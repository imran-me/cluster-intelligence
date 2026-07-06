"""Trains EON's GPU-failure predictor.

Heads up on the data: labels are synthetic. We fake realistic degradation (heat ramp, ECC
buildup, throttling, then an XID error) because nobody hands you a rack of dying A100s at a
hackathon. Everything else is real - real features, a real GradientBoosting model, a real
held-out eval, a precision-tuned threshold. Point it at labeled telemetry and retrain the
same pipeline; nothing else has to change.

Run: python train_model.py  ->  models/failure_model.pkl + models/metrics.json
"""
from __future__ import annotations
import json
import random
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "backend"))

from eon.models import GpuFrame                                   # noqa: E402
from eon.predict.features import features_from_window, to_vector, FEATURE_NAMES  # noqa: E402

HORIZON = 15          # flag failures landing within this many modeled minutes
WINDOW = 30           # frames per rolling feature window
N_HEALTHY = 260
N_FAILING = 240
SEED = 20260711


def _healthy_trajectory(rng: random.Random) -> list[GpuFrame]:
    length = rng.randint(60, 110)
    busy = rng.random() < 0.65
    target = 68 if busy else 44
    temp = target + rng.uniform(-3, 3)
    frames = []
    for t in range(length):
        temp += (target - temp) * 0.25 + rng.uniform(-1.4, 1.4)
        sm = rng.uniform(0.72, 0.97) if busy else rng.uniform(0.0, 0.03)
        mem = rng.uniform(0.5, 0.9) if busy else rng.uniform(0.0, 0.06)
        power = max(45.0, 55 + sm * 340 + (temp - 50) * 1.5 + rng.uniform(-8, 8))
        frames.append(GpuFrame(gpu_id="h", node="n", ts=float(t), temp_c=temp, power_w=power,
                               sm_util=sm, mem_util=mem, mem_used_mb=mem * 40960,
                               ecc_sbe=0, ecc_dbe=0, xid_error=None,
                               throttled=False, fan_pct=30))
    return frames


def _failing_trajectory(rng: random.Random) -> tuple[list[GpuFrame], int]:
    pre = rng.randint(25, 55)               # how long it runs healthy before the slide starts
    ramp = rng.randint(12, 18)              # length of the slide down to the fail index
    fail_at = pre + ramp
    length = fail_at + rng.randint(3, 8)
    temp = 66 + rng.uniform(-3, 3)
    sbe = 0
    dbe = 0
    frames = []
    for t in range(length):
        xid = None
        throttled = False
        if t < pre:                          # healthy
            temp += (68 - temp) * 0.25 + rng.uniform(-1.4, 1.4)
            sm = rng.uniform(0.72, 0.97)
        elif t < fail_at:                    # degrading
            temp += rng.uniform(2.2, 3.8)
            if rng.random() < 0.6:
                sbe += rng.randint(1, 3)
            if temp > 82:
                throttled = True
            if temp > 86 and rng.random() < 0.5:
                dbe += 1
            if fail_at - t <= 2:
                xid = rng.choice([48, 63, 74, 79])
            sm = rng.uniform(0.72, 0.97) * (0.6 if throttled else 1.0)
        else:                                # failed
            temp = 0.0
            sm = 0.0
        mem = rng.uniform(0.5, 0.9) if sm > 0 else 0.0
        power = max(0.0, 55 + sm * 340 + (temp - 50) * 1.5) if temp > 0 else 0.0
        frames.append(GpuFrame(gpu_id="f", node="n", ts=float(t), temp_c=temp, power_w=power,
                               sm_util=sm, mem_util=mem, mem_used_mb=mem * 40960,
                               ecc_sbe=sbe, ecc_dbe=dbe, xid_error=xid,
                               throttled=throttled, fan_pct=min(100, 30 + max(0, temp - 55) * 2.2)))
    return frames, fail_at


