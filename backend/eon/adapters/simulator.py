"""Default adapter, and the backbone of the demo: a synthetic GPU cluster.

Each GPU is a small state machine (HEALTHY -> DEGRADING -> CRITICAL -> FAILED, plus
FREE/BUSY/IDLE) with noisy but realistic telemetry. A scenario engine drives failures, idle
waste and job submits so the whole thing is one click; enact() hits the sim's own state, so
a drain or migrate actually shows up in the UI.

careful: time is accelerated - one tick ~= 1 modeled minute, so cost and lead-time move
visibly during a demo. We document that rather than hide it.
"""
from __future__ import annotations
import random
import time
from dataclasses import dataclass, field
from typing import Optional

from eon.adapters.base import TelemetryAdapter
from eon.models import (
    ClusterTopology, GpuFrame, GpuView, NodeView, Job, JobStatus,
    Action, ActionResult, ActionType, Health,
)

MEM_TOTAL = 40960.0  # MB, A100-40GB class


@dataclass
class SimGpu:
    gpu_id: str
    node: str
    # what it's running
    job_id: Optional[str] = None       # None => free capacity
    forced_idle: bool = False          # reserved but nobody's using it = waste
    starved: bool = False              # running a job but input-starved (dataloader bottleneck)
    # where it sits on the failure curve
    health: Health = Health.HEALTHY
    failing: bool = False
    watch: bool = False                # steady warm background risk (a WATCH that doesn't ramp)
    ticks_to_fail: int = 0
    temp_c: float = 52.0
    ecc_sbe: int = 0
    ecc_dbe: int = 0
    xid_error: Optional[int] = None
    throttled: bool = False
    powered: bool = True               # flips False once we scale-to-zero

    def base_busy(self) -> bool:
        return self.job_id is not None and not self.forced_idle


