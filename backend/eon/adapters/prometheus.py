"""LIVE adapter: pulls real GPU telemetry from a Prometheus that's scraping dcgm-exporter, maps
each series onto a GpuFrame, and (optionally) leans on the Kubernetes actor for topology +
enactment. Needs `pip install -e .[live]` and a reachable Prometheus.

Same brain as SIM - only where the frames come from changes."""
from __future__ import annotations
import time
from typing import Optional

from eon.models import ClusterTopology, GpuFrame, GpuView, NodeView, Action, ActionResult, Health

# dcgm-exporter metric -> GpuFrame field (+ scale factor)
DCGM = {
    "DCGM_FI_DEV_GPU_TEMP": ("temp_c", 1.0),
    "DCGM_FI_DEV_POWER_USAGE": ("power_w", 1.0),
    "DCGM_FI_DEV_GPU_UTIL": ("sm_util", 0.01),          # 0-100 -> 0-1
    "DCGM_FI_DEV_FB_USED": ("mem_used_mb", 1.0),
    "DCGM_FI_DEV_ECC_SBE_VOL_TOTAL": ("ecc_sbe", 1.0),
    "DCGM_FI_DEV_ECC_DBE_VOL_TOTAL": ("ecc_dbe", 1.0),
    "DCGM_FI_DEV_XID_ERRORS": ("xid_error", 1.0),
}
_LABEL_NODE = ("Hostname", "node", "instance", "kubernetes_node")
_LABEL_GPU = ("gpu", "device", "GPU_I_ID")


class PrometheusAdapter:
    mode = "LIVE"

    def __init__(self, url: str, kubeconfig: str = ""):
        from prometheus_api_client import PrometheusConnect  # lazy - keep it off the SIM path
        self.prom = PrometheusConnect(url=url, disable_ssl=True)
        if not self.prom.check_prometheus_connection():
            raise RuntimeError(f"cannot reach Prometheus at {url}")
        self.k8s = None
        try:
            from eon.adapters.kubernetes import KubernetesActor
            self.k8s = KubernetesActor(kubeconfig)
        except Exception as e:
            print(f"[EON] Kubernetes not available ({e}); telemetry-only mode, enact = annotate-only.")

    @staticmethod
    def _label(metric: dict, names) -> str:
        for n in names:
            if n in metric:
                return str(metric[n])
        return ""

    def poll(self) -> list[GpuFrame]:
        now = time.time()
        acc: dict[str, dict] = {}
        for metric_name, (field, scale) in DCGM.items():
            try:
                series = self.prom.custom_query(metric_name)
            except Exception:
                continue
            for s in series:
                node = self._label(s["metric"], _LABEL_NODE)
                gpu = self._label(s["metric"], _LABEL_GPU)
                gid = f"{node}/gpu{gpu}"
                val = float(s["value"][1])
                rec = acc.setdefault(gid, {"gpu_id": gid, "node": node, "ts": now})
                if field == "xid_error":
                    rec[field] = int(val) if val > 0 else None
                else:
                    rec[field] = val * scale
        frames = []
        for rec in acc.values():
            rec.setdefault("mem_total_mb", 40960.0)
            rec["throttled"] = rec.get("temp_c", 0) >= 84
            frames.append(GpuFrame(**{k: rec.get(k) for k in GpuFrame.model_fields if k in rec},
                                   gpu_id=rec["gpu_id"], node=rec["node"], ts=now))
        return frames

    def discover(self) -> ClusterTopology:
        if self.k8s:
            return self.k8s.topology()
        # no k8s: best-effort topology straight from the telemetry labels
        nodes: dict[str, NodeView] = {}
        gpus: list[GpuView] = []
        for f in self.poll():
            gpus.append(GpuView(gpu_id=f.gpu_id, node=f.node, health=Health.HEALTHY))
            nodes.setdefault(f.node, NodeView(node=f.node)).gpu_ids.append(f.gpu_id)
        return ClusterTopology(nodes=list(nodes.values()), gpus=gpus, pending_jobs=[])

    def enact(self, action: Action) -> ActionResult:
        if self.k8s:
            return self.k8s.enact(action)
        return ActionResult(ok=False, message="enact requires Kubernetes access (annotate-only in "
                            "telemetry mode). Set KUBECONFIG to enable cordon/drain.")
