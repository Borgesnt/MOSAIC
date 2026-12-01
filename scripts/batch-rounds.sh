#!/usr/bin/env bash
# Runner de rodadas do MOSAIC: idempotente e retomável.
#
# Pensado para as sessões curtas da AWS Academy (~4 h por sessão): o plano é
# uma lista de linhas "MODO RODADA"; o runner pula o que já está concluído,
# mantém um port-forward do Prometheus de pé, alterna a injeção de sidecar
# entre os modos e para sozinho antes de estourar o orçamento da sessão.
#
# MODO:
#   A     -> rodada do cenário A (sem sidecar): 1 baseline + 1 janela de teste
#   mesh  -> 1 coleta com sidecar: roda `hybrid` e deriva `B` da MESMA janela
#            (o cenário B usa só as 5 features L7, que já estão na coleta)
#
# Uso:
#   MOSAIC_TRAIN_MIN=40 MOSAIC_BUDGET_MIN=210 bash scripts/batch-rounds.sh
#   MOSAIC_PLAN=/caminho/plano.txt bash scripts/batch-rounds.sh
#
# Variáveis de ambiente:
#   MOSAIC_TRAIN_MIN     minutos de baseline por rodada (padrão: 40)
#   MOSAIC_TEST_MIN      minutos da janela de teste (padrão: 11)
#   MOSAIC_WARMUP_MIN    aquecimento antes da 1a rodada (padrão: 1)
#   MOSAIC_BUDGET_MIN    orçamento da sessão em minutos; o runner para ANTES de
#                        começar uma rodada que não cabe (default: 240)
#   MOSAIC_PLAN          arquivo de plano (default: results/batch-plan.txt)
#   MOSAIC_STOP_AFTER    para após N rodadas concluídas nesta execução
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# O cron @reboot invoca este script por caminho absoluto SEM cd, entao o CWD
# seria $HOME. O gate usa caminhos relativos (ex.: "attacks/stealth-l7-job.yaml")
# e falharia com "No such file or directory", o que faz o check 5b reprovar por
# motivo errado. Fixar o CWD na raiz do repo elimina a dependencia de quem
# invocou.
cd "$ROOT" || { echo "nao foi possivel entrar em $ROOT" >&2; exit 1; }
export PATH="$ROOT/.tools/bin:$PATH"
PY="$ROOT/.venv/bin/python"
PLAN="${MOSAIC_PLAN:-$ROOT/results/batch-plan.txt}"
TRAIN_MIN="${MOSAIC_TRAIN_MIN:-40}"
TEST_MIN="${MOSAIC_TEST_MIN:-11}"
WARMUP_MIN="${MOSAIC_WARMUP_MIN:-1}"
SETTLE_MIN="${MOSAIC_SETTLE_MIN:-2}"
BUDGET_MIN="${MOSAIC_BUDGET_MIN:-240}"
STOP_AFTER="${MOSAIC_STOP_AFTER:-0}"
PROGRESS="${MOSAIC_PROGRESS_LOG:-$ROOT/results/batch-progress.log}"
LOGDIR="$ROOT/results/batch-logs"
LOCKDIR="$ROOT/results/.batch.lock"
PROM_SVC="kps-kube-prometheus-stack-prometheus"
LOCK_NS="$LOCKDIR"
LOCK_POD="$LOCKDIR.pod"
ROUND_COST=$((TRAIN_MIN + TEST_MIN + 6))   # baseline + teste + troca de ns/eval
START_TS=$(date +%s)

mkdir -p "$LOGDIR"
touch "$PROGRESS"
log() { printf '%s | %s\n' "$(date -u +%H:%M:%S)" "$*" | tee -a "$PROGRESS"; }

acquire_lock() {
  if mkdir "$LOCK_NS" 2>/dev/null; then
    echo $$ >"$LOCK_NS/pid" 2>/dev/null || true
    trap 'release_lock' EXIT INT TERM
    return 0
  fi
  local other
  other="$(cat "$LOCK_NS/pid" 2>/dev/null || echo '?')"
  if [ -n "${other}" ] && ! kill -0 "$other" 2>/dev/null; then
    log "lock orfao (pid $other) removido; retomando"
    rm -rf "$LOCK_NS"; mkdir "$LOCK_NS"; echo $$ >"$LOCK_NS/pid"
    trap 'release_lock' EXIT INT TERM
    return 0
  fi
  log "ABORT: ja existe um batch rodando (pid ${other:-desconhecido})"
  exit 0
}
release_lock() { rm -rf "$LOCK_NS" "$LOCK_POD" 2>/dev/null || true; }

