"""Curiosity Engine - when the cluster is quiet, EON doesn't sit idle; it runs safe What-if
Digital-Twin simulations in the background and keeps the interesting findings. Everything runs on
the read-only twin (never touches live state), so it's always safe, and the probe order is fixed
so a demo grows the same insights every time."""
from __future__ import annotations

from eon.ai import whatif as _whatif

# a small rotation of safe questions to ask the twin while there's spare capacity
PROBES = [
    {"op": "add_gpus", "count": 2, "gpu_type": "H100"},
    {"op": "kill_server"},
    {"op": "add_gpus", "count": 4, "gpu_type": "A100"},
]
EVERY_TICKS = 5          # only probe occasionally, so insights accrue calmly
UTIL_CEILING = 0.6       # "quiet enough to explore" threshold
MAX_INSIGHTS = 8


def observe(engine):
    """Called each tick. If the cluster is quiet, run one twin probe and keep any new insight."""
    snap = engine.last_snapshot
    if snap is None:
        return
    insights = getattr(engine, "curiosity_insights", None)
    if insights is None:
        insights = engine.curiosity_insights = []
    if snap.counters.utilization > UTIL_CEILING:
        return
    if snap.tick % EVERY_TICKS != 0:
        return
    probe = PROBES[(snap.tick // EVERY_TICKS) % len(PROBES)]
    try:
        r = _whatif.simulate(snap, engine.s, probe)     # read-only twin, safe by construction
    except Exception:
        return
    text = f"{r['scenario']}: {r['explanation']}"
    if text not in [i["text"] for i in insights]:       # dedupe
        insights.insert(0, {"tick": snap.tick, "scenario": r["scenario"], "text": text,
                            "verdict": r.get("verdict", "")})
        del insights[MAX_INSIGHTS:]


def insights(engine):
    return {"insights": getattr(engine, "curiosity_insights", []) or []}
