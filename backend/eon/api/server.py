"""FastAPI app - REST + WebSocket + serves the static dashboard. Holds the EON engine and
runs the tick loop as a background task, pushing each snapshot out to any open dashboards."""
from __future__ import annotations
import asyncio
import contextlib
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Body
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles

from eon.config import settings
from eon.core.loop import EonEngine

FRONTEND = settings.root / "frontend"

app = FastAPI(title="EON - Cluster Intelligence", version="1.0.0")
engine = EonEngine(settings)


@app.middleware("http")
async def _no_cache_static(request, call_next):
    """Serve the dashboard assets with no-cache so a plain browser refresh always picks up the
    latest CSS/JS - a stale cached stylesheet is what makes an old theme 'stick' after an update."""
    resp = await call_next(request)
    path = request.url.path
    if path == "/" or path.endswith((".js", ".css", ".html")):
        resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp


class WSManager:
    def __init__(self) -> None:
        self.active: set[WebSocket] = set()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.active.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self.active.discard(ws)

    async def broadcast(self, payload: dict) -> None:
        dead = []
        for ws in list(self.active):
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)


manager = WSManager()
_loop_task: asyncio.Task | None = None


async def _run_loop() -> None:
    while True:
        try:
            snap = engine.step()
            await manager.broadcast(snap.model_dump())
        except Exception as e:
            import traceback
            print("[EON] cycle error:", e)
            traceback.print_exc()
        await asyncio.sleep(settings.tick_seconds)


@app.on_event("startup")
async def _startup() -> None:
    global _loop_task
    _loop_task = asyncio.create_task(_run_loop())
    print(f"[EON] engine started - adapter={settings.adapter} mode={settings.mode} "
          f"badge={settings.mode_badge} model_loaded={engine.predictor.loaded}")


@app.on_event("shutdown")
async def _shutdown() -> None:
    if _loop_task:
        _loop_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await _loop_task


# ---- REST routes ----
@app.get("/api/health")
def health():
    return {"mode": settings.mode_badge, "enact": settings.mode == "enact",
            "tick": engine.state.tick, "uptime_s": round(engine.state.model_minutes, 1),
            "model_loaded": engine.predictor.loaded}


@app.get("/api/state")
def state():
    snap = engine.last_snapshot or engine.step()
    return JSONResponse(snap.model_dump())


@app.get("/api/cluster")
def cluster():
    snap = engine.last_snapshot
    return {"nodes": [n.model_dump() for n in snap.nodes],
            "gpus": [g.model_dump() for g in snap.gpus]} if snap else {"nodes": [], "gpus": []}


@app.get("/api/gpu/{gpu_id:path}")
def gpu_detail(gpu_id: str):
    f = engine.state.latest.get(gpu_id)
    if not f:
        return JSONResponse({"error": "unknown gpu"}, status_code=404)
    window = engine.state.window_for(gpu_id)
    pred = engine.state.predictions.get(gpu_id)
    return {
        "gpu_id": gpu_id, "frame": f.model_dump(),
        "prediction": pred.model_dump() if pred else None,
        "series": {
            "temp_c": [round(x.temp_c, 1) for x in window],
            "power_w": [round(x.power_w, 1) for x in window],
            "sm_util": [round(x.sm_util, 3) for x in window],
            "ecc_sbe": [x.ecc_sbe for x in window],
        },
    }


@app.get("/api/incidents")
def incidents():
    snap = engine.last_snapshot
    return [i.model_dump() for i in snap.incidents] if snap else []


@app.post("/api/incidents/{incident_id:path}/{op}")
def incident_op(incident_id: str, op: str):
    if op == "enact":
        res = engine.enact_incident(incident_id)
        if res is None:
            return JSONResponse({"ok": False, "error": "unknown incident"}, status_code=404)
        return {"ok": res.ok, "message": res.message}
    status_map = {"ack": "acknowledged", "snooze": "snoozed", "dismiss": "dismissed"}
    if op in status_map:
        ok = engine.set_status(incident_id, status_map[op])
        return {"ok": ok}
    return JSONResponse({"ok": False, "error": "unknown op"}, status_code=400)


@app.get("/api/jobs")
def jobs():
    snap = engine.last_snapshot
    return {"jobs": [j.model_dump() for j in snap.jobs],
            "placements": [p.model_dump() for p in snap.placements]} if snap else {"jobs": [], "placements": []}


@app.post("/api/jobs")
def submit_job(body: dict = Body(default={})):
    job = engine.submit_job(int(body.get("gpus", 4)), float(body.get("hours", 6)),
                            int(body.get("priority", 3)))
    return {"ok": job is not None, "job": job.model_dump() if job else None}


