#!/usr/bin/env python3
"""Validação por ataque: correlação detecção x janela + pico |z| por feature.

Para cada técnica no timestamps.json, conta amostras pred=1 dentro da janela
(mesma regra do label: [start-7.5, end+7.5]) e o pico de |z| de cada feature
dentro da janela. Externo = pred=1 fora de qualquer janela (FPs).

Uso:
    python3 ml/validate_attacks.py <results/scenario/roundN>
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

RES = 15


def main():
    d = Path(sys.argv[1])
    df = pd.read_parquet(d / "labeled_pred.parquet")
    ts = json.loads((d / "timestamps.json").read_text())
    idx = df.index
    naive = idx.tz_convert(None) if idx.tz is not None else idx
    unit = np.datetime_data(naive.dtype)[0]
    scale = {"ns": 1e9, "us": 1e6, "ms": 1e3, "s": 1.0}[unit]
    t = naive.view("int64").astype("float64") / scale

    pred = df["pred"].values
    zcols = [c for c in df.columns if c.endswith("_z")]

    inside = np.zeros(len(df), dtype=bool)
    print(f"{'tecnica':<14} {'n_jan':>5} {'det_in':>6} {'recall':>7} {'det_out':>7}")
    for att in ts:
        s, e = float(att["start"]), float(att["end"])
        mask = (t + RES / 2 >= s) & (t - RES / 2 <= e)
        inside |= mask
        det = int((mask & (pred == 1)).sum())
        n = int(mask.sum())
        print(f"{att['technique']:<14} {n:>5} {det:>6} {det / n if n else 0:>7.3f} {'':>7}")

    det_out = int((~inside & (pred == 1)).sum())
    print(f"{'FORA de janela (FP)':<14} {'':>5} {'':>6} {'':>7} {det_out:>7}")

    print(f"\nPico |z| por feature dentro de cada janela:")
    hdr = f"{'tecnica':<14}"
    for c in zcols:
        hdr += f" {c[:-2]:>12}"
    print(hdr)
    for att in ts:
        s, e = float(att["start"]), float(att["end"])
        mask = (t + RES / 2 >= s) & (t - RES / 2 <= e)
        line = f"{att['technique']:<14}"
        for c in zcols:
            z = np.abs(df.loc[mask, c].values)
            line += f" {np.nanmax(z) if z.size else 0:>12.1f}"
        print(line)


if __name__ == "__main__":
    main()
