"""AI Recommendations (Module 14). A continuous feed of the next best moves, read straight off the
live state. Each item is concrete (move / delay / merge / hibernate / wake / batch / carbon / budget)
and carries a reason, a confidence, and estimated savings + performance gain - so it reads like an
ops co-pilot, not a static tip list."""
from __future__ import annotations

from eon.ai.catalog import gpu_rows


def recommend(engine) -> dict:
    snap = engine.last_snapshot or engine.step()
    rows = gpu_rows(snap)
    ws = getattr(engine, "wstate", {}) or {}
    w = getattr(engine, "world", None)
    price = engine.s.gpu_price_per_hour
    recs = []

    at_risk = [g for g in rows if g["risk"] >= 0.5]
    idle = [g for g in rows if g["idle"]]
    powered = [g for g in rows if g["powered"]]
    util = snap.counters.utilization
    queue = ws.get("queue", 0)

    if at_risk:
        g = at_risk[0]
        recs.append({"action": f"Migrate {g['running_job'] or g['gpu_id']} off {g['gpu_id']}",
                     "reason": f"{round(g['risk']*100)}% failure risk - move before it drops the job",
                     "confidence": 92, "savings": round(price * 8), "perf_gain": 0, "kind": "reliability"})
    if len(idle) >= 1:
        recs.append({"action": f"Reclaim {len(idle)} idle GPU(s)",
                     "reason": "reserved but doing no work - money burning for nothing",
                     "confidence": 95, "savings": round(len(idle) * price * 8), "perf_gain": 0, "kind": "cost"})
    if util < 0.35 and len(powered) > 8:
        n = len(powered) // 3
        recs.append({"action": f"Hibernate ~{n} nodes",
                     "reason": f"cluster only {round(util*100)}% used - consolidate and sleep the rest",
                     "confidence": 88, "savings": round(n * price * 8), "perf_gain": 0, "kind": "packing"})
    if queue > len(powered) * 2:
        recs.append({"action": "Wake reserve capacity",
                     "reason": f"queue is {queue} deep vs {len(powered)} GPUs - jobs are waiting",
                     "confidence": 84, "savings": 0, "perf_gain": 25, "kind": "throughput"})
    if w and w.active and w.electricity_cost >= 1.3:
        recs.append({"action": "Defer batch jobs to the 04:00 green window",
                     "reason": f"electricity at {w.electricity_cost}x - off-peak is far cheaper & cleaner",
                     "confidence": 90, "savings": round(len(powered) * price * 3), "perf_gain": 0, "kind": "carbon"})
    starved = [g for g in rows if g.get("running_job") and 0 < g["util"] < 0.25]
    if starved:
        recs.append({"action": f"Reduce batch size on {starved[0]['gpu_id']}",
                     "reason": "GPU starved for data (low util, high memory) - smaller batches unblock it",
                     "confidence": 80, "savings": 0, "perf_gain": 18, "kind": "performance"})
    if w and w.active and w.temperature >= 12:
        recs.append({"action": "Throttle & rebalance hot nodes",
                     "reason": f"+{w.temperature}C fleet bias - shed load before thermal failures",
                     "confidence": 86, "savings": round(price * 6), "perf_gain": 0, "kind": "reliability"})
    if not recs:
        recs.append({"action": "Hold - cluster is healthy and efficient",
                     "reason": "no risks, little waste, queue under control",
                     "confidence": 96, "savings": 0, "perf_gain": 0, "kind": "ok"})
    return {"recommendations": recs[:6], "count": len(recs)}
