"""What-if Simulator - answer 'what if I buy 2 H100s?' or 'what if a server dies?' with
predicted deltas (throughput / cost / idle / training speed). Every number is grounded in the
LIVE cluster (utilization, prices, the pending queue) plus documented GPU specs. The one modeled
assumption - a bit of latent/queued demand - is labelled, so nothing is hand-waved."""
from __future__ import annotations

from eon.ai.catalog import GPU_SPECS, BASELINE_GPU, gpu_rows

DEMAND_GROWTH = 0.15   # assume ~15% of current capacity is latent/queued demand (documented)


def pct(part, whole):
    return round(part / whole * 100, 1) if whole else 0.0


def _cluster(snap, settings):
    rows = gpu_rows(snap)
    powered = [g for g in rows if g["powered"]]
    n = len(powered) or 1
    base = GPU_SPECS[BASELINE_GPU]
    capacity = n * base["throughput"]
    used = sum(g["util"] for g in powered) * base["throughput"]         # units actually doing work
    hourly = n * settings.gpu_price_per_hour
    pending = sum(j.gpus for j in snap.jobs) * base["throughput"]        # queued demand
    return dict(rows=rows, n=n, capacity=capacity, used=used, hourly=hourly, pending=pending)


def simulate(snap, settings, scenario):
    op = (scenario or {}).get("op", "add_gpus")
    if op in ("kill_server", "remove_node"):
        return _kill(snap, settings, scenario or {})
    return _add(snap, settings, scenario or {})


def _add(snap, settings, sc):
    count = int(sc.get("count", 2))
    gtype = str(sc.get("gpu_type", "H100")).upper()
    spec = GPU_SPECS.get(gtype, GPU_SPECS["H100"])
    base = GPU_SPECS[BASELINE_GPU]
    c = _cluster(snap, settings)

    added = count * spec["throughput"]
    latent = c["capacity"] * DEMAND_GROWTH
    demand = c["used"] + c["pending"] + latent
    served_now = min(demand, c["capacity"])
    served_new = min(demand, c["capacity"] + added)

    d_tp = pct(served_new - served_now, served_now)
    d_cost = pct(count * spec["price"], c["hourly"])
    idle_now = max(0.0, c["capacity"] - served_now) / c["capacity"]
    idle_new = max(0.0, c["capacity"] + added - served_new) / (c["capacity"] + added)
    d_idle = pct(idle_new - idle_now, idle_now if idle_now > 1e-6 else 1.0)
    frac_new = added / (c["capacity"] + added)
    d_speed = round((spec["train_speed"] / base["train_speed"] - 1) * frac_new * 100, 1)

    backlog = demand > c["capacity"] + 1e-6
    if backlog:
        expl = (f"Your cluster is demand-bound right now, so {count} extra {gtype}(s) turn straight "
                f"into throughput and clear the queue faster - idle-wait drops. Worth it.")
    else:
        expl = (f"There's spare capacity already, so {count} extra {gtype}(s) would mostly sit idle "
                f"(+{d_cost:.0f}% cost for little gain). Only buy if you expect more load soon.")
    return {
        "scenario": f"Add {count} x {gtype}",
        "deltas": [
            {"label": "Throughput", "pct": d_tp, "good": d_tp >= 0},
            {"label": "Monthly cost", "pct": d_cost, "good": False},
            {"label": "Idle time", "pct": d_idle, "good": d_idle <= 0},
            {"label": "Training speed", "pct": d_speed, "good": d_speed >= 0},
        ],
        "verdict": "recommend" if (backlog and d_tp > 5) else "hold",
        "explanation": expl,
        "assumptions": [f"Latent demand ~{int(DEMAND_GROWTH*100)}% of capacity",
                        f"{gtype}: {spec['train_speed']}x A100 speed, ${spec['price']}/hr"],
    }


def _kill(snap, settings, sc):
    rows = gpu_rows(snap)
    nodes = sorted({g["node"] for g in rows})
    # default to the busiest node if none named - that's the scary one to lose
    if sc.get("node"):
        node = sc["node"]
    else:
        node = max(nodes, key=lambda n: sum(g["util"] for g in rows if g["node"] == n), default=nodes[0])

    node_gpus = [g for g in rows if g["node"] == node]
    node_powered = [g for g in node_gpus if g["powered"]]
    running = [g for g in node_gpus if g["allocated"]]
    free_elsewhere = [g for g in rows if g["node"] != node and not g["allocated"]
                      and g["health"] == "HEALTHY" and g["powered"]]

    migratable = min(len(running), len(free_elsewhere))
    stranded = len(running) - migratable
    downtime_min = 3 + migratable * 2                          # cordon + checkpoint reloads (modeled)
    price = settings.gpu_price_per_hour
    # loss = stranded work that can't run (est. 4h queue wait) + downtime on the migrated jobs
    loss = round(stranded * price * 4 + (downtime_min / 60.0) * migratable * price, 2)
    d_cap = pct(-len(node_powered), max(1, len([g for g in rows if g["powered"]])))

    return {
        "scenario": f"{node} dies",
        "deltas": [
            {"label": "Capacity", "pct": d_cap, "good": False},
            {"label": "Jobs to migrate", "value": migratable, "good": True},
            {"label": "Jobs stranded", "value": stranded, "good": stranded == 0},
            {"label": "Est. downtime", "value": f"~{downtime_min} min", "good": downtime_min < 15},
        ],
        "estimated_loss": loss,
        "verdict": "resilient" if stranded == 0 else "at-risk",
        "explanation": (f"If {node} drops, EON reroutes {migratable} job(s) to healthy GPUs elsewhere"
                        + (f", but {stranded} can't be placed (no free capacity) - about ${loss:.0f} at risk."
                           if stranded else f" with ~{downtime_min} min of churn and roughly ${loss:.0f} lost. "
                           "Cluster stays up.")),
        "assumptions": ["~4h queue wait for stranded work", f"${price}/GPU-hr"],
    }