@app.post("/api/sim/{action}")
async def sim_control(action: str, body: dict = Body(default={})):
    if settings.adapter not in ("simulator", "replay"):
        return JSONResponse({"ok": False, "error": "scenario controls are SIM/REPLAY only"},
                            status_code=400)

    async def push():
        # step once right now and push it out, so the Ops Standup / cluster map update instantly
        # instead of waiting up to a full tick for the injected scenario to appear.
        try:
            snap = engine.step()
            await manager.broadcast(snap.model_dump())
        except Exception:
            pass

    if action == "inject_failure":
        gid = engine.inject_failure(body.get("gpu_id"))
        await push()
        return {"ok": gid is not None, "gpu_id": gid}
    if action == "inject_idle":
        touched = engine.inject_idle(int(body.get("count", 6)))
        await push()
        return {"ok": True, "gpus": touched}
    if action == "inject_bottleneck":
        touched = engine.inject_bottleneck(int(body.get("count", 1)))
        await push()
        return {"ok": True, "gpus": touched}
    if action == "submit_job":
        job = engine.submit_job(int(body.get("gpus", 4)), float(body.get("hours", 6)),
                                int(body.get("priority", 3)))
        await push()
        return {"ok": True, "job": job.model_dump() if job else None}
    if action == "reset":
        engine.reset()
        await push()
        return {"ok": True}
    return JSONResponse({"ok": False, "error": "unknown action"}, status_code=400)


@app.get("/api/audit")
def audit():
    return {"actions": engine.audit.recent(40)}


# ------------------------------- AI features -------------------------------
# All read the live snapshot and reason on top of it. Return plain dicts (JSON-ready).
from eon.ai import whatif as _whatif, doctor as _doctor, guardian as _guardian
from eon.ai import autopilot as _autopilot, forecast as _forecast, ask as _ask
from eon.ai import green as _green, negotiate as _negotiate, memory as _memory, curiosity as _curiosity
from eon.ai import (workload as _workload, scenarios as _scenarios, stress as _stress,
                    metrics as _metrics, recommend as _recommend, burst as _burst,
                    placement as _placement, replay as _replay)


def _snap():
    return engine.last_snapshot or engine.step()


async def _push():
    """Step once and broadcast, so a Lab action shows on the dashboard immediately."""
    try:
        snap = engine.step()
        await manager.broadcast(snap.model_dump())
    except Exception:
        pass


# ---- Simulation Lab: world builder, live controls, scenarios, stress ----
@app.get("/api/lab/world")
def lab_world():
    return {"world": engine.world.dict(), "wstate": engine.wstate}


@app.post("/api/lab/launch")
async def lab_launch(body: dict = Body(default={})):
    """Build-your-own-world: apply the config, rebuild the cluster, and start managing it live."""
    r = engine.apply_world(body or {})
    await _push()
    return r


@app.post("/api/lab/control")
async def lab_control(body: dict = Body(default={})):
    """Live controls - set one world knob and see it take effect immediately."""
    ok = engine.set_world_param(str(body.get("key", "")), body.get("value"))
    await _push()
    return {"ok": ok, "world": engine.world.dict()}


@app.get("/api/lab/scenarios")
def lab_scenarios():
    return {"scenarios": _scenarios.list_scenarios(), "stress": list(_stress.STRESS_EVENTS.keys()),
            "floods": _stress.JOB_FLOODS}


@app.post("/api/lab/scenario")
async def lab_scenario(body: dict = Body(default={})):
    r = _scenarios.run(engine, str(body.get("name", "")))
    await _push()
    return r


@app.post("/api/lab/stress")
async def lab_stress(body: dict = Body(default={})):
    if body.get("event"):
        r = _stress.event(engine, str(body["event"]))
    else:
        r = _stress.flood(engine, int(body.get("jobs", 1000)))
    await _push()
    return r


# ---- new AI modules ----
@app.post("/api/ai/workload")
def ai_workload(body: dict = Body(default={})):
    """AI Workload Generator - a business description in, a full workload + Workload DNA out."""
    return _workload.generate(body or {})


@app.get("/api/ai/metrics")
def ai_metrics():
    """Enterprise scoreboard - Cluster IQ, mood, business impact, savings, latency, all live."""
    return _metrics.compute(engine)


@app.get("/api/ai/recommend")
def ai_recommend():
    """Continuous AI recommendations with reason + confidence + estimated savings/perf gain."""
    return _recommend.recommend(engine)


@app.get("/api/ai/burst")
def ai_burst():
    """Burst prediction - the next 12h workload wave (jobs / GPU / queue / cost)."""
    return _burst.forecast(engine)


@app.post("/api/ai/place")
def ai_place(body: dict = Body(default={})):
    """Intelligent Placement - Cluster Intelligence + Economic Scheduler + Cluster Packing:
    best cluster/node/gpu + reason + money/energy/GPU saved + utilization gain."""
    return _placement.place(engine, body or {})


