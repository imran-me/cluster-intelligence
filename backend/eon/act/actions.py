"""Decide and act. Advisory-first: we always surface the recommendation, but only enact when
EON_MODE=enact (or a human clicks Enact). Everything we do is reversible (cordon, never delete)
and every action lands in a SQLite audit log with before/after state."""
from __future__ import annotations
import json
import sqlite3
import time
from pathlib import Path
from typing import Optional

from eon.adapters.base import TelemetryAdapter
from eon.core.state import ClusterState
from eon.cost.optimizer import PROJECT_HOURS
from eon.models import (
    Incident, IncidentType, IncidentStatus, Action, ActionResult, ActionType, LeadTime,
)


class AuditLog:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS actions ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, type TEXT, target TEXT, "
            "reason TEXT, ok INTEGER, message TEXT, before_json TEXT, after_json TEXT)"
        )
        self.conn.commit()

    def record(self, action: Action, result: ActionResult) -> None:
        self.conn.execute(
            "INSERT INTO actions(ts,type,target,reason,ok,message,before_json,after_json) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (time.time(), action.type.value, action.target, action.reason,
             1 if result.ok else 0, result.message,
             json.dumps(result.before), json.dumps(result.after)),
        )
        self.conn.commit()

    def recent(self, limit: int = 50) -> list[dict]:
        cur = self.conn.execute(
            "SELECT ts,type,target,reason,ok,message FROM actions ORDER BY id DESC LIMIT ?",
            (limit,))
        cols = ["ts", "type", "target", "reason", "ok", "message"]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


class Actioner:
    def __init__(self, adapter: TelemetryAdapter, state: ClusterState, audit: AuditLog,
                 price_per_hour: float, idle_watts: float, journal=None):
        self.adapter = adapter
        self.state = state
        self.audit = audit
        self.price = price_per_hour
        self.idle_watts = idle_watts
        self.journal = journal          # Decision Journal (optional); logs the reasoning behind each act

    def enact_incident(self, incident: Incident) -> ActionResult:
        act = incident.recommended_action
        if act is None:
            return ActionResult(ok=False, message="no recommended action")
        result = self.adapter.enact(act)
        self.audit.record(act, result)
        if result.ok:
            self._apply_counters(incident, act, result)
            if act.type in (ActionType.MIGRATE, ActionType.DRAIN, ActionType.CONSOLIDATE,
                            ActionType.SCALE_TO_ZERO):
                incident.status = IncidentStatus.AUTO_RESOLVED
            self._journal(incident, act, result)
        return result

    def _journal(self, incident: Incident, act: Action, result: ActionResult) -> None:
        """Write one Decision-Journal entry: what we saw, why, what we did, and the lesson."""
        if not self.journal:
            return
        lesson = {
            IncidentType.FAILURE: "Acting on early warning signs prevents a hard failure and lost work.",
            IncidentType.IDLE: "Idle GPUs burn money for nothing - reclaim them fast.",
        }.get(incident.type, "Reversible, audited action kept the cluster healthy.")
        try:
            self.journal.record(
                observation=incident.why or incident.title,
                reasoning=f"{incident.title} (urgency {incident.urgency}, "
                          f"${round(incident.dollars_at_risk)} at risk)",
                action=f"{act.type.value} {act.target}",
                outcome=result.message,
                lesson=lesson,
                confidence=min(95, 60 + int(incident.urgency * 7)),
            )
        except Exception as e:
            print("[EON journal] could not record:", e)

    def _apply_counters(self, incident: Incident, act: Action, result: ActionResult) -> None:
        c = self.state.counters
        if act.type in (ActionType.MIGRATE, ActionType.DRAIN):
            if incident.type == IncidentType.FAILURE:
                c.failures_prevented += 1
        elif act.type in (ActionType.CONSOLIDATE, ActionType.SCALE_TO_ZERO):
            n = int(result.after.get("reclaimed", result.after.get("powered_down", 0)) or 0)
            c.gpus_reclaimed += n
            c.dollars_saved_today = round(c.dollars_saved_today + n * self.price * PROJECT_HOURS, 2)
            c.kwh_saved = round(c.kwh_saved + n * (self.idle_watts / 1000.0) * PROJECT_HOURS, 2)

    def auto_enact(self) -> list[ActionResult]:
        """enact mode only: auto-handle the incidents we're most sure about and that can't wait."""
        results = []
        for inc in list(self.state.incidents.values()):
            if inc.status not in (IncidentStatus.ACTIVE,):
                continue
            critical_failure = (inc.type == IncidentType.FAILURE
                                and inc.lead_time in (LeadTime.SOON, LeadTime.IMMINENT))
            big_idle = inc.type == IncidentType.IDLE and inc.dollars_at_risk >= 200
            if critical_failure or big_idle:
                results.append(self.enact_incident(inc))
        return results
