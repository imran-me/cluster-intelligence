"""Rolling window of GPU telemetry -> feature vector for the failure model.
Same code runs at train time (train_model.py) and at runtime, so the two can't drift apart."""
from __future__ import annotations
import numpy as np

from eon.models import GpuFrame

# order matters here: training and inference have to line up exactly, don't shuffle
FEATURE_NAMES = [
    "temp", "temp_slope", "power", "power_slope", "sm_util", "mem_util", "mem_slope",
    "ecc_sbe_rate", "ecc_dbe_rate", "xid_recent", "throttle_frac", "util_var", "hot_frac",
]


def _slope(values: list[float]) -> float:
    """least-squares slope per sample. won't blow up on tiny windows."""
    n = len(values)
    if n < 2:
        return 0.0
    x = np.arange(n, dtype=float)
    y = np.asarray(values, dtype=float)
    xm, ym = x.mean(), y.mean()
    denom = ((x - xm) ** 2).sum()
    if denom == 0:
        return 0.0
    return float(((x - xm) * (y - ym)).sum() / denom)


def _rate(values: list[float]) -> float:
    """average per-sample rise of a counter that only goes up (ECC totals, etc)."""
    if len(values) < 2:
        return 0.0
    return max(0.0, (values[-1] - values[0]) / (len(values) - 1))


def features_from_window(window: list[GpuFrame]) -> dict[str, float]:
    if not window:
        return {k: 0.0 for k in FEATURE_NAMES}
    temp = [f.temp_c for f in window]
    power = [f.power_w for f in window]
    util = [f.sm_util for f in window]
    mem = [f.mem_util for f in window]
    last = window[-1]
    recent = window[-5:]
    feats = {
        "temp": temp[-1],
        "temp_slope": _slope(temp),
        "power": power[-1],
        "power_slope": _slope(power),
        "sm_util": util[-1],
        "mem_util": mem[-1],
        "mem_slope": _slope(mem),
        "ecc_sbe_rate": _rate([f.ecc_sbe for f in window]),
        "ecc_dbe_rate": _rate([f.ecc_dbe for f in window]),
        "xid_recent": 1.0 if any(f.xid_error is not None for f in recent) else 0.0,
        "throttle_frac": sum(1.0 for f in window if f.throttled) / len(window),
        "util_var": float(np.var(util)) if len(util) > 1 else 0.0,
        "hot_frac": sum(1.0 for f in window if f.temp_c >= 80) / len(window),
    }
    return feats


def to_vector(feats: dict[str, float]) -> list[float]:
    return [float(feats.get(k, 0.0)) for k in FEATURE_NAMES]
