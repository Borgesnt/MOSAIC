#!/usr/bin/env bash
# Bootstrap do ambiente MOSAIC (dev local)
# Instala/valida as ferramentas necessárias. Idempotente.
set -euo pipefail

BIN_DIR="${HOME}/.local/bin"
mkdir -p "$BIN_DIR"

echo "==> Validando ferramentas base"
for t in docker kind kubectl helm git python3; do
  command -v "$t" >/dev/null 2>&1 || { echo "ERRO: $t não encontrado. Instale antes de continuar."; exit 1; }
done

echo "==> Instalando cilium CLI (se ausente)"
if ! command -v cilium >/dev/null 2>&1; then
  curl -sL https://github.com/cilium/cilium-cli/releases/latest/download/cilium-linux-amd64.tar.gz -o /tmp/cilium.tgz
  tar -xzf /tmp/cilium.tgz -C "$BIN_DIR"
  rm -f /tmp/cilium.tgz
fi
cilium version | head -1

echo "==> Instalando istioctl (se ausente)"
if ! command -v istioctl >/dev/null 2>&1; then
  cd /tmp
  curl -sL https://istio.io/downloadIstio | sh -
  cp /tmp/istio-*/bin/istioctl "$BIN_DIR/"
fi
istioctl version --remote=false

echo "==> Ambiente Python"
python3 -m venv .venv 2>/dev/null || true
source .venv/bin/activate 2>/dev/null || true
pip install --quiet --upgrade pip
pip install --quiet pandas numpy scikit-learn scipy prometheus-api-client pyyaml requests
echo "OK: $(python3 -c 'import sklearn; print("scikit-learn", sklearn.__version__)')"

echo "==> Bootstrap concluído. Docker ativo? $(docker info >/dev/null 2>&1 && echo sim || echo NÃO)"
