"""Negotiation Engine - several jobs want the cluster at once (each with a priority, deadline and
budget) but there aren't enough free GPUs for all of them. This scores every request and decides,
transparently, who runs now and who waits - and the 'resolve' action actually submits the winners
as real jobs, so the Scheduler panel updates. One honest scoring function, no black box."""
from __future__ import annotations


# deterministic contention queue for the demo. priority: 1 = highest. Swap for a real job queue later.
DEMO_QUEUE = [
    {"id": "neg-a", "name": "Prod inference rollout", "gpus": 4, "hours": 2, "priority": 1,
     "deadline_h": 2, "budget": 200},
    {"id": "neg-b", "name": "Research fine-tune", "gpus": 6, "hours": 8, "priority": 3,
     "deadline_h": 24, "budget": 150},
    {"id": "neg-c", "name": "Ad-hoc experiment", "gpus": 2, "hours": 4, "priority": 5,
     "deadline_h": 48, "budget": 40},
]


def _score(req: dict) -> float:
    """Higher = more deserving of GPUs now: high priority + tight deadline + bigger budget."""
    prio = (6 - req["priority"]) * 10                       # 1->50 ... 5->10
    urgency = max(0.0, 24 - req["deadline_h"]) / 24 * 20    # sooner deadline = more urgent
    budget = min(20.0, req["budget"] / 10.0)
    return round(prio + urgency + budget, 1)


def _free_gpus(engine) -> int:
    if hasattr(engine.adapter, "free_gpu_ids"):
        return len(engine.adapter.free_gpu_ids())
    return 0


def queue(engine):
    """Read-only preview: the current requests with their scores, ranked."""
    q = getattr(engine, "negotiation_queue", None) or DEMO_QUEUE
    ranked = sorted(q, key=_score, reverse=True)
    return {"free_gpus": _free_gpus(engine),
            "requests": [{**r, "score": _score(r)} for r in ranked]}


def resolve(engine):
    """Run the auction: allocate free GPUs to the highest scorers, defer the rest with a reason."""
    q = getattr(engine, "negotiation_queue", None) or list(DEMO_QUEUE)
    ranked = sorted(q, key=_score, reverse=True)
    free = _free_gpus(engine)
    decisions, ran = [], []
    for r in ranked:
        if free >= r["gpus"]:
            free -= r["gpus"]
            if hasattr(engine.adapter, "submit_job"):
                engine.adapter.submit_job(r["gpus"], r["hours"], r["priority"])   # real job created
            ran.append(r["name"])
            decisions.append({"name": r["name"], "verdict": "run now", "gpus": r["gpus"],
                              "score": _score(r),
                              "reason": f"P{r['priority']}, deadline {r['deadline_h']}h - fits the "
                                        f"{r['gpus']} free GPUs it needs"})
        else:
            decisions.append({"name": r["name"], "verdict": "deferred", "gpus": r["gpus"],
                              "score": _score(r),
                              "reason": f"lower priority (P{r['priority']}) and only {free} GPUs left "
                                        f"- waits for the next window"})
    engine.negotiation_queue = []   # consumed; a demo reset re-seeds it
    if getattr(engine, "journal", None) and decisions:
        engine.journal.record(
            observation=f"{len(ranked)} jobs contending for {_free_gpus(engine)} free GPUs",
            reasoning="scored on priority + deadline + budget",
            action="negotiate GPU allocation",
            outcome=f"ran now: {', '.join(ran) or 'none'}; deferred the rest",
            lesson="When capacity is tight, price the trade-offs openly and let priority + deadline decide.",
            confidence=88)
    return {"decisions": decisions, "ran": ran}
