# Protocolo de coleta em sessões curtas (AWS Academy ~4 h por sessão)

## O problema

A configuração oficial do MOSAIC (`pipeline/config.yaml`) pede, por cenário:
`rounds: 10` × `train_minutes: 1440` (24 h de tráfego legítimo) + 11 min de janela de
teste com ataques. Isso dá 3 cenários × 10 rodadas × ~24,2 h ≈ **30 dias** de coleta
contínua. A AWS Academy dá **~4 h por sessão** e a instância pode ser reiniciada ou
desligada entre sessões — portanto o protocolo oficial, literalmente, não cabe no lab.

## O que foi feito em vez disso

1. **Coleta automatizada e retomável.** `scripts/batch-rounds.sh` executa um plano de
   rodadas, é **idempotente** (pula rodada com `labeled_pred.parquet` já presente) e
   mantém estado em `results/batch-progress.log`. `scripts/install-batch-cron.sh`
   instala uma entrada `@reboot` (com a tag no **final** da linha — um `#` no meio
   comentaria o resto e viraria no-op) e sobe o processo desacoplado do SSH
   (`setsid nohup`). Se a instância reiniciar no meio de uma janela, o batch volta
   sozinho e refaz apenas a rodada incompleta.
2. **Orçamento de sessão.** `MOSAIC_BUDGET_MIN` faz o runner **parar antes** de
   começar uma rodada que não cabe no tempo restante, em vez de ser cortado no meio
   (uma rodada cortada é automaticamente refeita na sessão seguinte).
3. **Uma coleta de mesh entrega dois cenários.** A coleta `hybrid` consulta as 11
   features (6 L3/L4 + 5 L7); o cenário B usa só as 5 L7. `ml/derive_scenario.py`
   reanalisa a **mesma janela** com o subconjunto de B — mesma matemática, mesma
   janela de treino/teste, mesmo ataque, muda só o conjunto de features. Isso dá
   **B e hybrid por uma única coleta de 56 min** em vez de 112 min.
4. **Baseline reduzido.** `MOSAIC_TRAIN_MIN=45` (≈180 amostras a 15 s, em vez das
   5760 do oficial). É o que viabiliza várias rodadas por sessão.

## Por que 45 min de baseline (e não 10, como no piloto)

O ponto operacional do pipeline é `target_fpr = 0.05`: o limiar é o **percentil 5%
das `decision_function` do IsolationForest ajustadas nos próprios dados de treino**
(`ml/model.py`, `np.percentile(dec, group_alpha * 100)`). Como o modelo ajusta esses
mesmos pontos, as scores in-sample são otimistas e o limiar fica progressivamente
inalcançável conforme o treino encolhe:

| baseline | amostras de treino | percentil 5% cai entre | efeito observado |
|---|---|---|---|
| 10 min (piloto) | ~38 | 2ª menor score | limiar inalcançável → F1 = 0 |
| 45 min (série do lab) | ~180 | 9ª menor score | operating point utilizável |
| 24 h (oficial) | ~5760 | 289ª menor | bem definido |

Ou seja: o `F1 = 0` do piloto era **artefato do treino curto**, não falha do detector
(o mesmo dado tinha ROC-AUC 0,60–0,80). Com 45 min o ponto operacional passa a ter
amostras suficientes para discriminar.

## Quantas rodadas para responder às hipóteses

`ml/offline_auc.py` e `ml/report.py` comparam cenários com **Wilcoxon pareado por
rodada**. Com n pares, o menor p-valor possível é 2/2ⁿ; logo **n ≥ 6** é o mínimo
para p < 0.05. Por isso o plano tem **6 rodadas A + 6 rodadas mesh** (= 6 rodadas de
A, B e hybrid):

```
A 1 / mesh 1 / A 2 / mesh 2 / A 3 / mesh 3 / A 4 / mesh 4 / A 5 / mesh 5 / A 6 / mesh 6
```

Custo: 12 coletas × 56 min ≈ **11 h** de coleta ≈ **3–4 sessões** de lab.

## Matriz de cobertura dos ataques (o que torna a comparação interpretável)

O plano de ataque **não** é uniforme entre os cenários, e isso é deliberado:

| ataque       | namespace | L3/L4 (A) | L7 (B) | observações |
|--------------|-----------|-----------|--------|-------------|
| `nmap`       | `attacks` | sim       | **não** | corre **fora** da malha, sem sidecar |
| `http_enum`  | `ob`      | sim       | sim    | enumeração barulhenta, ~35–65 req/s de 404 |
| `stealth_l7` | `ob`      | sim       | sim    | ~1 req/s de 404, discreto |

