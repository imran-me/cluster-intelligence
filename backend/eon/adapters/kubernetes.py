"""LIVE Kubernetes actor: real cluster discovery plus reversible, audited actions. The Prometheus
adapter uses it for topology and enactment. Needs the `kubernetes` client
(`pip install -e .[live]`) and a reachable cluster (KUBECONFIG or in-cluster).

Guardrails on purpose: cordon (never delete), drain via eviction, annotate/label - everything
here can be undone.
"""
from __future__ import annotations
from typing import Optional

from eon.models import (
    ClusterTopology, GpuView, NodeView, Job, Action, ActionResult, ActionType, Health,
)

GPU_RESOURCE = "nvidia.com/gpu"


class KubernetesActor:
    def __init__(self, kubeconfig: str = ""):
        from kubernetes import client, config  # lazy import so SIM never needs the k8s client
        if kubeconfig:
            config.load_kube_config(config_file=kubeconfig)
        else:
            try:
                config.load_incluster_config()
            except Exception:
                config.load_kube_config()
        self.core = client.CoreV1Api()
        self._client = client

    def topology(self) -> ClusterTopology:
        nodes: dict[str, NodeView] = {}
        gpus: list[GpuView] = []
        for n in self.core.list_node().items:
            name = n.metadata.name
            cap = int((n.status.allocatable or {}).get(GPU_RESOURCE, 0) or 0)
            cordoned = bool(n.spec.unschedulable)
            nv = NodeView(node=name, cordoned=cordoned)
            for i in range(cap):
                gid = f"{name}/gpu{i}"
                nv.gpu_ids.append(gid)
                gpus.append(GpuView(gpu_id=gid, node=name, health=Health.HEALTHY))
            nodes[name] = nv
        # work out allocation from pods that request GPUs
        pending: list[Job] = []
        for p in self.core.list_pod_for_all_namespaces().items:
            req = 0
            for c in (p.spec.containers or []):
                req += int(((c.resources.requests or {}) if c.resources else {}).get(GPU_RESOURCE, 0) or 0)
            if req and p.status.phase == "Pending":
                pending.append(Job(id=p.metadata.name, gpus=req, hours=1.0, priority=1))
        return ClusterTopology(nodes=list(nodes.values()), gpus=gpus, pending_jobs=pending)

    def enact(self, action: Action) -> ActionResult:
        try:
            node = action.target.split("/")[0]
            if action.type == ActionType.CORDON:
                self._cordon(node, True)
                return ActionResult(ok=True, message=f"cordoned {node}", after={"unschedulable": True})
            if action.type in (ActionType.DRAIN, ActionType.MIGRATE):
                self._cordon(node, True)
                evicted = self._drain(node)
                return ActionResult(ok=True, message=f"cordoned + evicted {evicted} pod(s) from {node}",
                                    after={"evicted": evicted})
            if action.type == ActionType.ANNOTATE:
                self._annotate(node, action.params.get("key", "eon.io/risk"),
                               str(action.params.get("value", "high")))
                return ActionResult(ok=True, message=f"annotated {node}")
            if action.type in (ActionType.CONSOLIDATE, ActionType.SCALE_TO_ZERO):
                self._cordon(node, True)
                return ActionResult(ok=True, message=f"cordoned {node} for consolidation "
                                    "(scale-down handled by cluster-autoscaler/KEDA)")
            return ActionResult(ok=True, message=f"noted: {action.type} {action.target}")
        except Exception as e:
            return ActionResult(ok=False, message=f"k8s action failed: {e}")

    def _cordon(self, node: str, on: bool) -> None:
        self.core.patch_node(node, {"spec": {"unschedulable": on}})

    def _annotate(self, node: str, key: str, value: str) -> None:
        self.core.patch_node(node, {"metadata": {"annotations": {key: value}}})

    def _drain(self, node: str) -> int:
        evicted = 0
        for p in self.core.list_pod_for_all_namespaces(field_selector=f"spec.nodeName={node}").items:
            ns, name = p.metadata.namespace, p.metadata.name
            if ns in ("kube-system",):
                continue
            body = self._client.V1Eviction(metadata=self._client.V1ObjectMeta(name=name, namespace=ns))
            try:
                self.core.create_namespaced_pod_eviction(name=name, namespace=ns, body=body)
                evicted += 1
            except Exception:
                pass
        return evicted
