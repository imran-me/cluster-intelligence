"""Replays a recorded DCGM-style trace (CSV) so we can show a LIVE-looking degradation with no
hardware. Healthy background cluster comes from the simulator; the recorded trajectory is
overlaid onto one GPU. Badged REPLAY so it's never mistaken for the real thing."""
from __future__ import annotations
import csv
from pathlib import Path
from typing import Optional

from eon.adapters.simulator import SimulatorAdapter
from eon.models import ClusterTopology, GpuFrame, Action, ActionResult, Health


class ReplayAdapter:
    mode = "REPLAY"

    def __init__(self, trace_path: Path, nodes: int = 4, gpus_per_node: int = 8):
        self.sim = SimulatorAdapter(nodes=nodes, gpus_per_node=gpus_per_node)
        # this GPU carries the recorded trajectory
        allocated = [g for g in self.sim.gpus.values() if g.job_id]
        self.target = (allocated[0].gpu_id if allocated else next(iter(self.sim.gpus)))
        self.rows = self._load(trace_path)
        self.i = 0

    def _load(self, path: Path) -> list[dict]:
        try:
            with open(path, newline="", encoding="utf-8") as f:
                return list(csv.DictReader(f))
        except Exception:
            return []   # no file? just act like a healthy sim until a trace shows up

    def tick(self) -> None:
        self.sim.tick()
        if not self.rows:
            return
        row = self.rows[min(self.i, len(self.rows) - 1)]
        self.i += 1
        g = self.sim.gpus[self.target]
        g.failing = False                      # driven by the trace now, not the state machine
        g.temp_c = float(row.get("temp_c", g.temp_c))
        g.ecc_sbe = int(float(row.get("ecc_sbe", g.ecc_sbe)))
        g.ecc_dbe = int(float(row.get("ecc_dbe", g.ecc_dbe)))
        x = row.get("xid_error", "")
        g.xid_error = int(float(x)) if x not in ("", "None", None) else None
        g.throttled = str(row.get("throttled", "")).lower() in ("1", "true", "yes")
        if g.temp_c <= 0 or str(row.get("failed", "")).lower() in ("1", "true"):
            g.health = Health.FAILED
        elif g.temp_c >= 86 or g.ecc_dbe > 0:
            g.health = Health.CRITICAL
        elif g.temp_c >= 74 or g.ecc_sbe > 0:
            g.health = Health.DEGRADING
        else:
            g.health = Health.HEALTHY

    def poll(self) -> list[GpuFrame]:
        return self.sim.poll()

    def discover(self) -> ClusterTopology:
        return self.sim.discover()

    def enact(self, action: Action) -> ActionResult:
        return self.sim.enact(action)

    # scenario passthrough - idle/job/reset still work; "failure" just rewinds the trace
    def inject_failure(self, gpu_id: Optional[str] = None):
        self.i = 0
        return self.target

    def inject_idle(self, count: int = 6):
        return self.sim.inject_idle(count)

    def submit_job(self, gpus: int = 4, hours: float = 6.0, priority: int = 3):
        return self.sim.submit_job(gpus, hours, priority)

    def reset(self):
        self.sim.reset()
        self.i = 0
