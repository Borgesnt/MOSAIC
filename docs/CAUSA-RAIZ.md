# Causa raiz: o atacante estava fora da malha, e a malha é mTLS STRICT

Diagnostico fechado em 2026-10-01 no cluster de laboratorio.

## Resumo em uma linha

Os Jobs de ataque L7 (`http_enum`, `stealth_l7`) rodavam com
`sidecar.istio.io/inject: "false"`, mas o cluster tem `PeerAuthentication`
**STRICT**. Sem sidecar o atacante nao faz mTLS, o Envoy inbound reseta a
conexao, o preflight do atacante falhava **sempre**, e a rodada morria com
janelas de 303s no ground truth.

O datapath do mesh esteve saudavel o tempo todo (ver "O que nao era o problema").

## A cadeia completa

### Elo 1 — o workaround `inject: "false"`

Os dois Jobs L7 foram escritos com `sidecar.istio.io/inject: "false"` e o IP
do ClusterIP hardcoded (`PLACEHOLDER_FRONTEND_IP`). O comentario no codigo
justificava: "sem sidecar o DNS do cluster nao resolve Service: o Istio
implementa o DNS via sidecar".

Isso e verdade para o *redirecionamento de trafego*, mas nao para o DNS: um
Service do Kubernetes e resolvido pelo CoreDNS em qualquer namespace. O que
falha sem sidecar em mTLS STRICT e a **autenticacao**, nao o DNS.

### Elo 2 — mTLS STRICT rejeita o atacante sem sidecar

```
$ kubectl get peerauthentication -A
NAMESPACE      NAME      MODE     AGE
istio-system   default   STRICT   7d7h
```

Medido de um pod `inject=false` para o frontend, com verbose:

```
* Connected to frontend.ob.svc (10.152.183.80) port 80
> GET / HTTP/1.1
* Request completely sent off
* Recv failure: Connection reset by peer
```

O TCP conecta (kube-proxy faz o DNAT), o request sai, e o Envoy inbound
reseta porque o cliente nao apresentou mTLS. O preflight do atacante era um
`until curl ... done`, entao ele consumia 30 tentativas e imprimia
`preflight falhou`. **O ataque nunca acontecia.**

### Elo 3 — o ground truth era escrito a partir do ciclo de vida do Job

`wait_job()` procurava `job.status.succeeded` e o `finishedAt` do container de
ataque. Os dois sinais sumiam:

* com o preflight falhando, o container terminava com `exit 1` e o pod ia para
  `Error`; o `status.failed` do Job nao aparecia a tempo;
* o `activeDeadlineSeconds` matava o Job e o Kubernetes **apagava o pod**, e o
  `finishedAt` sumia junto;
* enquanto o pod estava `Pending` (pull da imagem depois de um reboot),
  `status.containerStatuses` vinha **vazio** — medido por 100s seguidos.

Sem sinal, `wait_job` segurava os 300s do `max_wait` e `run_attack` gravava
`end = now_ts()`. Resultado: janela de **303s** para ataques de 45s e 150s.

```
nmap              98s   <- correto (roda no ns `attacks`, sem sidecar, sem mTLS)
http_enum        303s   <- era 45s
stealth_l7       303s   <- era 150s
```

### Elo 4 — o dano silencioso: cenário B não tinha sinal nenhum

Este é o elo que invalidava a comparação do TCC, e não aparece em nenhum
`evaluate` porque o pipeline rodava "ok".

As features do cenário B sao todas `reporter="source"`
(`rps`, `rate_2xx`, `rate_4xx`, `rate_5xx`, `p95`). O `reporter="source"` é
emitido pelo **sidecar de origem**. O atacante sem sidecar nao emite nada.

Medido na janela de ataque da rodada `invalid-overlap` (22:14, dentro da
retencao do TSDB):

```
source_workload distintos em istio_requests_total{reporter="source"}:
  fortio      (carga benigna)
  frontend    (o app falando com os proprios backends)
  -- nenhum Job de atacante --
```

E nas features coletadas:

| feature     | baseline | ataque | razao |
|-------------|----------|--------|-------|
| `rate_4xx`  | 0.00     | 0.00   | —    |
| `rate_5xx`  | 0.00     | 0.00   | —    |
| `rate_2xx`  | 1057.19  | 1066.98| 1.01 (identico ao `rps`) |

