"""Cost side of things. Find GPUs that are reserved but sitting idle, put a dollar + energy
figure on the waste, and suggest consolidating so half-empty nodes can scale to zero.
Never touches a job that's actually doing work."""
from __future__ import annotations
from dataclasses import dataclass, field

from eon.core.state import ClusterState
from eon.models import ClusterTopology

PROJECT_HOURS = 8.0   # one shift; how far ahead we project the "reclaimable today" number


@dataclass
class IdleGpu:
    gpu_id: str
    node: str
    idle_minutes: float
    wasted_so_far: float


@dataclass
class CostResult:
    idle: list[IdleGpu] = field(default_factory=list)
    idle_count: int = 0
    wasted_so_far: float = 0.0        # cash already burned holding idle reservations
    reclaimable_today: float = 0.0    # what we'd save reclaiming now, projected over a shift
    reclaimable_kwh: float = 0.0
    consolidation_nodes: list[str] = field(default_factory=list)


class CostOptimizer:
    def __init__(self, idle_util_threshold: float, idle_minutes: float,
                 price_per_hour: float, idle_watts: float):
        self.util_thr = idle_util_threshold
        self.idle_minutes = idle_minutes
        self.price = price_per_hour
        self.idle_watts = idle_watts

    def evaluate(self, state: ClusterState, topo: ClusterTopology) -> CostResult:
        res = CostResult()
        alloc_by_node: dict[str, list[bool]] = {}   # node -> per allocated GPU, is it idle?
        for gv in topo.gpus:
            f = state.latest.get(gv.gpu_id)
            if not gv.allocated or f is None or f.temp_c <= 0:
                # unallocated or powered-off doesn't count as waste, so drop its idle timer
                state.idle_since.pop(gv.gpu_id, None)
                continue
            is_idle = f.sm_util < self.util_thr
            alloc_by_node.setdefault(gv.node, []).append(is_idle)
            if is_idle:
                if gv.gpu_id not in state.idle_since:
                    state.idle_since[gv.gpu_id] = state.model_minutes
                idle_min = state.model_minutes - state.idle_since[gv.gpu_id]
                if idle_min >= self.idle_minutes:     # idle long enough to call it real waste
                    wasted = (idle_min / 60.0) * self.price
                    res.idle.append(IdleGpu(gv.gpu_id, gv.node, round(idle_min, 1), round(wasted, 2)))
            else:
                state.idle_since.pop(gv.gpu_id, None)

        res.idle_count = len(res.idle)
        res.wasted_so_far = round(sum(i.wasted_so_far for i in res.idle), 2)
        res.reclaimable_today = round(res.idle_count * self.price * PROJECT_HOURS, 2)
        res.reclaimable_kwh = round(res.idle_count * (self.idle_watts / 1000.0) * PROJECT_HOURS, 2)
        # a node can only go to zero if every allocated GPU on it is idle waste
        idle_ids = {i.gpu_id for i in res.idle}
        for node, flags in alloc_by_node.items():
            node_idle_ids = [i.gpu_id for i in res.idle if i.node == node]
            if flags and all(flags) and node_idle_ids:
                res.consolidation_nodes.append(node)
        return res
