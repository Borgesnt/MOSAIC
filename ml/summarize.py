#!/usr/bin/env python3
"""Resumo consolidado dos experimentos (métricas por cenário/rodada).

Uso: python3 ml/summarize.py [--out results/summary.csv]
"""
import argparse
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="results/summary.csv")
    args = ap.parse_args()

    rows = []
    for scen in ("A", "B", "hybrid"):
        base = ROOT / "results" / scen
        if not base.exists():
            continue
        for d in sorted(base.glob("round*")):
            m = d / "metrics.csv"
            if not m.exists():
                continue
            r = pd.read_csv(m).iloc[0]
            r = r.rename({"Unnamed: 0": "metric"}).to_dict()
            rows.append(r)

    if not rows:
        print("[summarize] nenhuma rodada encontrada", file=sys.stderr)
        return

    df = pd.DataFrame(rows)
    out = ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out, index=False)

    print("\n=== Resumo MOSAIC ===\n")
    for scen in ("A", "B", "hybrid"):
        sub = df[df["scenario"] == scen]
        if len(sub) == 0:
            continue
        print(f"Cenário {scen} (n={len(sub)} rodadas):")
        for col in ("f1", "fpr", "precision", "recall"):
            if col in sub.columns:
                s = pd.to_numeric(sub[col], errors="coerce")
                print(f"  {col:>10}: média={s.mean():.4f} mediana={s.median():.4f} "
                      f"std={s.std():.4f} [{' '.join(f'{v:.3f}' for v in s.values)}]")
    print(f"\n[summarize] salvo em {out}", flush=True)


if __name__ == "__main__":
    main()
