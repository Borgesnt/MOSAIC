#!/usr/bin/env python3
"""Testes estatísticos Wilcoxon signed-rank (H1/H3 do TCC).

Compara F1 e FPR entre cenários (A vs B, A vs Híbrido, B vs Híbrido),
emparelhados por rodada. Input: results/<cenario>/round*/metrics.csv.

Uso: python3 ml/wilcoxon.py [--out results/wilcoxon.csv]
"""
import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

ROOT = Path(__file__).resolve().parent.parent
METRIC = "f1"


def load_rounds(scenario: str) -> pd.DataFrame:
    rows = []
    base = ROOT / "results" / scenario
    if not base.exists():
        return pd.DataFrame()
    for d in sorted(base.glob("round*")):
        m = d / "metrics.csv"
        if m.exists():
            rows.append(pd.read_csv(m).iloc[0])
    if rows:
        df = pd.DataFrame(rows)
        df["round"] = [int(d.name.replace("round", "")) for d in sorted(base.glob("round*")) if (d / "metrics.csv").exists()]
        return df
    return pd.DataFrame()


def wilcoxon_pair(a: np.ndarray, b: np.ndarray, label: str):
    n = min(len(a), len(b))
    a, b = a[:n], b[:n]
    if n < 2:
        return None
    try:
        stat, p = stats.wilcoxon(a, b)
        # direção: primeiro cenario > segundo?
        med = np.median(a - b)
    except ValueError:
        return None
    return {
        "comparacao": label,
        "n_rodadas": n,
        "mediana_dif": round(float(med), 4),
        "statistic": round(float(stat), 4),
        "p_value": round(float(p), 5),
        "significativo_005": bool(p < 0.05),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="results/wilcoxon.csv")
    ap.add_argument("--metric", choices=["f1", "fpr"], default="f1")
    args = ap.parse_args()

    data = {s: load_rounds(s) for s in ("A", "B", "hybrid")}
    for s, df in data.items():
        if len(df) == 0:
            print(f"[wilcoxon] AVISO: cenário {s} sem rodadas", file=sys.stderr)

    out_rows = []
    for a, b, lbl in [("A", "B", "A vs B"),
                      ("A", "hybrid", "A vs Hybrid"),
                      ("B", "hybrid", "B vs Hybrid")]:
        if a in data and b in data and len(data[a]) and len(data[b]):
            r = wilcoxon_pair(data[a][args.metric].values,
                              data[b][args.metric].values, lbl)
            if r:
                r["metrica"] = args.metric
                out_rows.append(r)
                print(f"[wilcoxon] {lbl} ({args.metric}): "
                      f"W={r['statistic']} p={r['p_value']} "
                      f"signif={r['significativo_005']} "
                      f"mediana_dif={r['mediana_dif']}", flush=True)

    if out_rows:
        df = pd.DataFrame(out_rows)
        out = ROOT / args.out
        out.parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(out, index=False)
        print(f"[wilcoxon] salvo em {out}", flush=True)


if __name__ == "__main__":
    main()
