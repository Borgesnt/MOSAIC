#!/usr/bin/env python3
"""Baixa e verifica os benchmarks externos declarados em datasets/manifest.yaml.

Uso:
  .venv/bin/python scripts/datasets.py list
  .venv/bin/python scripts/datasets.py fetch attackmate_lateral_movement
  .venv/bin/python scripts/datasets.py inspect attackmate_lateral_movement
"""
import argparse
import hashlib
import shutil
import sys
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = yaml.safe_load((ROOT / "datasets" / "manifest.yaml").read_text())["datasets"]
RAW = ROOT / "datasets" / "raw"


def digest(path: Path, algorithm: str) -> str:
    h = hashlib.new(algorithm)
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def artifact_path(name: str, item: dict) -> Path:
    if "url" not in item:
        raise SystemExit(f"{name} requer download manual pela fonte oficial: {item['source']}")
    suffix = ".zip" if item.get("format") == "zip" else ""
    return RAW / f"{name}{suffix}"


def fetch(name: str) -> None:
    item = MANIFEST[name]
    out = artifact_path(name, item)
    RAW.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(out.suffix + ".part")
    print(f"[datasets] baixando {name} de {item['source']}")
    with urllib.request.urlopen(item["url"], timeout=60) as response, tmp.open("wb") as stream:
        shutil.copyfileobj(response, stream)
    expected = item.get("checksum")
    if expected:
        actual = digest(tmp, expected["algorithm"])
        if actual.lower() != expected["value"].lower():
            tmp.unlink(missing_ok=True)
            raise SystemExit(f"checksum inválido para {name}: {actual}")
    tmp.replace(out)
    print(f"[datasets] salvo em {out} ({out.stat().st_size / 1_000_000:.1f} MB)")


def inspect(name: str) -> None:
    item = MANIFEST[name]
    try:
        out = artifact_path(name, item)
    except SystemExit as exc:
        print(exc)
        return
    if not out.exists():
        print(f"[datasets] ausente: {out}; execute fetch {name}")
        return
    expected = item.get("checksum")
    verified = "n/a"
    if expected:
        verified = digest(out, expected["algorithm"]) == expected["value"]
    print(f"[datasets] {name}: {out.stat().st_size / 1_000_000:.1f} MB; checksum={verified}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["list", "fetch", "inspect"])
    parser.add_argument("dataset", nargs="?")
    args = parser.parse_args()
    if args.command == "list":
        for name, item in MANIFEST.items():
            print(f"{name}: {item['purpose']} ({item['comparability']})")
        return
    if args.dataset not in MANIFEST:
        raise SystemExit(f"dataset inválido; opções: {', '.join(MANIFEST)}")
    {"fetch": fetch, "inspect": inspect}[args.command](args.dataset)


if __name__ == "__main__":
    main()
