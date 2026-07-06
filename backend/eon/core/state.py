"""Working memory for the brain: rolling telemetry windows per GPU, current topology, counters,
incident lifecycle and idle tracking. Also dumps a JSON snapshot so we survive a restart."""
from __future__ import annotations
import json
import time
from collections import deque, defaultdict
from pathlib import Path
from typing import Optional

from eon.models import (
    GpuFrame, ClusterTopology, Counters, Incident, Prediction, Job, Placement, Snapshot,
)


class ClusterState:
    def __init__(self, window: int = 30):
        self.window = window
        self.frames: dict[str, deque[GpuFrame]] = defaultdict(lambda: deque(maxlen=self.window))
        self.latest: dict[str, GpuFrame] = {}
        self.topology: ClusterTopology = ClusterTopology()
        self.predictions: dict[str, Prediction] = {}
        self.counters = Counters()
        self.incidents: dict[str, Incident] = {}
        self.placements: dict[str, Placement] = {}
        self.jobs: dict[str, Job] = {}

        # gpu_id -> the model-minute it first went idle, so we can age idle time
        self.idle_since: dict[str, float] = {}
        # gpu_ids already counted as a predicted failure this incident, so we don't double-count
        self.counted_predictions: set[str] = set()
        self.model_minutes: float = 0.0
        self.tick: int = 0
        self.started_at: float = time.time()

    # --- ingest ---
    def ingest(self, frames: list[GpuFrame]) -> None:
        utils = []
        for f in frames:
            self.frames[f.gpu_id].append(f)
            self.latest[f.gpu_id] = f
            if f.temp_c > 0:  # temp>0 means it's powered on
                utils.append(f.sm_util)
        self.counters.utilization = round(sum(utils) / len(utils), 4) if utils else 0.0

    def window_for(self, gpu_id: str) -> list[GpuFrame]:
        return list(self.frames.get(gpu_id, []))

    # --- snapshot ---
    def snapshot(self, mode: str, enact: bool, model_loaded: bool) -> Snapshot:
        gpus = list(self.topology.gpus)
        # hang the latest frame + prediction on each view
        for gv in gpus:
            gv.frame = self.latest.get(gv.gpu_id)
            gv.prediction = self.predictions.get(gv.gpu_id)
            gv.idle = gv.gpu_id in self.idle_since
        active = [i for i in self.incidents.values()
                  if i.status in ("active", "acknowledged", "snoozed")]
        active.sort(key=lambda i: i.score, reverse=True)
        return Snapshot(
            mode=mode, enact=enact, tick=self.tick,
            uptime_s=round(time.time() - self.started_at, 1), ts=time.time(),
            counters=self.counters, gpus=gpus, nodes=list(self.topology.nodes),
            incidents=active, jobs=list(self.jobs.values()),
            placements=list(self.placements.values()), model_loaded=model_loaded,
        )

    def persist(self, path: Path) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            snap = self.snapshot("SIM", False, False)
            path.write_text(snap.model_dump_json(indent=2), encoding="utf-8")
        except Exception:
            pass
