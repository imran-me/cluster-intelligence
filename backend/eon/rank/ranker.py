"""Builds the incident feed (think 'ops standup'): merges failure predictions, idle-cost
findings and placement advice into one list sorted by urgency x consequence, each with its
why and a suggested action. Also owns incident lifecycle (upsert / resolve)."""
from __future__ import annotations
import time

from eon.core.state import ClusterState
from eon.cost.optimizer import CostResult
from eon.explain.explain import failure_why, idle_why
from eon.models import (
    ClusterTopology, Incident, IncidentType, IncidentStatus, Action, ActionType,
    Prediction, Placement, LeadTime, Health,
)

_URGENCY = {LeadTime.IMMINENT: 1.0, LeadTime.SOON: 0.8, LeadTime.WATCH: 0.6, LeadTime.SAFE: 0.2}
_LIVE = (IncidentStatus.ACTIVE, IncidentStatus.ACKNOWLEDGED, IncidentStatus.SNOOZED)


class Ranker:
    def __init__(self, price_per_hour: float, risk_threshold: float):
        self.price = price_per_hour
        self.risk_threshold = risk_threshold

    def build(self, state: ClusterState, topo: ClusterTopology,
              predictions: dict[str, Prediction], cost: CostResult,
              placements: list[Placement]) -> None:
        now = time.time()
        seen: set[str] = set()
        free_exists = any(
            (not g.allocated and g.health == Health.HEALTHY) for g in topo.gpus
        )

        # --- failure incidents ---
        for gv in topo.gpus:
            p = predictions.get(gv.gpu_id)
            if p is None:
                continue
            iid = f"failure:{gv.gpu_id}"
            failed = gv.health == Health.FAILED
            # only fire once there's real risk (lead-time past SAFE). Deliberately not keying off
            # the classifier's low precision-tuned threshold, otherwise every healthy GPU with a
            # tiny baseline risk floods the feed. alert fatigue is the enemy.
            relevant = p.lead_time != LeadTime.SAFE or failed
            if not relevant:
                # back to healthy -> clear any incident we'd raised
                self._resolve(state, iid)
                continue
            seen.add(iid)
            window = state.window_for(gv.gpu_id)
            why, evidence = failure_why(window, p)
            job = state.jobs.get(gv.running_job_id or "")
            has_job = gv.running_job_id is not None
            saved_hours = (job.hours if job else 2.0)
            dollars = round(self.price * saved_hours, 2)
            urgency = _URGENCY[p.lead_time] * (0.6 + 0.4 * p.risk)
            consequence = 1.0 + (0.6 if has_job else 0.0) + min(0.4, (job.priority if job else 1) * 0.1)

            if failed and not has_job:
                self._resolve(state, iid)          # already failed but nothing running on it, nothing to save
                continue

            # pick the action we'd recommend
            if has_job and free_exists:
                act = Action(type=ActionType.MIGRATE, target=gv.gpu_id,
                             params={"job": gv.running_job_id},
                             reason="migrate the job to a healthy GPU before failure")
            else:
                act = Action(type=ActionType.CORDON, target=gv.node,
                             reason="stop scheduling onto a failing node")

            title = (f"GPU {gv.gpu_id} FAILED" if failed
                     else f"GPU {gv.gpu_id} predicted to fail ({p.risk*100:.0f}%)")
            self._upsert(state, Incident(
                id=iid, type=IncidentType.FAILURE, target=gv.gpu_id, node=gv.node,
                title=title, why=why, evidence=evidence,
                urgency=round(urgency, 3), consequence=round(consequence, 3),
                score=round(urgency * consequence, 4), lead_time=p.lead_time,
                recommended_action=act, created_ts=now, dollars_at_risk=dollars,
            ))
            if (gv.gpu_id not in state.counted_predictions
                    and p.lead_time in (LeadTime.SOON, LeadTime.IMMINENT)):
                state.counted_predictions.add(gv.gpu_id)
                state.counters.failures_predicted += 1

        # --- idle / cost, rolled up into one incident ---
        if cost.idle_count > 0:
            iid = "idle:cluster"
            seen.add(iid)
            worst = max(cost.idle, key=lambda i: i.idle_minutes)
            window = state.window_for(worst.gpu_id)
            why, evidence = idle_why(f"{cost.idle_count} GPUs", worst.node, worst.idle_minutes,
                                     cost.wasted_so_far, window, self.price)
            why = (f"{cost.idle_count} reserved GPUs sitting idle - about "
                   f"${cost.wasted_so_far:.0f} burned so far; reclaim ~${cost.reclaimable_today:.0f} "
                   f"& {cost.reclaimable_kwh:.0f} kWh this shift by consolidating.")
            tgt = cost.consolidation_nodes[0] if cost.consolidation_nodes else "cluster"
            act = Action(type=ActionType.CONSOLIDATE, target=tgt,
                         reason="release idle reservations; scale emptied nodes to zero")
            urgency = min(0.6, 0.25 + cost.idle_count * 0.05)
            consequence = 1.0 + min(0.8, cost.reclaimable_today / 500.0)
            self._upsert(state, Incident(
                id=iid, type=IncidentType.IDLE, target=tgt, node=tgt,
                title=f"{cost.idle_count} idle GPUs wasting ~${cost.reclaimable_today:.0f}/shift",
                why=why, evidence=evidence, urgency=round(urgency, 3),
                consequence=round(consequence, 3), score=round(urgency * consequence, 4),
                recommended_action=act, created_ts=now, dollars_at_risk=cost.reclaimable_today,
            ))
        else:
            self._resolve(state, "idle:cluster")

        # --- placement advice ---
        for pl in placements:
            iid = f"placement:{pl.job_id}"
            seen.add(iid)
            if pl.recommended_node:
                bd = next((c for c in pl.candidates if c.node == pl.recommended_node), None)
                why = (f"Place {pl.job_id} on {pl.recommended_node}: {pl.reason}. "
                       + ("Avoided a degrading node. " if any(c.refused for c in pl.candidates) else "")
                       + (f"fit {bd.fit}, risk penalty {bd.risk_penalty}." if bd else ""))
                act = Action(type=ActionType.RECOMMEND, target=pl.recommended_node,
                             params={"job": pl.job_id}, reason="recommended placement")
                title = f"Place {pl.job_id} -> {pl.recommended_node}"
            else:
                why = f"No healthy node has enough free GPUs for {pl.job_id}. {pl.reason}"
                act = Action(type=ActionType.RECOMMEND, target="cluster",
                             params={"job": pl.job_id}, reason="cannot place - add capacity")
                title = f"Cannot place {pl.job_id}"
            urgency, consequence = 0.5, 1.0
            self._upsert(state, Incident(
                id=iid, type=IncidentType.PLACEMENT, target=pl.recommended_node or "cluster",
                node=pl.recommended_node or "", title=title, why=why,
                urgency=urgency, consequence=consequence, score=round(urgency * consequence, 4),
                recommended_action=act, created_ts=now,
            ))

        # --- anything we didn't touch this pass has gone away, resolve it ---
        for iid, inc in list(state.incidents.items()):
            if iid not in seen and inc.status in _LIVE:
                self._resolve(state, iid)

        # headline $-at-risk = sum over the live failure incidents
        state.counters.dollars_at_risk = round(sum(
            i.dollars_at_risk for i in state.incidents.values()
            if i.type == IncidentType.FAILURE and i.status in _LIVE), 2)

    # --- lifecycle helpers ---
    def _upsert(self, state: ClusterState, inc: Incident) -> None:
        old = state.incidents.get(inc.id)
        if old and old.status in (IncidentStatus.SNOOZED, IncidentStatus.DISMISSED,
                                  IncidentStatus.ACKNOWLEDGED):
            # operator already made a call on this one; keep the status, just refresh the live fields
            old.why, old.evidence, old.score = inc.why, inc.evidence, inc.score
            old.title, old.lead_time = inc.title, inc.lead_time
            old.recommended_action = inc.recommended_action
            old.dollars_at_risk = inc.dollars_at_risk
            return
        if old:
            inc.status = old.status
            inc.created_ts = old.created_ts
        state.incidents[inc.id] = inc

    def _resolve(self, state: ClusterState, iid: str) -> None:
        inc = state.incidents.get(iid)
        if inc and inc.status in _LIVE:
            inc.status = IncidentStatus.AUTO_RESOLVED
