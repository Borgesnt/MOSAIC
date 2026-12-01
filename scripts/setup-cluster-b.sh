#!/usr/bin/env bash
# Setup do cluster B (Istio STRICT) para os cenários B e hybrid.
# Executa: kind create → cilium → istio → prometheus → app → port-forward.
# Deleta e recria o cluster do zero.
set -euo pipefail

CLUSTER="mosaic-b"
CTX="kind-${CLUSTER}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PATH="$ROOT/.tools/bin:$PATH"
PF_LOG="/tmp/pf-b.log"

echo "==> [1/8] Deletando cluster ${CLUSTER}..."
kind delete cluster --name "$CLUSTER" 2>/dev/null || true

echo "==> [2/8] Criando cluster ${CLUSTER}..."
kind create cluster --config "$ROOT/cluster/kind-config-b.yaml"

echo "==> [3/8] Instalando Cilium..."
cilium install --context "$CTX" \
  --helm-values "$ROOT/cilium/values.yaml" \
  --set "cluster.name=${CLUSTER}" --set cluster.id=2 \
  --wait

echo "==> [4/8] Instalando Istio (default profile)..."
istioctl install --context "$CTX" -f "$ROOT/istio/profile.yaml" --skip-confirmation

echo "==> [5/8] Aplicando mTLS STRICT..."
kubectl --context "$CTX" apply -f "$ROOT/istio/peer-authentication.yaml"

echo "==> [6/8] Instalando kube-prometheus-stack..."
helm repo update prometheus-community
helm upgrade --install kps prometheus-community/kube-prometheus-stack \
  -n monitoring --create-namespace -f "$ROOT/monitoring/values.yaml" \
  --kube-context "$CTX" --wait

kubectl --context "$CTX" apply -f "$ROOT/monitoring/service-monitors.yaml"

echo "==> [7/8] Deployando Online Boutique + Fortio (com sidecar)..."
kubectl --context "$CTX" create namespace ob
kubectl --context "$CTX" label ns ob istio-injection=enabled --overwrite
kubectl --context "$CTX" apply -k "$ROOT/app/overlay-dev" -n ob
kubectl --context "$CTX" apply -f "$ROOT/app/fortio.yaml"

echo "  Aguardando pods do ob ficarem prontos..."
kubectl --context "$CTX" rollout status deployment -n ob --timeout=300s

echo "==> [8/8] Port-forward Prometheus (9090)..."
kill "$(lsof -ti:9090)" 2>/dev/null || true
cat > /tmp/pf-b.sh << EOF
#!/bin/bash
exec kubectl --context $CTX port-forward -n monitoring svc/kps-kube-prometheus-stack-prometheus 9090:9090
EOF
chmod +x /tmp/pf-b.sh
nohup setsid /tmp/pf-b.sh > "$PF_LOG" 2>&1 &
sleep 5
if curl -s --max-time 10 http://127.0.0.1:9090/-/ready >/dev/null 2>&1; then
  echo "  PORT-FORWARD B OK (9090)"
else
  echo "  PORT-FORWARD B FALHOU" >&2
  exit 1
fi

echo "==> Setup do cluster ${CLUSTER} CONCLUÍDO"
