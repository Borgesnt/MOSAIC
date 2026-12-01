#!/usr/bin/env bash
# Status do batch de rodadas: o que já foi concluído, o que está em curso e
# quanto falta do plano. Pensado para ser o primeiro comando da sessão.
#
# Uso: bash scripts/batch-status.sh [--plan results/batch-plan.txt]
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PLAN="${MOSAIC_PLAN:-$ROOT/results/batch-plan.txt}"
RES="$ROOT/results"
PROGRESS="$RES/batch-progress.log"

printf '== nós ==\n'
kubectl get nodes --no-headers 2>/dev/null |
  awk '{printf "  %-18s %s\n", $1, $2}'
printf '  cilium: %s | sock-hostns-only: %s\n' \
  "$(kubectl -n kube-system get pods -l k8s-app=cilium --no-headers 2>/dev/null | awk '{print $2}' | sort | uniq -c | tr -s ' ' | tr '\n' ' ')" \
  "$(kubectl -n kube-system get cm cilium-config -o jsonpath='{.data.bpf-lb-sock-hostns-only}' 2>/dev/null)"

printf '\n== rodadas concluídas (série oficial) ==\n'
for s in A B hybrid; do
  rounds="$(ls -d "$RES/$s"/round*/labeled_pred.parquet 2>/dev/null | sed 's#.*/round##' | sort -n | tr '\n' ' ')"
  printf '  %-7s %s\n' "$s" "${rounds:-—}"
done
if [ -d "$RES/pilot-only" ]; then
  n_piloto=$(ls -d "$RES/pilot-only"/*/round*/labeled_pred.parquet 2>/dev/null | wc -l | tr -d ' ')
  printf '  %s rodada(s) do piloto (baseline 10min) fora da serie oficial\n' "$n_piloto"
fi

printf '\n== F1 / AUC por rodada concluída ==\n'
"$ROOT/.venv/bin/python" - <<'PY' 2>/dev/null || echo "  (reportes ainda não gerados)"
from pathlib import Path
import pandas as pd
res = Path("results")
rows = []
for s in ("A", "B", "hybrid"):
    for lp in sorted((res / s).glob("round*/labeled_pred.parquet")):
        m = lp.parent / "metrics.csv"
        if not m.exists():
            continue
        d = pd.read_csv(m, index_col=0).iloc[:, 0]
        rows.append((s, lp.parent.name.replace("round", ""),
                     d.get("f1"), d.get("tp"), d.get("fpr"),
                     "derivada" if str(d.get("derived_from", "")) not in ("nan", "") else "coletada"))
if not rows:
    raise SystemExit
print(f"  {'cen':<7}{'rod':<6}{'F1':<9}{'TP':<5}{'FPR':<9}origem")
for s, r, f1, tp, fpr, org in rows:
    fmt = lambda v: "—" if v is None or pd.isna(v) else f"{float(v):.3f}"
    print(f"  {s:<7}{r:<6}{fmt(f1):<9}{fmt(tp):<5}{fmt(fpr):<9}{org}")
PY

printf '\n== plano ==\n'
if [ -f "$PLAN" ]; then
  total=0; pend=0
  while read -r mode rnd _; do
    case "${mode:-}" in ''|\#*) continue ;; esac
    total=$((total + 1))
    if [ "$mode" = "A" ]; then
      d="$RES/A/round$rnd"; [ -f "$d/labeled_pred.parquet" ] || pend=$((pend + 1))
    else
      d="$RES/hybrid/round$rnd"; [ -f "$d/labeled_pred.parquet" ] || pend=$((pend + 1))
    fi
  done <"$PLAN"
  printf '  %d etapa(s) no plano, %d pendente(s)\n' "$total" "$pend"
else
  printf '  plano não encontrado: %s\n' "$PLAN"
fi

printf '\n== em execução ==\n'
pgrep -af "batch-rounds.sh|run_experiment.py" 2>/dev/null |
  grep -v "pgrep\|batch-status" | sed 's/^/  /' | head -5 || printf '  nada em execução\n'

printf '\n== últimas linhas do progresso ==\n'
tail -8 "$PROGRESS" 2>/dev/null | sed 's/^/  /' || printf '  (sem log)\n'

printf '\n== lab: %s ==\n' "$(kubectl -n ob get pods --no-headers 2>/dev/null | awk '{print $2}' | sort | uniq -c | tr -s ' ' | tr '\n' ' ')"