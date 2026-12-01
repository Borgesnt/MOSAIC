#!/usr/bin/env python3
"""Métricas de avaliação da detecção (H1/H3) + overhead (H2).

A partir do parquet com label real e predição, calcula:
  TP, FP, TN, FN, precisão, recall, F1, FPR, acurácia, e latência P95
  da inferência (registrada no run_experiment).

Uso:
    python3 ml/evaluate.py <labeled.parquet> <out.csv>
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd


def evaluate(labeled_path: str, out_path: str) -> dict:
    df = pd.read_parquet(labeled_path)
    y = df["label"].values
    p = df["pred"].values

    tp = int(((y == 1) & (p == 1)).sum())
    fp = int(((y == 0) & (p == 1)).sum())
    tn = int(((y == 0) & (p == 0)).sum())
    fn = int(((y == 1) & (p == 0)).sum())

    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    fpr = fp / (fp + tn) if fp + tn else 0.0
    acc = (tp + tn) / (tp + tn + fp + fn) if len(y) else 0.0

    rows = {
        "n": len(y),
        "n_anomalias": int(y.sum()),
        "n_pred_anomalias": int(p.sum()),
        "tp": tp, "fp": fp, "tn": tn, "fn": fn,
        "precision": round(prec, 4),
        "recall": round(rec, 4),
        "f1": round(f1, 4),
        "fpr": round(fpr, 4),
        "accuracy": round(acc, 4),
    }
    if "latency_infer" in df.columns:
        rows["latency_infer_p95_ms"] = round(float(np.nanpercentile(df["latency_infer"], 95) * 1000), 2)

    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    pd.Series(rows).to_csv(out_path, header=True)
    print(f"[evaluate] F1={f1:.3f} FPR={fpr:.3f} P={prec:.3f} R={rec:.3f} "
          f"TP={tp} FP={fp} TN={tn} FN={fn}", flush=True)
    return rows


if __name__ == "__main__":
    evaluate(sys.argv[1], sys.argv[2])
