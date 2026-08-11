#!/usr/bin/env python3
"""Fusão das features (L3/L4 + L7) na grade temporal única.

O alinhamento já é feito pelo Prometheus (query_range com step=15s e
rate[1m] = janela de fusão de 60s). Este módulo faz a pós-limpeza:
  - remove amostras iniciais sem lookback completo (NaN),
  - forward-fill de lacunas curtas,
  - padronização das features (z-score) opcional.

Uso:
    python3 pipeline/fuse.py <scenario> <train.parquet> <test.parquet> <out_dir>
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG = yaml.safe_load((ROOT / "pipeline" / "config.yaml").read_text())


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    # remove as ~4 primeiras linhas (lookback de 60s do rate[1m] inexistente)
    df = df.dropna(how="any")
    return df


def fuse(scenario: str, train_path: str, test_path: str, out_dir: str,
         standardize: bool = True):
    train = _clean(pd.read_parquet(train_path))
    test = _clean(pd.read_parquet(test_path))

    feats = CONFIG["scenarios"][scenario]["features"]

    if standardize:
        mu, sd = train[feats].mean(), train[feats].std().replace(0, 1.0)
        train_s = (train[feats] - mu) / sd
        test_s = (test[feats] - mu) / sd
        train_s.columns = [f"{c}_z" for c in train_s.columns]
        test_s.columns = [f"{c}_z" for c in test_s.columns]
        train = pd.concat([train[feats], train_s], axis=1)
        test = pd.concat([test[feats], test_s], axis=1)

    Path(out_dir).mkdir(parents=True, exist_ok=True)
    train.to_parquet(f"{out_dir}/train_features.parquet")
    test.to_parquet(f"{out_dir}/test_features.parquet")
    print(f"[fuse] train={train.shape}, test={test.shape}", flush=True)
    return train, test


if __name__ == "__main__":
    fuse(sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4])