start_pf() {
  local port="$1"
  if curl -fsS -m 3 "http://127.0.0.1:${port}/-/ready" >/dev/null 2>&1; then return 0; fi
  pkill -f "port-forward .*:${port}:9090" 2>/dev/null || true
  nohup kubectl port-forward -n monitoring "svc/${PROM_SVC}" "${port}:9090" \
    >>"$LOGDIR/pf-${port}.log" 2>&1 &
  local pf_pid=$!
  echo "$pf_pid" >"$LOCK_POD" 2>/dev/null || true
  for _ in $(seq 1 30); do
    curl -fsS -m 3 "http://127.0.0.1:${port}/-/ready" >/dev/null 2>&1 && return 0
    kill -0 "$pf_pid" 2>/dev/null || break
    sleep 2
  done
  log "ERRO: Prometheus nao respondeu na porta ${port} (veja $LOGDIR/pf-${port}.log)"
  return 1
}

wait_cluster_ready() {
  local t=0
  log "preflight: aguardando prontidao do cluster"
  while [ $t -lt 600 ]; do
    local ready cil ist prom
    ready=$(kubectl get nodes --no-headers 2>/dev/null | awk '$2=="Ready"' | wc -l)
    cil=$(kubectl -n kube-system get pods -l k8s-app=cilium --no-headers 2>/dev/null | grep -c "1/1")
    ist=$(kubectl -n istio-system get pods -l app=istiod --no-headers 2>/dev/null | grep -c "1/1")
    prom=$(kubectl -n monitoring get endpoints "${PROM_SVC}" -o jsonpath='{.subsets[*].addresses[*].ip}' 2>/dev/null | wc -w)
    if [ "$ready" -ge 1 ] && [ "$cil" -ge 1 ] && [ "$ist" -ge 1 ] && [ "$prom" -ge 1 ]; then
      log "preflight ok (nos=${ready} cilium=${cil} istiod=${ist} prometheus=${prom})"
      return 0
    fi
    t=$((t + 15)); sleep 15
  done
  log "ERRO: cluster nao ficou pronto em 10min (nos=${ready:-0} cilium=${cil:-0} istiod=${ist:-0} prom=${prom:-0})"
  return 1
}

# Os checks de wait_cluster_ready so dizem que os componentes SUBIRAM. Ja
# happened de o cluster ficar "pronto" com o inbound do Envoy mudo: o app
# respondia em loopback mas todo trafego IPv4/ClusterIP era reset, os Jobs de
# ataque morriam no preflight e os labels nasciam sem telemetria. Isso nao e
# detectado por readiness, so por um request real.
check_datapath() {
  local mode="$1"
  log "preflight: validando datapath (modo=${mode})"
  if MOSAIC_DATAPATH_MODE="$mode" bash "$ROOT/scripts/preflight-datapath.sh" >>"$LOGDIR/datapath.log" 2>&1; then
    log "preflight: datapath OK"
    return 0
  fi
  log "ERRO: datapath quebrado - coleta abortada (veja $LOGDIR/datapath.log e docs/CAUSA-RAIZ.md)"
  tail -6 "$LOGDIR/datapath.log" 2>/dev/null | sed 's/^/    /'
  return 1
}

