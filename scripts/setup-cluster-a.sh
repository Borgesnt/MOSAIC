#!/usr/bin/env bash
# Cria o cluster A: Cilium/eBPF sem Istio, usado como controle L3/L4.
set -euo pipefail

CLUSTER="mosaic-a"
CTX="kind-${CLUSTER}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PATH="$ROOT/.tools/bin:$PATH"

kind delete cluster --name "$CLUSTER" 2>/dev/null || true
kind create cluster --config "$ROOT/cluster/kind-config-a.yaml"
cilium install --context "$CTX" --helm-values "$ROOT/cilium/values.yaml" \
  --set "cluster.name=${CLUSTER}" --set cluster.id=1 --wait
helm repo update prometheus-community
helm upgrade --install kps prometheus-community/kube-prometheus-stack \
  -n monitoring --create-namespace -f "$ROOT/monitoring/values.yaml" \
  --kube-context "$CTX" --wait
kubectl --context "$CTX" apply -f "$ROOT/monitoring/service-monitors.yaml"
kubectl --context "$CTX" create namespace ob --dry-run=client -o yaml | kubectl --context "$CTX" apply -f -
kubectl --context "$CTX" apply -k "$ROOT/app/overlay-dev" -n ob
kubectl --context "$CTX" apply -f "$ROOT/app/fortio.yaml"
kubectl --context "$CTX" rollout status deployment -n ob --timeout=300s

nohup kubectl --context "$CTX" port-forward -n monitoring svc/kps-kube-prometheus-stack-prometheus 9091:9090 \
  >/tmp/mosaic-prometheus-a.log 2>&1 &
for _ in $(seq 1 12); do
  curl -fsS --max-time 5 http://127.0.0.1:9091/-/ready >/dev/null && exit 0
  sleep 5
done
echo "Prometheus do cenário A não ficou pronto." >&2
exit 1
