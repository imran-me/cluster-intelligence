"""Loads the trained sklearn model and, per GPU, spits out a failure risk + lead-time bucket +
anomaly score. No model on disk yet? Fall back to plain rules so the loop keeps running (and
the UI is honest about it)."""
from __future__ import annotations
import json
from pathlib import Path
from typing import Optional

from eon.models import GpuFrame, Prediction, LeadTime
from eon.predict.features import features_from_window, to_vector
from eon.predict.anomaly import OnlineAnomaly


def _heuristic_risk(feats: dict[str, float]) -> float:
    """Stopgap risk score. Only used until train_model.py has produced a real model."""
    r = 0.0
    r += min(0.45, max(0.0, feats["temp"] - 78) / 22 * 0.45)       # just hot
    r += min(0.25, feats["temp_slope"] / 3.5 * 0.25)               # heating up quick
    r += min(0.20, feats["ecc_sbe_rate"] / 2.0 * 0.20)             # correctable errors, minor
    r += 0.35 if feats["ecc_dbe_rate"] > 0 else 0.0                # double-bit = bad news
    r += 0.30 if feats["xid_recent"] > 0 else 0.0                  # an XID basically seals it
    r += min(0.15, feats["throttle_frac"] * 0.15)
    return max(0.0, min(1.0, r))


def _lead_time(risk: float, feats: dict[str, float]) -> LeadTime:
    if feats["xid_recent"] > 0 or risk >= 0.9:
        return LeadTime.IMMINENT
    if risk >= 0.75:
        return LeadTime.SOON
    if risk >= 0.5:
        return LeadTime.WATCH
    return LeadTime.SAFE


class Predictor:
    def __init__(self, model_path: Path, metrics_path: Path, threshold: float = 0.7,
                 horizon_minutes: int = 15):
        self.threshold = threshold
        self.horizon = horizon_minutes
        self.model = None
        self.loaded = False
        self.anomaly = OnlineAnomaly()
        self._risk_hold: dict[str, float] = {}   # per-GPU ratchet, risk jumps up fast but bleeds off slow
        self._load(model_path, metrics_path)

    def reset(self) -> None:
        self._risk_hold.clear()
        self.anomaly = OnlineAnomaly()

    def _load(self, model_path: Path, metrics_path: Path) -> None:
        try:
            import joblib
            if Path(model_path).exists():
                self.model = joblib.load(model_path)
                self.loaded = True
                if Path(metrics_path).exists():
                    m = json.loads(Path(metrics_path).read_text(encoding="utf-8"))
                    self.threshold = float(m.get("chosen_threshold", self.threshold))
                    self.horizon = int(m.get("horizon_minutes", self.horizon))
        except Exception:
            self.model = None
            self.loaded = False

    def _model_risk(self, feats: dict[str, float]) -> float:
        if not self.loaded or self.model is None:
            return _heuristic_risk(feats)
        try:
            import numpy as np
            x = np.asarray([to_vector(feats)], dtype=float)
            proba = self.model.predict_proba(x)[0]
            # want P(will fail), i.e. the positive class
            return float(proba[1]) if len(proba) > 1 else float(proba[0])
        except Exception:
            return _heuristic_risk(feats)

    def predict(self, window: list[GpuFrame]) -> Optional[Prediction]:
        if not window:
            return None
        last = window[-1]
        feats = features_from_window(window)
        risk = self._model_risk(feats)
        anom = self.anomaly.update(last)
        # model/heuristic risk drives; the anomaly score can only push it up, never down
        risk = max(risk, 0.55 * anom)
        # careful: don't cry "failure" without an actual physical symptom to back it up.
        # keeps the model/anomaly from firing on GPUs that are just warm and fine.
        symptom = (feats["temp"] >= 74 or feats["ecc_sbe_rate"] > 0 or feats["ecc_dbe_rate"] > 0
                   or feats["xid_recent"] > 0 or feats["throttle_frac"] > 0
                   or feats["temp_slope"] >= 2.0)
        if not symptom:
            risk = min(risk, 0.35)
        # the ratchet again: instant on the way up, ~12%/tick on the way down. stops a degrading
        # GPU from flickering under the alert line, lets a recovered one cool off smoothly.
        held = self._risk_hold.get(last.gpu_id, 0.0) * 0.88
        risk = max(risk, held)
        self._risk_hold[last.gpu_id] = risk
        return Prediction(
            gpu_id=last.gpu_id,
            risk=round(risk, 3),
            lead_time=_lead_time(risk, feats),
            anomaly_score=round(anom, 3),
            will_fail=risk >= self.threshold,
            horizon_minutes=self.horizon,
        )
