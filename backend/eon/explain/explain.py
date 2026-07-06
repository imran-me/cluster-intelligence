"""Explainability. Take a prediction or cost finding and hand back a plain-English 'why'
plus the metric series that backs it up. No black box, every incident has to show its work."""
from __future__ import annotations

from eon.models import GpuFrame, Prediction, EvidenceSeries, LeadTime

_LEAD_TEXT = {
    LeadTime.SAFE: "no imminent risk",
    LeadTime.WATCH: "~10 min",
    LeadTime.SOON: "~5 min",
    LeadTime.IMMINENT: "imminent",
}


def _series(window: list[GpuFrame], attr: str, unit: str, note: str, n: int = 20) -> EvidenceSeries:
    vals = [round(float(getattr(f, attr) or 0.0), 2) for f in window[-n:]]
    return EvidenceSeries(metric=attr, unit=unit, values=vals, note=note)


def failure_why(window: list[GpuFrame], pred: Prediction) -> tuple[str, list[EvidenceSeries]]:
    if not window:
        return "insufficient telemetry", []
    last = window[-1]
    first = window[0]
    dtemp = last.temp_c - first.temp_c
    ecc = last.ecc_sbe - first.ecc_sbe
    dbe = last.ecc_dbe
    bits = [f"{last.gpu_id}"]
    reasons = []
    if dtemp > 4:
        reasons.append(f"temp +{dtemp:.0f}C over the window (now {last.temp_c:.0f}C)")
    elif last.temp_c >= 80:
        reasons.append(f"running hot at {last.temp_c:.0f}C")
    if ecc > 0:
        reasons.append(f"{ecc} new ECC error(s)")
    if dbe > 0:
        reasons.append(f"{dbe} uncorrectable (double-bit) ECC error(s)")
    if last.throttled:
        reasons.append("thermal throttling")
    if last.xid_error is not None:
        reasons.append(f"XID {last.xid_error} fault raised")
    if not reasons:
        reasons.append("anomalous telemetry pattern")
    why = (f"{last.gpu_id}: " + " + ".join(reasons)
           + f" -> {pred.risk*100:.0f}% failure risk within {_LEAD_TEXT[pred.lead_time]}"
           + (f" (~{pred.horizon_minutes}m horizon)" if pred.lead_time != LeadTime.SAFE else ""))
    evidence = [
        _series(window, "temp_c", "C", "temperature"),
        _series(window, "power_w", "W", "power draw"),
        _series(window, "ecc_sbe", "count", "cumulative ECC errors"),
        _series(window, "sm_util", "", "GPU utilization"),
    ]
    return why, evidence


def idle_why(gpu_id: str, node: str, idle_minutes: float, wasted: float,
             window: list[GpuFrame], price: float) -> tuple[str, list[EvidenceSeries]]:
    why = (f"{gpu_id}: reserved but idle for ~{idle_minutes:.0f} min "
           f"(utilization under threshold) - about ${wasted:.2f} burned so far, "
           f"~${price:.2f}/GPU-hr ongoing. Reclaim it.")
    evidence = [
        _series(window, "sm_util", "", "utilization (flat-lined)"),
        _series(window, "mem_util", "", "memory still reserved"),
        _series(window, "power_w", "W", "idle power draw"),
    ]
    return why, evidence
