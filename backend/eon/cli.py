"""Headless console runner for quick sanity checks without the web UI (handy for M0-M2 verification).
Usage:  python -m eon.cli loop --ticks 14"""
from __future__ import annotations
import argparse

from eon.config import settings
from eon.core.loop import EonEngine


def main() -> None:
    ap = argparse.ArgumentParser(description="EON console loop")
    ap.add_argument("cmd", nargs="?", default="loop")
    ap.add_argument("--ticks", type=int, default=14)
    args = ap.parse_args()

    eng = EonEngine(settings)
    print(f"EON [{settings.mode_badge}] adapter={settings.adapter} mode={settings.mode} "
          f"model_loaded={eng.predictor.loaded} gpus={settings.sim_nodes*settings.sim_gpus_per_node}")
    print("-" * 78)

    for t in range(args.ticks):
        snap = eng.step()
        if t == 2:
            gid = eng.inject_failure()
            print(f"  >> injected failure on {gid}")
        if t == 4:
            touched = eng.inject_idle(6)
            print(f"  >> injected idle on {len(touched)} GPUs")
        if t == 5:
            job = eng.submit_job(4, 6, 3)
            print(f"  >> submitted {job.id} ({job.gpus} GPUs, {job.hours:g}h)")
        c = snap.counters
        print(f"tick {snap.tick:2d} | util {c.utilization*100:4.0f}% | incidents {len(snap.incidents):2d} "
              f"| $risk {c.dollars_at_risk:7.0f} | predicted {c.failures_predicted} | "
              f"reclaimable {c.dollars_at_risk:.0f}")
        for i in snap.incidents[:3]:
            print(f"     [{i.type.value:9}] {i.title}  (score {i.score})")
            if i.why:
                print(f"        why: {i.why[:112]}")
    print("-" * 78)
    print("OK - pipeline ran clean.")


if __name__ == "__main__":
    main()
