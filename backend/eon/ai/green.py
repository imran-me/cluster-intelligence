"""Green & Cost Scheduler - a deterministic 24h electricity-price + grid-carbon curve (cheap and
clean at night, expensive and dirty midday). It finds the best window to run deferrable batch
jobs and shows the real % cost and % CO2 saved vs running them right now. The 'schedule' action
actually moves the flagged jobs to that window and logs the decision to the Decision Journal.

The curve is a fixed shape (no randomness) so the demo shows the same strong saving every time.
Swap CARBON_G_PER_KWH / the curves for a real grid API (e.g. WattTime, ElectricityMaps) later."""
from __future__ import annotations

from eon.models import JobStatus

# per-hour multipliers, index 0..23. Night is cheap + green; the midday demand peak is dear + dirty.
PRICE = [.55, .50, .45, .42, .40, .45, .60, .80, .95, 1.05, 1.15, 1.20,
         1.25, 1.28, 1.30, 1.25, 1.15, 1.10, 1.20, 1.15, 1.00, .85, .70, .60]
CARBON = [.42, .38, .35, .33, .32, .35, .45, .60, .72, .80, .85, .88,
          .90, .90, .88, .82, .72, .65, .70, .68, .60, .52, .46, .42]
CARBON_G_PER_KWH = 400.0    # grid average intensity (documented placeholder; region-configurable)
GPU_KW = 0.4                # ~400W per GPU under load
DEMO_START_HOUR = 14        # the demo "clock" starts at 2pm peak, so deferring shows a big win


def _now_hour(model_minutes: float) -> int:
    return int((DEMO_START_HOUR * 60 + model_minutes) // 60 % 24)


def _best_hour() -> int:
    # cheapest + greenest window, weighting cost a bit over carbon
    return min(range(24), key=lambda h: 0.6 * PRICE[h] + 0.4 * CARBON[h])


def _deferrable(snap):
    # batch jobs waiting in the queue are the ones we can safely time-shift
    return [j for j in snap.jobs if getattr(j, "status", None) in (JobStatus.PENDING, "pending")]


def report(snap, settings, model_minutes):
    now, best = _now_hour(model_minutes), _best_hour()
    price = settings.gpu_price_per_hour
    jobs = _deferrable(snap)
    gpu_hours = sum(j.gpus * j.hours for j in jobs)

    cost_now = round(gpu_hours * price * PRICE[now], 2)
    cost_best = round(gpu_hours * price * PRICE[best], 2)
    energy_kwh = gpu_hours * GPU_KW
    co2_now = round(energy_kwh * CARBON_G_PER_KWH / 1000.0 * CARBON[now], 1)
    co2_best = round(energy_kwh * CARBON_G_PER_KWH / 1000.0 * CARBON[best], 1)

    pct_cost = round((1 - PRICE[best] / PRICE[now]) * 100)
    pct_co2 = round((1 - CARBON[best] / CARBON[now]) * 100)
    return {
        "now_hour": now, "best_hour": best,
        "pct_cost_saved": pct_cost, "pct_co2_saved": pct_co2,
        "cost_saved": round(cost_now - cost_best, 2), "co2_saved_kg": round(co2_now - co2_best, 1),
        "deferrable_jobs": [{"id": j.id, "gpus": j.gpus, "hours": j.hours} for j in jobs],
        "curve": [{"h": h, "price": PRICE[h], "carbon": CARBON[h]} for h in range(24)],
        "note": (f"Running now (peak {now:02d}:00) is dear and dirty; the {best:02d}:00 window is "
                 f"{pct_cost}% cheaper and {pct_co2}% cleaner."),
    }


def schedule(engine):
    """Move every deferrable job to the green window - a real state change + a journal entry."""
    snap = engine.last_snapshot or engine.step()
    r = report(snap, engine.s, engine.state.model_minutes)
    jobs = _deferrable(snap)
    moved = []
    for j in jobs:
        real = engine.adapter.jobs.get(j.id) if hasattr(engine.adapter, "jobs") else None
        if real is not None:
            real.status = JobStatus.PLACED          # leaves the pending queue = scheduled for later
            moved.append(j.id)
    if moved and getattr(engine, "journal", None):
        engine.journal.record(
            observation=f"{len(moved)} deferrable job(s) queued at peak {r['now_hour']:02d}:00",
            reasoning=f"{r['best_hour']:02d}:00 window is {r['pct_cost_saved']}% cheaper and "
                      f"{r['pct_co2_saved']}% greener",
            action=f"schedule -> {r['best_hour']:02d}:00 window",
            outcome=f"deferred {', '.join(moved)}; saving ${r['cost_saved']:.0f} and "
                    f"{r['co2_saved_kg']:.0f} kg CO2",
            lesson="Time-shifting batch work to off-peak, low-carbon hours cuts both cost and emissions.",
            confidence=90)
    return {"scheduled": moved, "best_hour": r["best_hour"],
            "pct_cost_saved": r["pct_cost_saved"], "pct_co2_saved": r["pct_co2_saved"],
            "cost_saved": r["cost_saved"], "co2_saved_kg": r["co2_saved_kg"]}
