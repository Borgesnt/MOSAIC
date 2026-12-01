#!/usr/bin/env bash
# Roda piloto completo A/B/hybrid em aproximadamente 90--120 min, incluindo setup.
# É uma validação de infraestrutura e métricas piloto; não substitui o protocolo final.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PATH="$ROOT/.tools/bin:$PATH"
PY="$ROOT/.venv/bin/python"
TRAIN_MIN="${MOSAIC_PILOT_TRAIN_MIN:-10}"
TEST_MIN="${MOSAIC_PILOT_TEST_MIN:-11}"
WARMUP_MIN="${MOSAIC_PILOT_WARMUP_MIN:-1}"

for tool in docker kind kubectl helm cilium istioctl curl; do
  command -v "$tool" >/dev/null || { echo "Falta ferramenta: $tool. Execute scripts/bootstrap.sh." >&2; exit 1; }
done
test -x "$PY" || { echo "Ambiente Python ausente. Execute scripts/bootstrap.sh." >&2; exit 1; }

echo "[pilot] preparando os dois clusters; isto recria mosaic-a e mosaic-b."
bash "$ROOT/scripts/setup-cluster-a.sh"
bash "$ROOT/scripts/setup-cluster-b.sh"

for scenario in A B hybrid; do
  echo "[pilot] cenário ${scenario}"
  MOSAIC_TRAIN_MIN="$TRAIN_MIN" MOSAIC_TEST_MIN="$TEST_MIN" MOSAIC_WARMUP_MIN="$WARMUP_MIN" \
    "$PY" "$ROOT/ml/run_experiment.py" "$scenario" 99
done

mkdir -p "$ROOT/results/pilot"
"$PY" "$ROOT/ml/report.py" | tee "$ROOT/results/pilot/report.txt"
"$PY" "$ROOT/ml/analyze_overhead.py" --out results/pilot/overhead.csv | tee "$ROOT/results/pilot/overhead.txt"
"$PY" "$ROOT/ml/offline_auc.py" --out results/pilot/offline_auc.csv | tee "$ROOT/results/pilot/offline_auc.txt"
printf '%s\n' "[pilot] concluído. Artefatos: $ROOT/results/{A,B,hybrid}/round99 e $ROOT/results/pilot"
