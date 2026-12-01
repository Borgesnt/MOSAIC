#!/usr/bin/env bash
# Piloto de até duas horas no cluster Kubernetes já existente.
# Não cria/deleta o cluster e não reinstala Cilium. Remove apenas o namespace
# de laboratório `ob` entre A e B para alternar a injeção de sidecar.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PATH="$ROOT/.tools/bin:$PATH"
PY="$ROOT/.venv/bin/python"
TRAIN_MIN="${MOSAIC_PILOT_TRAIN_MIN:-10}"
TEST_MIN="${MOSAIC_PILOT_TEST_MIN:-11}"
WARMUP_MIN="${MOSAIC_PILOT_WARMUP_MIN:-1}"
PROM_SERVICE="${MOSAIC_PROMETHEUS_SERVICE:-kps-kube-prometheus-stack-prometheus}"

for tool in kubectl helm istioctl curl; do
  command -v "$tool" >/dev/null || { echo "Falta ferramenta: $tool" >&2; exit 1; }
done
test -x "$PY" || { echo "Ambiente Python ausente. Execute scripts/bootstrap.sh." >&2; exit 1; }
kubectl auth can-i create namespaces >/dev/null || { echo "Sem permissão para criar namespace." >&2; exit 1; }
MIN_NODES="${MOSAIC_MIN_NODES:-4}"
test "$(kubectl get nodes --no-headers | awk '$2 == "Ready" {n++} END {print n+0}')" -ge "$MIN_NODES" || {
  echo "São necessários ${MIN_NODES} nós Ready para este piloto." >&2; exit 1;
}
kubectl -n kube-system get daemonset cilium >/dev/null || {
  echo "Cilium não encontrado; este script não instala nem substitui CNI." >&2; exit 1;
}
CILIUM_PORTS="$(kubectl -n kube-system get pods -l k8s-app=cilium -o jsonpath='{.items[0].spec.containers[*].ports[*].name}')"
case "$CILIUM_PORTS" in
  *prometheus*' '*hubble-metrics*) ;;
  *) echo "Cilium/Hubble não expõe as portas prometheus e hubble-metrics. Ative métricas no Charmed Kubernetes antes do piloto." >&2; exit 1 ;;
esac

echo "[pilot-existing] instalando/atualizando Istio e Prometheus no cluster atual..."
istioctl install -f "$ROOT/istio/profile.yaml" --skip-confirmation
kubectl apply -f "$ROOT/istio/peer-authentication.yaml"
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts --force-update
helm repo update prometheus-community
helm upgrade --install kps prometheus-community/kube-prometheus-stack \
  -n monitoring --create-namespace -f "$ROOT/monitoring/values.yaml" \
  ${MOSAIC_PROM_EXTRA_VALUES:+-f "$MOSAIC_PROM_EXTRA_VALUES"} --wait
kubectl apply -f "$ROOT/monitoring/service-monitors.yaml"
kubectl apply -f "$ROOT/attacks/namespace.yaml"
kubectl apply -f "$ROOT/attacks/rbac.yaml"

start_prometheus() {
  local port="$1"
  nohup kubectl port-forward -n monitoring "svc/${PROM_SERVICE}" "${port}:9090" \
    >"/tmp/mosaic-prometheus-${port}.log" 2>&1 &
  for _ in $(seq 1 18); do
    curl -fsS --max-time 5 "http://127.0.0.1:${port}/-/ready" >/dev/null && return 0
    sleep 5
  done
  echo "Prometheus não respondeu na porta ${port}." >&2; return 1
}

deploy_online_boutique() {
  local mesh="$1"
  kubectl delete namespace ob --ignore-not-found --wait=true
  kubectl create namespace ob
  if [ "$mesh" = "enabled" ]; then
    kubectl label namespace ob istio-injection=enabled
  fi
  kubectl apply -k "$ROOT/app/overlay-dev" -n ob
  kubectl apply -f "$ROOT/app/fortio.yaml"
  kubectl rollout status deployment -n ob --timeout=420s
}

run_scenario() {
  local scenario="$1" port="$2"
  echo "[pilot-existing] cenário ${scenario}"
  start_prometheus "$port"
  MOSAIC_TRAIN_MIN="$TRAIN_MIN" MOSAIC_TEST_MIN="$TEST_MIN" MOSAIC_WARMUP_MIN="$WARMUP_MIN" \
    "$PY" "$ROOT/ml/run_experiment.py" "$scenario" 99
}

echo "[pilot-existing] A: somente telemetria eBPF, sem sidecar"
deploy_online_boutique disabled
run_scenario A 9091

echo "[pilot-existing] B e híbrido: Istio com mTLS STRICT"
deploy_online_boutique enabled
kubectl -n ob rollout status deployment --timeout=420s
run_scenario B 9090
run_scenario hybrid 9090

mkdir -p "$ROOT/results/pilot"
"$PY" "$ROOT/ml/report.py" | tee "$ROOT/results/pilot/report.txt"
"$PY" "$ROOT/ml/analyze_overhead.py" --out results/pilot/overhead.csv | tee "$ROOT/results/pilot/overhead.txt"
"$PY" "$ROOT/ml/offline_auc.py" --out results/pilot/offline_auc.csv | tee "$ROOT/results/pilot/offline_auc.txt"
echo "[pilot-existing] concluído: $ROOT/results/pilot"
