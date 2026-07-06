"""Auto Scheduler - type 'Train Llama 3' and EON turns it into a concrete deployment: how many
GPUs, which node, a batch-size guess, a priority and an ETA. Placement reuses the same risk-aware
idea as the main scheduler (never a node that's about to fail), so a one-liner becomes one click."""
from __future__ import annotations

from eon.ai.catalog import match_model, size_multiplier, GPU_SPECS, BASELINE_GPU, gpu_rows


def _batch_size(model_vram_gb, gpus, per_gpu_vram):
    total = gpus * per_gpu_vram
    headroom = max(0.1, (total - model_vram_gb) / total)   # what's left for activations/batch
    return int(max(1, round(8 + headroom * 56)))           # lands ~8..64


def plan(snap, settings, request_text):
    text = (request_text or "").strip() or "custom job"
    prof = match_model(text)
    gpus = max(1, round(prof["gpus"] * size_multiplier(text)))
    low = text.lower()
    priority = 5 if any(w in low for w in ["urgent", "asap", "now", "priority"]) else 3

    rows = gpu_rows(snap)
    free_by_node, risk_by_node = {}, {}
    for g in rows:
        risk_by_node[g["node"]] = max(risk_by_node.get(g["node"], 0.0), g["risk"])
        if not g["allocated"] and g["health"] == "HEALTHY" and g["powered"]:
            free_by_node.setdefault(g["node"], []).append(g["gpu_id"])

    candidates = [(n, ids) for n, ids in free_by_node.items() if len(ids) >= gpus]
    # prefer the lowest-risk node, then the tightest fit (leaves whole nodes free)
    candidates.sort(key=lambda c: (risk_by_node.get(c[0], 0.0), len(c[1])))
    node = candidates[0][0] if candidates else None
    spanned = False
    if node is None:
        # no single node fits - span the job across the lowest-risk nodes (distributed training)
        pool, chosen = [], []
        for n in sorted(free_by_node, key=lambda n: risk_by_node.get(n, 0.0)):
            for gid in free_by_node[n]:
                pool.append(n)
        if len(pool) >= gpus:
            for n in pool[:gpus]:
                if n not in chosen:
                    chosen.append(n)
            node = "+".join(chosen)
            spanned = True

    per_gpu_vram = GPU_SPECS[BASELINE_GPU]["mem_gb"]
    batch = _batch_size(prof["vram_gb"], gpus, per_gpu_vram)
    speed = GPU_SPECS[BASELINE_GPU]["train_speed"]
    # more GPUs finish sooner, but sub-linearly (comms overhead)
    eta = round(prof["hours"] * (prof["gpus"] / max(1, gpus)) ** 0.8 / speed, 1)

    return {
        "request": text, "model": prof["name"], "gpus": gpus,
        "node": node, "batch_size": batch, "priority": priority, "eta_hours": eta,
        "placeable": node is not None, "spanned": spanned,
        "reason": (
            ((f"Distributed across {node} - {gpus} GPUs on the lowest-risk nodes. " if spanned
              else f"Placed on {node} (lowest failure risk, {gpus} free GPUs). ")
             + f"Batch ~{batch}, priority {priority}, ~{eta}h to finish.")
            if node else
            f"No {gpus} free healthy GPUs anywhere right now - free capacity or add nodes."),
        # what the one-click Deploy hands to the scheduler
        "deploy": {"gpus": gpus, "hours": eta, "priority": priority} if node else None,
    }
