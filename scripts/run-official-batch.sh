#!/usr/bin/env bash
# Coleta oficial do MOSAIC (baseline 60 min), pensada para rodar em tmux.
#
# Fase VALIDANDO: A r1 + mesh r1 (hybrid r1, B r1 derivada) e gate de aceite
#   (A e B com F1 > 0; nmap >= 5 amostras; integrity APROVADO com spans
#   ~90/45/150 s). As rodadas de validação usam o protocolo oficial e contam
#   como rodada 1. Se o gate reprovar, grava results/FAILED e para.
# Fase RUNNING: rodadas 2..N alternando A e mesh, com backup após cada uma.
#
# Saídas: results/STATUS, results/batch-progress.log, results/DONE|FAILED.
# Uso: MOSAIC_NTFY_TOPIC=<topic> bash scripts/run-official-batch.sh
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT" || exit 1
export PATH="$ROOT/.tools/bin:$PATH"
PY="$ROOT/.venv/bin/python"
RES="$ROOT/results"
ROUNDS="${MOSAIC_ROUNDS:-6}"
FIRST="${MOSAIC_FIRST_ROUND:-1}"
TOPIC="${MOSAIC_NTFY_TOPIC:-}"
MIN_NMAP_SAMPLES="${MOSAIC_MIN_NMAP_SAMPLES:-5}"
SPAN_TOL="${MOSAIC_SPAN_TOL:-20}"

export MOSAIC_TRAIN_MIN="${MOSAIC_TRAIN_MIN:-60}"
export MOSAIC_TEST_MIN="${MOSAIC_TEST_MIN:-11}"
export MOSAIC_WARMUP_MIN="${MOSAIC_WARMUP_MIN:-5}"
export MOSAIC_SETTLE_MIN="${MOSAIC_SETTLE_MIN:-8}"
export MOSAIC_BUDGET_MIN="${MOSAIC_BUDGET_MIN:-100000}"
export MOSAIC_PROGRESS_LOG="$RES/batch-runner.log"

mkdir -p "$RES" "$RES/batch-logs"
rm -f "$RES/DONE" "$RES/FAILED"
touch "$RES/batch-progress.log"

status() { printf '%s | %s | %s\n' "$(date -u +%FT%TZ)" "$1" "$2" >"$RES/STATUS"; }

notify() {
  [ -n "$TOPIC" ] || return 0
  curl -s -m 20 -d "$1" "https://ntfy.sh/$TOPIC" >/dev/null 2>&1 || true
}

fail() {
  printf '%s\n%s\n' "$(date -u +%FT%TZ)" "$1" >"$RES/FAILED"
  status FAILED "$1"
  notify "MOSAIC: FALHOU - ver results/FAILED ($1)"
  exit 1
}

metric() { awk -F, -v k="$3" '$1==k {print $2}' "$RES/$1/round$2/metrics.csv" 2>/dev/null; }

auc() {
  "$PY" - "$RES/$1/round$2/labeled_pred.parquet" <<'EOF' 2>/dev/null || echo nan
import sys
import pandas as pd
from sklearn.metrics import roc_auc_score
d = pd.read_parquet(sys.argv[1])
print(f"{roc_auc_score(d['label'], -d['score']):.3f}")
EOF
}

integrity() { head -1 "$RES/$1/round$2/integrity.txt" 2>/dev/null || echo AUSENTE; }

progress() {
  local s="$1" r="$2"
  printf '%s %s r%s %s F1=%s AUC=%s\n' "$(date -u +%FT%TZ)" "$s" "$r" "$(integrity "$s" "$r")" \
    "$(metric "$s" "$r" f1)" "$(auc "$s" "$r")" >>"$RES/batch-progress.log"
}

clock_check() {
  [ "$(timedatectl show -p NTPSynchronized --value 2>/dev/null)" = "yes" ]
}

round_ok() { [ "$(integrity "$1" "$2")" = "APROVADO" ] && [ -f "$RES/$1/round$2/labeled_pred.parquet" ]; }

quarantine() {
  local d="$RES/$1/round$2"
  [ -d "$d" ] || return 0
  mv "$d" "$RES/$1/round$2.reprovada.$(date -u +%Y%m%d-%H%M%S)"
}

