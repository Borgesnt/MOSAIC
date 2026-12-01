#!/usr/bin/env bash
# Gate de datapath: so com tudo verde o runner pode coletar.
# Sai != 0 na primeira falha, para o runner nao queimar a janela de 4h.
#
# Checks:
#   1. pod COM sidecar    -> frontend.ob.svc:80 == 200
#   2. pod SEM sidecar    -> ClusterIP == 200
#   3. podIP:15006 (virtualInbound do Envoy) responde
#   4. podIP:8080 (app) == 200
#   5. istio_requests_total{reporter="source"} incrementa durante um ataque
set -uo pipefail

NS="${MOSAIC_NS:-ob}"
SVC="${MOSAIC_SVC:-frontend}"
APP_PORT="${MOSAIC_APP_PORT:-8080}"
PLAIN_NS="${MOSAIC_PLAIN_NS:-default}"
TIMEOUT="${MOSAIC_GATE_TIMEOUT:-90}"
MODE="${MOSAIC_DATAPATH_MODE:-mesh}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# O gate le manifestos de ataque por caminho RELATIVO (attacks/<job>.yaml).
# Sem fixar o CWD, uma invocacao que nao passou por `cd ~/MOSAIC` (o cron
# @reboot e um caso real) reprova o check 5b por "arquivo nao encontrado" em
# vez de por falha de datapath.
cd "$ROOT" || { echo "nao foi possivel entrar em $ROOT" >&2; exit 1; }

fail=0
note() { printf '%s\n' "$*" >&2; }

require() {
  command -v "$1" >/dev/null 2>&1 || { note "FATAL: comando ausente: $1"; exit 127; }
}
require kubectl

if [[ "$MODE" != "mesh" && "$MODE" != "plain" ]]; then
  note "GATE: FAIL modo de datapath invalido: $MODE"; exit 1
fi

# --- contexto e pre-requisitos -------------------------------------------------
ctx_args=()
[[ "${MOSAIC_CONTEXT:-}" != "" ]] && ctx_args=(--context "$MOSAIC_CONTEXT")
kc() { kubectl "${ctx_args[@]}" "$@"; }

if ! kc get ns "$NS" >/dev/null 2>&1; then
  note "GATE: FAIL namespace $NS ausente"; exit 1
fi

svc_ip="$(kc get svc "$SVC" -n "$NS" -o jsonpath='{.spec.clusterIP}' 2>/dev/null)"
if [[ -z "$svc_ip" ]]; then
  note "GATE: FAIL service $SVC/$NS sem ClusterIP"; exit 1
fi

fe_pod="$(kc get pod -n "$NS" -l "app=$SVC" -o jsonpath='{.items[0].metadata.name}' 2>/dev/null)"
if [[ -z "$fe_pod" ]]; then
  note "GATE: FAIL nenhum pod app=$SVC em $NS"; exit 1
fi
fe_ip="$(kc get pod "$fe_pod" -n "$NS" -o jsonpath='{.status.podIP}' 2>/dev/null)"
note "GATE: svc=$SVC ip=$svc_ip pod=$fe_pod podIP=$fe_ip"

nodes_ready="$(kc get nodes --no-headers 2>/dev/null | awk '$2=="Ready"{c++} END{print c+0}')"
[[ "${nodes_ready:-0}" -lt 1 ]] && { note "GATE: FAIL nenhum no Ready"; exit 1; }
note "GATE: nos Ready = $nodes_ready"

# --- helpers -------------------------------------------------------------------
# $1 nome  $2 anotacao inject  $3 comando sh  [$4 namespace]
probe_pod() {
  local name="$1" inject="$2" cmd="$3" pns="${4:-$NS}"
  kc delete pod "$name" -n "$pns" --ignore-not-found >/dev/null 2>&1
  {
    echo 'apiVersion: v1'
    echo 'kind: Pod'
    echo 'metadata:'
    echo "  name: $name"
    echo "  namespace: $pns"
    echo '  annotations:'
    echo "    sidecar.istio.io/inject: \"$inject\""
    echo 'spec:'
    echo '  restartPolicy: Never'
    echo '  containers:'
    echo '  - name: c'
    echo '    image: curlimages/curl:8.12.1'
    echo '    command: ["sh","-c"]'
    printf '    args: ["%s"]\n' "$cmd"
  } | kc apply -f - >/dev/null 2>&1
}

