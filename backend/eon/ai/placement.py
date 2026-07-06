"""Intelligent Placement - Modules 5, 6 and 7 in one decision, because they're facets of the same
question: where should this workload run?

  M5 Cluster Intelligence - score every criterion (complexity, runtime, deadline, cost, risk, GPU/
     memory/power need, carbon, historical similarity, budget, priority, company importance,
     confidence) and pick the Best Cluster / Node / GPU + expected finish + a plain-English reason.
  M6 Economic Scheduler   - prefer packing into an already-active cluster over waking idle infra;
     report Money / Energy / GPU saved by NOT spinning up a fresh node.
  M7 Cluster Packing      - show utilization before/after and which nodes can stay hibernated.

Every placement is remembered (engine.workload_memory) so Compute Memory can learn from it."""
from __future__ import annotations

from eon.ai.catalog import gpu_rows
from eon.ai import workload as _workload

# rough "how much does this customer matter" weighting for the priority/importance criterion
COMPANY_IMPORTANCE = {"Bank": 95, "Hospital": 92, "Government": 88, "Media": 70,
                      "University": 65, "Retail": 75, "Startup": 60}
IDLE_NODE_WATTS = 8 * 60.0     # a woken-but-idle 8-GPU node's baseline draw


def _clusters(rows):
    """Group nodes into 2-3 'clusters' (zones) so Best Cluster is meaningful, not just Best Node."""
    nodes = sorted({g["node"] for g in rows})
    zones = {}
    for i, n in enumerate(nodes):
        zones.setdefault(f"cluster-{chr(65 + i // 2)}", []).append(n)   # A,A,B,B,C,C...
    return zones


