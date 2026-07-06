"""The world engine behind the Simulation Lab. A WorldConfig holds every knob (traffic, workload
mix, temperature, electricity/carbon cost, failure rate, GPU inventory, budget pressure...), and
director_tick() applies it to the live simulator every cycle: it drives job arrivals, a fluid job
queue (a COUNT, so it scales to 100k jobs without 100k objects), completions, delays, failures,
and utilization. Every other module - metrics, recommendations, cost, green, ask - reads the state
this produces, so everything moves together.

It's ADDITIVE: world.active is False by default, so the normal seeded demo is untouched until a
judge launches a Lab simulation, runs a scenario, or moves a live control."""
from __future__ import annotations
from dataclasses import dataclass, field, asdict

from eon.models import Health

TRAFFIC = {  # per-hour shape multiplier for a 24h day (index 0..23)
    "Stable":   [1.0] * 24,
    "Spiky":    [.4,.3,.3,.3,.4,.6,.9,1.4,1.6,1.3,1.1,1.5,1.7,1.4,1.2,1.3,1.6,1.5,1.2,1.0,.9,.8,.6,.5],
    "Seasonal": [.5,.4,.4,.4,.5,.7,1.0,1.3,1.5,1.5,1.4,1.3,1.3,1.4,1.5,1.5,1.4,1.3,1.2,1.1,1.0,.8,.7,.6],
    "Random":   [.8,1.2,.6,1.4,.7,1.3,.9,1.5,.5,1.6,.8,1.1,1.4,.7,1.5,.9,1.2,.6,1.3,.8,1.4,.7,1.1,.9],
}
BUDGET_MULT = {"Low": 1.5, "Medium": 1.0, "Unlimited": 0.4}     # how hard budget pressure bites
CARBON_W = {"Ignore": 0.0, "Balanced": 0.5, "Green First": 1.0}
FAILURE_RATE = {"None": 0.0, "Low": 0.015, "Medium": 0.05, "High": 0.12, "Catastrophic": 0.28}


@dataclass
class WorldConfig:
    active: bool = False
    label: str = "Seeded demo"
    # --- Simulation Lab world builder ---
    users: int = 10_000
    company: str = "Startup"          # Startup / Hospital / Bank / University / Government
    workload: str = "LLM"             # LLM / Vision / Speech / Robotics / Agents
    traffic: str = "Stable"           # Stable / Spiky / Seasonal / Random
    budget: str = "Medium"            # Low / Medium / Unlimited
    carbon: str = "Balanced"          # Ignore / Balanced / Green First
    failure_rate: str = "Low"         # None..Catastrophic
    gpu_inventory: int = 32
    # --- live controls (module 3) ---
    jobs_per_sec: float = 1.5
    training_pct: int = 60
    urgent_pct: int = 20
    deadline_pct: int = 30
    gpu_heavy_pct: int = 50
    memory_heavy_pct: int = 20
    cpu_heavy_pct: int = 10
    large_dataset_pct: int = 30
    huge_jobs_pct: int = 10
    temperature: int = 0              # +/- C bias
    electricity_cost: float = 1.0     # multiplier
    carbon_cost: float = 1.0
    failure_chance: float = 0.015     # per-tick, derived from failure_rate but tweakable live
    power_limit: int = 100            # %
    network_delay: int = 20           # ms
    packet_loss: float = 0.0          # %
    budget_pressure: int = 50         # %
    user_growth: int = 0              # % per day

    def dict(self):
        return asdict(self)


def apply_lab(world: WorldConfig, cfg: dict) -> WorldConfig:
    """Take a world-builder / scenario dict and fold it into the config, deriving the live knobs."""
    for k, v in (cfg or {}).items():
        if hasattr(world, k) and v is not None:
            setattr(world, k, v)
    # derive live knobs from the high-level choices
    world.failure_chance = FAILURE_RATE.get(world.failure_rate, world.failure_chance)
    world.electricity_cost = round(BUDGET_MULT.get(world.budget, 1.0), 2)
    world.carbon_cost = round(0.6 + CARBON_W.get(world.carbon, 0.5), 2)
    # bigger user base + spiky traffic => more jobs arriving
    base = max(0.3, world.users / 8000.0)
    world.jobs_per_sec = round(base * (1.6 if world.traffic == "Spiky" else 1.0), 2)
    world.active = True
    return world


def _hour(model_minutes: float) -> int:
    return int((9 * 60 + model_minutes) // 60 % 24)     # lab clock starts at 9am


def director_tick(engine) -> None:
    """Advance the world one tick: arrivals -> queue -> placement -> completion, plus failures,
    temperature bias and utilization. No-op unless world.active."""
    w: WorldConfig = engine.world
    if not w.active:
        return
    adp = engine.adapter
    rng = adp.rng
    st = engine.wstate                                   # per-run world metrics (see EonEngine)
    hour = _hour(engine.state.model_minutes)
    tmult = TRAFFIC.get(w.traffic, TRAFFIC["Stable"])[hour]

    # 1) arrivals - a fluid count so we scale to any number of jobs
    growth = 1.0 + (w.user_growth / 100.0) * (engine.state.tick / 200.0)
    arrivals = w.jobs_per_sec * 2.0 * tmult * growth
    arrivals = max(0, int(arrivals + (rng.random() < (arrivals % 1))))   # fractional -> occasional +1
    st["queue"] += arrivals
    st["arrived"] += arrivals

    # 2) capacity + placement (fluid): free GPUs process the queue at ~1 job / 2 GPUs / tick
    healthy = [g for g in adp.gpus.values() if g.powered and g.health != Health.FAILED]
    cap = len(healthy)
    throughput = max(1, int(cap / 2))
    drained = min(st["queue"], throughput)
    st["queue"] -= drained
    st["completed"] += drained

    # 3) deadlines - if the queue is backed up, a slice of deadline-sensitive jobs slip
    if st["queue"] > cap:
        slip = int((st["queue"] - cap) * (w.deadline_pct / 100.0) * 0.15)
        st["delayed"] += slip
        st["queue"] = max(0, st["queue"] - slip)         # they drop off the queue, counted as delayed

    # 4) utilization target from queue pressure -> mark GPUs busy/idle for the cluster map
    demand = drained + st["queue"] * 0.3
    target = max(0.05, min(0.98, demand / max(1, cap)))
    st["util_target"] = round(target, 3)
    busy_n = int(target * cap)
    for i, g in enumerate(healthy):
        if g.failing or g.forced_idle or g.starved:
            continue
        g.job_id = f"wl-{engine.state.tick}-{i}" if i < busy_n else None

    # 5) failures driven by the world failure_chance (scaled by power stress)
    stress = 1.0 + max(0, (100 - w.power_limit)) / 100.0 + (w.temperature / 40.0)
    if rng.random() < w.failure_chance * stress:
        if hasattr(adp, "inject_failure"):
            adp.inject_failure()
            st["injected_failures"] += 1

    # 6) temperature bias for the whole fleet (heat wave / cooling failure)
    adp.temp_bias = float(w.temperature)


def new_wstate() -> dict:
    return {"queue": 0, "arrived": 0, "completed": 0, "delayed": 0,
            "injected_failures": 0, "util_target": 0.0}
