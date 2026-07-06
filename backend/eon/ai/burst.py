"""Burst Prediction (Module 8). Looks ahead over the next 12 hours and projects the workload wave -
expected jobs, GPU usage, queue depth and cost per hour - from the world's traffic pattern. Names
the notable moments (9am rush, lunch drop, night batch...) so a human sees the day coming."""
from __future__ import annotations

from eon.core.world import TRAFFIC

LABELS = {  # hour -> a human name for the notable beats
    9: "9 AM Office Rush", 13: "Lunch Drop", 17: "Friday Evening", 20: "Prime-time Spike",
    23: "Night Batch", 8: "Monday Peak", 0: "Weekend Idle",
}


def _hour(engine):
    from eon.core.world import _hour as wh
    return wh(engine.state.model_minutes)


def forecast(engine) -> dict:
    w = getattr(engine, "world", None)
    pattern = TRAFFIC.get(getattr(w, "traffic", "Stable") if w else "Stable", TRAFFIC["Stable"])
    base_rate = (w.jobs_per_sec if w and w.active else 1.5)
    gpus = len([g for g in engine.adapter.gpus.values() if getattr(g, "powered", True)]) or 32
    price = engine.s.gpu_price_per_hour
    now = _hour(engine)

    series = []
    for i in range(12):
        h = (now + i) % 24
        mult = pattern[h]
        jobs = round(base_rate * 120 * mult)                     # expected jobs that hour
        gpu_use = round(min(100, 30 + mult * 55))                # % expected GPU usage
        queue = max(0, round((jobs - gpu_use / 100 * gpus * 30)))
        cost = round(gpu_use / 100 * gpus * price)
        series.append({"hour": h, "label": f"{h:02d}:00", "jobs": jobs,
                       "gpu_pct": gpu_use, "queue": queue, "cost": cost,
                       "peak": h in LABELS, "name": LABELS.get(h, "")})
    peak = max(series, key=lambda s: s["jobs"])
    return {"series": series, "now_hour": now,
            "next_peak": {"hour": peak["hour"], "label": peak["label"],
                          "name": peak["name"] or "peak load", "jobs": peak["jobs"]}}
