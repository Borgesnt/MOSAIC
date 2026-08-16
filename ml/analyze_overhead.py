#!/usr/bin/env python3
"""Análise de overhead (H2): CPU/RAM dos componentes de observabilidade + latência.

Lê results/<cenario>/round*/overhead.csv (query instantânea do cAdvisor ao
final do teste) e test_raw.parquet/train_raw.parquet (para a latência P95 de
requisição: no mesh a feature `p95` = histogram_quantile do
istio_request_duration_milliseconds; no cenário A não há proxy -> N/A).

Imprime, por cenário e rodada:
  1. mem/cpu dos componentes (prometheus, cilium, istiod, sidecars, total);
  2. latência P95 de requisição no baseline (train) e na janela de teste;

Uso: python3 ml/analyze_overhead.py [--out results/overhead_summary.csv]
"""
import argparse
import statistics as st
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
RES = ROOT / "results"
SCENS = ("A", "B", "hybrid")

COMPONENTS = {
    "mem_prometheus_bytes": "prometheus_mem",
    "cpu_prometheus_core": "prometheus_cpu",
    "mem_cilium_bytes": "cilium_mem",
    "cpu_cilium_core": "cilium_cpu",
    "mem_cilium_operator_bytes": "cilium_operator_mem",
    "cpu_cilium_operator_core": "cilium_operator_cpu",
    "mem_istiod_bytes": "istiod_mem",
    "cpu_istiod_core": "istiod_cpu",
    "mem_sidecars_bytes": "sidecars_mem",
    "cpu_sidecars_core": "sidecars_cpu",
    "total_mem_bytes": "total_mem",
    "total_cpu_core": "total_cpu",
}


def load_overhead(scen: str, r: int):
    f = RES / scen / f"round{r}" / "overhead.csv"
    if not f.exists():
        return {}
    s = pd.read_csv(f, index_col=0).iloc[:, 0]
    s = pd.to_numeric(s, errors="coerce")
    return {COMPONENTS.get(k, k): (float(v) if not np.isnan(v) else None)
            for k, v in s.items()}


def p95_latency(scen: str, r: int):
    """Latência P95 de requisição (ms) via feature `p95` (mesh). A -> N/A."""
    out = {"baseline_p95_ms": None, "test_p95_ms": None}
    if scen == "A":
        return out
    for key, fname in (("baseline_p95_ms", "train_raw.parquet"),
                       ("test_p95_ms", "test_raw.parquet")):
        f = RES / scen / f"round{r}" / fname
        if not f.exists():
            continue
        try:
            df = pd.read_parquet(f)
        except Exception:
            continue
        if "p95" not in df.columns:
            continue
        v = df["p95"].dropna()
        if len(v):
            out[key] = round(float(np.nanmedian(v)), 3)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="results/overhead_summary.csv")
    args = ap.parse_args()

    rows = []
    for s in SCENS:
        base = RES / s
        if not base.exists():
            continue
        for d in sorted(base.glob("round*")):
            r = int(d.name.replace("round", ""))
            oh = load_overhead(s, r)
            lat = p95_latency(s, r)
            if not oh and lat["baseline_p95_ms"] is None:
                continue
            row = {"scenario": s, "round": r, **oh, **lat}
            rows.append(row)

    df = pd.DataFrame(rows)

    print("=" * 74)
    print("H2) Overhead de observabilidade: mediana por cenário (rodadas)")
    print("=" * 74)
    cols = [c for c in df.columns if c not in ("scenario", "round")]
    for s in SCENS:
        sub = df[df["scenario"] == s]
        if len(sub) == 0:
            continue
        print(f"\n[{s}] n={len(sub)}")
        for c in cols:
            vals = pd.to_numeric(sub[c], errors="coerce").dropna()
            if len(vals) == 0:
                print(f"  {c:>22}: --")
                continue
            unit = "MB" if c.endswith("_mem") else ("ms" if c.endswith("ms") else "cores")
            scale = 1e-6 if c.endswith("_mem") else 1.0
            print(f"  {c:>22}: mediana={st.median(vals) * scale:.3f} {unit} "
                  f"(min={vals.min() * scale:.3f}, max={vals.max() * scale:.3f})")

    out = ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out, index=False)
    print(f"\n[overhead] salvo em {out}")


if __name__ == "__main__":
    main()
