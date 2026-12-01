#!/usr/bin/env bash
# Demonstracao do experimento de impacto: o ponto cego da telemetria L7.
#
# Roda o MESMO payload HTTP (enumeracao de paths) em duas posicoes e mostra o
# que cada camada registra:
#   braco (a) in-mesh  -> Job `http-enum-job`      (namespace ob, com sidecar)
#   braco (b) externo  -> Job `http-enum-external` (namespace attacks, sem sidecar)
#
# Leitura esperada:
#   (a) reporter="source" com source_workload=http-enum-job      -> PRESENTE
#   (b) reporter="source" com source_workload=http-enum-external -> AUSENTE
#   eBPF (syn/flows) presente nos dois.
# Sob mTLS STRICT o braco (b) tende a receber RST; em PERMISSIVE o trafego
# passa, mas ainda sem reporter="source" (so "destination").
#
# Uso:
#   CTX=kind-mosaic-b PROM=9090 bash scripts/blindspot-demo.sh
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1

CTX="${CTX:-kind-mosaic-b}"
PROM="${PROM:-9090}"
KC=(kubectl --context "$CTX")
OUT="${OUT:-results/blindspot}"
mkdir -p "$OUT"

note() { printf '%s\n' "$*" >&2; }

ensure_pf() {
  if curl -s --max-time 4 "http://127.0.0.1:$PROM/-/ready" >/dev/null 2>&1; then
    return 0
  fi
  note "[blindspot] subindo port-forward $PROM -> Prometheus"
  kill "$(lsof -ti:"$PROM" 2>/dev/null)" 2>/dev/null || true
  sleep 1
  "${KC[@]}" port-forward -n monitoring svc/kps-kube-prometheus-stack-prometheus \
    "$PROM":9090 >/tmp/blindspot-pf.log 2>&1 &
  for _ in $(seq 1 20); do
    curl -s --max-time 3 "http://127.0.0.1:$PROM/-/ready" >/dev/null 2>&1 && return 0
    sleep 1
  done
  note "[blindspot] ERRO: port-forward nao ficou pronto"; return 1
}

q() {  # q <promql>
  curl -sG "http://127.0.0.1:$PROM/api/v1/query" --data-urlencode "query=$1" \
    | ./.venv/bin/python -c \
      "import json,sys; d=json.load(sys.stdin); r=d.get('data',{}).get('result',[]); print(r[0]['value'][1] if r else 'SEM_SERIE')" 2>/dev/null
}

run_arm() {  # run_arm <job> <namespace> <manifest>
  local job="$1" ns="$2" manifest="$3"
  note "[blindspot] braco: $job (ns=$ns)"
  "${KC[@]}" delete job "$job" -n "$ns" --ignore-not-found >/dev/null 2>&1
  "${KC[@]}" apply -f "$manifest" >/dev/null 2>&1 || { note "  apply falhou"; return 1; }

  # espera a janela aparecer nos logs do atacante
  local win="" tries=0
  while [ "$tries" -lt 40 ]; do
    win="$("${KC[@]}" logs -n "$ns" -l "job-name=$job" --tail=40 2>/dev/null | grep -o 'MOSAIC_WINDOW start=[0-9]* end=[0-9]*' | tail -1)"
    [ -n "$win" ] && break
    sleep 5; tries=$((tries + 1))
  done
  if [ -z "$win" ]; then note "  sem MOSAIC_WINDOW (job nao reportou)"; win="start= end="; fi
  local s e
  s="$(printf '%s' "$win" | sed -n 's/.*start=\([0-9]*\).*/\1/p')"
  e="$(printf '%s' "$win" | sed -n 's/.*end=\([0-9]*\).*/\1/p')"
  note "  janela: $win"

  local dur=45 src dst syn flows
  [ -n "$s" ] && [ -n "$e" ] && dur=$((e - s))
  sleep 15
  src="$(q "sum(increase(istio_requests_total{reporter=\"source\",response_code=~\"4..\"}[${dur}s]))")"
  dst="$(q "sum(increase(istio_requests_total{reporter=\"destination\",response_code=~\"4..\"}[${dur}s]))")"
  syn="$(q 'sum(rate(hubble_tcp_flags_total{flag="SYN"}[1m]))')"
  flows="$(q 'sum(rate(hubble_flows_processed_total[1m]))')"

  "${KC[@]}" delete job "$job" -n "$ns" --ignore-not-found >/dev/null 2>&1
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$job" "$ns" "$src" "$dst" "$syn" "$flows" >>"$OUT/arms.tsv"
  printf '  L7 source 4xx : %s\n' "$src"
  printf '  L7 destination 4xx : %s\n' "$dst"
  printf '  eBPF syn=%s flows=%s\n' "$syn" "$flows"
}

ensure_pf || exit 1
: >"$OUT/arms.tsv"
printf 'job\tns\tl7_source_4xx\tl7_destination_4xx\tebpf_syn\tebpf_flows\n' >>"$OUT/arms.tsv"

echo "======================================================================"
echo " Experimento de impacto: ponto cego da telemetria L7 (cluster $CTX)"
echo "======================================================================"
run_arm http-enum-job ob attacks/http-enum-job.yaml
echo "----------------------------------------------------------------------"
run_arm http-enum-external attacks attacks/http-enum-external-job.yaml
echo "======================================================================"
echo "Tabela salva em $OUT/arms.tsv"
echo "Leitura: se o braco externo tem l7_source ~0 (ou SEM_SERIE) enquanto o"
echo "in-mesh tem l7_source > 0, o ponto cego esta demonstrado."
