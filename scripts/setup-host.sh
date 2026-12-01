#!/usr/bin/env bash
# Prepara Ubuntu 24.04 para executar o laboratório MOSAIC em uma VM comum.
# Execute como usuário com sudo; não cria clusters nem cobra recursos de nuvem.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"

sudo apt-get update
sudo apt-get install -y ca-certificates curl git make lsof python3 python3-venv docker.io gnupg
sudo usermod -aG docker "$USER"

if ! command -v kubectl >/dev/null; then
  curl -fsSL https://pkgs.k8s.io/core:/stable:/v1.34/deb/Release.key | \
    sudo gpg --dearmor -o /usr/share/keyrings/kubernetes-apt-keyring.gpg
  echo 'deb [signed-by=/usr/share/keyrings/kubernetes-apt-keyring.gpg] https://pkgs.k8s.io/core:/stable:/v1.34/deb/ /' | \
    sudo tee /etc/apt/sources.list.d/kubernetes.list >/dev/null
  sudo apt-get update
  sudo apt-get install -y kubectl
fi

if ! command -v kind >/dev/null; then
  arch="$(uname -m)"
  case "$arch" in x86_64) kind_arch=amd64 ;; aarch64|arm64) kind_arch=arm64 ;; *) echo "Arquitetura não suportada: $arch"; exit 1 ;; esac
  curl -fsSL "https://kind.sigs.k8s.io/dl/v0.32.0/kind-linux-${kind_arch}" -o /tmp/kind
  sudo install -m 0755 /tmp/kind /usr/local/bin/kind
  rm -f /tmp/kind
fi

cd "$ROOT"
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
echo 'Host preparado. Faça logout/login para ativar o grupo docker e então execute scripts/bootstrap.sh.'
