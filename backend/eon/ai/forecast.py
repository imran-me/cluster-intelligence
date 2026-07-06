"""Failure Forecast - the forward-looking view. For every GPU it gives a failure probability, a
rough ETA and the reason, by combining the trained model's risk with the physical signals (heat,
throttling, ECC). The point: predict the failure, don't just detect it after the fact."""
from __future__ import annotations

from eon.ai.catalog import gpu_rows

# lead-time bucket -> a human ETA. The model's horizon is configurable; on real telemetry with a
# longer history these stretch to hours/days. In the accelerated sim they read as minutes.
_ETA = {"IMMINENT": "< 2 min", "SOON": "~5 min", "WATCH": "~10-15 min"}


def _reason(g):
    bits = []
    if g["temp"] >= 80:
        bits.append(f"{g['temp']:.0f}C")
    if g["throttled"]:
        bits.append("throttling")
    if g["ecc"] > 0:
        bits.append(f"{g['ecc']} ECC")
    return "thermal trend: " + ", ".join(bits) if bits else f"{g['risk']*100:.0f}% model risk"


def forecast(snap, settings):
    rows = gpu_rows(snap)
    items = []
    for g in rows:
        if not g["powered"]:
            if g["health"] == "FAILED":
                items.append({"gpu_id": g["gpu_id"], "risk_pct": 100, "eta": "now",
                              "reason": "already down", "level": "failed"})
            continue
        # only forecast GPUs that are actually trending bad - not warm-but-fine ones
        if g["lead"] == "SAFE" and g["risk"] < 0.5 and g["ecc"] == 0 and g["temp"] < 78:
            continue
        items.append({
            "gpu_id": g["gpu_id"], "risk_pct": round(g["risk"] * 100),
            "eta": _ETA.get(g["lead"], "watching"),
            "reason": _reason(g), "level": g["lead"].lower(),
        })
    items.sort(key=lambda x: -x["risk_pct"])
    healthy = sum(1 for g in rows if g["powered"] and g["risk"] < 0.25)
    return {"forecast": items[:8], "healthy": healthy, "watched": len(items),
            "total": sum(1 for g in rows if g["powered"])}
