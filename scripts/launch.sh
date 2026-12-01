#!/usr/bin/env bash
# Launcher para cenário MOSAIC que sobrevive ao timeout do shell.
# Uso: scripts/launch.sh A [rounds] [start]
set -uo pipefail

SCEN="${1:-A}"
ROUNDS="${2:-10}"
START="${3:-1}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

setsid nohup bash "$ROOT/scripts/run_scenario.sh" "$SCEN" "$ROUNDS" "$START" \
  >> "$ROOT/results/${SCEN}/runner.log" 2>&1 &

PID=$!
echo "$PID" > "$ROOT/results/${SCEN}/runner.pid"
echo "[launch] cenário=$SCEN rodadas=$START..$ROUNDS PID=$PID"
echo "[launch] monitor: tail -f $ROOT/results/${SCEN}/runner.log"
echo "[launch] check:   ps -p $PID"
