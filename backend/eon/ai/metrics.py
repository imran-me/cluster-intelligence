"""Metrics (Module 16). One enterprise scoreboard, all derived from the live simulated state so it
moves with everything else. Cluster IQ, Cluster Mood, business impact, savings, jobs, failures,
latency, and the 'how automated / how happy / how efficient' scores an ops centre would show."""
from __future__ import annotations

from eon.ai.catalog import gpu_rows


def _mood(util, at_risk, failing_now):
    if failing_now or at_risk >= 3:
        return "Critical"
    if util > 0.9 or at_risk >= 1:
        return "Stressed"
    if util > 0.55:
        return "Busy"
    return "Calm"


def compute(engine) -> dict:
    snap = engine.last_snapshot or engine.step()
    c = snap.counters
    ws = getattr(engine, "wstate", {}) or {}
    w = getattr(engine, "world", None)
    rows = gpu_rows(snap)
    powered = [g for g in rows if g["powered"]]
    at_risk = sum(1 for g in rows if g["risk"] >= 0.5)
    failed = sum(1 for g in rows if g["health"] == "FAILED")
    util = c.utilization

    completed = ws.get("completed", 0)
    delayed = ws.get("delayed", 0)
    queue = ws.get("queue", 0)
    total_jobs = max(1, completed + delayed)

    # Cluster IQ: a 0-200 composite - reward high (but not maxed) utilization, punish risk/queue
    iq = 100 + int(util * 60) - at_risk * 12 - failed * 15 - min(30, queue // 200)
    iq = max(10, min(200, iq))

    net_delay = getattr(w, "network_delay", 20) if w else 20
    avg_latency = round(net_delay + (queue / max(1, len(powered))) * 1.5 + at_risk * 8)
    completion_rate = round(completed / total_jobs * 100)
    prevented = c.failures_prevented

    # money/energy/carbon
    money_saved = round(c.dollars_saved_today)
    energy_saved = round(c.kwh_saved, 1)
    carbon_saved = round(c.kwh_saved * 0.4, 1)      # kg CO2 at ~400 g/kWh
    business_impact = round(money_saved + completed * 3 + prevented * 500)

    automation = min(100, 60 + prevented * 6 + c.gpus_reclaimed * 3)
    satisfaction = max(20, min(100, 100 - delayed // 5 - at_risk * 4 - max(0, avg_latency - 40) // 3))
    efficiency = max(10, min(100, round(util * 100) - min(40, queue // 100) + prevented * 2))
    confidence = max(50, min(99, 92 - at_risk * 5 - failed * 6))

    return {
        "cluster_iq": iq,
        "cluster_mood": _mood(util, at_risk, failed > 0),
        "business_impact": business_impact,
        "money_saved": money_saved,
        "energy_saved_kwh": energy_saved,
        "carbon_saved_kg": carbon_saved,
        "jobs_completed": completed,
        "jobs_delayed": delayed,
        "queue": queue,
        "predicted_failures": c.failures_predicted,
        "prevented_failures": prevented,
        "recovered_nodes": c.gpus_reclaimed,
        "avg_latency_ms": avg_latency,
        "decision_confidence": confidence,
        "automation_score": automation,
        "customer_satisfaction": satisfaction,
        "operational_efficiency": efficiency,
        "completion_rate": completion_rate,
        "utilization_pct": round(util * 100),
        "gpus": len(powered),
        "world": (w.label if w and w.active else "Seeded demo") if w else "Seeded demo",
    }
