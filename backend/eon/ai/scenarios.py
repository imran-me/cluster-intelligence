"""Scenario Studio (Module 2). Each named scenario is a world preset - it reshapes traffic, power,
temperature, cost, carbon, failure rate and the job queue, then EON reacts live. Running one just
folds its deltas into the world config (via engine.apply_world) and, where it makes sense, seeds an
immediate event (a burst of jobs or a failure)."""
from __future__ import annotations

# name -> (world overrides, immediate {queue:+N, fail:bool}, one-line what-happens)
SCENARIOS = {
    "Morning Rush":        ({"traffic": "Spiky", "jobs_per_sec": 6, "training_pct": 20, "urgent_pct": 55}, {"queue": 400}, "Office login surge - inference-heavy, latency matters."),
    "Night Batch":         ({"traffic": "Seasonal", "jobs_per_sec": 4, "training_pct": 90, "electricity_cost": 0.5, "carbon_cost": 0.7}, {"queue": 250}, "Cheap, green off-peak hours - big training runs."),
    "Black Friday":        ({"traffic": "Spiky", "jobs_per_sec": 14, "urgent_pct": 70, "budget_pressure": 85}, {"queue": 3000}, "Retail traffic explodes - inference storm, budget on fire."),
    "Cyber Attack":        ({"failure_rate": "High", "packet_loss": 8, "network_delay": 180, "jobs_per_sec": 9}, {"queue": 1500}, "Malicious traffic + packet loss + node instability."),
    "GPU Failure":         ({"failure_rate": "High"}, {"fail": True}, "Hardware degrades - EON must predict and migrate."),
    "Power Crisis":        ({"power_limit": 55, "electricity_cost": 1.8, "temperature": 6}, {}, "Grid brownout - power capped, everything runs hot and dear."),
    "University Research Day": ({"traffic": "Seasonal", "training_pct": 85, "huge_jobs_pct": 40, "large_dataset_pct": 70}, {"queue": 600}, "Big parallel research jobs, huge datasets."),
    "Startup Product Launch":  ({"traffic": "Spiky", "jobs_per_sec": 8, "user_growth": 40, "urgent_pct": 60}, {"queue": 800}, "Viral launch - user growth spikes hour by hour."),
    "Hospital Emergency":  ({"urgent_pct": 90, "deadline_pct": 90, "failure_rate": "Low"}, {"queue": 300}, "Life-critical inference - deadlines are non-negotiable."),
    "Autonomous Vehicle Simulation": ({"training_pct": 70, "gpu_heavy_pct": 90, "huge_jobs_pct": 50}, {"queue": 500}, "Massive GPU-heavy simulation workloads."),
    "Government AI Census": ({"traffic": "Stable", "jobs_per_sec": 5, "large_dataset_pct": 90, "carbon": "Green First"}, {"queue": 1200}, "Enormous batch data crunch, green-first policy."),
    "Space Mission":       ({"urgent_pct": 80, "failure_rate": "Medium", "network_delay": 300}, {"queue": 200}, "High-latency links, zero tolerance for failure."),
    "Election Night":      ({"traffic": "Spiky", "jobs_per_sec": 12, "urgent_pct": 75, "budget_pressure": 70}, {"queue": 2500}, "Real-time tallying spike - inference under deadline."),
    "Financial Trading Peak": ({"urgent_pct": 95, "deadline_pct": 95, "network_delay": 5, "jobs_per_sec": 10}, {"queue": 1800}, "Microsecond-sensitive inference at market open."),
    "Streaming Platform Spike": ({"traffic": "Spiky", "jobs_per_sec": 13, "gpu_heavy_pct": 70}, {"queue": 2200}, "Prime-time recommendation + transcode load."),
    "Viral AI App":        ({"traffic": "Random", "jobs_per_sec": 11, "user_growth": 80}, {"queue": 3000}, "Unpredictable viral traffic, explosive user growth."),
    "Datacenter Cooling Failure": ({"temperature": 22, "failure_rate": "High", "power_limit": 70}, {"fail": True}, "Cooling down - fleet overheats, failures cascade."),
    "Electricity Price Spike": ({"electricity_cost": 2.4, "carbon_cost": 1.6}, {}, "Energy market spike - EON must shift work to cheap hours."),
    "Natural Disaster":    ({"failure_rate": "Catastrophic", "packet_loss": 15, "power_limit": 45}, {"fail": True, "queue": 500}, "Region degraded - power, network and nodes all hit."),
    "Cluster Expansion":   ({"gpu_inventory": 96, "traffic": "Stable", "jobs_per_sec": 6}, {"queue": 400}, "New GPUs arrive - EON rebalances onto fresh capacity."),
}


def list_scenarios():
    return [{"name": n, "detail": d} for n, (o, e, d) in SCENARIOS.items()]


def run(engine, name: str) -> dict:
    entry = SCENARIOS.get(name)
    if not entry:
        return {"ok": False, "error": f"unknown scenario '{name}'"}
    overrides, event, detail = entry
    engine.apply_world(overrides)
    if event.get("queue"):
        engine.inject_jobs(int(event["queue"]))
    if event.get("fail") and hasattr(engine.adapter, "inject_failure"):
        engine.adapter.inject_failure()
    if getattr(engine, "journal", None):
        engine.journal.record(
            observation=f"Scenario launched: {name}", reasoning=detail,
            action=f"apply world '{name}'", outcome="world reshaped; EON now managing it live",
            lesson="Different worlds demand different strategies - the same brain adapts.",
            confidence=90)
    return {"ok": True, "name": name, "detail": detail, "world": engine.world.dict()}
