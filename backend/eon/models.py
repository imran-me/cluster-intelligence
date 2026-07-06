"""Pydantic domain models - the shared vocabulary every layer passes around."""
from __future__ import annotations
from enum import Enum
from typing import Optional, Any
from pydantic import BaseModel, Field


# --- enums ---
class Health(str, Enum):
    HEALTHY = "HEALTHY"
    DEGRADING = "DEGRADING"
    CRITICAL = "CRITICAL"
    FAILED = "FAILED"


class LeadTime(str, Enum):
    SAFE = "SAFE"          # > 30 min
    WATCH = "WATCH"        # ~10 min
    SOON = "SOON"          # ~5 min
    IMMINENT = "IMMINENT"  # < 2 min / now


class IncidentType(str, Enum):
    FAILURE = "failure"
    IDLE = "idle"
    PLACEMENT = "placement"


class IncidentStatus(str, Enum):
    ACTIVE = "active"
    ACKNOWLEDGED = "acknowledged"
    SNOOZED = "snoozed"
    DISMISSED = "dismissed"
    AUTO_RESOLVED = "auto-resolved"


class ActionType(str, Enum):
    RECOMMEND = "recommend"
    CORDON = "cordon"
    DRAIN = "drain"
    MIGRATE = "migrate"
    CONSOLIDATE = "consolidate"
    SCALE_TO_ZERO = "scale-to-zero"
    ANNOTATE = "annotate"


class JobStatus(str, Enum):
    PENDING = "pending"
    PLACED = "placed"
    RUNNING = "running"
    DONE = "done"


# --- telemetry ---
class GpuFrame(BaseModel):
    """One telemetry sample for one GPU. Field names follow NVIDIA DCGM so the mapping stays 1:1."""
    gpu_id: str
    node: str
    ts: float                       # unix seconds
    temp_c: float = 0.0
    power_w: float = 0.0
    sm_util: float = 0.0            # 0..1
    mem_util: float = 0.0          # 0..1
    mem_used_mb: float = 0.0
    mem_total_mb: float = 40960.0
    ecc_sbe: int = 0               # single-bit ECC, cumulative count
    ecc_dbe: int = 0               # double-bit ECC, cumulative count
    xid_error: Optional[int] = None
    throttled: bool = False
    fan_pct: float = 30.0
    running_job_id: Optional[str] = None


class Prediction(BaseModel):
    gpu_id: str
    risk: float = 0.0              # 0..1, chance it fails within the horizon
    lead_time: LeadTime = LeadTime.SAFE
    anomaly_score: float = 0.0     # 0..1, unsupervised online-anomaly score
    will_fail: bool = False        # true once risk >= threshold
    horizon_minutes: int = 15


class EvidenceSeries(BaseModel):
    metric: str
    unit: str = ""
    values: list[float] = Field(default_factory=list)
    note: str = ""


# --- entities ---
class GpuView(BaseModel):
    gpu_id: str
    node: str
    health: Health = Health.HEALTHY
    allocated: bool = False
    idle: bool = False
    frame: Optional[GpuFrame] = None
    prediction: Optional[Prediction] = None
    running_job_id: Optional[str] = None


class NodeView(BaseModel):
    node: str
    gpu_ids: list[str] = Field(default_factory=list)
    cordoned: bool = False
    worst_health: Health = Health.HEALTHY
    util: float = 0.0              # mean sm_util over this node's GPUs
    idle_gpus: int = 0


class Job(BaseModel):
    id: str
    gpus: int = 1
    hours: float = 1.0
    priority: int = 1             # higher = more important
    status: JobStatus = JobStatus.PENDING
    placed_node: Optional[str] = None
    gpu_ids: list[str] = Field(default_factory=list)


class PlacementScore(BaseModel):
    node: str
    score: float
    fit: float
    risk_penalty: float
    contention_penalty: float
    refused: bool = False
    reason: str = ""


class Placement(BaseModel):
    job_id: str
    recommended_node: Optional[str]
    candidates: list[PlacementScore] = Field(default_factory=list)
    reason: str = ""


# --- decisions ---
class Action(BaseModel):
    type: ActionType
    target: str                   # gpu_id or node
    params: dict[str, Any] = Field(default_factory=dict)
    reason: str = ""


class ActionResult(BaseModel):
    ok: bool
    message: str = ""
    before: dict[str, Any] = Field(default_factory=dict)
    after: dict[str, Any] = Field(default_factory=dict)


class Incident(BaseModel):
    id: str
    type: IncidentType
    target: str                   # gpu_id or node
    node: str = ""
    title: str
    why: str = ""                 # human-readable reason we raised it
    evidence: list[EvidenceSeries] = Field(default_factory=list)
    urgency: float = 0.0
    consequence: float = 0.0
    score: float = 0.0            # urgency * consequence, what we sort by
    lead_time: Optional[LeadTime] = None
    recommended_action: Optional[Action] = None
    status: IncidentStatus = IncidentStatus.ACTIVE
    created_ts: float = 0.0
    dollars_at_risk: float = 0.0


# --- topology + snapshot ---
class ClusterTopology(BaseModel):
    nodes: list[NodeView] = Field(default_factory=list)
    gpus: list[GpuView] = Field(default_factory=list)
    pending_jobs: list[Job] = Field(default_factory=list)


class Counters(BaseModel):
    dollars_saved_today: float = 0.0
    kwh_saved: float = 0.0
    gpus_reclaimed: int = 0
    failures_predicted: int = 0
    failures_prevented: int = 0
    utilization: float = 0.0
    dollars_at_risk: float = 0.0


class Snapshot(BaseModel):
    mode: str = "SIM"
    enact: bool = False
    tick: int = 0
    uptime_s: float = 0.0
    ts: float = 0.0
    counters: Counters = Field(default_factory=Counters)
    gpus: list[GpuView] = Field(default_factory=list)
    nodes: list[NodeView] = Field(default_factory=list)
    incidents: list[Incident] = Field(default_factory=list)
    jobs: list[Job] = Field(default_factory=list)
    placements: list[Placement] = Field(default_factory=list)
    model_loaded: bool = False
