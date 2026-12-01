#!/usr/bin/env bash
# Monitor do batch MOSAIC. Roda NO servidor (dentro do repo MOSAIC) ou via ssh.
#
# Uso (no servidor):   bash scripts/watch-status.sh
# Uso (do notebook):   ssh root@IP 'bash /root/MOSAIC/scripts/watch-status.sh'
# Loop a cada 5 min:   watch -n 300 "ssh root@IP 'bash /root/MOSAIC/scripts/watch-status.sh'"
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1

echo "=============================="
echo " MOSAIC — status do batch"
echo " $(date -u +%FT%TZ)"
echo "=============================="

if [ -f results/STATUS ]; then
  echo "[STATUS] $(cat results/STATUS)"
else
  echo "[STATUS] (arquivo ausente — batch ainda não iniciou?)"
fi

[ -f results/DONE ]   && echo "[OK] DONE detectado — terminou com sucesso."
[ -f results/FAILED ] && { echo "[!!] FAILED:"; cat results/FAILED; }

echo
echo "--- progresso (últimas 12 linhas) ---"
tail -12 results/batch-progress.log 2>/dev/null || echo "(sem progresso registrado)"
echo
echo "--- runner ativo? ---"
if pgrep -af "run-official-batch|batch-rounds|run_scenario|run_experiment" >/dev/null 2>&1; then
  pgrep -af "run-official-batch|batch-rounds|run_scenario|run_experiment"
else
  echo "(nenhum runner ativo)"
fi
echo
echo "--- sessões tmux ---"
tmux ls 2>/dev/null || echo "(sem tmux)"
echo
echo "--- recursos ---"
df -h / | tail -1
free -m | head -2