@app.post("/api/ai/similar")
def ai_similar(body: dict = Body(default={})):
    """Compute Memory - find similar past workloads + success rate + prior cluster/cost + strategy."""
    return _memory.similar_workloads(engine, body or {})


@app.get("/api/ai/replay")
def ai_replay():
    """Decision Replay - the timeline of decisions/migrations/failures/recoveries for playback."""
    return _replay.timeline(engine)


@app.post("/api/ai/whatif")
def ai_whatif(body: dict = Body(default={})):
    """Predict the effect of a change - e.g. {op:'add_gpus', count:2, gpu_type:'H100'} or {op:'kill_server'}."""
    return _whatif.simulate(_snap(), settings, body)


@app.get("/api/ai/doctor")
def ai_doctor():
    """Root-cause diagnosis of whatever's wrong right now, in plain English."""
    return _doctor.diagnose(_snap(), settings)


@app.get("/api/ai/cost")
def ai_cost():
    """Cost Guardian - spend so far + tomorrow/month projection + savings recommendations."""
    return _guardian.report(_snap(), settings, engine.state.model_minutes)


@app.post("/api/ai/schedule")
def ai_schedule(body: dict = Body(default={})):
    """Turn a plain request ('Train Llama 3') into a deployment plan. Pass deploy:true to launch it."""
    plan = _autopilot.plan(_snap(), settings, str(body.get("request", "")))
    if body.get("deploy") and plan.get("deploy"):
        d = plan["deploy"]
        job = engine.submit_job(d["gpus"], d["hours"], d["priority"])
        plan["deployed"] = job.model_dump() if job else None
        if job and engine.journal:      # Goal-Based Computing writes its decision to the Journal too
            engine.journal.record(
                observation=f"Goal: {plan.get('request', 'run a job')}",
                reasoning=plan.get("reason", "planned placement"),
                action=f"goal-plan {plan.get('model', 'job')} -> {job.id}",
                outcome=f"deployed {d['gpus']} GPU(s) on {plan.get('node') or 'the cluster'}, ETA {d['hours']}h",
                lesson="Turning a plain-English goal into a placement keeps scheduling fast and auditable.",
                confidence=82)
    return plan


@app.get("/api/ai/forecast")
def ai_forecast():
    """Forward-looking failure forecast: per-GPU probability + ETA + reason."""
    return _forecast.forecast(_snap(), settings)


@app.post("/api/ai/ask")
def ai_ask(body: dict = Body(default={})):
    """Ask EON in plain English. Understands the live cluster, answers with Claude when a key is
    set (else a rule-based reply), and runs real actions on commands like 'fix the risky GPU'."""
    return _ask.answer(engine, str(body.get("question", "")))


@app.get("/api/ai/journal")
def ai_journal():
    """Decision Journal - the last actions EON took, with the reasoning and lesson behind each."""
    return {"entries": engine.journal.recent(25), "total": engine.journal.count(),
            "llm": bool(settings.eon_api_key)}


@app.get("/api/ai/green")
def ai_green():
    """Green & Cost Scheduler - best off-peak/low-carbon window + % cost and % CO2 saved."""
    return _green.report(_snap(), settings, engine.state.model_minutes)


@app.post("/api/ai/green/schedule")
def ai_green_schedule():
    """Move the deferrable jobs to the green window (real state change + journal entry)."""
    return _green.schedule(engine)


@app.get("/api/ai/negotiate")
def ai_negotiate():
    """Negotiation Engine - the current contention queue with scores (read-only preview)."""
    return _negotiate.queue(engine)


@app.post("/api/ai/negotiate")
def ai_negotiate_resolve():
    """Run the auction: allocate free GPUs to the top scorers, defer the rest (real jobs created)."""
    return _negotiate.resolve(engine)


@app.get("/api/ai/memory")
def ai_memory():
    """Compute Memory - what past Journal cases resemble the current problem."""
    return _memory.recall(engine)


@app.post("/api/ai/memory/apply")
def ai_memory_apply():
    """Reuse the remembered fix on the current top incident."""
    return _memory.apply(engine)


@app.get("/api/ai/curiosity")
def ai_curiosity():
    """Curiosity Engine - insights EON discovered running twin sims while the cluster was quiet."""
    return _curiosity.insights(engine)


# ---- WebSocket ----
@app.websocket("/ws/stream")
async def ws_stream(ws: WebSocket):
    await manager.connect(ws)
    try:
        if engine.last_snapshot:
            await ws.send_json(engine.last_snapshot.model_dump())
        while True:
            await ws.receive_text()  # keepalive only - we push, never read the client
    except WebSocketDisconnect:
        manager.disconnect(ws)
    except Exception:
        manager.disconnect(ws)


# ---- static UI ----
@app.get("/")
def index():
    return FileResponse(str(FRONTEND / "index.html"))


if FRONTEND.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND), html=True), name="static")
