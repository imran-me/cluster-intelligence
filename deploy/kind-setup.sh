#!/usr/bin/env bash
# Spin up a local Kubernetes cluster (kind) with dcgm-exporter + Prometheus so EON can run LIVE.
# Prereqs: docker, kind, kubectl, helm.  A real GPU + the NVIDIA k8s device plugin are required
# for genuine DCGM metrics; without a GPU you get topology (LIVE) but flat telemetry - use SIM/REPLAY
# for the failure story on a laptop.
set -euo pipefail

echo "==> creating kind cluster 'eon'"
kind create cluster --name eon || true

echo "==> installing kube-prometheus-stack (Prometheus + operator)"
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts >/dev/null 2>&1 || true
helm repo update >/dev/null
helm upgrade --install prom prometheus-community/kube-prometheus-stack \
  --namespace monitoring --create-namespace --wait

echo "==> installing NVIDIA dcgm-exporter (needs GPU nodes + NVIDIA device plugin)"
helm repo add gpu-helm-charts https://nvidia.github.io/dcgm-exporter/helm-charts >/dev/null 2>&1 || true
helm repo update >/dev/null
helm upgrade --install dcgm gpu-helm-charts/dcgm-exporter --namespace monitoring || \
  echo "   (dcgm-exporter needs GPU nodes; skip on a CPU-only laptop)"

echo "==> deploying EON"
kubectl apply -f "$(dirname "$0")/k8s/eon.yaml"

cat <<EOF

Done. To reach things locally:
  kubectl -n monitoring port-forward svc/prom-kube-prometheus-stack-prometheus 9090:9090 &
  kubectl port-forward deploy/eon 8000:8000 &
Then set EON_ADAPTER=prometheus and PROMETHEUS_URL=http://localhost:9090 (already the eon.yaml default),
open http://localhost:8000, and you are LIVE.
EOF
