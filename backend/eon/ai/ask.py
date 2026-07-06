"""Ask EON - a natural-language assistant over the live cluster. It builds a small snapshot of
the current state, routes commands to the SAME functions the buttons use (fix the risky GPU,
reclaim idle, what-if, plan a job...), and writes the answer with Claude when EON_API_KEY is set
- otherwise a rule-based reply so it never goes blank in a demo."""
from __future__ import annotations

from eon.ai import whatif as _whatif, doctor as _doctor, guardian as _guardian
from eon.ai import autopilot as _autopilot, forecast as _forecast
from eon.ai.catalog import gpu_rows

SYSTEM = (
    "You are EON (Efficiency & Operations Nexus), the AI operations assistant for a GPU cluster. "
    "Answer the operator in 2-4 short sentences, grounded ONLY in the live cluster data provided - "
    "never invent numbers. If an action was already taken, confirm it plainly. Be direct and useful, "
    "like a sharp on-call engineer. No preamble."
)


def _context(engine):
    snap = engine.last_snapshot
    if not snap:
        snap = engine.step()
    c = snap.counters
    rows = gpu_rows(snap)
    failing = [g for g in rows if g["risk"] >= 0.5 or g["health"] in ("DEGRADING", "CRITICAL", "FAILED")]
    idle = [g for g in rows if g["idle"]]
    top = snap.incidents[0] if snap.incidents else None
    # recent Journal + Compute Memory, so answers reflect what EON has already learned/done
    recent = engine.journal.recent(3) if getattr(engine, "journal", None) else []
    return {
        "mode": snap.mode, "enact": snap.enact,
        "gpus_total": len(rows),
        "utilization_pct": round(c.utilization * 100),
        "at_risk_gpus": len(failing),
        "idle_gpus": len(idle),
        "open_incidents": len(snap.incidents),
        "top_incident": (top.title if top else None),
        "dollars_saved_today": round(c.dollars_saved_today),
        "gpus_reclaimed": c.gpus_reclaimed,
        "failures_predicted": c.failures_predicted,
        "failures_prevented": c.failures_prevented,
        "dollars_at_risk": round(c.dollars_at_risk),
        "recent_decisions": [f"{e['action']} -> {e['outcome']}" for e in recent],
        "snap": snap,
    }


def _do_action(engine, q, ctx):
    """Turn a command into the same call a button would make. Returns a short confirmation or None."""
    low = q.lower()
    snap = ctx["snap"]

    def find(itype, leads=None):
        for i in snap.incidents:
            if i.type.value == itype and i.status.value == "active":
                if leads is None or (i.lead_time and i.lead_time.value in leads):
                    return i
        return None

    # fix / migrate / prevent a failing GPU
    if any(w in low for w in ["fix", "migrate", "prevent", "save", "drain", "cordon"]) and \
       any(w in low for w in ["gpu", "node", "risk", "fail", "failing", "it", "that"]):
        inc = find("failure")
        if not inc:
            return {"changed": False, "text": "Nothing is trending to failure right now - all healthy."}
        res = engine.enact_incident(inc.id)
        if res and res.ok:
            return {"changed": True, "text": f"Done - {res.message}. Saved that job before {inc.target} could go down."}
        return {"changed": False, "text": f"Tried to act on {inc.target} but couldn't ({res.message if res else 'no action'})."}

    # reclaim / consolidate idle GPUs
    if any(w in low for w in ["reclaim", "consolidate", "idle", "waste", "money back"]) and \
       "what if" not in low:
        inc = find("idle")
        if not inc:
            return {"changed": False, "text": "No reclaimable idle GPUs at the moment."}
        res = engine.enact_incident(inc.id)
        if res and res.ok:
            return {"changed": True, "text": f"Reclaimed it - {res.message}."}
        return {"changed": False, "text": f"Couldn't reclaim right now ({res.message if res else 'no action'})."}

    # schedule deferrable jobs to the cheap/green window ("schedule tonight", "defer to off-peak")
    if "defer" in low or ("schedule" in low and any(w in low for w in
                          ["tonight", "night", "later", "green", "off-peak", "offpeak", "cheap"])):
        from eon.ai import green as _green
        r = _green.schedule(engine)
        if r["scheduled"]:
            return {"changed": True, "text": f"Scheduled {len(r['scheduled'])} job(s) to the "
                    f"{r['best_hour']:02d}:00 window - saving ${r['cost_saved']:.0f} and "
                    f"{r['co2_saved_kg']:.0f} kg CO2."}
        return {"changed": False, "text": "No deferrable jobs to schedule right now."}

    # resolve GPU contention between competing jobs
    if any(w in low for w in ["negotiate", "resolve contention", "who gets", "allocate", "auction"]):
        from eon.ai import negotiate as _negotiate
        r = _negotiate.resolve(engine)
        ran = ", ".join(r["ran"]) or "nobody (no free GPUs)"
        return {"changed": bool(r["ran"]), "text": f"Negotiated the queue - running now: {ran}. "
                "Lower-priority jobs were deferred to the next window."}

    # launch a named Simulation Lab scenario ("run Black Friday", "launch cyber attack")
    if any(w in low for w in ["run ", "launch ", "scenario", "simulate the", "start the"]):
        from eon.ai.scenarios import SCENARIOS, run as _run_scenario
        for name in SCENARIOS:
            if name.lower() in low:
                r = _run_scenario(engine, name)
                return {"changed": True, "text": f"Launched the {name} scenario - {r.get('detail', '')} "
                        "EON is now managing that world live."}

    return None