`rate_2xx == rps` exatamente: 100% do trafego L7 era benigno. O `config.yaml`
comentava que o `stealth_l7` geraria "1-2 req/s de erro, diluidos como
percentual mas saltando como taxa absoluta" — mas com `inject=false` nao havia
erro nenhum para diluir.

Consequencia: **B media apenas trafego benigno.** O `hybrid` e
`ensemble: [A, B]` combinado por OR, entao somava os falsos positivos de um B
cego ao sinal bom do A. Daí o `hybrid` antigo com F1 0.105 contra F1
0.579–0.721 do A: nao era "fusao piora", era ruido de um B sem informacao.

## O conserto

### 1. Atacante L7 de volta para dentro da malha

Isto **restaura a intencao original** do `config.yaml`, que ja dizia
`in-mesh (sidecar) p/ visibilidade L7`. Removido `inject: "false"` e trocado o
IP hardcoded pelo nome `frontend.ob.svc`.

O vetor fora da malha continua existindo, e de proposito: o `nmap` roda no
namespace `attacks` (sem injeção) e é visto so em L3/L4. A cobertura dos dois
cenarios fica complementar:

| ataque        | namespace | L3/L4 (A) | L7 (B) |
|---------------|-----------|-----------|--------|
| `nmap`        | `attacks` | sim       | nao    |
| `http_enum`   | `ob`      | sim       | sim    |
| `stealth_l7`  | `ob`      | sim       | sim    |

Medido depois do conserto:

```
src=http-enum-job  code=404  n=3168    (enumeracao barulhenta)
src=stealth-l7-job code=404  n=146     (~1 req/s, discreta)
src=stealth-l7-job code=200  n=1       (so o preflight)
```

As duas taxas batem com o desenho: `http_enum` é "enumeracao barulhenta" e
`stealth_l7` é "~1 req/s -> invisivel no L3/L4, visivel no L7".

### 2. O atacante passa a reportar a propria janela

`timestamps.json` nao vem mais do ciclo de vida do Job. Cada script de ataque
imprime, ao terminar:

```
MOSAIC_WINDOW start=<epoch> end=<epoch>
```

e `run_attack` le esse marcador. Motivo: com sidecar o pod nunca chega a
`Completed` (medido: `job status: 1||` mesmo com o ataque encerrado), o
`finishedAt` desaparece quando o pod e apagado, e `containerStatuses` fica
vazio enquanto o pod esta `Pending`. Nenhuma dessas tres coisas e confiavel.

O `activeDeadlineSeconds` subiu para 300/420s para o pod ter tempo de iniciar
e emitir o marcador.

Agora a falha e explicita em vez de silenciosa: se o atacante nao emitir a
janela, ou se o preflight falhar, `run_attack` levanta erro com o diagnostico
do Job, do pod e dos logs — em vez de gravar 303s e seguir.

### 3. Gate de preprocessamento

`scripts/preflight-datapath.sh` roda antes de cada rodada. O check 5b
agora executa os Jobs de ataque de verdade e exige a janela
`MOSAIC_WINDOW`. Antes ele só checava que o `apply` funcionava — que é
exatamente o que passou enquanto o ataque não acontecia.

## O que nao era o problema

O **datapath do mesh esteve saudavel o tempo todo**. Duas hipoteses foram
refutadas por medicao:

**"O app escuta so IPv6."** No pod do frontend:

| alvo                        | resultado |
|-----------------------------|-----------|
| `127.0.0.1:8080`            | **200**   |
| `[::1]:8080`                | **200**   |
| `podIP:15021` (health Envoy) | **200**   |

O socket e `:::8080` dual-stack e responde IPv4 em loopback.

**"O inbound do Envoy esta mudo."** Com fortio a 100 qps:

```
istio_requests_total{reporter="source", destination_workload="frontend",
                     response_code="200"} = 193511 (crescendo)
```

O caminho L7 completo estava funcionando.

E os curls que me enganaram no caminho, para quem for mexer nisso:

* `curl de dentro do frontend -> ClusterIP do frontend`: **hairpin**, o Envoy
  nao faz esse caminho, da `000` com mesh perfeito.
