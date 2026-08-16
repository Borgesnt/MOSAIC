#!/usr/bin/env python3
"""Coleta de telemetria do Prometheus.

Consulta /api/v1/query_range para cada feature (expressão PromQL) e produz
um DataFrame indexado por tempo (epoch s) com uma coluna por feature.
A janela de fusão de 60s e a resolução de 15s são definidas pelo rate[1m]
e pelo step do query_range.

Uso:
    python3 pipeline/collect.py <scenario> <start_epoch> <end_epoch> <out.parquet>
"""
import json
import sys
import time
from pathlib import Path

import pandas as pd
import requests
import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG = yaml.safe_load((ROOT / "pipeline" / "config.yaml").read_text())

FEATURES = CONFIG["features"]
RESOLUTION = CONFIG["experiment"]["resolution"]


def query_range(base_url, expr, start, end, step=RESOLUTION, retries=4):
    url = f"{base_url}/api/v1/query_range"
    last_exc = None
    for attempt in range(retries):
        try:
            resp = requests.get(
                url,
                params={"query": expr, "start": start, "end": end, "step": step},
                timeout=60,
            )
            resp.raise_for_status()
            data = resp.json()["data"]["result"]
            if not data:
                return {}
            series = {}
            for s in data:
                for ts, val in s["values"]:
                    v = float(val)
                    series.setdefault(int(ts), 0.0)
                    series[int(ts)] += v
            return series
        except Exception as exc:
            last_exc = exc
            print(f"[collect] retry {attempt + 1}/{retries} ({type(exc).__name__}: {exc})", flush=True)
            time.sleep(2 * (attempt + 1))
    raise last_exc


def collect(scenario: str, start: float, end: float, out: str):
    cfg = CONFIG["scenarios"][scenario]
    base = cfg["prometheus"]
    feats = cfg["features"]

    rows = {}
    for fname in feats:
        expr = FEATURES[fname]
        print(f"[collect] {fname}: {expr}", flush=True)
        try:
            rows[fname] = query_range(base, expr, start, end)
        except Exception as exc:
            print(f"[collect] ERRO em {fname}: {exc}", flush=True)
            rows[fname] = {}

    df = pd.DataFrame(rows, dtype="float64")
    df.index.name = "time"
    df.index = pd.to_datetime(df.index, unit="s", utc=True)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out)
    print(f"[collect] salvo: {out} ({df.shape[0]} amostras x {df.shape[1]} feats)", flush=True)
    return df


if __name__ == "__main__":
    scen, t0, t1, outf = sys.argv[1], float(sys.argv[2]), float(sys.argv[3]), sys.argv[4]
    collect(scen, t0, t1, outf)