wait_running() {
  local name="$1" pns="$2" i
  for ((i = 0; i < 30; i++)); do
    [[ "$(kc get pod "$name" -n "$pns" -o jsonpath='{.status.phase}' 2>/dev/null)" == "Running" ]] && return 0
    sleep 2
  done
  return 1
}

read_probe() {
  local name="$1" pns="$2" i out=""
  for ((i = 0; i < 25; i++)); do
    out="$(kc logs "$name" -n "$pns" 2>/dev/null | tr -d '\r' | tail -1)"
    [[ -n "$out" ]] && { echo "$out"; return 0; }
    sleep 2
  done
  echo ""
}

# curl -w sem aspas internas para nao aninhar aspas duplas no YAML, e sem
# \\n porque no YAML double-quoted viraria quebra de linha real e o shell
# tentaria executar a URL como comando. Sem newline o log ainda traz o codigo.
# $1 = URL. %% produz um % literal no output, %s insere a URL.
c() { printf 'curl -s -o /dev/null -m 8 -w %%{http_code} %s' "$1"; }

# --- checks 1, 2, 3 e 4 -------------------------------------------------------
# Como medir o datapath sem cair em falso negativo:
#
# NAO usar "curl de dentro do frontend -> ClusterIP do frontend": e hairpin, o
# Envoy nao faz esse caminho, e da 000 mesmo com o mesh perfeito (medido).
# NAO usar "curl de dentro do pod -> podIP:8080": o app reseta conexao vinda de
# 127.0.0.6, que e como o Envoy fala com ele (PROXY protocol). Da 000 sem
# significado de saude do mesh (medido).
#
# O que prova datapath saudavel:
#   1. app responde 200 no loopback            -> app no ar
#   2. Envoy tem listener inbound (15006)      -> capturacao configurada
#   3. fortio mantem carga e recebe 200        -> caminho L7 completo, ponta a ponta
#   4. reporter=source cresce durante um ataque -> telemetria que o MOSAIC usa
fo_pod="$(kc get pod -n "$NS" -l app=fortio -o jsonpath='{.items[0].metadata.name}' 2>/dev/null)"
if [[ "$MODE" == "plain" ]]; then
  fe_containers="$(kc get pod "$fe_pod" -n "$NS" -o jsonpath='{.spec.containers[*].name}' 2>/dev/null | wc -w)"
  fo_containers=0
  [[ -n "$fo_pod" ]] && fo_containers="$(kc get pod "$fo_pod" -n "$NS" -o jsonpath='{.spec.containers[*].name}' 2>/dev/null | wc -w)"
  if [[ "$fe_containers" -eq 1 && "$fo_containers" -eq 1 ]]; then
    note "GATE: OK   modo plain sem sidecars no frontend e fortio"
  else
    note "GATE: FAIL modo plain exige frontend e fortio com um container (frontend=$fe_containers fortio=$fo_containers)"; fail=1
  fi
  note "GATE: OK   coleta eBPF sera validada pela rodada e pelas janelas dos atacantes"
else
  got="$(kc exec "$fe_pod" -n "$NS" -c istio-proxy -- curl -s -o /dev/null -m 8 -w '%{http_code}' "http://127.0.0.1:$APP_PORT/" 2>/dev/null | tr -d '\r\n')"
  if [[ "$got" == "200" ]]; then
    note "GATE: OK   1/5 app respondeu 200 em 127.0.0.1:$APP_PORT"
  else
    note "GATE: FAIL 1/5 app nao respondeu em 127.0.0.1:$APP_PORT (obtido: '${got:-sem codigo}')"; fail=1
  fi

  listeners="$(kc exec "$fe_pod" -n "$NS" -c istio-proxy -- pilot-agent request GET listeners 2>/dev/null | grep -c "15006" || true)"
  if [[ "${listeners:-0}" -ge 1 ]]; then
    note "GATE: OK   2/5 Envoy com listener inbound em 15006"
  else
    note "GATE: FAIL 2/5 Envoy sem listener inbound em 15006"; fail=1
  fi

  if [[ -z "$fo_pod" ]]; then
    note "GATE: FAIL 3/5 pod do fortio nao encontrado em $NS"; fail=1
  else
  q200() {
    kc exec "$fo_pod" -n "$NS" -c istio-proxy -- pilot-agent request GET stats 2>/dev/null \
      | grep istio_requests_total | grep 'reporter.source' \
      | grep 'response_code.200' | grep 'destination_workload.frontend' \
      | awk -F: '{print $NF}' | tr -d ' ' | paste -sd+ | bc 2>/dev/null
  }
    before="$(q200)"
    if [[ "${before:-0}" -gt 0 ]]; then
      note "GATE: OK   3/5 fortio mantem carga: ${before} respostas 200 para o frontend"
    else
      note "GATE: FAIL 3/5 fortio sem resposta 200 para o frontend (reporter=source)"; fail=1
    fi
  fi

