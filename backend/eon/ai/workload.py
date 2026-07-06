"""AI Workload Generator (Module 1). Turns a business description into a realistic workload plus
its 'Workload DNA' - the shape that tells EON how to place it. Deterministic: the same inputs give
the same DNA every time (we seed a local RNG from the inputs), so a demo is reproducible."""
from __future__ import annotations
import random

MODELS = ["LLM", "Vision", "Speech", "Robotics", "Agents", "Recommender", "Diffusion"]
COMPANIES = ["Startup", "Hospital", "Bank", "University", "Government", "Retail", "Media"]
REGIONS = ["US-East", "US-West", "EU-West", "Asia-Pacific", "South-Asia"]


def _rng(params: dict) -> random.Random:
    key = "|".join(f"{k}={params.get(k)}" for k in sorted(params)) if params else "default"
    return random.Random(hash(key) & 0xffffffff)


def generate(params: dict) -> dict:
    p = dict(params or {})
    rng = _rng(p)
    model = p.get("model_type") or rng.choice(MODELS)
    company = p.get("company_type") or rng.choice(COMPANIES)
    mode = p.get("mode") or rng.choice(["Training", "Inference"])
    training = mode == "Training"
    users = int(p.get("users") or rng.choice([500, 5000, 50000, 500000]))
    dataset_gb = int(p.get("dataset_size") or rng.choice([10, 100, 500, 2000, 8000]))
    gpus = int(p.get("gpu_requirement") or max(1, min(64, {
        "LLM": 16, "Vision": 8, "Speech": 4, "Robotics": 8, "Agents": 6,
        "Recommender": 4, "Diffusion": 12}.get(model, 4) * (2 if training else 1))))
    runtime_h = round(float(p.get("runtime") or (gpus * (1.4 if training else 0.2) + dataset_gb / 500.0)), 1)

    # --- Workload DNA (0..100 traits) ---
    gpu_heavy = min(100, 40 + gpus * 3 + (25 if model in ("LLM", "Diffusion", "Vision") else 0))
    memory_heavy = min(100, 30 + (dataset_gb // 100) * 6 + (30 if model == "LLM" else 0))
    latency_sensitive = min(100, (80 if not training else 20) + (users // 20000))
    parallel_friendly = min(100, (75 if training else 30) + gpus * 2)
    storage_heavy = min(100, 20 + (dataset_gb // 80) * 8)
    checkpoint_required = training and runtime_h >= 3

    price = 2.5
    est_cost = round(gpus * price * runtime_h, 2)
    complexity = min(100, round((gpu_heavy * .3 + memory_heavy * .25 + parallel_friendly * .2 +
                                 storage_heavy * .15 + (dataset_gb / 100) * .1)))
    difficulty = min(100, round(complexity * .6 + (30 if training else 10) +
                                (15 if latency_sensitive > 70 else 0)))
    confidence = max(55, 98 - difficulty // 4 - (10 if dataset_gb > 4000 else 0))

    def tag(v): return "High" if v >= 66 else ("Medium" if v >= 33 else "Low")
    return {
        "summary": {
            "company_type": company, "industry": p.get("industry") or company,
            "users": users, "region": p.get("region") or rng.choice(REGIONS),
            "model_type": model, "mode": mode, "dataset_gb": dataset_gb,
            "runtime_h": runtime_h, "deadline_h": int(p.get("deadline") or round(runtime_h * 2)),
            "budget": p.get("budget") or est_cost * 1.4, "sla": p.get("sla") or "99.5%",
            "gpu_req": gpus, "cpu_req": p.get("cpu_requirement") or gpus * 4,
            "memory_req_gb": p.get("memory_requirement") or gpus * 40,
            "network_req": p.get("network_requirement") or ("High" if training else "Medium"),
            "storage_req_gb": p.get("storage_requirement") or dataset_gb,
            "priority": p.get("priority") or (rng.choice([1, 2]) if not training else rng.choice([3, 4])),
            "risk_tolerance": p.get("risk_tolerance") or "Medium",
            "carbon_preference": p.get("carbon_preference") or "Balanced",
        },
        "dna": {
            "GPU Heavy": {"score": gpu_heavy, "tag": tag(gpu_heavy)},
            "Memory Heavy": {"score": memory_heavy, "tag": tag(memory_heavy)},
            "Latency Sensitive": {"score": latency_sensitive, "tag": tag(latency_sensitive)},
            "Parallel Friendly": {"score": parallel_friendly, "tag": tag(parallel_friendly)},
            "Storage Heavy": {"score": storage_heavy, "tag": tag(storage_heavy)},
            "Checkpoint Required": {"score": 100 if checkpoint_required else 0,
                                    "tag": "Yes" if checkpoint_required else "No"},
        },
        "estimates": {
            "runtime_h": runtime_h, "cost": est_cost,
            "complexity": complexity, "difficulty": difficulty, "confidence": confidence,
        },
        "deploy": {"gpus": gpus, "hours": runtime_h,
                   "priority": p.get("priority") or (2 if not training else 3)},
    }
