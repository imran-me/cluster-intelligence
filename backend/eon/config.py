"""Config, read once from the environment (.env works too). Defaults are safe enough that the
whole thing runs on a laptop with no external infra (SIM mode)."""
from __future__ import annotations
import os
from dataclasses import dataclass, field
from pathlib import Path

try:
    from dotenv import load_dotenv
    # pull in .env from the project root if it's there - real env vars still win
    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
except Exception:  # dotenv is optional, no big deal if it's missing
    pass


def _f(key: str, default: float) -> float:
    try:
        return float(os.getenv(key, default))
    except (TypeError, ValueError):
        return default


def _i(key: str, default: int) -> int:
    try:
        return int(os.getenv(key, default))
    except (TypeError, ValueError):
        return default


@dataclass
class Settings:
    # where telemetry comes from
    adapter: str = os.getenv("EON_ADAPTER", "simulator").lower()          # simulator | replay | prometheus
    mode: str = os.getenv("EON_MODE", "advisory").lower()                 # advisory | enact
    tick_seconds: float = _f("EON_TICK_SECONDS", 2.0)

    # simulator shape
    sim_nodes: int = _i("EON_SIM_NODES", 4)
    sim_gpus_per_node: int = _i("EON_SIM_GPUS_PER_NODE", 8)

    # cost / idle knobs
    idle_util_threshold: float = _f("EON_IDLE_UTIL_THRESHOLD", 0.05)
    idle_minutes: float = _f("EON_IDLE_MINUTES", 5.0)
    gpu_price_per_hour: float = _f("EON_GPU_PRICE_PER_HOUR", 2.50)         # placeholder $/hr, documented as such
    gpu_idle_watts: float = _f("EON_GPU_IDLE_WATTS", 60.0)

    # prediction
    failure_risk_threshold: float = _f("EON_FAILURE_RISK_THRESHOLD", 0.70)
    predict_window: int = _i("EON_PREDICT_WINDOW", 30)

    # live / replay sources
    prometheus_url: str = os.getenv("PROMETHEUS_URL", "http://localhost:9090")
    kubeconfig: str = os.getenv("KUBECONFIG", "")
    replay_trace: str = os.getenv("EON_REPLAY_TRACE", "data/traces/sample_degradation.csv")

    # Ask EON assistant. Leave the key empty to run fully offline (rule-based answers);
    # set EON_API_KEY (an Anthropic key) to have Claude write the answers. The model is
    # env-overridable - opus is the default; EON_MODEL=claude-sonnet-4-6 is a cheaper option.
    eon_api_key: str = os.getenv("EON_API_KEY", os.getenv("ANTHROPIC_API_KEY", ""))
    eon_model: str = os.getenv("EON_MODEL", "claude-opus-4-8")

    # paths
    root: Path = field(default_factory=lambda: Path(__file__).resolve().parents[2])

    @property
    def mode_badge(self) -> str:
        return {"simulator": "SIM", "replay": "REPLAY", "prometheus": "LIVE"}.get(self.adapter, "SIM")

    @property
    def model_path(self) -> Path:
        return self.root / "models" / "failure_model.pkl"

    @property
    def metrics_path(self) -> Path:
        return self.root / "models" / "metrics.json"


settings = Settings()