def place(engine, workload: dict | None = None) -> dict:
    snap = engine.last_snapshot or engine.step()
    rows = gpu_rows(snap)
    # accept a full workload (from the generator) or raw params, or nothing (make one up)
    wl = workload if (workload and "dna" in workload) else _workload.generate(workload or {})
    summ, dna, est = wl["summary"], wl["dna"], wl["estimates"]
    need = max(1, int(wl["deploy"]["gpus"]))
    runtime = est["runtime_h"]
    price = engine.s.gpu_price_per_hour

    by_node: dict[str, list] = {}
    for g in rows:
        by_node.setdefault(g["node"], []).append(g)

    def free(n):
        return [g for g in by_node[n] if g["powered"] and not g["allocated"]
                and g["health"] == "HEALTHY" and g["risk"] < 0.45]

    def is_active(n):
        return any(g["allocated"] for g in by_node[n])

    def node_risk(n):
        return sum(g["risk"] for g in by_node[n]) / max(1, len(by_node[n]))

    zones = _clusters(rows)
    free_by_node = {n: free(n) for n in by_node}
    idle_nodes = [n for n in by_node if not is_active(n)]

    # pick a scope that fits `need`: a single node first (best packing), then a cluster (span),
    # then the whole fleet. Prefer already-active capacity so we don't wake idle infra (M6).
    chosen, scope = [], "none"
    single = [n for n in by_node if len(free_by_node[n]) >= need]
    if single:
        chosen, scope = [max(single, key=lambda n: (is_active(n), -node_risk(n), -len(free_by_node[n])))], "single"
    else:
        for z, ns in sorted(zones.items(), key=lambda kv: -sum(is_active(n) for n in kv[1])):
            if sum(len(free_by_node[n]) for n in ns) >= need:
                chosen, scope = [n for n in ns if free_by_node[n]], "cluster"
                break
        if not chosen and sum(len(v) for v in free_by_node.values()) >= need:
            chosen, scope = [n for n in by_node if free_by_node[n]], "fleet"

    if chosen:
        best_cluster = ("fleet-wide" if scope == "fleet"
                        else next((z for z, ns in zones.items() if chosen[0] in ns), "fleet-wide"))
        best_node = chosen[0] if scope == "single" else "+".join(chosen[:3])
        pool = [g for n in chosen for g in free_by_node[n]]
        best_gpu = sorted(pool, key=lambda g: (g["risk"], g["temp"]))[0]["gpu_id"] if pool else "n/a"
        woke_fresh = not any(is_active(n) for n in chosen)
    else:
        best_cluster, best_node, best_gpu, woke_fresh = "n/a", "needs capacity", "n/a", True

    # --- economic (M6): packing into active capacity avoids powering idle nodes for `runtime` h ---
    nodes_reused = sum(1 for n in chosen if is_active(n))
    money_saved = round(nodes_reused * 8 * price * runtime * 0.25, 2) if not woke_fresh else 0.0
    energy_saved = round(nodes_reused * IDLE_NODE_WATTS / 1000.0 * runtime, 2) if not woke_fresh else 0.0
    gpu_saved = min(need, nodes_reused * 8) if not woke_fresh else 0

    # --- packing (M7): utilization before/after across the chosen scope ---
    util_before = round(snap.counters.utilization * 100)
    if chosen:
        cap = sum(len(by_node[n]) for n in chosen)
        used_before = sum(1 for n in chosen for g in by_node[n] if g["allocated"])
        util_after_node = round(min(cap, used_before + need) / max(1, cap) * 100)
    else:
        util_after_node = util_before
    hibernated = len(idle_nodes)

    # --- criteria scoreboard (M5) ---
    def sc(v): return int(max(0, min(100, v)))
    crit = {
        "Complexity": est["complexity"], "Runtime": sc(runtime * 4),
        "Deadline": sc(100 - summ["deadline_h"] * 2), "Cost": sc(est["cost"] / 60),
        "Risk": sc((sum(node_risk(n) for n in chosen) / len(chosen)) * 100) if chosen else 20,
        "GPU Need": sc(need * 4), "Memory Need": dna["Memory Heavy"]["score"],
        "Power Need": sc(need * 5), "Carbon": {"Green First": 90, "Balanced": 55, "Ignore": 20}.get(summ["carbon_preference"], 55),
        "Priority": sc((6 - int(summ["priority"])) * 20),
        "Company Importance": COMPANY_IMPORTANCE.get(summ["company_type"], 65),
        "Historical Similarity": _similarity_pct(engine, dna),
        "Budget": sc(100 - est["cost"] / max(1, float(summ["budget"])) * 100) if summ.get("budget") else 60,
        "Confidence": est["confidence"],
    }

    job = f"{need} GPUs for a {summ['model_type']} {summ['mode'].lower()} job"
    if not chosen:
        reason = f"{job}, but the cluster is full - recommend waking reserve capacity or expanding the fleet."
    elif woke_fresh:
        reason = (f"{job}. No active cluster had room, so waking {best_node} "
                  f"({'spanned' if scope != 'single' else 'single node'}); coolest low-risk GPUs chosen. ~{runtime}h.")
    else:
        reason = (f"{job}. Packed onto {best_node} ({'spanned across the cluster' if scope != 'single' else 'already active'}) "
                  f"- no idle cluster woken, saving ~${money_saved:.0f} and {energy_saved:.0f} kWh. ~{runtime}h.")

    result = {
        "workload": {"model": summ["model_type"], "mode": summ["mode"], "gpus": need,
                     "runtime_h": runtime, "company": summ["company_type"]},
        "best_cluster": best_cluster or "-",
        "best_node": best_node or "needs capacity",
        "best_gpu": best_gpu or "-",
        "expected_finish_h": runtime,
        "reason": reason,
        "criteria": crit,
        "economic": {"strategy": "pack into active cluster" if not woke_fresh else "wake capacity",
                     "money_saved": money_saved, "energy_saved_kwh": energy_saved, "gpu_saved": gpu_saved},
        "packing": {"util_before": util_before, "util_after_node": util_after_node,
                    "hibernated_nodes": hibernated, "fit": "tight" if best_node else "none"},
        "confidence": est["confidence"],
    }
    _remember(engine, wl, result)
    return result


def _similarity_pct(engine, dna) -> int:
    mem = getattr(engine, "workload_memory", []) or []
    if not mem:
        return 0
    best = 0
    for m in mem:
        same = sum(1 for k in dna if m["dna"].get(k, {}).get("tag") == dna[k]["tag"])
        best = max(best, round(same / len(dna) * 100))
    return best


def _remember(engine, wl, result):
    mem = getattr(engine, "workload_memory", None)
    if mem is None:
        mem = engine.workload_memory = []
    mem.insert(0, {
        "model": wl["summary"]["model_type"], "mode": wl["summary"]["mode"],
        "company": wl["summary"]["company_type"], "gpus": wl["deploy"]["gpus"],
        "dna": wl["dna"], "cost": wl["estimates"]["cost"],
        "cluster": result["best_cluster"], "node": result["best_node"],
        "outcome": "placed" if result["best_node"] != "needs capacity" else "queued",
    })
    del mem[40:]
