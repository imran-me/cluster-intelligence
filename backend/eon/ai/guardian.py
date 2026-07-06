"""Cost Guardian - watches the money in real time: what you've spent, where it's heading
(tomorrow / end of month at the current burn rate) and what to do about it. Deliberately plain
arithmetic on the live rate - you can check every number by hand, no forecasting black box."""
from __future__ import annotations

from eon.ai.catalog import gpu_rows


def report(snap, settings, model_minutes):
    rows = gpu_rows(snap)
    powered = [g for g in rows if g["powered"]]
    price = settings.gpu_price_per_hour
    hourly = len(powered) * price
    hours_elapsed = max(0.05, model_minutes / 60.0)

    spent_so_far = round(hourly * hours_elapsed, 2)      # this session, since the sim started
    daily = round(hourly * 24, 2)
    monthly = round(daily * 30, 2)

    idle = [g for g in rows if g["idle"]]
    waste_monthly = round(len(idle) * price * 24 * 30, 2)

    recs = []
    if idle:
        recs.append({"text": f"Reclaim {len(idle)} idle GPU(s) by consolidating now",
                     "save_month": round(len(idle) * price * 24 * 30, 2)})
    low = [g for g in powered if g["allocated"] and not g["idle"] and 0.05 < g["util"] < 0.4]
    if low:
        g = low[0]
        recs.append({"text": f"Move {g['running_job'] or g['gpu_id']} to a cheaper tier "
                             f"(only {g['util']*100:.0f}% used)",
                     "save_month": round(price * 0.7 * 24 * 30, 2)})
    recs.append({"text": "Auto scale-to-zero idle GPUs after 10 min", "save_month": round(waste_monthly * 0.5, 2)})

    return {
        "hourly": round(hourly, 2),
        "spent_today": spent_so_far,
        "projected_tomorrow": daily,
        "projected_month": monthly,
        "idle_waste_month": waste_monthly,
        "idle_gpus": len(idle),
        "idle_hourly": round(len(idle) * price, 2),   # $/hr burning on reclaimable idle GPUs
        "recommendations": recs[:3],
        "note": f"{len(powered)} GPUs powered at ${price}/hr = ${hourly:.0f}/hr burn.",
    }