deploy_lab() {
  local mode="$1"
  log "deploy do laboratorio (modo=${mode})"
  kubectl delete ns ob --ignore-not-found --wait=true >/dev/null 2>&1
  kubectl create ns ob >/dev/null 2>&1 || return 1
  if [ "$mode" = "mesh" ]; then
    kubectl label ns ob istio-injection=enabled >/dev/null 2>&1 || return 1
  fi
  kubectl apply -k "$ROOT/app/overlay-dev" -n ob >/dev/null 2>&1 || return 1
  kubectl apply -f "$ROOT/app/fortio.yaml" >/dev/null 2>&1 || return 1
  kubectl -n ob rollout status deployment --timeout=420s 2>&1 | tail -1
  local expected_ready=2
  [ "$mode" = "plain" ] && expected_ready=1
  local w=0; local ok=0
  while [ $w -lt 240 ]; do
    local c=$(kubectl -n ob get pods --no-headers 2>/dev/null | awk -v expected="$expected_ready" '$2 == expected "/" expected' | wc -l)
    if [ "$c" -ge 6 ]; then ok=1; break; fi
    w=$((w + 10)); sleep 10
  done
  if [ "$ok" -eq 0 ]; then
    kubectl -n ob get pods --no-headers 2>/dev/null | awk -v expected="$expected_ready" '$2 != expected "/" expected {print "  ATENCAO: " $1 " " $2 " " $3}' | head -5
  fi
  log "assentando ${SETTLE_MIN}min para o scraping do Prometheus"
  sleep $((SETTLE_MIN * 60))
}

# Uma rodada so conta como concluida se passou nos checks de integridade.
# Aceitar so a existencia do parquet foi exatamente o que deixou rodadas com
# ground truth corrompido entrarem no historico como "OK".
round_done() {
  local d="$ROOT/results/$1/round$2"
  [ -f "$d/labeled_pred.parquet" ] || return 1
  if [ ! -f "$d/integrity.txt" ]; then
    log "REPROVADA ${1} r${2}: integrity.txt ausente"
    return 1
  fi
  if ! head -1 "$d/integrity.txt" | grep -q APROVADO; then
    log "REPROVADA ${1} r${2}: existe mas passou nos checks?"
    grep -v '^APROVADO' "$d/integrity.txt" 2>/dev/null | sed 's/^/    /'
    return 1
  fi
  return 0
}

backup_round() {
  local scen="$1" rnd="$2" stamp archive
  stamp="$(date -u +%Y%m%d-%H%M%S)"
  archive="$HOME/mosaic-${scen}-r${rnd}-${stamp}.tar.gz"
  tar -C "$ROOT" -czf "$archive" "results/${scen}/round${rnd}" || return 1
  sha256sum "$archive" >"${archive}.sha256" || return 1
  log "backup local da VM: $archive"
}

run_round() {
  local scen="$1" rnd="$2"
  if round_done "$scen" "$rnd"; then
    log "SKIP ${scen} r${rnd} (ja concluida)"
    return 0
  fi
  local port
  local datapath_mode
  if [ "$scen" = "A" ]; then deploy_lab plain || return 1; port=9091; datapath_mode=plain
  else deploy_lab mesh || return 1; port=9090; datapath_mode=mesh; fi
  start_pf "$port" || return 1
  check_datapath "$datapath_mode" || return 1
  log "rodada ${scen} r${rnd}: baseline ${TRAIN_MIN}min + teste ${TEST_MIN}min"
  # Log por tentativa, nao acumulado: uma reexecucao da MESMA rodada nao pode
  # herdar o output da tentativa anterior. Sem isso, --evaluate de uma rodada
  # reprovada aparece no log da rodada boa seguinte e o historico fica
  # impossivel de auditar (foi o que aconteceu com hybrid r1).
  RLOG="$LOGDIR/${scen}-r${rnd}.log"
  [ -s "$RLOG" ] && cp "$RLOG" "$RLOG.$(date +%Y%m%d-%H%M%S).prev"
  : > "$RLOG"
  MOSAIC_TRAIN_MIN="$TRAIN_MIN" MOSAIC_TEST_MIN="$TEST_MIN" MOSAIC_WARMUP_MIN="$WARMUP_MIN" \
    "$PY" "$ROOT/ml/run_experiment.py" "$scen" "$rnd" \
    >>"$RLOG" 2>&1
  local rc=$?
  if [ "$rc" -eq 2 ]; then
    log "REPROVADA ${scen} r${rnd}: ground truth reprovado nos checks de integridade (quarentena)"
    grep -h 'INTEGRIDADE' "$RLOG" 2>/dev/null | head -5 | sed 's/^/    /'
    return 1
  fi
  if [ $rc -ne 0 ] || ! round_done "$scen" "$rnd"; then
    log "ERRO: rodada ${scen} r${rnd} terminou com rc=${rc} (veja $LOGDIR/${scen}-r${rnd}.log)"
    return 1
  fi
  log "OK ${scen} r${rnd}: $(grep -h '^f1,' "$ROOT/results/${scen}/round${rnd}/metrics.csv" 2>/dev/null | cut -d, -f2) (F1)"
  backup_round "$scen" "$rnd" || log "ATENCAO: backup da VM falhou para ${scen} r${rnd}"
  return 0
}