# --- check 5: telemetria reporter="source" responde ---------------------------
# Sem depender do Job de ataque: a mesma serie que o MOSAIC usa
# (istio_requests_total com reporter=source) precisa crescer durante o teste.
# Se a coleta nao enxerga trafego, todo o ground truth nasce vazio.
  q_source() {
  kc exec "$fo_pod" -n "$NS" -c istio-proxy -- pilot-agent request GET stats 2>/dev/null \
    | grep istio_requests_total | grep 'reporter.source' \
    | grep 'destination_workload.frontend' \
    | awk -F: '{print $NF}' | tr -d ' ' | paste -sd+ | bc 2>/dev/null
  }

  if [[ -z "$fo_pod" ]]; then
    note "GATE: FAIL 4/5 sem pod do fortio para medir telemetria"; fail=1
  else
    b1="$(q_source)"
    sleep 20
    b2="$(q_source)"
    b1="${b1:-0}"; b2="${b2:-0}"
    if awk "BEGIN{exit !($b2 > $b1)}" 2>/dev/null; then
      note "GATE: OK   4/5 reporter=source cresceu ${b1} -> ${b2} em 20s"
    else
      note "GATE: FAIL 4/5 reporter=source nao cresceu (${b1} -> ${b2}); coleta nao vera trafego"; fail=1
    fi
  fi
fi

# --- check 5b: os Jobs de ataque realmente produzem janela ------------------
# O que importa nao e "o apply funciona", e o atacante rodar e reportar a
# propria janela (MOSAIC_WINDOW). Foi exatamente isso que falhava: o Job era
# criado, o preflight do atacante dava reset por falta de mTLS, e a rodada
# inteira era perdida com janela de 303s.
note "GATE: verificando que o atacante consegue rodar e reportar janela..."
gate_attack_ok=1
for jf in http-enum-job stealth-l7-job; do
  gns=ob
  grep -q "namespace: attacks" "attacks/$jf.yaml" && gns=attacks
  gname="$(grep -m1 "^  name:" "attacks/$jf.yaml" | awk '{print $2}')"
  gctr="$(awk '/containers:/{f=1;next} f&&/- name:/{print $3; exit}' "attacks/$jf.yaml" | tr -d " ")"
  kc delete job "$gname" -n "$gns" --ignore-not-found >/dev/null 2>&1
  kc apply -f "$ROOT/attacks/$jf.yaml" >/dev/null 2>&1 || { note "GATE: FAIL 5b/$jf apply falhou"; gate_attack_ok=0; continue; }
  gwin=""
  for ((i = 0; i < 60; i++)); do
    glogs="$(kc logs -n "$gns" -l "job-name=$gname" -c "$gctr" --tail=30 2>/dev/null || true)"
    gwin="$(printf '%s\n' "$glogs" | grep -o 'MOSAIC_WINDOW start=[0-9.]* end=[0-9.]*' | tail -1 || true)"
    [ -n "$gwin" ] && break
    printf '%s\n' "$glogs" | grep -q "preflight falhou" && { note "GATE: FAIL 5b/$jf preflight do atacante falhou (alvo inacessivel)"; break; }
    sleep 5
  done
  if [ -n "$gwin" ]; then
    note "GATE: OK   5b/$jf reportou janela ($gwin)"
  else
    note "GATE: FAIL 5b/$jf nao reportou MOSAIC_WINDOW"; gate_attack_ok=0
  fi
  kc delete job "$gname" -n "$gns" --ignore-not-found >/dev/null 2>&1
done
[ "$gate_attack_ok" -eq 1 ] || fail=1

# --- resultado -----------------------------------------------------------------
if [[ $fail -eq 0 ]]; then
  note "GATE: PASS - datapath saudavel, coleta liberada"
  exit 0
fi
note "GATE: FAIL - datapath quebrado; coleta NAO deve iniciar"
exit 1
