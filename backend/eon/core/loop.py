"""The orchestrator. Wires up the pipeline for whichever adapter is configured and runs one
cycle per tick: discover -> ingest -> predict -> cost -> schedule -> rank -> decide -> explain.
Same cycle for SIM/REPLAY/LIVE - only the adapter underneath changes."""
from __future__ import annotations
import asyncio
import time
from typing import Callable, Optional

from eon.config import Settings
from eon.core.state import ClusterState
from eon.adapters.base import TelemetryAdapter
from eon.adapters.simulator import SimulatorAdapter
from eon.predict.failure_model import Predictor
from eon.cost.optimizer import CostOptimizer
from eon.schedule.scheduler import Scheduler
from eon.rank.ranker import Ranker
from eon.act.actions import Actioner, AuditLog
from eon.ai.journal import Journal
from eon.core.world import WorldConfig, director_tick, new_wstate, apply_lab
from eon.models import (
    Snapshot, Prediction, LeadTime, Health, Job, JobStatus, IncidentStatus,
)


def build_adapter(s: Settings) -> TelemetryAdapter:
    if s.adapter == "simulator":
        return SimulatorAdapter(nodes=s.sim_nodes, gpus_per_node=s.sim_gpus_per_node)
    if s.adapter == "replay":
        from eon.adapters.replay import ReplayAdapter
        return ReplayAdapter(s.root / s.replay_trace, nodes=s.sim_nodes,
                             gpus_per_node=s.sim_gpus_per_node)
    if s.adapter == "prometheus":
        from eon.adapters.prometheus import PrometheusAdapter
        return PrometheusAdapter(s.prometheus_url, kubeconfig=s.kubeconfig)
    raise ValueError(f"unknown adapter '{s.adapter}'")


