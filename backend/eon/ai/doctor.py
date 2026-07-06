"""Cluster Doctor - instead of another chart, it names the ROOT CAUSE in plain English, with a
confidence score and concrete fixes. Rule/heuristic reasoning over the live signals (util, temp,
memory, throttling, ECC, model risk). Explainable by design - you can check every call."""
from __future__ import annotations
import statistics

from eon.ai.catalog import gpu_rows


def _dx(title, target, conf, sev, cause, evidence, fixes):
    return {"title": title, "target": target, "confidence": int(conf), "severity": sev,
            "root_cause": cause, "evidence": evidence, "fixes": fixes}


def _sev(s):
    return {"none": 0, "low": 1, "medium": 2, "high": 3}.get(s, 0)


def diagnose(snap, settings):
    rows = gpu_rows(snap)
    dx = []
    for g in rows:
        if not g["powered"]:
            continue
        # the classic: job running, GPU barely used, but memory still full -> starved by the input pipeline
        if g["allocated"] and g["running_job"] and 0.03 < g["util"] < 0.35 and g["mem"] > 0.5 and not g["throttled"]:
            conf = min(97, 70 + (0.5 - g["util"]) * 60 + (g["mem"] - 0.5) * 30)
            dx.append(_dx("Data-loader bottleneck", g["gpu_id"], conf, "high",
                f"Busy with a job but only {g['util']*100:.0f}% utilized while VRAM sits at {g['mem']*100:.0f}% "
                "- the GPU is waiting on data, not computing.",
                [f"GPU util {g['util']*100:.0f}%", f"VRAM {g['mem']*100:.0f}%", "no throttling"],
                ["Increase dataloader workers / prefetch factor",
                 "Enable pinned memory + non_blocking host->device copies",
                 "Move the dataset to faster NVMe or cache it in RAM"]))
        elif g["throttled"] or g["temp"] >= 84:
            conf = min(96, 75 + (g["temp"] - 82) * 3)
            dx.append(_dx("Thermal throttling", g["gpu_id"], conf, "high",
                f"{g['gpu_id']} is at {g['temp']:.0f}C and clocking itself down to stay cool - you're losing performance.",
                [f"temp {g['temp']:.0f}C", "throttling" if g["throttled"] else "near thermal limit"],
                ["Check airflow / inlet temperature on the rack",
                 "Lower the power cap slightly to stabilise clocks",
                 "Rebalance load off this node"]))
        elif g["mem"] >= 0.95:
            dx.append(_dx("Memory pressure (OOM risk)", g["gpu_id"], 88, "medium",
                f"VRAM is at {g['mem']*100:.0f}% - one more allocation could OOM-kill the job.",
                [f"VRAM {g['mem']*100:.0f}%"],
                ["Reduce batch size", "Enable gradient checkpointing", "Use mixed precision (bf16)"]))
        elif g["ecc"] > 0 or g["risk"] >= 0.6:
            conf = min(95, 60 + g["risk"] * 35 + min(20, g["ecc"] * 3))
            dx.append(_dx("Hardware degradation", g["gpu_id"], conf, "high",
                f"{g['gpu_id']} shows {g['ecc']} ECC error(s) and a {g['risk']*100:.0f}% failure risk - it's on the way out.",
                [f"ECC {g['ecc']}", f"failure risk {g['risk']*100:.0f}%"],
                ["Drain the node and migrate its job now",
                 "Flag the GPU for RMA / replacement", "Stop placing new work here"]))

    idle = [g for g in rows if g["idle"]]
    if len(idle) >= 3:
        dx.append(_dx("Over-provisioning (idle reservations)", "cluster", 90, "medium",
            f"{len(idle)} GPUs are reserved but idle - you're paying to hold capacity nobody is using.",
            [f"{len(idle)} idle GPUs"],
            ["Consolidate the idle jobs and scale those nodes to zero",
             "Put a TTL / quota on reservations", "Right-size the default GPU request"]))

    node_names = sorted({g["node"] for g in rows})
    node_util = [statistics.mean([g["util"] for g in rows if g["node"] == n and g["powered"]] or [0]) for n in node_names]
    if len(node_util) >= 2 and (max(node_util) - min(node_util)) > 0.5:
        dx.append(_dx("Load imbalance across nodes", "cluster", 82, "low",
            f"Per-node utilization ranges {min(node_util)*100:.0f}%-{max(node_util)*100:.0f}% - "
            "some nodes are hammered while others sit idle.",
            [f"spread {(max(node_util)-min(node_util))*100:.0f} points"],
            ["Rebalance jobs across nodes", "Let EON's scheduler place new work",
             "Bin-pack so whole nodes can free up"]))

    dx.sort(key=lambda d: (_sev(d["severity"]), d["confidence"]), reverse=True)
    if not dx:
        dx = [_dx("All clear", "cluster", 99, "none",
                  "No problems detected - utilization, temperatures and memory all look healthy.",
                  ["cluster healthy"], ["Nothing to fix. Keep shipping."])]
    return {"diagnoses": dx[:6], "count": len(dx)}