run_one() {
  local mode="$1" rnd="$2" plan="$RES/batch-plan-current.txt" attempt
  for attempt in 1 2; do
    printf '%s %s\n' "$mode" "$rnd" >"$plan"
    MOSAIC_PLAN="$plan" bash "$ROOT/scripts/batch-rounds.sh" >>"$RES/batch-logs/official-batch.log" 2>&1
    if [ "$mode" = "A" ]; then
      round_ok A "$rnd" && { progress A "$rnd"; return 0; }
      progress A "$rnd"; quarantine A "$rnd"
    else
      if round_ok hybrid "$rnd" && round_ok B "$rnd"; then
        progress hybrid "$rnd"; progress B "$rnd"; return 0
      fi
      progress hybrid "$rnd"
      quarantine hybrid "$rnd"; quarantine B "$rnd"
    fi
    status "$CUR_PHASE" "$mode r$rnd reprovada na tentativa $attempt; repetindo"
  done
  return 1
}

backup() {
  bash "$ROOT/scripts/backup-results.sh" >>"$RES/batch-logs/backup.log" 2>&1 || true
  ls -1t "$HOME"/mosaic-results-*.tar.gz 2>/dev/null | tail -n +4 | xargs -r rm -f
}

span_of() { sed -n "s/^span $3=\([0-9]*\)s.*/\1/p" "$RES/$1/round$2/integrity.txt" 2>/dev/null; }
samples_of() { sed -n "s/^span $3=.*amostras=\([0-9]*\).*/\1/p" "$RES/$1/round$2/integrity.txt" 2>/dev/null; }

gate() {
  local r="$1" why=""
  local fa fb
  fa=$(metric A "$r" f1); fb=$(metric B "$r" f1)
  awk -v x="${fa:-0}" 'BEGIN{exit !(x>0)}' || why+="A F1=${fa:-?}; "
  awk -v x="${fb:-0}" 'BEGIN{exit !(x>0)}' || why+="B F1=${fb:-?}; "
  for s in A hybrid; do
    [ "$(integrity "$s" "$r")" = "APROVADO" ] || why+="$s integrity=$(integrity "$s" "$r"); "
    local n
    n=$(samples_of "$s" "$r" nmap)
    [ "${n:-0}" -ge "$MIN_NMAP_SAMPLES" ] || why+="$s nmap amostras=${n:-?}; "
    for pair in nmap:90 http_enum:45 stealth_l7:150; do
      local a="${pair%%:*}" nom="${pair##*:}" sp
      sp=$(span_of "$s" "$r" "$a")
      if [ -z "$sp" ] || [ $((sp > nom ? sp - nom : nom - sp)) -gt "$SPAN_TOL" ]; then
        why+="$s $a span=${sp:-?}s; "
      fi
    done
  done
  clock_check || why+="relogio sem NTP; "
  echo "$why"
}

trap 'fail "runner interrompido (sinal)"' INT TERM

CUR_PHASE=SETUP
status SETUP "train=${MOSAIC_TRAIN_MIN}min settle=${MOSAIC_SETTLE_MIN}min rodadas=${FIRST}..${ROUNDS}"
kubectl get nodes >/dev/null 2>&1 || fail "kubectl sem acesso ao cluster"

if [ "$FIRST" -le 1 ]; then
  CUR_PHASE=VALIDANDO
  status VALIDANDO "A r1 (baseline ${MOSAIC_TRAIN_MIN}min)"
  run_one A 1 || fail "validacao: A r1 reprovada 2x (ver results/batch-runner.log)"
  backup
  status VALIDANDO "mesh r1 (hybrid + B derivada)"
  run_one mesh 1 || fail "validacao: mesh r1 reprovada 2x (ver results/batch-runner.log)"
  backup
  why="$(gate 1)"
  [ -z "$why" ] || fail "gate de aceite reprovado: $why"
  echo "$(date -u +%FT%TZ) GATE r1 APROVADO" >>"$RES/batch-progress.log"
  notify "MOSAIC: validacao aprovada (A F1=$(metric A 1 f1), B F1=$(metric B 1 f1)); batch seguindo"
  FIRST=2
fi

CUR_PHASE=RUNNING
for r in $(seq "$FIRST" "$ROUNDS"); do
  status RUNNING "round $r/$ROUNDS - A"
  run_one A "$r" || fail "A r$r reprovada 2x"
  backup
  status RUNNING "round $r/$ROUNDS - mesh"
  run_one mesh "$r" || fail "mesh r$r reprovada 2x"
  backup
done

"$PY" "$ROOT/ml/report.py" >"$RES/report.txt" 2>&1 || true
backup
date -u +%FT%TZ >"$RES/DONE"
status DONE "rodadas 1..$ROUNDS concluidas"
notify "MOSAIC: batch concluido"