class SimulatorAdapter(TelemetryAdapter):
    mode = "SIM"

    def __init__(self, nodes: int = 4, gpus_per_node: int = 8, seed: int | None = 7):
        self._seed = seed                       # kept so every reset reproduces the SAME cluster
        self.rng = random.Random(seed)
        self.n_nodes = nodes
        self.gpus_per_node = gpus_per_node
        self.temp_bias = 0.0                    # fleet-wide temperature offset (set by the world director)
        self.cordoned: set[str] = set()
        self.model_clock_minutes: float = 0.0
        self.jobs: dict[str, Job] = {}
        self._job_seq = 0
        self.gpus: dict[str, SimGpu] = {}
        self.reset()

    # --------------------------- lifecycle ---------------------------
    def reset(self) -> None:
        # re-seed from the SAME seed so the layout is identical on every reset - a demo that
        # looks its best every single time, not by luck. Live/replay adapters don't do this.
        self.rng = random.Random(self._seed)
        self.gpus.clear()
        self.cordoned.clear()
        self.jobs.clear()
        self._job_seq = 0
        for n in range(self.n_nodes):
            node = f"node{n+1}"
            for g in range(self.gpus_per_node):
                gid = f"{node}/gpu{g}"
                self.gpus[gid] = SimGpu(gpu_id=gid, node=node, temp_c=50 + self.rng.uniform(-2, 4))
        # pin ~65% of GPUs to fake long-running jobs so utilization looks realistic
        ids = list(self.gpus)
        self.rng.shuffle(ids)
        for gid in ids[: int(0.65 * len(ids))]:
            self._job_seq += 1
            jid = f"bg-{self._job_seq}"
            self.gpus[gid].job_id = jid

    def seed_demo(self) -> dict:
        """Deterministic 'hero' scenario, laid out on FIXED GPUs so the story is identical every
        run: one clearly-critical GPU (Predictive Radar), two clearly-wasted idle GPUs (Auto-Reclaim),
        one input-starved GPU (Cluster Doctor), and a deferrable job (Green Scheduler / Negotiation)."""
        fail_id, idle_ids, starve_id = "node2/gpu3", ["node1/gpu5", "node3/gpu2"], "node4/gpu1"
        # 1) a critical GPU, pre-heated so the Radar lights up within a few seconds
        gf = self.gpus[fail_id]
        gf.job_id = gf.job_id or "train-vision-7b"
        gf.forced_idle = False; gf.starved = False
        gf.failing = True; gf.ticks_to_fail = 60        # ~2 min of runway - stays critical, won't die mid-demo
        gf.temp_c = 83.0; gf.ecc_sbe = 11; gf.ecc_dbe = 1
        gf.throttled = True; gf.health = Health.CRITICAL
        # 2) two idle-but-reserved GPUs = money burning for nothing
        for gid in idle_ids:
            gi = self.gpus[gid]
            gi.job_id = gi.job_id or f"held-{gid.split('/')[0]}"
            gi.forced_idle = True; gi.failing = False; gi.starved = False; gi.health = Health.HEALTHY
        # 3) one input-starved GPU (high mem, low util) for the Doctor to root-cause
        gb = self.gpus[starve_id]
        gb.job_id = gb.job_id or "etl-nightly"
        gb.starved = True; gb.forced_idle = False; gb.failing = False; gb.health = Health.HEALTHY
        # 4) a second, milder at-risk GPU (WATCH) so the Radar/standup has real depth, not one alert
        gw = self.gpus["node3/gpu6"]
        gw.job_id = gw.job_id or "serve-rec-model"
        gw.forced_idle = False; gw.starved = False; gw.failing = False
        gw.watch = True                                 # steady WATCH - warm but not ramping to failure
        gw.temp_c = 75.0; gw.ecc_sbe = 3; gw.throttled = False; gw.health = Health.DEGRADING
        # 5) a deferrable batch job the Green Scheduler can move to a cheap/green window
        job = self.submit_job(gpus=6, hours=8, priority=2)
        return {"failing": fail_id, "watch": "node3/gpu6", "idle": idle_ids,
                "starved": starve_id, "pending_job": job.id}

    def resize(self, total_gpus: int) -> int:
        """Rebuild a clean cluster of N GPUs (Simulation Lab inventory). No demo scenario / bg jobs -
        the world director drives utilization. 8 GPUs per node."""
        total = max(4, min(512, int(total_gpus)))
        self.gpus_per_node = 8
        self.n_nodes = max(1, (total + 7) // 8)
        self.rng = random.Random(self._seed)
        self.gpus.clear(); self.cordoned.clear(); self.jobs.clear(); self._job_seq = 0
        self.temp_bias = 0.0
        made = 0
        for n in range(self.n_nodes):
            node = f"node{n+1}"
            for g in range(self.gpus_per_node):
                if made >= total:
                    break
                gid = f"{node}/gpu{g}"
                self.gpus[gid] = SimGpu(gpu_id=gid, node=node, temp_c=50 + self.rng.uniform(-2, 4))
                made += 1
        return len(self.gpus)

    def tick(self) -> None:
        """Step the sim forward one modeled minute, evolving every GPU."""
        self.model_clock_minutes += 1
        for gpu in self.gpus.values():
            self._evolve(gpu)

    def _evolve(self, gpu: SimGpu) -> None:
        if gpu.health == Health.FAILED or not gpu.powered:
            return
        if gpu.failing:
            gpu.ticks_to_fail -= 1
            # climbs steadily then holds near the throttle ceiling (a real GPU throttles, it doesn't
            # cook to 200C) - so it reads as a believable, sustained critical state during the demo
            gpu.temp_c = min(97.0, gpu.temp_c + self.rng.uniform(1.4, 2.2))
            if self.rng.random() < 0.5:
                gpu.ecc_sbe += self.rng.randint(1, 2)               # correctable errors pile up
            if gpu.temp_c > 82:
                gpu.throttled = True
            if gpu.temp_c > 86 and self.rng.random() < 0.5:
                gpu.ecc_dbe += 1                                     # now the uncorrectable ones start
            if gpu.ticks_to_fail <= 2 and gpu.xid_error is None:
                gpu.xid_error = self.rng.choice([48, 63, 74, 79])    # an actual XID fires near the end
            # drop it into a health band
            if gpu.temp_c >= 86 or gpu.ecc_dbe > 0:
                gpu.health = Health.CRITICAL
            else:
                gpu.health = Health.DEGRADING
            if gpu.ticks_to_fail <= 0:
                gpu.health = Health.FAILED
                gpu.throttled = False
        elif gpu.watch:
            # steady warm background risk: holds ~76C with a trickle of ECC, never ramps to failure -
            # gives the Radar a believable secondary WATCH without a second crisis.
            gpu.temp_c += (76.0 - gpu.temp_c) * 0.3 + self.rng.uniform(-0.6, 0.6)
            if self.rng.random() < 0.12:
                gpu.ecc_sbe += 1
            gpu.throttled = False
            gpu.health = Health.DEGRADING
        else:
            # not failing: ease back toward a normal idle/busy temp (gentle jitter for calm KPIs).
            # temp_bias lets the world director simulate a heat wave / cooling failure fleet-wide.
            target = (68 if gpu.base_busy() else 45) + self.temp_bias
            gpu.temp_c += (target - gpu.temp_c) * 0.25 + self.rng.uniform(-0.7, 0.7)
            gpu.health = Health.HEALTHY

    # --------------------------- adapter API ---------------------------
    def poll(self) -> list[GpuFrame]:
        now = time.time()
        frames: list[GpuFrame] = []
        for gpu in self.gpus.values():
            frames.append(self._frame(gpu, now))
        return frames

    def _frame(self, gpu: SimGpu, now: float) -> GpuFrame:
        if gpu.health == Health.FAILED or not gpu.powered:
            return GpuFrame(gpu_id=gpu.gpu_id, node=gpu.node, ts=now, temp_c=0.0,
                            power_w=0.0, sm_util=0.0, mem_util=0.0, mem_used_mb=0.0,
                            mem_total_mb=MEM_TOTAL, ecc_sbe=gpu.ecc_sbe, ecc_dbe=gpu.ecc_dbe,
                            xid_error=gpu.xid_error, throttled=False, fan_pct=0.0,
                            running_job_id=None)
        busy = gpu.base_busy()
        # narrower jitter bands than a real GPU so the demo KPIs move calmly, not frantically
        if busy and gpu.starved:                 # job's running but the input pipeline can't keep up
            sm = self.rng.uniform(0.14, 0.22)    # GPU mostly waiting on data
            mem = self.rng.uniform(0.74, 0.88)   # batches are loaded, so memory stays high
        elif busy:
            sm = min(1.0, self.rng.uniform(0.78, 0.92))
            mem = self.rng.uniform(0.6, 0.85)
        elif gpu.forced_idle:                    # reserved but wasted
            sm = self.rng.uniform(0.0, 0.02)
            mem = self.rng.uniform(0.18, 0.35)   # mem's still held
        else:                                    # genuinely free
            sm = self.rng.uniform(0.0, 0.012)
            mem = self.rng.uniform(0.0, 0.04)
        # throttling drags utilization down
        if gpu.throttled:
            sm *= 0.6
        power = 55 + sm * 340 + (gpu.temp_c - 50) * 1.5 + self.rng.uniform(-3, 3)
        power = max(45.0, power)
        fan = min(100.0, 30 + max(0.0, gpu.temp_c - 55) * 2.2)
        return GpuFrame(
            gpu_id=gpu.gpu_id, node=gpu.node, ts=now,
            temp_c=round(gpu.temp_c, 1), power_w=round(power, 1),
            sm_util=round(sm, 3), mem_util=round(mem, 3),
            mem_used_mb=round(mem * MEM_TOTAL, 0), mem_total_mb=MEM_TOTAL,
            ecc_sbe=gpu.ecc_sbe, ecc_dbe=gpu.ecc_dbe, xid_error=gpu.xid_error,
            throttled=gpu.throttled, fan_pct=round(fan, 0),
            running_job_id=gpu.job_id if busy else (gpu.job_id if gpu.forced_idle else None),
        )

    def discover(self) -> ClusterTopology:
        gviews: list[GpuView] = []
        node_map: dict[str, NodeView] = {}
        for gpu in self.gpus.values():
            gviews.append(GpuView(
                gpu_id=gpu.gpu_id, node=gpu.node, health=gpu.health,
                allocated=gpu.job_id is not None, running_job_id=gpu.job_id,
            ))
            nv = node_map.setdefault(gpu.node, NodeView(node=gpu.node))
            nv.gpu_ids.append(gpu.gpu_id)
            nv.cordoned = gpu.node in self.cordoned
        pending = [j for j in self.jobs.values() if j.status == JobStatus.PENDING]
        return ClusterTopology(nodes=list(node_map.values()), gpus=gviews, pending_jobs=pending)

    # --------------------------- scenario engine ---------------------------
    def inject_failure(self, gpu_id: Optional[str] = None) -> Optional[str]:
        """Start a busy, healthy GPU down the degradation path."""
        if gpu_id is None:
            candidates = [g.gpu_id for g in self.gpus.values()
                          if g.health == Health.HEALTHY and g.base_busy() and not g.failing]
            if not candidates:
                candidates = [g.gpu_id for g in self.gpus.values() if g.health == Health.HEALTHY]
            if not candidates:
                return None
            gpu_id = self.rng.choice(candidates)
        gpu = self.gpus.get(gpu_id)
        if not gpu or gpu.health == Health.FAILED:
            return None
        # start it already symptomatic so the incident shows up on the very next tick, not after a
        # slow climb - the operator clicked "inject failure" and wants to see it immediately.
        gpu.failing = True
        gpu.ticks_to_fail = 45
        gpu.temp_c = max(gpu.temp_c, 80.0)
        gpu.ecc_sbe += 8
        gpu.throttled = True
        gpu.health = Health.CRITICAL
        return gpu_id

    def inject_idle(self, count: int = 6) -> list[str]:
        """Flip some allocated GPUs to idle-but-reserved - the reclaimable kind of waste."""
        allocated = [g for g in self.gpus.values()
                     if g.base_busy() and g.health == Health.HEALTHY and not g.failing]
        self.rng.shuffle(allocated)
        touched = []
        for g in allocated[:count]:
            g.forced_idle = True
            touched.append(g.gpu_id)
        return touched

    def inject_bottleneck(self, count: int = 1) -> list[str]:
        """Starve a running GPU of input data - low util, high memory: a dataloader bottleneck."""
        busy = [g for g in self.gpus.values()
                if g.base_busy() and g.health == Health.HEALTHY and not g.failing and not g.starved]
        self.rng.shuffle(busy)
        touched = []
        for g in busy[:count]:
            g.starved = True
            touched.append(g.gpu_id)
        return touched

    def submit_job(self, gpus: int = 4, hours: float = 6.0, priority: int = 3) -> Job:
        self._job_seq += 1
        job = Job(id=f"job-{self._job_seq}", gpus=gpus, hours=hours, priority=priority,
                  status=JobStatus.PENDING)
        self.jobs[job.id] = job
        return job

    def free_gpu_ids(self) -> list[str]:
        return [g.gpu_id for g in self.gpus.values()
                if g.job_id is None and g.health == Health.HEALTHY and g.powered
                and g.node not in self.cordoned]

    # --------------------------- enact ---------------------------
    def enact(self, action: Action) -> ActionResult:
        t = action.type
        if t == ActionType.CORDON:
            return self._cordon(action.target)
        if t in (ActionType.DRAIN, ActionType.MIGRATE):
            return self._migrate(action.target)
        if t == ActionType.CONSOLIDATE:
            return self._consolidate(action)
        if t == ActionType.SCALE_TO_ZERO:
            return self._scale_to_zero(action.target)
        if t in (ActionType.ANNOTATE, ActionType.RECOMMEND):
            return ActionResult(ok=True, message=f"annotated {action.target}: {action.reason}")
        return ActionResult(ok=False, message=f"unknown action {t}")

    def _cordon(self, node: str) -> ActionResult:
        self.cordoned.add(node)
        return ActionResult(ok=True, message=f"cordoned {node} (no new jobs scheduled here)",
                            after={"cordoned": True})

    def _migrate(self, target: str) -> ActionResult:
        """Move the job(s) off a GPU (or a whole node) onto healthy free GPUs somewhere else."""
        sources = ([g for g in self.gpus.values() if g.node == target and g.job_id]
                   if "/" not in target else
                   [self.gpus[target]] if target in self.gpus and self.gpus[target].job_id else [])
        if not sources:
            return ActionResult(ok=False, message=f"nothing to migrate on {target}")
        moved = 0
        for src in sources:
            dest_id = next((fid for fid in self.free_gpu_ids()
                            if self.gpus[fid].node != src.node), None)
            if dest_id is None:
                continue
            dest = self.gpus[dest_id]
            dest.job_id = src.job_id
            dest.forced_idle = False
            src.job_id = None
            src.forced_idle = False
            # auto-fix, per spec: once the job is safe, service the GPU - cool it and clear errors
            # so it visibly returns to HEALTHY instead of lingering hot on the map.
            if src.failing or src.watch or src.health in (Health.DEGRADING, Health.CRITICAL):
                src.failing = False; src.watch = False; src.ticks_to_fail = 0
                src.temp_c = 55.0; src.ecc_sbe = 0; src.ecc_dbe = 0
                src.xid_error = None; src.throttled = False; src.health = Health.HEALTHY
            moved += 1
        return ActionResult(ok=moved > 0,
                            message=f"migrated {moved} job(s) off {target} to healthy GPUs",
                            after={"migrated": moved})

    def _consolidate(self, action: Action) -> ActionResult:
        """Release idle-but-reserved GPUs so their nodes can eventually scale to zero."""
        idle = [g for g in self.gpus.values() if g.forced_idle]
        reclaimed = 0
        for g in idle:
            g.forced_idle = False
            g.job_id = None          # drop the wasteful reservation
            reclaimed += 1
        return ActionResult(ok=reclaimed > 0,
                            message=f"consolidated - released {reclaimed} idle GPU reservation(s)",
                            after={"reclaimed": reclaimed})

    def _scale_to_zero(self, node: str) -> ActionResult:
        freed = 0
        for g in self.gpus.values():
            if g.node == node and g.job_id is None:
                g.powered = False
                freed += 1
        self.cordoned.add(node)
        return ActionResult(ok=freed > 0, message=f"scaled {node} to zero ({freed} GPUs powered down)",
                            after={"powered_down": freed})
