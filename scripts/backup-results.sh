#!/usr/bin/env bash
# Backup incremental dos resultados coletados.
#
# Motivo: as rodadas do mesh existem em um unico disco (a VM). Este script
# gera um tar com timestamp + checksum para copiar para fora imediatamente
# apos cada sessao de coleta.
#
# Uso:
#   bash scripts/backup-results.sh [destino.tar.gz]
set -euo pipefail
cd "$(dirname "$0")/.." || exit 1
STAMP="$(date -u +%Y%m%d-%H%M%S)"
OUT="${1:-$HOME/mosaic-results-$STAMP.tar.gz}"

[ -d results ] || { echo "sem results/ para empacotar" >&2; exit 1; }

tar -czf "$OUT" results
echo "backup: $OUT"
echo "tamanho: $(du -h "$OUT" | cut -f1)"
echo "sha256:  $(sha256sum "$OUT" | cut -d' ' -f1)"
echo
echo "Copie para fora da VM AGORA:"
echo "  scp -i ~/Downloads/labsuser.pem ubuntu@\$H:'$OUT' ~/Videos/TCC1__Alfredo_/"
