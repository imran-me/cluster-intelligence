"""EON tests - features, anomaly, prediction, cost, scheduler, ranker, simulator, engine."""
import time
import pytest

from eon.config import Settings
from eon.models import (GpuFrame, GpuView, NodeView, ClusterTopology, Job, Health,
                        Prediction, LeadTime)
from eon.predict.features import features_from_window, FEATURE_NAMES, to_vector, _slope, _rate
from eon.predict.anomaly import OnlineAnomaly
from eon.predict.failure_model import Predictor
from eon.cost.optimizer import CostOptimizer
from eon.schedule.scheduler import Scheduler
from eon.core.state import ClusterState
from eon.adapters.simulator import SimulatorAdapter
from eon.core.loop import EonEngine


def _frame(gid="n1/gpu0", node="n1", temp=55, util=0.8, sbe=0, dbe=0, xid=None,
           thr=False, ts=0.0):
    return GpuFrame(gpu_id=gid, node=node, ts=ts, temp_c=temp, power_w=200, sm_util=util,
                    mem_util=0.5, ecc_sbe=sbe, ecc_dbe=dbe, xid_error=xid, throttled=thr)


# --- features ---
def test_slope_and_rate():
    assert _slope([1, 2, 3, 4]) == pytest.approx(1.0)
    assert _slope([5, 5, 5]) == 0.0
    assert _rate([0, 0, 3]) == pytest.approx(1.5)


def test_feature_vector_shape():
    win = [_frame(temp=60 + i, ts=i) for i in range(10)]
    feats = features_from_window(win)
    assert set(FEATURE_NAMES) <= set(feats)
    assert len(to_vector(feats)) == len(FEATURE_NAMES)
    assert feats["temp_slope"] > 0            # temp is climbing


# --- anomaly ---
def test_anomaly_reacts_to_spike():
    a = OnlineAnomaly()
    for i in range(20):
        a.update(_frame(temp=55, ts=i))
    calm = a.update(_frame(temp=55, ts=21))
    spike = a.update(_frame(temp=90, ts=22))
    assert spike > calm


# --- prediction ---
def test_predictor_hot_high_healthy_low():
    p = Predictor(Settings().model_path, Settings().metrics_path)
    healthy = [_frame(temp=66, util=0.85, ts=i) for i in range(30)]
    hot = [_frame(temp=60 + i * 1.3, util=0.8, sbe=i, thr=i > 12, ts=i) for i in range(30)]
    ph = p.predict(healthy)
    px = p.predict(hot)
    assert ph.risk <= 0.4              # healthy GPU stays calm - symptom gate holds it down
    assert px.risk >= 0.7              # the degrading one gets flagged
    assert px.lead_time in (LeadTime.WATCH, LeadTime.SOON, LeadTime.IMMINENT)


def test_symptom_gate_blocks_false_positive():
    """Warm but flat and error-free should never read high-risk, even when the model is noisy."""
    p = Predictor(Settings().model_path, Settings().metrics_path)
    win = [_frame(temp=69, util=0.95, sbe=0, thr=False, ts=i) for i in range(30)]
    assert p.predict(win).risk <= 0.4


# --- cost ---
def test_cost_flags_idle_and_quantifies():
    s = ClusterState(window=30)
    co = CostOptimizer(idle_util_threshold=0.05, idle_minutes=2, price_per_hour=2.5, idle_watts=60)
    topo = ClusterTopology(
        nodes=[NodeView(node="n1", gpu_ids=["n1/gpu0"])],
        gpus=[GpuView(gpu_id="n1/gpu0", node="n1", allocated=True)])
    # 10 minutes of a GPU that's allocated but sitting idle
    for m in range(10):
        s.model_minutes = m
        s.latest["n1/gpu0"] = _frame(temp=45, util=0.0)
        res = co.evaluate(s, topo)
    assert res.idle_count == 1
    assert res.reclaimable_today == pytest.approx(1 * 2.5 * 8)


# --- scheduler ---
def test_scheduler_refuses_failing_node_prefers_fit():
    s = ClusterState(window=5)
    topo = ClusterTopology(
        nodes=[NodeView(node="n1", gpu_ids=["n1/gpu0", "n1/gpu1"]),
               NodeView(node="n2", gpu_ids=["n2/gpu0", "n2/gpu1"])],
        gpus=[GpuView(gpu_id="n1/gpu0", node="n1", allocated=False, health=Health.HEALTHY),
              GpuView(gpu_id="n1/gpu1", node="n1", allocated=False, health=Health.HEALTHY),
              GpuView(gpu_id="n2/gpu0", node="n2", allocated=False, health=Health.HEALTHY),
              GpuView(gpu_id="n2/gpu1", node="n2", allocated=False, health=Health.HEALTHY)])
    for g in ["n1/gpu0", "n1/gpu1", "n2/gpu0", "n2/gpu1"]:
        s.latest[g] = _frame(gid=g, node=g.split("/")[0], temp=60, util=0.0)
    preds = {"n2/gpu0": Prediction(gpu_id="n2/gpu0", risk=0.95, lead_time=LeadTime.SOON)}
    placements = Scheduler().place([Job(id="j1", gpus=2, hours=6, priority=3)], s, topo, preds)
    pl = placements[0]
    assert pl.recommended_node == "n1"                     # should steer clear of the degrading n2
    n2 = next(c for c in pl.candidates if c.node == "n2")
    assert n2.refused


# --- simulator ---
def test_sim_failure_progresses_to_failed():
    sim = SimulatorAdapter(nodes=2, gpus_per_node=4, seed=1)
    gid = sim.inject_failure()
    assert gid is not None
    healths = []
    for _ in range(50):          # injected failures now get a longer, demo-friendly runway before dying
        sim.tick()
        healths.append(sim.gpus[gid].health)
    assert Health.FAILED in healths
    assert max(f.temp_c for f in [sim._frame(sim.gpus[gid], 0.0)]) >= 0  # sanity: a frame still builds


def test_sim_enact_migrate_frees_source():
    from eon.models import Action, ActionType
    sim = SimulatorAdapter(nodes=2, gpus_per_node=4, seed=3)
    busy = next(g for g in sim.gpus.values() if g.job_id)
    res = sim.enact(Action(type=ActionType.MIGRATE, target=busy.gpu_id))
    assert res.ok
    assert sim.gpus[busy.gpu_id].job_id is None            # job got migrated off it


# --- engine integration ---
def test_engine_predicts_and_reclaims():
    s = Settings()
    s.adapter = "simulator"
    eng = EonEngine(s)
    for t in range(6):
        eng.step()
    eng.inject_failure()
    eng.inject_idle(6)
    for t in range(12):
        snap = eng.step()
    # by now both a failure and an idle incident should have surfaced
    types = {i.type.value for i in eng.state.incidents.values()}
    assert "failure" in types
    assert "idle" in types
    assert snap.counters.failures_predicted >= 1
