"""Training-free anomaly detection, per-GPU EWMA + robust z-score on the metrics that matter.
Point is to catch weird drift the trained classifier never saw. Score comes back in [0, 1]."""
from __future__ import annotations
import math
from dataclasses import dataclass, field

from eon.models import GpuFrame

_METRICS = ("temp_c", "power_w", "ecc_sbe", "ecc_dbe")
_ALPHA = 0.2  # how fast the EWMA reacts; higher = twitchier


@dataclass
class _Stat:
    mean: float = 0.0
    mad: float = 0.0    # EWMA of the abs deviation, stands in for spread
    seen: int = 0


class OnlineAnomaly:
    def __init__(self) -> None:
        self._stats: dict[str, dict[str, _Stat]] = {}

    def update(self, frame: GpuFrame) -> float:
        per = self._stats.setdefault(frame.gpu_id, {m: _Stat() for m in _METRICS})
        zmax = 0.0
        for m in _METRICS:
            x = float(getattr(frame, m) or 0.0)
            s = per[m]
            if s.seen == 0:
                s.mean, s.mad, s.seen = x, 1.0, 1
                continue
            dev = abs(x - s.mean)
            s.mean = (1 - _ALPHA) * s.mean + _ALPHA * x
            s.mad = (1 - _ALPHA) * s.mad + _ALPHA * dev
            s.seen += 1
            z = dev / (1.4826 * s.mad + 1e-6)   # MAD-based z-score, the 1.4826 makes it match sigma
            zmax = max(zmax, z)
        # squash worst z into [0,1]. z~3 lands near 0.63, z~6 near 0.86
        return 1.0 - math.exp(-zmax / 4.0)
