#!/usr/bin/env bash
# Instala apenas as ferramentas cliente para usar um cluster Kubernetes já existente.
# Não instala Docker, Kind nem Cilium e não modifica componentes do cluster.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BIN_DIR="$ROOT/.tools/bin"
mkdir -p "$BIN_DIR"
export PATH="$BIN_DIR:$PATH"

for tool in kubectl curl git python3 tar; do
  command -v "$tool" >/dev/null || { echo "Falta ferramenta base: $tool" >&2; exit 1; }
done

arch="$(uname -m)"
case "$arch" in x86_64) platform=amd64 ;; aarch64|arm64) platform=arm64 ;; *) echo "Arquitetura não suportada: $arch" >&2; exit 1 ;; esac

if ! command -v helm >/dev/null; then
  helm_version="v3.17.3"
  curl -fsSL "https://get.helm.sh/helm-${helm_version}-linux-${platform}.tar.gz" -o /tmp/mosaic-helm.tgz
  tar -xzf /tmp/mosaic-helm.tgz -C /tmp
  install -m 0755 "/tmp/linux-${platform}/helm" "$BIN_DIR/helm"
fi

if ! command -v istioctl >/dev/null; then
  istio_work="/tmp/mosaic-istio"
  mkdir -p "$istio_work"
  (cd "$istio_work" && curl -fsSL https://istio.io/downloadIstio | sh -s -- -y)
  istio_dir="$(find "$istio_work" -maxdepth 1 -type d -name 'istio-*' | head -n 1)"
  test -n "$istio_dir" || { echo "Falha ao instalar istioctl" >&2; exit 1; }
  install -m 0755 "$istio_dir/bin/istioctl" "$BIN_DIR/istioctl"
fi

python3 -m venv "$ROOT/.venv"
"$ROOT/.venv/bin/python" -m pip install --quiet --upgrade pip
"$ROOT/.venv/bin/python" -m pip install --quiet -r "$ROOT/requirements.txt"
kubectl get nodes
echo "Pronto. Execute: bash scripts/pilot-existing-cluster.sh"
