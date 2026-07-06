"""Risk-aware placement. Score each node for a pending job by how tightly it packs, then dock
points for predicted failure risk and contention. Hard rule: refuse any node whose predicted
lead-time is shorter than the job. No parking a 6-hour job on a node that's about to die."""
from __future__ import annotations

from eon.core.state import ClusterState
from eon.models import (
    ClusterTopology, Job, Placement, PlacementScore, Prediction, LeadTime, Health,
)

# ballpark lead-time minutes per bucket, used for the "will it outlast the job?" check
_LEAD_MINUTES = {LeadTime.SAFE: 999, LeadTime.WATCH: 10, LeadTime.SOON: 5, LeadTime.IMMINENT: 1}


class Scheduler:
    def place(self, jobs: list[Job], state: ClusterState, topo: ClusterTopology,
              predictions: dict[str, Prediction]) -> list[Placement]:
        placements: list[Placement] = []
        cordoned = {n.node for n in topo.nodes if n.cordoned}
        # free + healthy GPUs, grouped by node
        free: dict[str, list[str]] = {}
        node_risk: dict[str, float] = {}
        for gv in topo.gpus:
            p = predictions.get(gv.gpu_id)
            node_risk[gv.node] = max(node_risk.get(gv.node, 0.0), p.risk if p else 0.0)
            if (not gv.allocated and gv.health == Health.HEALTHY and gv.node not in cordoned):
                f = state.latest.get(gv.gpu_id)
                if f and f.temp_c > 0:
                    free.setdefault(gv.node, []).append(gv.gpu_id)

        for job in jobs:
            cands: list[PlacementScore] = []
            job_minutes = job.hours * 60.0
            for node, ids in free.items():
                if len(ids) < job.gpus:
                    continue
                # take the worst predicted lead-time across the node's GPUs
                worst_lead = LeadTime.SAFE
                worst_risk = node_risk.get(node, 0.0)
                for gid in topo_gpu_ids_on(topo, node):
                    p = predictions.get(gid)
                    if p and _LEAD_MINUTES[p.lead_time] < _LEAD_MINUTES[worst_lead]:
                        worst_lead = p.lead_time
                refused = _LEAD_MINUTES[worst_lead] < job_minutes and worst_lead != LeadTime.SAFE
                # bin-packing: favor whichever node has the least left over after we place
                leftover = len(ids) - job.gpus
                fit = 1.0 - (leftover / max(1, len(ids)))          # 1.0 means it fills the node exactly
                risk_penalty = worst_risk
                contention = mean_node_util(state, topo, node)
                score = round(fit - 0.8 * risk_penalty - 0.3 * contention, 3)
                reason = ""
                if refused:
                    reason = (f"refused - {node} predicted to fail in ~{_LEAD_MINUTES[worst_lead]}m, "
                              f"shorter than the {job.hours:g}h job")
                    score = -1.0
                cands.append(PlacementScore(node=node, score=score, fit=round(fit, 3),
                                            risk_penalty=round(risk_penalty, 3),
                                            contention_penalty=round(contention, 3),
                                            refused=refused, reason=reason))
            cands.sort(key=lambda c: c.score, reverse=True)
            best = next((c for c in cands if not c.refused), None)
            reason = (f"best fit on {best.node} (fit {best.fit}, risk {best.risk_penalty})"
                      if best else "no healthy node has enough free GPUs")
            placements.append(Placement(job_id=job.id, recommended_node=best.node if best else None,
                                        candidates=cands, reason=reason))
        return placements


def topo_gpu_ids_on(topo: ClusterTopology, node: str) -> list[str]:
    for n in topo.nodes:
        if n.node == node:
            return n.gpu_ids
    return []


def mean_node_util(state: ClusterState, topo: ClusterTopology, node: str) -> float:
    utils = []
    for gid in topo_gpu_ids_on(topo, node):
        f = state.latest.get(gid)
        if f and f.temp_c > 0:
            utils.append(f.sm_util)
    return sum(utils) / len(utils) if utils else 0.0
