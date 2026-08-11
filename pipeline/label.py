#!/usr/bin/env python3
"""Rotulação do ground truth (ataques) na janela de teste.

Lê o arquivo de timestamps dos ataques (JSON) e marca cada amostra da grade
de 15s como anômala (1) se qualquer ataque estiver ativo no intervalo
[amostra - resolution/2, amostra + resolution/2].

Uso:
    python3 pipeline/label.py <test_features.parquet> <timestamps.json> <out.parquet>
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

RESOLUTION = 15


def _epoch_seconds(idx: pd.DatetimeIndex) -> np.ndarray:
    naive = idx.tz_convert(None) if idx.tz is not None else idx
    unit = np.datetime_data(naive.dtype)[0]  # 'ns' | 'us' | 'ms' | 's'
    scale = {"ns": 1e9, "us": 1e6, "ms": 1e3, "s": 1.0}[unit]
    return naive.view("int64").astype("float64") / scale


def label(test_path: str, ts_path: str, out_path: str) -> pd.DataFrame:
    df = pd.read_parquet(test_path)
    with open(ts_path) as f:
        attacks = json.load(f)

    ts = _epoch_seconds(df.index)
    df["label"] = 0
    for att in attacks:
        start = float(att["start"])
        end = float(att["end"])
        # amostra t representa o intervalo [t-7.5, t+7.5] (grade de 15s)
        mask = (ts + RESOLUTION / 2 >= start) & (ts - RESOLUTION / 2 <= end)
        df.loc[mask, "label"] = 1

    df.to_parquet(out_path)
    print(f"[label] {df['label'].sum()} de {len(df)} amostras anômalas "
          f"({100 * df['label'].mean():.1f}%)", flush=True)
    return df


if __name__ == "__main__":
    label(sys.argv[1], sys.argv[2], sys.argv[3])
