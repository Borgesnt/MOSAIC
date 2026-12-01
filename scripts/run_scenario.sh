#!/usr/bin/env bash
# Executa as rodadas de um cenário MOSAIC sequencialmente.
# Uso: scripts/run_scenario.sh <A|B|hybrid> [num_rounds] [inicio]
set -euo pipefail

SCEN="${1:?Uso: scripts/run_scenario.sh <A|B|hybrid> [num_rounds] [inicio]}"
case "$SCEN" in A|B|hybrid) ;; *) echo "Cenário inválido: $SCEN" >&2; exit 2 ;; esac
ROUNDS="${2:-10}"
START="${3:-1}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="$ROOT/.venv/bin/python"
LOG="$ROOT/results/${SCEN}/runner.log"
mkdir -p "$ROOT/results/${SCEN}"

echo "[runner] cenário=$SCEN rodadas=$START..$ROUNDS iniciado $(date -u +%FT%TZ)" >> "$LOG"
for r in $(seq "$START" "$ROUNDS"); do
  echo "[runner] === rodada $r início $(date -u +%FT%TZ) ===" >> "$LOG"
  "$PY" "$ROOT/ml/run_experiment.py" "$SCEN" "$r" >> "$LOG" 2>&1
  echo "[runner] === rodada $r fim $? $(date -u +%FT%TZ) ===" >> "$LOG"
done
echo "[runner] cenário=$SCEN CONCLUÍDO $(date -u +%FT%TZ)" >> "$LOG"