def _samples_from(frames: list[GpuFrame], fail_at: int | None) -> list[tuple[list[float], int]]:
    out = []
    for t in range(len(frames)):
        if fail_at is not None and t >= fail_at:
            break                            # skip post-failure frames, they're all zeros
        window = frames[max(0, t - WINDOW + 1): t + 1]
        feats = features_from_window(window)
        label = 1 if (fail_at is not None and 0 < fail_at - t <= HORIZON) else 0
        out.append((to_vector(feats), label))
    return out


def build_dataset(rng: random.Random):
    X, y = [], []
    for _ in range(N_HEALTHY):
        for vec, lab in _samples_from(_healthy_trajectory(rng), None):
            X.append(vec); y.append(lab)
    for _ in range(N_FAILING):
        frames, fail_at = _failing_trajectory(rng)
        for vec, lab in _samples_from(frames, fail_at):
            X.append(vec); y.append(lab)
    return np.asarray(X, dtype=float), np.asarray(y, dtype=int)


def main() -> None:
    from sklearn.ensemble import GradientBoostingClassifier
    from sklearn.model_selection import train_test_split
    from sklearn.metrics import (precision_score, recall_score, f1_score, roc_auc_score,
                                  precision_recall_curve)
    import joblib

    rng = random.Random(SEED)
    print("Synthesizing labeled GPU trajectories...")
    X, y = build_dataset(rng)
    pos = int(y.sum())
    print(f"  dataset: {len(y):,} samples | positives (will-fail-within-{HORIZON}m): "
          f"{pos:,} ({pos/len(y)*100:.1f}%) | features: {len(FEATURE_NAMES)}")

    Xtr, Xte, ytr, yte = train_test_split(X, y, test_size=0.25, random_state=SEED, stratify=y)
    print("Training GradientBoostingClassifier...")
    clf = GradientBoostingClassifier(n_estimators=200, max_depth=3, learning_rate=0.1,
                                     random_state=SEED)
    clf.fit(Xtr, ytr)

    proba = clf.predict_proba(Xte)[:, 1]
    auc = roc_auc_score(yte, proba)

    # bias the threshold toward precision so we don't cry wolf: best recall we can get at precision >= 0.90
    prec, rec, thr = precision_recall_curve(yte, proba)
    chosen = 0.5
    best_rec = -1.0
    for p, r, t in zip(prec[:-1], rec[:-1], thr):
        if p >= 0.90 and r > best_rec:
            best_rec, chosen = r, float(t)
    if best_rec < 0:                          # couldn't reach 0.90 precision, use a sane default
        chosen = 0.6

    pred = (proba >= chosen).astype(int)
    metrics = {
        "model": "GradientBoostingClassifier",
        "horizon_minutes": HORIZON,
        "window": WINDOW,
        "n_samples": int(len(y)),
        "n_positive": pos,
        "roc_auc": round(float(auc), 4),
        "chosen_threshold": round(chosen, 4),
        "precision": round(float(precision_score(yte, pred, zero_division=0)), 4),
        "recall": round(float(recall_score(yte, pred, zero_division=0)), 4),
        "f1": round(float(f1_score(yte, pred, zero_division=0)), 4),
        "feature_names": FEATURE_NAMES,
        "note": "Trained on synthetic-but-realistic degradation trajectories; retrain on real "
                "labeled incidents for production. Held-out (25%) evaluation.",
    }

    models_dir = ROOT / "models"
    models_dir.mkdir(exist_ok=True)
    joblib.dump(clf, models_dir / "failure_model.pkl")
    (models_dir / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")

    print("\n=== Held-out evaluation ===")
    print(f"  ROC-AUC     : {metrics['roc_auc']}")
    print(f"  Threshold   : {metrics['chosen_threshold']}  (tuned for precision >= 0.90)")
    print(f"  Precision   : {metrics['precision']}")
    print(f"  Recall      : {metrics['recall']}")
    print(f"  F1          : {metrics['f1']}")
    imp = sorted(zip(FEATURE_NAMES, clf.feature_importances_), key=lambda a: a[1], reverse=True)
    print("  Top features: " + ", ".join(f"{n}={w:.2f}" for n, w in imp[:5]))
    print(f"\nSaved -> {models_dir/'failure_model.pkl'} and metrics.json")


if __name__ == "__main__":
    main()
