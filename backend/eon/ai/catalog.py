"""Reference data the AI features reason over: GPU economics/performance and a small catalog
of job profiles for the natural-language scheduler. Everything here is a documented placeholder
based on public specs - swap in your own rates and profiles for a real deployment."""
from __future__ import annotations
import re

# A100-40GB is our cluster's baseline (throughput/speed = 1.0). Prices are $/GPU-hour.
GPU_SPECS = {
    "A100": {"price": 2.50, "throughput": 1.0, "train_speed": 1.0, "mem_gb": 40},
    "H100": {"price": 4.00, "throughput": 2.2, "train_speed": 2.2, "mem_gb": 80},
    "L4":   {"price": 0.80, "throughput": 0.4, "train_speed": 0.35, "mem_gb": 24},
    "CPU":  {"price": 0.15, "throughput": 0.05, "train_speed": 0.03, "mem_gb": 0},
}
BASELINE_GPU = "A100"

# rough profiles so "Train Llama 3" can become a concrete plan
MODEL_CATALOG = [
    {"keys": ["llama"], "name": "Llama 3", "gpus": 8, "hours": 6.0, "vram_gb": 160},
    {"keys": ["mistral", "mixtral"], "name": "Mistral", "gpus": 4, "hours": 4.0, "vram_gb": 80},
    {"keys": ["gpt", "nanogpt"], "name": "GPT", "gpus": 8, "hours": 8.0, "vram_gb": 160},
    {"keys": ["falcon"], "name": "Falcon", "gpus": 4, "hours": 5.0, "vram_gb": 80},
    {"keys": ["stable diffusion", "diffusion", "sdxl"], "name": "Stable Diffusion", "gpus": 2, "hours": 4.0, "vram_gb": 40},
    {"keys": ["whisper", "speech", "asr"], "name": "Whisper", "gpus": 1, "hours": 2.0, "vram_gb": 20},
    {"keys": ["bert", "roberta"], "name": "BERT", "gpus": 2, "hours": 3.0, "vram_gb": 24},
    {"keys": ["resnet", "vit", "vision", "image", "cnn"], "name": "Vision model", "gpus": 1, "hours": 2.0, "vram_gb": 16},
]
DEFAULT_JOB = {"name": "Custom job", "gpus": 2, "hours": 3.0, "vram_gb": 32}


def match_model(text: str) -> dict:
    t = " " + text.lower() + " "
    for m in MODEL_CATALOG:
        if any(k in t for k in m["keys"]):
            return dict(m)
    return dict(DEFAULT_JOB)


def size_multiplier(text: str) -> float:
    """Scale the GPU count from a size hint like 70b / 13b / 7b (catalog assumes the big one)."""
    m = re.search(r"(\d+)\s*b\b", text.lower())
    if not m:
        return 1.0
    b = int(m.group(1))
    if b >= 60:
        return 1.0
    if b >= 30:
        return 0.6
    if b >= 10:
        return 0.4
    return 0.25


def ev(x):
    """Enum -> its string value (Health/LeadTime come through as enums off the live snapshot)."""
    return getattr(x, "value", x)


def gpu_rows(snap) -> list[dict]:
    """Flatten a Snapshot's GpuViews into plain dicts the AI features can chew on."""
    rows = []
    for g in snap.gpus:
        f, p = g.frame, g.prediction
        rows.append({
            "gpu_id": g.gpu_id, "node": g.node, "health": ev(g.health),
            "allocated": g.allocated, "idle": g.idle, "running_job": g.running_job_id,
            "util": f.sm_util if f else 0.0,
            "temp": f.temp_c if f else 0.0,
            "mem": f.mem_util if f else 0.0,
            "power": f.power_w if f else 0.0,
            "throttled": f.throttled if f else False,
            "ecc": f.ecc_sbe if f else 0,
            "risk": p.risk if p else 0.0,
            "lead": ev(p.lead_time) if p else "SAFE",
            "powered": bool(f and f.temp_c > 0),
        })
    return rows