derive_b() {
  local rnd="$1"
  if round_done B "$rnd"; then
    log "SKIP B r${rnd} (ja derivada)"
    return 0
  fi
  if ! round_done hybrid "$rnd"; then
    log "B r${rnd}: coleta hybrid ausente/invalida - nao derivar"
    return 1
  fi
  start_pf 9090 || return 1
  "$PY" "$ROOT/ml/derive_scenario.py" hybrid "$rnd" B "$rnd" \
    >>"$LOGDIR/derive-B-r${rnd}.log" 2>&1
  local rc=$?
  if [ $rc -ne 0 ] || ! round_done B "$rnd"; then
    log "ERRO: derivacao B r${rnd} falhou (veja $LOGDIR/derive-B-r${rnd}.log)"
    return 1
  fi
  log "OK B r${rnd} (derivada da coleta hybrid r${rnd})"
  backup_round B "$rnd" || log "ATENCAO: backup da VM falhou para B r${rnd}"
}

elapsed_min() { echo $(( ( $(date +%s) - START_TS ) / 60 )); }
remaining_min() { echo $(( BUDGET_MIN - $(elapsed_min) )); }

main() {
  acquire_lock
  log "batch iniciado: train=${TRAIN_MIN}min test=${TEST_MIN}min budget=${BUDGET_MIN}min"
  log "nós Ready: $(kubectl get nodes --no-headers 2>/dev/null | awk '$2=="Ready"' | wc -l)"
  if [ ! -f "$PLAN" ]; then
    log "ABORT: plano não encontrado: $PLAN"
    exit 1
  fi
  local done_here=0 fails=0
  wait_cluster_ready || exit 1
  while read -r mode rnd rest; do
    [ -z "${mode:-}" ] && continue
    case "$mode" in \#*) continue ;; esac
    [ -z "${rnd:-}" ] && continue
    if [ "$(remaining_min)" -le "$ROUND_COST" ]; then
      log "orcamento: restam $(remaining_min)min e a rodada custa ~${ROUND_COST}min -> parando"
      break
    fi
    log "--- plano: ${mode} rodada ${rnd} ---"
    local ok=1
    case "$mode" in
      A)    run_round A "$rnd" || ok=0 ;;
      mesh) if run_round hybrid "$rnd"; then derive_b "$rnd" || ok=0; else ok=0; fi ;;
      *)    log "modo desconhecido no plano: $mode"; ok=0 ;;
    esac
    # Disjuntor: sem isso, um cluster ainda subindo faz o runner falhar em
    # segundos e "queimar" o plano inteiro sem coletar nada.
    if [ "$ok" -eq 0 ]; then
      fails=$((fails + 1))
      log "FALHA ${mode} r${rnd} (${fails} consecutivas)"
      if [ "$fails" -ge 3 ]; then
        log "ABORT: 3 falhas consecutivas - o plano NAO foi consumido, sera retomado na proxima sessao"
        break
      fi
      sleep 60
    else
      fails=0
    fi
    done_here=$((done_here + 1))
    if [ "$STOP_AFTER" -gt 0 ] && [ "$done_here" -ge "$STOP_AFTER" ]; then
      log "MOSAIC_STOP_AFTER=$STOP_AFTER atingido; parando"
      break
    fi
  done <"$PLAN"
  log "batch finalizado: ${done_here} rodada(s) OK nesta execucao; rodadas totais: A=$(ls -d "$ROOT"/results/A/round*/labeled_pred.parquet 2>/dev/null | wc -l) B=$(ls -d "$ROOT"/results/B/round*/labeled_pred.parquet 2>/dev/null | wc -l) hybrid=$(ls -d "$ROOT"/results/hybrid/round*/labeled_pred.parquet 2>/dev/null | wc -l)"
}

main "$@"