Duas consequências que o TCC precisa assumir explicitamente:

1. **`B` nunca vê `nmap`**, por construção — as features de B são todas
   `reporter="source"`, emitido pelo sidecar de origem, e o `nmap` não está na
   malha. Isso não é falha do detector, é limitação de instrumentação. Como o
   `nmap` ocupa ~1/3 das amostras anómalas, ele **derruba o recall agregado de
   B** e faz a comparação parecer pior do que é.
2. **`A` e `B` vêm de clusters diferentes** (A do lab `plain`, sem malha; B e
   hybrid do lab `mesh`, com `PeerAuthentication STRICT`). O vetor fora da malha
   é o mesmo nos dois, mas as conexões L7 do atacante carregam mTLS só no lab
   mesh. A e B não são o mesmo experimento com camadas diferentes.

Por isso o recall agregado sozinho é enganoso. `ml/per_attack_recall.py`
separa por ataque e reporta também o recall **restrito aos ataques in-mesh**:

```
.venv/bin/python ml/per_attack_recall.py --rounds 1 2 3
```

Medido em `hybrid round1` / `B round1`:

| ataque           | B r1  | hybrid r1 |
|------------------|-------|-----------|
| `nmap` (fora da malha) | 0.00 | 0.14 |
| `http_enum`      | 0.50  | 0.75 |
| `stealth_l7`     | 0.45  | 0.73 |
| **só in-mesh**   | **0.47** (7/15) | **0.73** (11/15) |
| FPR              | 0.07  | 0.07 |

Ou seja: B **não está quebrado** — atinge 0.47 nos ataques que está
instrumentado para ver, e o hybrid eleva para 0.73. O número agregado (B F1
0.452) esconde isso. Ao reportar, apresentar as duas colunas; apresentar só o
agregado é subestimar B por uma limitação de sensor, não de algoritmo.

## Duas camadas de garantia da integridade

Ambas existem porque a primeira versão do pipeline rodava "ok" com ground truth
inutilizável (ver `docs/CAUSA-RAIZ.md`).

1. **`ml/integrity.py`** — reprova a rodada por span fora de tolerância (±45s),
   sobreposição entre ataques, gap < 55s ou ground truth degenerado. Reprova
   *antes* das métricas, movendo a rodada para `results/invalid-*/`. A
   tolerância foi calibrada nos spans reais de A1–A3 (94–98s / 50–51s /
   154–157s; gaps 58–86s), não em palpite.
2. **Gate 5b** (`scripts/preflight-datapath.sh`) — antes de cada rodada,
   executa os Jobs de ataque de verdade e exige a janela `MOSAIC_WINDOW`. Sem
   isso o preflight só checava que o `apply` funcionava, que é exatamente o que
   passa enquanto o ataque não acontece.

### Caso de reinforce: o gate pegou um bug de invocacao

Entre as sessões, o runner foi abortado com 3 falhas seguidas de "datapath
quebrado". A causa **nao** era o datapath: o cron `@reboot` invoca
`scripts/batch-rounds.sh` por caminho absoluto **sem `cd`**, e o gate le os
manifestos de ataque por caminho relativo (`attacks/<job>.yaml`). Com o CWD em
`$HOME`, o check 5b reprovava por "arquivo nao encontrado" em vez de por falha
de telemetria — e a mensagem de erro apontava para o lugar errado.

Corrigido com `cd "$ROOT"` no topo de `batch-rounds.sh` e
`preflight-datapath.sh`. Validado rodando o gate de fora do repo
(`cd /home/ubuntu && bash .../preflight-datapath.sh`): PASS com as duas janelas.

Vale registrar porque e o segundo bug de "o pipeline falhou em silencio" que
esta rede de seguranca pegou. Nos dois casos a falha nao foi do detector, e sim
do harness — e sem o gate, teria gerado outra rodada inutilizavel.

## Limiar instável: por que comparar por AUROC e não por F1

O limiar operacional do pipeline é o percentil 5% das `decision_function`
ajustadas in-sample. Com ~180 amostras de treino isso é instável, e o FPR real
varia muito entre rodadas do **mesmo** cenário:

| rodada | FPR real | F1 |
|---|---|---|
| hybrid r1 / B r1 | 0.071 | 0.667 / 0.452 |
| A r1 | 0.115 | 0.579 |
| hybrid r2 / B r2 | 0.393 | 0.800 / 0.706 |
| A r3 | 0.346 | 0.680 |
| A r2 | 0.577 | 0.721 |
| hybrid r3 | 0.250 | 0.550 |
| hybrid r4 | 0.179 | 0.744 |

