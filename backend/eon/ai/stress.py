"""Stress Test Center (Module 4). Two kinds of stress: raw job floods (100 .. 100000) that pour
straight into the fluid world queue, and named chaos events that reshape the world AND flood it.
Every test flips the world active and lets EON's normal loop react - predictions, migrations,
reclaim, scheduling all kick in on their own."""
from __future__ import annotations

STRESS_EVENTS = {
    "Flash Crowd":            ({"traffic": "Spiky", "jobs_per_sec": 12, "urgent_pct": 70}, 5000, False),
    "Queue Explosion":        ({"jobs_per_sec": 16}, 30000, False),
    "GPU Meltdown":           ({"failure_rate": "Catastrophic", "temperature": 14}, 500, True),
    "Memory Leak":            ({"memory_heavy_pct": 90, "temperature": 8}, 1500, False),
    "Network Congestion":     ({"packet_loss": 12, "network_delay": 220}, 2000, False),
    "Power Failure":          ({"power_limit": 40, "electricity_cost": 2.0}, 800, True),
    "Disk Failure":           ({"large_dataset_pct": 90, "failure_rate": "Medium"}, 1200, True),
    "Slow Storage":           ({"large_dataset_pct": 80, "network_delay": 90}, 2500, False),
    "Region Failure":         ({"failure_rate": "Catastrophic", "power_limit": 45, "packet_loss": 10}, 1000, True),
    "Node Failure":           ({"failure_rate": "High"}, 300, True),
    "Massive AI Training Day": ({"training_pct": 95, "huge_jobs_pct": 60, "gpu_heavy_pct": 90}, 4000, False),
    "Inference Storm":        ({"training_pct": 10, "urgent_pct": 85, "jobs_per_sec": 13}, 9000, False),
    "Mixed Workload Storm":   ({"traffic": "Random", "jobs_per_sec": 12}, 12000, True),
}
JOB_FLOODS = [100, 1000, 5000, 10000, 50000, 100000]


def flood(engine, n: int) -> dict:
    n = max(1, int(n))
    depth = engine.inject_jobs(n)
    if getattr(engine, "journal", None):
        engine.journal.record(
            observation=f"Stress flood: {n:,} jobs injected", reasoning="load test",
            action=f"inject {n} jobs", outcome=f"queue now {depth:,} deep - EON absorbing",
            lesson="Fluid queueing lets the brain stay responsive even under a 100k-job flood.",
            confidence=85)
    return {"ok": True, "injected": n, "queue": depth}


def event(engine, name: str) -> dict:
    ent = STRESS_EVENTS.get(name)
    if not ent:
        return {"ok": False, "error": f"unknown stress event '{name}'"}
    overrides, jobs, fail = ent
    engine.apply_world(overrides)
    engine.inject_jobs(jobs)
    if fail and hasattr(engine.adapter, "inject_failure"):
        engine.adapter.inject_failure()
        engine.adapter.inject_failure()
    if getattr(engine, "journal", None):
        engine.journal.record(
            observation=f"Stress event: {name}", reasoning="chaos test",
            action=f"apply stress '{name}'", outcome=f"world reshaped + {jobs:,} jobs queued",
            lesson="Adversarial conditions are where autonomous ops earns its keep.",
            confidence=87)
    return {"ok": True, "name": name, "injected": jobs, "world": engine.world.dict()}
