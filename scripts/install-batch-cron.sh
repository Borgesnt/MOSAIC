#!/usr/bin/env bash
# Instala a retomada automática do batch de rodadas:
#   1. @reboot no crontab  -> se a instância do lab reiniciar, o batch volta
#                              a rodar sozinho e continua de onde parou
#   2.可选: inicia agora em background (sessão corrente)
#
# Uso:
#   bash scripts/install-batch-cron.sh --plan results/batch-plan.txt --train 40 --budget 210
#   bash scripts/install-batch-cron.sh --stop
#   bash scripts/install-batch-cron.sh --uninstall
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LOGDIR="$ROOT/results/batch-logs"
TAG="# mosaic-batch"
ACTION="${1:---install}"
TRAIN=40
BUDGET=210
PLAN=""

while [ $# -gt 0 ]; do
  case "$1" in
    --stop) ACTION="--stop"; shift ;;
    --uninstall) ACTION="--uninstall"; shift ;;
    --plan) PLAN="$2"; shift 2 ;;
    --train) TRAIN="$2"; shift 2 ;;
    --budget) BUDGET="$2"; shift 2 ;;
    *) shift ;;
  esac
done

mkdir -p "$LOGDIR" "$ROOT/results"
# A tag precisa ficar NO FIM: um "#" no meio da linha do crontab comenta
# o resto, e a entrada @reboot viraria um no-op silencioso.
CRON_LINE="MOSAIC_TRAIN_MIN=$TRAIN MOSAIC_BUDGET_MIN=$BUDGET /bin/bash $ROOT/scripts/batch-rounds.sh >>$LOGDIR/cron.log 2>&1 $TAG"

have_cron() { crontab -l 2>/dev/null; }

strip_mosaic() { have_cron | grep -v -F "$TAG" || true; }

case "$ACTION" in
  --stop)
    if [ -d "$ROOT/results/.batch.lock" ]; then
      pid="$(cat "$ROOT/results/.batch.lock/pid" 2>/dev/null || true)"
      [ -n "$pid" ] && kill "$pid" 2>/dev/null && log_stopped=1
    fi
    pkill -f "$ROOT/scripts/batch-rounds.sh" 2>/dev/null || true
    rm -rf "$ROOT/results/.batch.lock" "$ROOT/results/.batch.lock.pod" 2>/dev/null || true
    echo "batch interrompido."
    exit 0
    ;;
  --uninstall)
    { have_cron | grep -v -F "$TAG" || true; } | crontab - 2>/dev/null \
      && echo "linha @reboot removida." || echo "aviso: nao foi possivel editar o crontab"
    exit 0
    ;;
esac

[ -n "$PLAN" ] && [ -f "$PLAN" ] || { echo "informe --plan <arquivo de plano existente>"; exit 1; }

# 1) @reboot (idempotente)
if { strip_mosaic; echo "@reboot $CRON_LINE"; } | crontab - 2>/dev/null; then
  echo "@reboot instalado. Conteudo relevante do crontab:"
  have_cron | grep -F "$TAG"
else
  echo "AVISO: sem permissao para editar o crontab; o batch NAO voltara sozinho apos reboot."
  echo "       Alternativa: rode manualmente  MOSAIC_TRAIN_MIN=$TRAIN MOSAIC_BUDGET_MIN=$BUDGET \\"
  echo "       bash scripts/batch-rounds.sh   ao reconectar na sessao."
fi

# 2) inicia agora, desacoplado do SSH (setsid + nohup)
if pgrep -f "$ROOT/scripts/batch-rounds.sh" >/dev/null 2>&1; then
  echo "batch ja esta em execucao."
else
  MOSAIC_TRAIN_MIN="$TRAIN" MOSAIC_BUDGET_MIN="$BUDGET" MOSAIC_PLAN="$PLAN" \
    setsid nohup /bin/bash "$ROOT/scripts/batch-rounds.sh" >>"$LOGDIR/runner.log" 2>&1 &
  disown 2>/dev/null || true
  sleep 3
  echo "batch iniciado em background (log: $LOGDIR/runner.log)"
  tail -5 "$ROOT/results/batch-progress.log" 2>/dev/null || true
fi