* `curl de dentro do pod -> podIP:8080`: o app reseta conexao vinda de
  `127.0.0.6`, que e como o Envoy fala com ele (PROXY protocol). Da `000` sem
  significado de saude do mesh.
* `curl de pod sem sidecar -> Service com mTLS STRICT`: **reset**, e o
  comportamento correto.

## Rede de seguranca

Duas camadas independentes, porque a primeira falhou em silêncio:

1. **`ml/integrity.py`** — reprova a rodada por span fora de tolerancia
   (+-45s), sobreposicao, gap < 55s ou ground truth degenerado. Foi o que
   reprovou a `hybrid r1` de 2026-10-01T01:53 com
   `http_enum: span 303s fora da tolerancia (nominal 45s +- 45s)`.
2. **gate 5b** — exige que o atacante rode e reporte janela antes da rodada
   comecar.

Calibracao do integridade: vinda dos dados reais de A1-A3 (spans
nmap 94-98s, http_enum 50-51s, stealth_l7 154-157s; gaps 58-86s), nao de
palpite.

## Verificacao de campo: mesh round 1 valida

A primeira rodada mesh rodada depois do conserto confirma os quatro elos.

```
nmap       janela 91s   (nominal 90s)
http_enum  janela 45s   (nominal 45s)
stealth_l7 janela 150s  (nominal 150s)
INTEGRIDADE: APROVADO
```

E o sinal L7 que faltava no B aparece, com a assinatura que o desenho previa:

| ataque       | `rate_4xx` observado | L3/L4 (A) | L7 (B) |
|--------------|----------------------|-----------|--------|
| `nmap`       | 0                    | sim (SYN 2,5x) | **nao** |
| `http_enum`  | 34 -> 62 req/s       | sim       | sim    |
| `stealth_l7` | ~0,98 req/s          | sim       | sim    |

Metricas da round 1: `hybrid` F1 0.667 (P 0.857, R 0.545), `B` F1 0.452
(P 0.778, R 0.318). `A/round1..3` seguem validas (F1 0.579 / 0.721 / 0.680).

### Duas hipoteses testadas e descartadas

**Estender o label com a cauda do `rate[1m]`.** As features deslocam o sinal
~30-60s do ataque, entao o pico do `http_enum` cai em amostras marcadas como
normais. Reavaliei as tresjanelas sem recoletir (labels vem so de
`timestamps.json`): `hybrid` F1 0.667 -> 0.667 -> 0.583 e `B` 0.452 -> 0.486
-> 0.419 para cauda de 0 / +30s / +60s. O recall cai mais do que a precision
sobe. Nao e o gargalo, `label.py` fica como esta e `A/round1..3` nao precisam
ser invalidadas.

**Recoletar o A.** `A/round1..3` vieram do lab `plain`, que nao tem sidecar e
portanto nao tem mTLS para falhar — por isso os spans sairam certos na
primeira tentativa. Nao precisam ser refeitos.

## Ressalva sobre a comparabilidade de A e B

A e medido num cluster **sem malha**; `B`/`hybrid`, num cluster **com** malha.
O vetor `nmap` fica fora da malha nos dois, mas as conexoes L7 do atacante
carregam mTLS so no lab mesh. Isso e a premissa da comparacao (plano de
instrumentacao diferente), mas A e B nao sao o mesmo experimento com camadas
adicionais: sao clusters diferentes com o atacante em posicoes diferentes em
relacao a malha. Precisa ficar explicito na escrita.

## Estado dos dados

* `A/round1..3`: validas (spans corretos, 50 amostras, 24 anomalos cada).
  Coletadas no lab `plain`, onde o atacante fora da malha funciona — o lab nao
  tem sidecar e portanto nao ha mTLS para falhar. As janelas batem com as
  nominais.
* `hybrid/round1` e `B/round1`: primeiras rodadas mesh validas apos o conserto.
* Rodadas mesh/B anteriores: invalidadas, em `results/invalid-mesh-labels/`,
  `results/invalid-overlap/` e `results/invalid-integrity/`.
* `results/quarentena/`: artefatos da Sessao 1 superados.
* Faltam `hybrid/round2..6` e `A/round4..6`; o Wilcoxon pareado so fecha com os
  6 pares. `B/round1` com R 0.318 ainda e o numero que mais merece atencao.