class EonEngine:
    def __init__(self, settings: Settings):
        self.s = settings
        self.adapter = build_adapter(settings)
        self.state = ClusterState(window=settings.predict_window)
        self.predictor = Predictor(settings.model_path, settings.metrics_path,
                                   threshold=settings.failure_risk_threshold)
        self.cost = CostOptimizer(settings.idle_util_threshold, settings.idle_minutes,
                                  settings.gpu_price_per_hour, settings.gpu_idle_watts)
        self.scheduler = Scheduler()
        self.ranker = Ranker(settings.gpu_price_per_hour, settings.failure_risk_threshold)
        self.audit = AuditLog(settings.root / "data" / "eon_audit.db")
        self.journal = Journal(settings.root / "data" / "eon_journal.db")
        self.actioner = Actioner(self.adapter, self.state, self.audit,
                                 settings.gpu_price_per_hour, settings.gpu_idle_watts,
                                 journal=self.journal)
        self.minutes_per_tick = (1.0 if settings.adapter in ("simulator", "replay")
                                 else settings.tick_seconds / 60.0)
        self._running = False
        self.on_snapshot: Optional[Callable[[Snapshot], None]] = None
        self.last_snapshot: Optional[Snapshot] = None
        # Simulation Lab world (additive; inactive by default so the demo is untouched)
        self.world = WorldConfig()
        self.wstate = new_wstate()
        self.negotiation_queue = []
        self.curiosity_insights = []
        self.workload_memory = []        # past placements, so Compute Memory learns (persists across resets)
        # deterministic demo scenario on boot (SIM only), so a judge sees the story immediately
        if settings.adapter == "simulator":
            self.seed_demo()

    # --- Simulation Lab controls ---
    def apply_world(self, cfg: dict) -> dict:
        """Launch / reconfigure a world from the Lab builder or a scenario. Rebuilds the cluster to
        the requested GPU inventory and switches the engine into live-world mode."""
        prev_inv = self.world.gpu_inventory
        apply_lab(self.world, cfg)
        if self.world.gpu_inventory != prev_inv and hasattr(self.adapter, "resize"):
            self.adapter.resize(self.world.gpu_inventory)
        elif hasattr(self.adapter, "resize"):
            self.adapter.resize(self.world.gpu_inventory)   # clean slate for the new world
        self.wstate = new_wstate()
        self.predictor.reset()
        self.state.incidents.clear(); self.state.idle_since.clear()
        self.state.counted_predictions.clear(); self.state.predictions.clear()
        return {"ok": True, "world": self.world.dict()}

    def set_world_param(self, key: str, value) -> bool:
        if not hasattr(self.world, key):
            return False
        cur = getattr(self.world, key)
        try:
            setattr(self.world, key, type(cur)(value) if not isinstance(cur, bool) else bool(value))
        except (TypeError, ValueError):
            setattr(self.world, key, value)
        self.world.active = True
        return True

    def inject_jobs(self, n: int) -> int:
        """Stress test: drop N jobs straight into the world queue (fluid count, scales to 100k+)."""
        self.world.active = True
        self.wstate["queue"] += max(0, int(n))
        self.wstate["arrived"] += max(0, int(n))
        return self.wstate["queue"]

    def seed_demo(self) -> dict:
        """Lay out the reproducible hero scenario and pre-age the idle GPUs so Auto-Reclaim shows
        real wasted $/hr within seconds rather than after the idle timer elapses."""
        from eon.ai.negotiate import DEMO_QUEUE
        info = {}
        if hasattr(self.adapter, "seed_demo"):
            info = self.adapter.seed_demo()
            # backdate the idle timers past the threshold -> flagged as waste on the very next tick
            for gid in info.get("idle", []):
                self.state.idle_since[gid] = self.state.model_minutes - (self.s.idle_minutes + 1)
        self.negotiation_queue = [dict(r) for r in DEMO_QUEUE]   # fresh contention queue
        self.curiosity_insights = []                            # Curiosity Engine starts empty
        return info

    # --- one cycle ---
    def step(self) -> Snapshot:
        director_tick(self)              # Simulation Lab world (no-op unless a world is active)
        if hasattr(self.adapter, "tick"):
            self.adapter.tick()          # SIM/REPLAY step their own world forward; LIVE has no tick
        self.state.model_minutes += self.minutes_per_tick

        frames = self.adapter.poll()
        self.state.ingest(frames)

        topo = self.adapter.discover()
        self.state.topology = topo
        self.state.jobs = {j.id: j for j in topo.pending_jobs}

        # run the failure model over each GPU's window
        health = {g.gpu_id: g.health for g in topo.gpus}
        for gv in topo.gpus:
            window = self.state.window_for(gv.gpu_id)
            if health.get(gv.gpu_id) == Health.FAILED:
                self.state.predictions[gv.gpu_id] = Prediction(
                    gpu_id=gv.gpu_id, risk=1.0, lead_time=LeadTime.IMMINENT,
                    will_fail=True, anomaly_score=1.0)
                continue
            pred = self.predictor.predict(window)
            if pred:
                self.state.predictions[gv.gpu_id] = pred

        cost = self.cost.evaluate(self.state, topo)
        placements = self.scheduler.place(topo.pending_jobs, self.state, topo,
                                          self.state.predictions)
        self.state.placements = {p.job_id: p for p in placements}

        self.ranker.build(self.state, topo, self.state.predictions, cost, placements)

        if self.s.mode == "enact":
            self.actioner.auto_enact()

        self._aggregate_nodes(topo)
        self.state.tick += 1
        snap = self.state.snapshot(self.s.mode_badge, self.s.mode == "enact",
                                   self.predictor.loaded)
        self.last_snapshot = snap
        # Curiosity Engine: while things are quiet, explore the twin and stash any findings
        try:
            from eon.ai import curiosity as _curiosity
            _curiosity.observe(self)
        except Exception:
            pass
        return snap

    def _aggregate_nodes(self, topo) -> None:
        order = {Health.HEALTHY: 0, Health.DEGRADING: 1, Health.CRITICAL: 2, Health.FAILED: 3}
        for nv in topo.nodes:
            utils, worst, idle = [], Health.HEALTHY, 0
            for gid in nv.gpu_ids:
                f = self.state.latest.get(gid)
                g = next((x for x in topo.gpus if x.gpu_id == gid), None)
                if f and f.temp_c > 0:
                    utils.append(f.sm_util)
                if g and order[g.health] > order[worst]:
                    worst = g.health
                if gid in self.state.idle_since:
                    idle += 1
            nv.util = round(sum(utils) / len(utils), 4) if utils else 0.0
            nv.worst_health = worst
            nv.idle_gpus = idle

    # --- async run ---
    async def run(self) -> None:
        self._running = True
        while self._running:
            try:
                snap = self.step()
                if self.on_snapshot:
                    self.on_snapshot(snap)
            except Exception as e:  # one bad tick shouldn't take down the whole loop
                import traceback
                print("[EON] cycle error:", e)
                traceback.print_exc()
            await asyncio.sleep(self.s.tick_seconds)

    def stop(self) -> None:
        self._running = False

    # --- demo controls (inject/submit/reset) ---
    def inject_failure(self, gpu_id: Optional[str] = None):
        if hasattr(self.adapter, "inject_failure"):
            return self.adapter.inject_failure(gpu_id)
        return None

    def inject_idle(self, count: int = 6):
        if hasattr(self.adapter, "inject_idle"):
            return self.adapter.inject_idle(count)
        return []

    def inject_bottleneck(self, count: int = 1):
        if hasattr(self.adapter, "inject_bottleneck"):
            return self.adapter.inject_bottleneck(count)
        return []

    def submit_job(self, gpus: int = 4, hours: float = 6.0, priority: int = 3):
        if hasattr(self.adapter, "submit_job"):
            return self.adapter.submit_job(gpus, hours, priority)
        return None

    def reset(self):
        # leaving world mode: restore the default demo cluster shape + deactivate the world
        self.world = WorldConfig()
        self.wstate = new_wstate()
        if hasattr(self.adapter, "n_nodes"):
            self.adapter.n_nodes = self.s.sim_nodes
            self.adapter.gpus_per_node = self.s.sim_gpus_per_node
            self.adapter.temp_bias = 0.0
        if hasattr(self.adapter, "reset"):
            self.adapter.reset()
        self.predictor.reset()
        self.state.incidents.clear()
        self.state.idle_since.clear()
        self.state.counted_predictions.clear()
        self.state.predictions.clear()
        # replay the exact same demo scenario so "Reset" restarts the story cleanly (SIM only).
        # Note: the $-saved / prevented counters are intentionally left intact across a reset so a
        # judge can see the running session total; they only zero on a full server restart.
        if self.s.adapter == "simulator":
            self.seed_demo()

    def enact_incident(self, incident_id: str):
        inc = self.state.incidents.get(incident_id)
        if not inc:
            return None
        return self.actioner.enact_incident(inc)

    def set_status(self, incident_id: str, status: str):
        inc = self.state.incidents.get(incident_id)
        if not inc:
            return False
        try:
            inc.status = IncidentStatus(status)
        except ValueError:
            return False
        return True
