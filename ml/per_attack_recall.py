#!/usr/bin/env python3
"""Recall por ataque, separado por cenario.

Por que isso existe: o recall agregado de B e enganoso. As features de B sao
todas `reporter="source"` (sidecar de origem), e o vetor `nmap` roda no
namespace `attacks`, FORA da malha. Logo B tem recall 0.00 no nmap por
construcao, nao por falha do detector. Como o nmap ocupa ~1/3 das amostras
anomalas, ele derruba o recall agregado de B e faz a comparacao A vs B
parecer pior do que e.

Uso:
    .venv/bin/python ml/per_attack_recall.py
    .venv/bin/python ml/per_attack_recall.py --rounds 1 2 3
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
HALF_STEP = 15 / 2


def is_in_mesh(technique: str) -> bool:
    """True se o Job do ataque roda dentro da malha (namespace `ob`, com sidecar).

    Determinado pelo manifesto, nao pelo nome: e o namespace do Job que decide
    se o atacante emite `reporter="source"`. Ler o manifesto evita o erro de
    assumir que todo ataque chamado `*_l7` esta in-mesh.
    """
    manifest = ROOT / "attacks" / f"{technique}-job.yaml"
    if not manifest.exists():
        return True
    in_ob = re.search(r"^\s*namespace:\s*(\S+)", manifest.read_text(), re.M)
    return bool(in_ob) and in_ob.group(1).strip('"\'') == "ob"


def _window_mask(index_ts: np.ndarray, attack: dict, tail: float = 0.0) -> np.ndarray:
    return (index_ts + HALF_STEP >= attack["start"]) & (
        index_ts - HALF_STEP <= attack["end"] + tail
    )


def analyse(scenario: str, round_id: int, tail: float = 0.0) -> list[str]:
    pred_path = ROOT / "results" / scenario / f"round{round_id}" / "labeled_pred.parquet"
    ts_path = ROOT / "results" / "hybrid" / f"round{round_id}" / "timestamps.json"
    if not pred_path.exists() or not ts_path.exists():
        return []

    df = pd.read_parquet(pred_path)
    stamps = json.loads(ts_path.read_text())
    ts = np.array([float(x.timestamp()) for x in df.index])
    pred = np.asarray(df["pred"])

    label = np.zeros(len(ts), dtype=int)
    for attack in stamps:
        label[_window_mask(ts, attack, tail)] = 1

    lines = [f"--- {scenario} round{round_id} (tail=+{tail:.0f}s) ---"]
    recalls = []
    for attack in stamps:
        mask = _window_mask(ts, attack, tail)
        n = int(mask.sum())
        k = int(pred[mask].sum())
        recall = k / n if n else 0.0
        recalls.append(recall)
        lines.append(
            f"  {attack['technique']:<11s} amostras={n:2d} detectadas={k:2d} recall={recall:.2f}"
        )

    if recalls:
        lines.append(f"  pior recall por ataque: {min(recalls):.2f}")

    normal = ~label.astype(bool)
    fpr = float(pred[normal].mean()) if normal.any() else 0.0
    lines.append(f"  {'normal':<11s} detectadas={int(pred[normal].sum()):2d} FPR={fpr:.2f}")

    in_mesh = np.array(
        [
            any(
                (t + HALF_STEP >= a["start"])
                and (t - HALF_STEP <= a["end"])
                and is_in_mesh(a["technique"])
                for a in stamps
            )
            for t in ts
        ]
    )
    visible = in_mesh & label.astype(bool)
    if visible.any():
        r_vis = float(pred[visible].mean())
        lines.append(
            f"  recall so nos ataques in-mesh (exclui fora da malha): {r_vis:.2f} "
            f"({int(pred[visible].sum())}/{int(visible.sum())})"
        )
    return lines


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--rounds", nargs="*", type=int, default=[1])
    ap.add_argument("--scenarios", nargs="*", default=["A", "B", "hybrid"])
    ap.add_argument("--tail", type=float, default=0.0)
    args = ap.parse_args()

    found = False
    for round_id in args.rounds:
        for scenario in args.scenarios:
            for line in analyse(scenario, round_id, args.tail):
                print(line)
                found = True
        if found:
            print()

    if not found:
        print("nenhuma rodada valida encontrada")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
