# MOSAIC — Detecção de Movimentação Lateral em Kubernetes sob mTLS STRICT

Pipeline de experimentos para o TCC: detecção de ataques de movimentação
lateral (MITRE ATT&CK T1046/T1110/T1210) em clusters Kubernetes com **mTLS
STRICT** (Istio), fusionando telemetria de três camadas:

| Camada | Fonte | Métricas |
|---|---|---|
| L3/L4 (eBPF) | Cilium + Hubble + node_sockstat | fwd_bytes, fwd_count, flows, syn, tw, orphan |
| L7 (mesh) | Istio/Envoy sidecar (porta 15090) | rps, rate_2xx, rate_4xx, rate_5xx, p95 |
| Overhead (H2) | Prometheus cAdvisor | CPU/RAM de prometheus, cilium, istiod, sidecars |

Detector: **IsolationForest** por janela (baseline oficial de treino de 24 h, teste mínimo de 11 min,
grade de 15 s). Comparação de 3 cenários × 4 rodadas via **Wilcoxon** (H1: fusão >
camada única). No cenário hybrid, **ensemble** de dois IF independentes (eBPF +
mesh), combinados por OR (sub-modelo marca anomalia se qualquer plano isolar).

## Arquitetura

- `kind` v0.32, k8s v1.34, 2 clusters: `mosaic-a` (eBPF-only, cenário A) e
  `mosaic-b` (Istio STRICT, cenários B e hybrid). Online Boutique em ambos,
  Fortio (100 qps) como carga de fundo no cluster do cenário.
- Cilium/Hubble: `cilium/values.yaml`; Istio: `istio/profile.yaml` +
  `istio/peer-authentication.yaml`; Prometheus: `monitoring/` (Service/PodMonitors
  incl. `istio-sidecars` para a porta 15090).

## Experimentos

### Piloto de até duas horas (AWS Academy ou VM)

Depois de copiar a pasta para a VM Ubuntu, execute somente:

```bash
bash scripts/setup-host.sh
# saia e entre novamente na sessão para ativar o grupo docker
bash scripts/bootstrap.sh
bash scripts/pilot-2h.sh
```

O comando recria os clusters de laboratório e produz `results/pilot/` e uma
rodada `round99` para cada cenário. Ele é uma verificação operacional, não a
evidência estatística final.

### Piloto em cluster Kubernetes já existente

Para Charmed Kubernetes com Cilium já instalado, não execute os scripts que
criam Kind. No nó de controle, após copiar a pasta e preparar as ferramentas,
use:

```bash
bash scripts/bootstrap-existing-cluster.sh
bash scripts/pilot-existing-cluster.sh
```

Esse script preserva o cluster e o Cilium; instala Istio/Prometheus e remove
somente o namespace de laboratório `ob` entre os cenários A e B. Ele exige ao
menos quatro nós `Ready` e permissões administrativas no cluster.

```bash
# 1. venv
scripts/bootstrap.sh

# 2. rodadas (treino 12min + teste 7min por rodada)
bash scripts/run_scenario.sh A 4 1      # 4 rodadas, cenário A
bash scripts/run_scenario.sh B 4 1
bash scripts/run_scenario.sh hybrid 4 1

# overrides rápidos (teste de integração):
MOSAIC_TRAIN_MIN=2 MOSAIC_TEST_MIN=11 .venv/bin/python ml/run_experiment.py A 99
```

Cada rodada gera `results/<cenario>/round<i>/`: `train_raw.parquet`,
`test_raw.parquet`, `train_features.parquet`, `test_features.parquet`,
`labeled.parquet`, `labeled_pred.parquet`, `timestamps.json` (ground truth dos
ataques), `metrics.csv`, `overhead.csv`, `experiment.log`.

## Ataques (MITRE ATT&CK)

| Job | Técnica | Alvo | Visibilidade |
|---|---|---|---|
| `attacks/nmap-job.yaml` | T1046 (SYN scan) | shippingservice.ob.svc | L3/L4 (SYN ↑↑) |
| `attacks/http-enum-job.yaml` | T1110 (enumeração HTTP barulhenta, in-mesh) | frontend.ob.svc | L7 (4xx ↑↑) + L3/L4 |
| `attacks/stealth-l7-job.yaml` | T1110/T1078 (probe lento ~1 req/s, in-mesh) | frontend.ob.svc | **L7 apenas** (4xx ~1/s sustentado; L3/L4 plano) |

O desenho garante um ataque exclusivo de cada plano (nmap → eBPF; stealth-L7 →
mesh) e um compartilhado (http_enum → ambos), de modo que cada cenário de plano
único tem um ponto cego e o hybrid (ensemble) cobre 100% do conjunto.

## Análise

```bash
.venv/bin/python ml/wilcoxon.py --out results/wilcoxon.csv   # testes emparelhados
.venv/bin/python ml/plot.py <cenario> <round>                # features z + escore + rótulos
.venv/bin/python ml/summarize.py                             # tabela resumo
```

## Arquivos principais

```
pipeline/    coleta (PromQL), fusão/z-score, rotulação
ml/          model (IF), evaluate, wilcoxon, plot, run_experiment, summarize
attacks/     jobs de ataque + namespace/RBAC
monitoring/  valores do kube-prometheus-stack + Service/PodMonitors
app/         Online Boutique (base + overlay) + Fortio
cluster/     kind-configs
scripts/     bootstrap + run_scenario
```
