"""Decision Replay (Module 10). Turns the Decision Journal into a chronological timeline of the
important beats - decisions, migrations, failures, recoveries, optimizations, scenarios - so the
frontend can animate them back like a flight recorder. Read-only; it just reshapes the journal."""
from __future__ import annotations


def _kind(action: str, observation: str) -> str:
    a = (action or "").lower()
    o = (observation or "").lower()
    if a.startswith(("migrate", "drain", "cordon")):
        return "recovery" if ("fail" in o or "ecc" in o or "temp" in o) else "migration"
    if a.startswith(("consolidate", "scale", "schedule")):
        return "optimization"
    if a.startswith("negotiate"):
        return "decision"
    if a.startswith("apply world") or a.startswith("apply stress"):
        return "scenario"
    if a.startswith("goal-plan") or a.startswith("enact"):
        return "decision"
    return "decision"


def _title(kind, action, outcome):
    return {"recovery": "Failure recovered", "migration": "Job migrated",
            "optimization": "Optimized", "scenario": "World changed",
            "decision": "Decision"}.get(kind, "Event") + " - " + (action or "")


def timeline(engine, limit: int = 20) -> dict:
    entries = engine.journal.recent(limit) if getattr(engine, "journal", None) else []
    events = []
    for e in reversed(entries):                       # oldest -> newest for playback
        kind = _kind(e.get("action", ""), e.get("observation", ""))
        events.append({
            "ts": e.get("ts", 0), "kind": kind,
            "title": _title(kind, e.get("action", ""), e.get("outcome", "")),
            "observation": e.get("observation", ""), "reason": e.get("reasoning", ""),
            "outcome": e.get("outcome", ""), "lesson": e.get("lesson", ""),
            "confidence": e.get("confidence", 0),
        })
    counts = {}
    for ev in events:
        counts[ev["kind"]] = counts.get(ev["kind"], 0) + 1
    return {"events": events, "count": len(events), "by_kind": counts}