def _read_only(engine, q, ctx):
    """Answer questions that call an AI feature but change nothing (what-if, plan, cost, doctor...)."""
    low = q.lower()
    s = engine.last_snapshot
    if "what if" in low or "what-if" in low:
        if any(w in low for w in ["die", "dies", "dead", "lose", "loses", "down", "kill"]):
            r = _whatif.simulate(s, engine.s, {"op": "kill_server"})
            return f"{r['scenario']}: {r['explanation']}"
        gtype = "H100" if "h100" in low else ("L4" if "l4" in low else "A100")
        import re
        m = re.search(r"(\d+)", low)
        cnt = int(m.group(1)) if m else 2
        r = _whatif.simulate(s, engine.s, {"op": "add_gpus", "count": cnt, "gpu_type": gtype})
        return f"{r['scenario']} ({r['verdict']}): {r['explanation']}"
    if any(w in low for w in ["train", "deploy", "schedule ", "run the", "plan"]):
        p = _autopilot.plan(s, engine.s, q)
        return f"{p['model']}: {p['reason']}"
    if any(w in low for w in ["cost", "spend", "money", "budget", "$"]):
        r = _guardian.report(s, engine.s, engine.state.model_minutes)
        return (f"Burning ${r['hourly']}/hr - about ${r['projected_month']:,}/month at this rate. "
                f"{r['recommendations'][0]['text']} to save ~${round(r['recommendations'][0]['save_month']):,}/mo."
                if r["recommendations"] else f"Burning ${r['hourly']}/hr, ~${r['projected_month']:,}/month.")
    if any(w in low for w in ["diagnose", "doctor", "root cause", "wrong", "problem", "bottleneck", "why"]):
        dx = _doctor.diagnose(s, engine.s)["diagnoses"]
        if not dx:
            return "Nothing wrong right now - no bottlenecks, no degradation, no stranded jobs."
        d = dx[0]
        fix = d["fixes"][0] if d.get("fixes") else "monitor"
        return f"{d['title']} ({d['confidence']}%): {d['root_cause']} Fix: {fix}."
    if any(w in low for w in ["forecast", "predict", "about to fail", "at risk"]):
        f = _forecast.forecast(s, engine.s)
        if f["forecast"]:
            x = f["forecast"][0]
            return f"{x['gpu_id']} is the top risk at {x['risk_pct']}% ({x['eta']}) - {x['reason']}. {f['healthy']} GPUs healthy."
        return f"All {f['total']} GPUs look healthy - nothing forecast to fail."
    # intelligent placement - where should this workload run?
    if any(w in low for w in ["where should i run", "where to run", "place this", "best node for",
                              "best gpu for", "where do i put", "which node"]):
        from eon.ai.placement import place
        r = place(engine, {})
        eco = r["economic"]
        return (f"Run it on {r['best_node']} ({r['best_cluster']}), GPU {r['best_gpu']}. {r['reason']}"
                + (f" Strategy: {eco['strategy']} - saves ${eco['money_saved']:.0f}." if eco['money_saved'] else ""))
    # generate a workload + read its DNA
    if any(w in low for w in ["generate", "workload dna", "tomorrow's workload", "new workload"]):
        from eon.ai.workload import generate
        w = generate({})
        heavy = [k for k, v in w["dna"].items() if v["tag"] in ("High", "Yes")]
        e = w["estimates"]
        return (f"Generated a {w['summary']['model_type']} {w['summary']['mode'].lower()} workload - "
                f"{', '.join(heavy[:3]) or 'balanced'}. ~{e['runtime_h']}h, ${e['cost']:.0f}, "
                f"complexity {e['complexity']}, confidence {e['confidence']}%.")
    # continuous recommendation / "what should I do" / "biggest risk today"
    if any(w in low for w in ["recommend", "what should", "next move", "biggest risk", "today's risk", "reduce cost", "save money today"]):
        from eon.ai.recommend import recommend
        rc = recommend(engine)["recommendations"][0]
        tail = f" Saves ~${rc['savings']}/shift." if rc.get("savings") else (f" +{rc['perf_gain']}% throughput." if rc.get("perf_gain") else "")
        return f"Top move: {rc['action']} - {rc['reason']} ({rc['confidence']}% confident).{tail}"
    return None


