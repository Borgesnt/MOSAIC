# AGENTS.md — repositório MOSAIC (código)

Guia para agentes que forem continuar o **código** do experimento. Para o
contexto do TCC e o plano geral, ver `~/Videos/TCC1__Alfredo_/AGENTS.md`.

> **Atenção**: este checkout (`~/Videos/MOSAIC`) está ATRÁS do repo canônico em
> `~/MOSAIC` na VM (`ubuntu@3.82.79.16`). Ao reconciliar, rode o rsync descrito
> no handoff do TCC. Arquivos que só existem no remote: `scripts/batch-rounds.sh`,
> `scripts/preflight-datapath.sh`, `ml/per_attack_recall.py`, `docs/CAUSA-RAIZ.md`,
> `docs/PROTOCOLO_LAB_4H.md`.

## 1. O que o repo faz

Compara três cenários de detecção de movimentação lateral em Kubernetes, no
mesmo cluster e nas mesmas janelas:

- **A** — só eBPF/Cilium/Hubble (L3/L4): `kind-mosaic-a`, Prometheus `:9091`.
- **B** — só Istio/Envoy (L7, `reporter="source"`): `kind-mosaic-b`, `:9090`.
- **hybrid** — fusão das 11 features (L3/L4 + L7): `kind-mosaic-b`.

Config central: `pipeline/config.yaml` (cenários, PromQL das features, parâmetros
do experimento, definição dos ataques com offsets).

## 2. Como rodar

```bash
# uma rodada específica
.venv/bin/python ml/run_experiment.py <A|B|hybrid> <round>

# um cenário inteiro (n rodadas)
scripts/run_scenario.sh <A|B|hybrid> <num_rounds> <inicio>

# gate de integridade do datapath (deploya os Jobs e confere as janelas)
scripts/preflight-datapath.sh
```

A janela de ground truth **vem do `MOSAIC_WINDOW start=… end=…` impresso pelo
job de ataque**, nunca de `wait_job`. Cada rodada válida termina com
`results/<cenario>/round<N>/integrity.txt = APROVADO` e 3 janelas 91/45/150 s.

## 3. Pipeline

```
attacks/*.yaml  ->  run_experiment.py  ->  pipeline/collector (PromQL)  ->
pipeline/label.py (rótulo temporal)  ->  ml/model.py (IsolationForest)  ->
ml/evaluate.py  ->  results/<cen>/round<N>/{features.csv,labels.csv,metrics.json}
```

Análise:
- `ml/offline_auc.py` — AUROC/PR-AUC, ponto operacional, **regras de fusão**, Wilcoxon.
- `ml/per_attack_recall.py` — recall por técnica e recorte in-mesh vs externo.
- `ml/analyze_overhead.py` — H2 (overhead, lê `overhead.csv`).

## 4. Ataques e a variável "posição"

| job | namespace | posição | papel |
|---|---|---|---|
| `nmap-job.yaml` | `attacks` | fora da malha | scan L3/L4 (só A vê) |
| `http-enum-job.yaml` | `ob` | in-mesh | enum HTTP (A e B veem) |
| `stealth-l7-job.yaml` | `ob` | in-mesh | probe lento (só B vê) |
| `http-enum-external-job.yaml` | `attacks` | **fora da malha** | **novo** — mesmo payload do `http-enum`, braço (b) do experimento de impacto |

`PeerAuthentication` default = **STRICT** (mTLS obrigatório). É a origem do
ponto cego L7: sem sidecar de origem não há `reporter="source"`.

## 5. Bugs já corrigidos (não reintroduzir)

1. **Escaping do `awk`** em `preflight-datapath.sh`:
   `print $3` (NÃO `print \$3`).
2. **`cd "$ROOT"` no topo** de `batch-rounds.sh` e `preflight-datapath.sh`:
   o cron `@reboot` invocava o runner por caminho absoluto sem `cd`, e o gate
   lia `attacks/<job>.yaml` relativo a `$HOME` → "No such file or directory" →
   3 falhas → abort.
3. **Atacantes L7 in-mesh**: DNS `frontend.ob.svc`, SEM `inject: false`.
   Com `inject:false` + STRICT o Envoy reseta a conexão e não há telemetria
   source-side (B cego). Documentado em `docs/CAUSA-RAIZ.md`.

## 6. Experimentos/artefatos novos nesta rodada

- `scripts/blindspot-demo.sh` — roda os dois braços (in-mesh vs externo) e mede
  o que cada camada enxerga. **Ainda não validado no cluster** (VM estava fora).
- `scripts/package_dataset.sh` — empacota dataset reproduzível + `MANIFEST.sha256`.
  Testado localmente (444 arquivos). Rodar no remote para incluir as rodadas.
- `attacks/http-enum-external-job.yaml` — braço (b) do experimento de impacto.

## 7. Convenções

- **Nunca commitar segredos**; `labsuser.pem` nunca entra no repo.
- Sem comentários em código sem pedido explícito.
- Não reabrir a cauda de label (`pipeline/label.py`): testada e descartada.
