"""Tests for the AI feature layer: what-if, doctor, cost guardian, auto-scheduler, forecast."""
from eon.config import Settings
from eon.core.loop import EonEngine
from eon.ai import whatif, doctor, guardian, autopilot, forecast


def _engine():
    s = Settings()
    s.adapter = "simulator"
    eng = EonEngine(s)
    for _ in range(3):
        eng.step()
    return eng, s


def test_whatif_add_and_kill():
    eng, s = _engine()
    snap = eng.last_snapshot
    add = whatif.simulate(snap, s, {"op": "add_gpus", "count": 2, "gpu_type": "H100"})
    assert add["verdict"] in ("recommend", "hold")
    labels = {d["label"] for d in add["deltas"]}
    assert {"Throughput", "Monthly cost"} <= labels
    kill = whatif.simulate(snap, s, {"op": "kill_server"})
    assert kill["verdict"] in ("resilient", "at-risk")
    assert "estimated_loss" in kill


def test_doctor_finds_bottleneck():
    eng, s = _engine()
    eng.inject_bottleneck(1)
    for _ in range(2):
        eng.step()
    titles = [x["title"].lower() for x in doctor.diagnose(eng.last_snapshot, s)["diagnoses"]]
    assert any("bottleneck" in t for t in titles)


def test_guardian_projects_cost():
    eng, s = _engine()
    r = guardian.report(eng.last_snapshot, s, eng.state.model_minutes)
    assert r["projected_month"] > r["projected_tomorrow"] > 0
    assert isinstance(r["recommendations"], list)


def test_autopilot_plans_a_job():
    eng, s = _engine()
    p = autopilot.plan(eng.last_snapshot, s, "Train Stable Diffusion asap")
    assert p["model"] == "Stable Diffusion"
    assert p["gpus"] >= 1 and p["eta_hours"] > 0 and p["priority"] == 5


def test_forecast_structure():
    eng, s = _engine()
    eng.inject_failure()
    for _ in range(9):
        eng.step()
    f = forecast.forecast(eng.last_snapshot, s)
    assert f["total"] >= 1
    assert isinstance(f["forecast"], list)