def _local_answer(q, ctx, action, read):
    """Rule-based reply used when there's no API key (or the call fails)."""
    if action:
        return action["text"]
    if read:
        return read
    low = q.lower()
    if any(w in low for w in ["health", "status", "how are", "summary", "overview", "everything ok", "how's"]):
        return (f"{ctx['gpus_total']} GPUs at {ctx['utilization_pct']}% utilization. "
                f"{ctx['at_risk_gpus']} at risk, {ctx['idle_gpus']} idle, {ctx['open_incidents']} open incidents. "
                + (f"Top issue: {ctx['top_incident']}." if ctx['top_incident'] else "Nothing urgent."))
    if any(w in low for w in ["save", "saved", "reclaim", "money"]):
        return f"Saved ${ctx['dollars_saved_today']:,} today and reclaimed {ctx['gpus_reclaimed']} GPUs so far."
    # default
    return (f"Cluster is {ctx['utilization_pct']}% utilized with {ctx['at_risk_gpus']} GPU(s) at risk and "
            f"{ctx['idle_gpus']} idle. Ask me to 'fix the risky GPU', 'reclaim idle', 'what if a server dies', "
            f"or 'plan Train Llama 3'.")


def _llm_answer(settings, q, ctx, action, read):
    try:
        import anthropic
    except Exception:
        return None
    facts = {k: v for k, v in ctx.items() if k != "snap"}
    extra = ""
    if action:
        extra += f"\nACTION JUST TAKEN: {action['text']}"
    if read:
        extra += f"\nRELEVANT ANALYSIS: {read}"
    try:
        client = anthropic.Anthropic(api_key=settings.eon_api_key)
        msg = client.messages.create(
            model=settings.eon_model, max_tokens=1000, system=SYSTEM,
            messages=[{"role": "user",
                       "content": f"Live cluster state (JSON):\n{facts}{extra}\n\nOperator asks: {q}"}],
        )
        return "".join(b.text for b in msg.content if b.type == "text").strip()
    except Exception as e:
        print("[EON ask] Claude call failed, using local answer:", e)
        return None


def answer(engine, question):
    q = (question or "").strip()
    if not q:
        return {"answer": "Ask me about the cluster - health, cost, risks, or tell me to fix something.",
                "source": "local", "acted": False}
    ctx = _context(engine)
    action = _do_action(engine, q, ctx)          # may change state (fix/reclaim)
    read = None if action else _read_only(engine, q, ctx)

    text = None
    if engine.s.eon_api_key:
        text = _llm_answer(engine.s, q, ctx, action, read)
    if text is None:
        text = _local_answer(q, ctx, action, read)

    # NB: we don't journal here - if an action ran, engine.enact_incident already logged a
    # richer Decision-Journal entry (with the incident's reasoning + lesson) via the Actioner.
    return {"answer": text, "source": ("claude" if (engine.s.eon_api_key and text) else "local"),
            "acted": bool(action and action.get("changed"))}