Com `target_fpr = 0.05` nominal, o FPR observado varia por um fator de **8**
(0.07 a 0.58) entre rodadas do mesmo cenário, e continua caindo no r4.
Consequência prática: **recall isolado é ininterpretável**. A r2 atinge recall
1.00 nos três ataques, mas porque marca 39% do tráfego benigno como anômalo.
Logo o Wilcoxon deve rodar sobre **AUROC / PR-AUC** (livres de limiar); F1 e
recall entram só como número descritivo, sempre com o FPR ao lado.

Medianas nas rodadas válidas (`ml/offline_auc.py`):

| cenário | AUC | PR-AUC | F1@α=0.05 | FPR@α=0.05 |
|---|---|---|---|---|
| A | 0.755 | 0.727 | 0.680 | 0.346 |
| B | 0.670 | 0.564 | 0.426 | 0.179 |
| hybrid | **0.793** | **0.728** | **0.756** | 0.232 |

### A regra de fusão importa mais que a fusão

Regras alternativas no hybrid (medianas r1+r2):

| regra | AUC | PR-AUC | F1@0.10 | FPR@0.10 |
|---|---|---|---|---|
| OR binário (implementado) | 0.825 | 0.767 | 0.748 | 0.446 |
| min | 0.825 | 0.767 | 0.775 | 0.375 |
| mean / soma | 0.834 | 0.805 | 0.734 | **0.321** |
| max conservador | 0.774 | 0.760 | 0.691 | 0.304 |
| **IsolationForest único (11 features)** | **0.839** | **0.808** | **0.765** | 0.304 |

Ou seja: **fusão ajuda** (AUC 0.825 contra 0.755 do A sozinho), mas o OR
binário é a *pior* das regras — ele soma os falsos positivos dos dois
detectores. Um único IsolationForest sobre o conjunto de 11 features vence o OR
em AUC, PR-AUC, F1 e FPR. Isso contraria a premissa do TCC e precisa ser
reportado como resultado, não escondido.

Ainda são só 3 pares válidos (falta A5/A6 e mesh5/mesh6), então o Wilcoxon
reporta `p=0.25` em todos — que é o **mínimo atingível** com n=3 (2/2³), logo
ausência de significância ainda não é evidência contra a hipótese. Em todos os
3 pares o hybrid bateu A em AUC e F1 (`W=0`), o que é o sinal certo na direção
certa; falta n para significância.

Nota: as medianas da tabela acima são de n=3 rounds (A) e n=4 (B/hybrid) — são
cálculos exploratórios intermediários, não o resultado final do TCC.

## Como retomar a cada sessão

```bash
ssh -i ~/Downloads/labsuser.pem ubuntu@<host-do-lab>
cd ~/MOSAIC
bash scripts/batch-status.sh          # o que já existe, o que falta, o que está rodando
# se o processo não estiver de pé (ex.: sessão nova sem reboot):
MOSAIC_TRAIN_MIN=45 MOSAIC_BUDGET_MIN=195 \
  setsid nohup bash scripts/batch-rounds.sh >>results/batch-logs/runner.log 2>&1 &
```

Ao final de cada sessão, exportar antes de a instância sumir:

```bash
cd ~/MOSAIC && tar -czf ~/mosaic-oficial-$(date -u +%Y%m%d-%H%M).tar.gz results
scp ~/mosaic-oficial-*.tar.gz <destino-local>
```

Relatórios (aceitam as séries parciais):

```bash
.venv/bin/python ml/report.py
.venv/bin/python ml/offline_auc.py --out results/pilot/offline_auc.csv
.venv/bin/python ml/analyze_overhead.py --out results/pilot/overhead.csv
```

## Como declarar isto no TCC (honestidade metodológica)

O texto deve apresentar **duas coisas separadas**:

1. **O protocolo oficial** (10 rodadas × 24 h por cenário), como método proposto —
   com a observação de que exige ~30 dias de cluster dedicado (ou a VM com Kind
   recomendada em `docs/EXECUCAO_NUVEM.md`).
2. **O resultado do lab** (6 rodadas × 45 min de baseline por cenário), como
   **validação de viabilidade em escala reduzida**, com a limitação explícita:
   baseline de 45 min em vez de 24 h (≈3% das amostras), 1 rodada por dia em tráfego
   diurno, sem par A/B na mesma janela (exceto onde derivado).

Isso é mais defensável do que apresentar 30 dias de rodadas como se tivessem sido
coletados: o piloto existe justamente para medir o que é viável antes de comprometer
a máquina de coleta do experimento principal.