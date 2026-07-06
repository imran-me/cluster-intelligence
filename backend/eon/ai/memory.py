"""Compute Memory - EON's recall. When a problem shows up, it searches the Decision Journal for
times it handled the same kind of thing before ("seen this 3x - last time a migrate fixed it"),
so decisions get better with experience instead of starting from scratch each time. The 'apply'
action reuses that remembered fix on the current incident."""
from __future__ import annotations

from eon.ai import workload as _workload


def similar_workloads(engine, params: dict | None = None) -> dict:
    """M11 - given a workload, find similar past ones EON has placed and recommend a strategy."""
    wl = params if (params and "dna" in params) else _workload.generate(params or {})
    dna = wl["dna"]
    mem = [m for m in (getattr(engine, "workload_memory", []) or [])]
    scored = []
    for m in mem:
        same = sum(1 for k in dna if m["dna"].get(k, {}).get("tag") == dna[k]["tag"])
        scored.append((round(same / len(dna) * 100), m))
    scored = [s for s in scored if s[0] >= 50]
    scored.sort(key=lambda s: s[0], reverse=True)
    if not scored:
        return {"found": 0, "query": {"model": wl["summary"]["model_type"], "mode": wl["summary"]["mode"]},
                "hint": "No similar workload on record yet - EON will remember this one."}
    placed = [m for _, m in scored if m["outcome"] == "placed"]
    top = scored[0][1]
    return {
        "found": len(scored),
        "query": {"model": wl["summary"]["model_type"], "mode": wl["summary"]["mode"], "gpus": wl["deploy"]["gpus"]},
        "match_pct": scored[0][0],
        "success_rate": round(len(placed) / len(scored) * 100),
        "previous_cluster": top["cluster"],
        "previous_cost": round(sum(m["cost"] for _, m in scored) / len(scored), 2),
        "strategy": (f"Last {len(scored)} similar {top['model']} jobs placed best on {top['cluster']} "
                     f"({top['node']}) - reuse that cluster and pack tight."),
    }


def _top_failure(snap):
    for i in snap.incidents:
        if i.type.value == "failure" and i.status.value in ("active", "acknowledged"):
            return i
    return None


def recall(engine):
    """What have we seen like the current top problem, and how did we resolve it before?"""
    snap = engine.last_snapshot or engine.step()
    top = _top_failure(snap)
    entries = engine.journal.recent(200) if getattr(engine, "journal", None) else []
    if not top:
        # no live incident - surface the most recent lesson so the panel is never empty
        last = entries[0] if entries else None
        return {"problem": None, "found": len(entries), "last": last,
                "hint": (f"{len(entries)} decisions on record."
                         if entries else "No decisions logged yet - act on an incident to teach EON.")}

    verb = (top.recommended_action.type.value if top.recommended_action else "migrate")
    similar = [e for e in entries if (e.get("action") or "").split(" ")[0] == verb]
    last = similar[0] if similar else None
    return {
        "problem": top.title,
        "verb": verb,
        "found": len(similar),
        "last": last,
        "hint": (f"Seen {len(similar)} case(s) like this - last time a '{verb}' worked "
                 f"(confidence {last['confidence']}%)." if last
                 else f"First time seeing '{top.title}' - no prior case to draw on yet."),
    }


def apply(engine):
    """Reuse the remembered fix: enact the current top failure incident (same call the button uses)."""
    snap = engine.last_snapshot or engine.step()
    top = _top_failure(snap)
    if not top:
        return {"ok": False, "message": "nothing to apply a remembered fix to right now"}
    res = engine.enact_incident(top.id)     # this also writes a fresh Journal entry via the Actioner
    return {"ok": bool(res and res.ok),
            "message": res.message if res else "no action",
            "target": top.target}
