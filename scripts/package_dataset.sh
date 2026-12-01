#!/usr/bin/env bash
# Empacota o dataset MOSAIC para redistribuicao / anexo do TCC.
#
# Gera um .tar.gz com:
#   - codigo e manifests (subir o lab inteiro: kind + Istio + Cilium + ataques)
#   - resultados das rodadas validas (results/<cenario>/round*/)
#   - PROVENANCE.md (data, commit, contagens, checksums)
#   - MANIFEST.sha256 (integridade arquivo a arquivo)
#
# Sanitizacao: exclui .venv, .git, caches, datasets brutos pesados e qualquer
# kubeconfig. Nao ha segredos versionados no repo (scan feito); se houver
# qualquer arquivo local sensivel, adicione o padrao em EXTRA_EXCLUDES.
#
# Uso:
#   bash scripts/package_dataset.sh [destino.tar.gz]
set -euo pipefail
cd "$(dirname "$0")/.." || exit 1
ROOT="$(pwd)"
STAMP="$(date -u +%Y%m%d-%H%M)"
DEST="${1:-$HOME/mosaic-dataset-${STAMP}.tar.gz}"
PKG="mosaic-dataset-${STAMP}"
STAGE="$(mktemp -d)/${PKG}"
mkdir -p "$STAGE"

EXTRA_EXCLUDES="${EXTRA_EXCLUDES:-}"
GITHEAD="$(git rev-parse --short HEAD 2>/dev/null || echo sem-git)"
GITDIRTY=""
[ -n "$(git status --porcelain 2>/dev/null)" ] && GITDIRTY="worktree-modificado"
echo "[pkg] commit=$GITHEAD ${GITDIRTY:+($GITDIRTY)} -> $DEST"

# --- 1. codigo e manifests (sem dados pesados) ---
rsync -a --delete \
  --exclude '.git/' --exclude '.venv/' --exclude '__pycache__/' \
  --exclude '*.pyc' --exclude '.pytest_cache/' \
  --exclude 'datasets/raw/' --exclude 'results/' \
  --exclude '*.tgz' --exclude 'kubeconfig-*' --exclude 'istio-*/' \
  $EXTRA_EXCLUDES \
  "$ROOT"/ "$STAGE"/

# --- 2. resultados (a parte valiosa) ---
if [ -d "$ROOT/results" ]; then
  rsync -a \
    --exclude '*.log' --exclude 'batch-logs/' --exclude 'runner.log' \
    "$ROOT/results"/ "$STAGE/results"/
fi

# --- 3. proveniencia ---
{
  echo "# Proveniencia do dataset MOSAIC"
  echo
  echo "- Gerado em (UTC): $(date -u +%FT%TZ)"
  echo "- Commit: $GITHEAD${GITDIRTY:+ (worktree $GITDIRTY)}"
  echo "- Host de coleta: (propositalmente omitido)"
  echo
  echo "## Rodadas incluidas"
  if [ -d "$STAGE/results" ]; then
    find "$STAGE/results" -maxdepth 2 -type d -name 'round*' 2>/dev/null \
      | sed "s#$STAGE/##" | sort | sed 's/^/- /' || true
  fi
  echo
  echo "## Estrutura"
  echo '```'
  printf 'results/<cenario>/round<N>/{features.csv,labels.csv,metrics.json,overhead.csv,integrity.txt}\n'
  echo '```'
  echo
  echo "## Reuso"
  echo "Sobe o lab com scripts/bootstrap-existing-cluster.sh; a lista de ataques"
  echo "e offsets esta em pipeline/config.yaml. Analise com ml/offline_auc.py e"
  echo "ml/per_attack_recall.py."
} > "$STAGE/PROVENANCE.md"

# --- 4. checksums ---
( cd "$STAGE" && find . -type f ! -name MANIFEST.sha256 -print0 \
    | sort -z | xargs -0 sha256sum > MANIFEST.sha256 )

# --- 5. tarball ---
tar -C "$(dirname "$STAGE")" -czf "$DEST" "$PKG"

N_FILES="$(wc -l < "$STAGE/MANIFEST.sha256" | tr -d ' ')"
echo "[pkg] arquivos=$N_FILES"
echo "[pkg] tamanho=$(du -h "$DEST" | cut -f1)"
echo "[pkg] destino=$DEST"
echo "[pkg] sha256=$(sha256sum "$DEST" | cut -d' ' -f1)"
