#!/usr/bin/env python3
"""Gera gráficos por rodada: features z + escore de anomalia + ground truth.

Uso: python3 ml/plot.py <scenario> <round>
"""
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent


def main():
    scen, rnd = sys.argv[1], sys.argv[2]
    d = ROOT / "results" / scen / f"round{rnd}"
    df = pd.read_parquet(d / "labeled_pred.parquet")

    feat_cols = [c for c in df.columns if c.endswith("_z")]
    n_feat = len(feat_cols)
    fig, axes = plt.subplots(n_feat + 2, 1, figsize=(14, 2.2 * (n_feat + 2)),
                             sharex=True)
    t = np.arange(len(df))

    for ax, c in zip(axes, feat_cols):
        ax.plot(t, df[c], lw=0.8)
        ax.set_ylabel(c.replace("_z", ""), fontsize=7)
        ax.grid(alpha=0.3)

    ax = axes[n_feat]
    ax.plot(t, df["score"], color="tab:blue", lw=1)
    ax.fill_between(t, df["score"], alpha=0.2, color="tab:blue")
    ax.set_ylabel("score (IF)", fontsize=8)
    ax.grid(alpha=0.3)

    ax = axes[n_feat + 1]
    ax.plot(t, df["pred"], label="predição", color="tab:red", drawstyle="steps-post")
    ax.fill_between(t, 0.5, df["label"], where=df["label"] == 1,
                    color="tab:green", alpha=0.35, label="ground truth (ataque)")
    ax.set_ylim(-0.1, 1.1)
    ax.set_yticks([0, 1])
    ax.legend(fontsize=8, loc="upper right")
    ax.set_xlabel(f"amostras (grade 15s) - cenário {scen} rodada {rnd}")

    out = d / "plot.png"
    fig.tight_layout()
    fig.savefig(out, dpi=110)
    print(f"[plot] salvo {out}", flush=True)


if __name__ == "__main__":
    main()
