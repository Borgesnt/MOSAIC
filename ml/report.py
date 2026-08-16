#!/usr/bin/env python3
"""Relatório consolidado dos 3 cenários (A/B/hybrid).

Lê results/<cenario>/round*/ (metrics.csv + labeled_pred.parquet + timestamps.json)
e imprime:
  1. Tabela F1/P/R/FPR por cenário x rodada + mediana
  2. Recall por ataque (nmap/http_enum/stealth_l7) por cenário
  3. Pico |z| por ataque (força de sinal / pontos cegos)
  4. Wilcoxon pareado (F1 e FPR): A vs B, A vs H, B vs H
"""
import json
import statistics as st
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

ROOT = Path(__file__).resolve().parent.parent
RES = ROOT / "results"
SCENS = ("A", "B", "hybrid")
ATTACKS = ("nmap", "http_enum", "stealth_l7")
MARGIN = 7.5


def _t_epoch(idx: pd.DatetimeIndex) -> np.ndarray:
    naive = idx.tz_convert(None)
    unit = np.datetime_data(naive.dtype)[0]
    scale = {"ns": 1e9, "us": 1e6, "ms": 1e3, "s": 1.0}[unit]
    return naive.view("int64").astype("float64") / scale


def load_round(scen: str, d: Path):
    m = d / "metrics.csv"
    if not m.exists():
        return None
    te = pd.read_parquet(d / "labeled_pred.parquet")
    ts = json.loads((d / "timestamps.json").read_text())
    s = pd.read_csv(m, index_col=0).iloc[:, 0]
    s = pd.to_numeric(s, errors="coerce")
    return {"metrics": s, "te": te, "ts": ts}


def attack_breakdown(te: pd.DataFrame, ts: list) -> tuple[dict, int, int]:
    t = _t_epoch(te.index)
    preds = te["pred"].values
    inside = np.zeros(len(te), dtype=bool)
    per = {}
    for att in ts:
        s, e = att["start"], att["end"]
        m = (t + MARGIN >= s) & (t - MARGIN <= e)
        inside |= m
        per[att["technique"]] = (int((m & (preds == 1)).sum()), int(m.sum()))
    fp = int((~inside & (preds == 1)).sum())
    return per, fp, int((inside & (preds == 1)).sum())


def peakz(te: pd.DataFrame, ts: list) -> dict:
    t = _t_epoch(te.index)
    zcols = [c for c in te.columns if c.endswith("_z")]
    out = {}
    for att in ts:
        s, e = att["start"], att["end"]
        m = (t + MARGIN >= s) & (t - MARGIN <= e)
        if m.sum() == 0:
            out[att["technique"]] = {}
            continue
        row = te.loc[m, zcols].abs().max()
        out[att["technique"]] = dict(
            (k.replace("_z", ""), round(v, 1)) for k, v in row.nlargest(2).items()
        )
    return out


def round_dirs(scen: str) -> list[Path]:
    base = RES / scen
    if not base.exists():
        return []
    return sorted(base.glob("round*"), key=lambda d: int(d.name.replace("round", "")))


def main() -> None:
    print("=" * 62)
    print("1) F1 / P / R / FPR por rodada (mediana em destaque)")
    print("=" * 62)
    f1_med, fpr_med = {}, {}
    for scen in SCENS:
        rows = []
        for d in round_dirs(scen):
            lr = load_round(scen, d)
            if lr is None:
                continue
            r = int(d.name.replace("round", ""))
            s = lr["metrics"]
            rows.append((r, s["f1"], s["precision"], s["recall"], s["fpr"],
                         int(s["tp"]), int(s["fp"])))
        if not rows:
            continue
        print(f"\n[{scen}]")
        for r, f1, p, rec, fpr, tp, fp in rows:
            print(f"  r{r}: F1={f1:.3f} P={p:.3f} R={rec:.3f} FPR={fpr:.3f} TP={tp} FP={fp}")
        med = lambda v: st.median([x[v] for x in rows])
        f1_med[scen] = med(1)
        fpr_med[scen] = med(4)
        print(f"  mediana: F1={f1_med[scen]:.3f}  P={med(2):.3f}  R={med(3):.3f}  "
              f"FPR={fpr_med[scen]:.3f}")

    print("\n" + "=" * 62)
    print("2) Recall por ataque (TP/amostras no ataque, soma das rodadas)")
    print("=" * 62)
    for scen in SCENS:
        sums = {a: [0, 0] for a in ATTACKS}
        for d in round_dirs(scen):
            lr = load_round(scen, d)
            if lr is None:
                continue
            per, _, _ = attack_breakdown(lr["te"], lr["ts"])
            for a in ATTACKS:
                if a in per:
                    sums[a][0] += per[a][0]
                    sums[a][1] += per[a][1]
        line = f"\n[{scen}]"
        for a in ATTACKS:
            tp, n = sums[a]
            line += f"  {a}={tp}/{n} ({tp / n:.0%})" if n else f"  {a}=--"
        print(line)

    print("\n" + "=" * 62)
    print("3) Pico |z| por ataque (mediana das rodadas; força de sinal)")
    print("=" * 62)
    for scen in SCENS:
        agg = {a: [] for a in ATTACKS}
        for d in round_dirs(scen):
            lr = load_round(scen, d)
            if lr is None:
                continue
            for a, zs in peakz(lr["te"], lr["ts"]).items():
                agg[a].append(zs)
        print(f"\n[{scen}]")
        for a in ATTACKS:
            if not agg[a]:
                continue
            keys = sorted({k for zs in agg[a] for k in zs})
            top = {}
            for k in keys:
                vals = [zs[k] for zs in agg[a] if k in zs]
                if vals:
                    top[k] = round(st.median(vals), 1)
            print(f"  {a:12s} {top}")

    print("\n" + "=" * 62)
    print("4) Wilcoxon pareado (F1 e FPR), emparelhado por rodada")
    print("=" * 62)
    pairs = [("A", "B"), ("A", "hybrid"), ("B", "hybrid")]
    for m, name in (("f1", "F1"), ("fpr", "FPR")):
        print(f"\n  [{name}]")
        for x, y in pairs:
            xv, yv = [], []
            xmap = {int(d.name.replace("round", "")): d for d in round_dirs(x)}
            ymap = {int(d.name.replace("round", "")): d for d in round_dirs(y)}
            for r in sorted(set(xmap) & set(ymap)):
                lx, ly = load_round(x, xmap[r]), load_round(y, ymap[r])
                if lx and ly:
                    xv.append(float(lx["metrics"][m]))
                    yv.append(float(ly["metrics"][m]))
            if len(xv) < 3:
                print(f"    {x} vs {y}: dados insuficientes ({len(xv)} pares)")
                continue
            stat, p = stats.wilcoxon(xv, yv, zero_method="wilcox")
            medx, medy = st.median(xv), st.median(yv)
            sig = " *" if p < 0.05 else ""
            print(f"    {x} vs {y}: {medx:.3f} vs {medy:.3f}  W={stat:.1f} p={p:.3f}{sig}")


if __name__ == "__main__":
    main()
