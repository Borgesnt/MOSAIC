#!/usr/bin/env python3
"""Reanalisa um cenário a partir da MESMA coleta (janela) de outro cenário.

Por que isso é válido: numa janela com mesh a coleta `hybrid` consulta as 11
features (6 L3/L4 + 5 L7). O cenário B usa só as 5 features L7, e o cenário A
só as 6 L3/L4. Reanalisar os mesmos arquivos `train_raw.parquet`,
`test_raw.parquet` e `timestamps.json` com o subconjunto de features do
destino é matematicamente idêntico a rodar o cenário com baseline e janela
próprias — e é uma comparação *mais controlada*: mesmo tráfego, mesmos
ataques, mesmo instante; muda apenas o conjunto de features e o ensemble.

Diferença em relação a rodar o cenário separado: o baseline e a janela de
teste são compartilhados, logo B e hybrid deixam de ter janelas
independentes. Isso é registrado em metrics.csv (`derived_from`).

Uso:
    python3 ml/derive_scenario.py <src_scenario> <src_round> <dst_scenario> <dst_round>
"""
import argparse
import shutil
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pipeline.fuse import fuse
from pipeline.label import label as apply_labels
from ml.model import AnomalyDetector
from ml.evaluate import evaluate
from ml.run_experiment import CONFIG, EXP, SCEN_FEATS, collect_overhead

SCENS = ("A", "B", "hybrid")


def inherit_integrity(source: Path, target: Path, source_scenario: str, source_round: int) -> None:
    report = source / "integrity.txt"
    if not report.is_file() or report.read_text().splitlines()[:1] != ["APROVADO"]:
        raise RuntimeError(f"[derive] fonte sem integridade aprovada: {report}")
    (target / "integrity.txt").write_text(
        f"APROVADO\nDerivada de {source_scenario}/round{source_round}.\n"
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("src_scenario", choices=SCENS)
    ap.add_argument("src_round", type=int)
    ap.add_argument("dst_scenario", choices=SCENS)
    ap.add_argument("dst_round", type=int)
    ap.add_argument("--no-overhead", action="store_true",
                    help="pula a coleta de overhead (ex.: sem port-forward do Prometheus)")
    args = ap.parse_args()

    sdir = ROOT / "results" / args.src_scenario / f"round{args.src_round}"
    ddir = ROOT / "results" / args.dst_scenario / f"round{args.dst_round}"
    for f in ("train_raw.parquet", "test_raw.parquet", "timestamps.json"):
        if not (sdir / f).exists():
            raise SystemExit(f"[derive] fonte incompleta: {sdir/f} ausente")

    have = set(pd.read_parquet(sdir / "train_raw.parquet").columns)
    missing = [c for c in SCEN_FEATS[args.dst_scenario] if c not in have]
    if missing:
        raise SystemExit(f"[derive] features de {args.dst_scenario} ausentes na coleta de "
                         f"{args.src_scenario}: {missing}")

    ddir.mkdir(parents=True, exist_ok=True)
    inherit_integrity(sdir, ddir, args.src_scenario, args.src_round)
    # timestamps.json e run_config.yaml: o primeiro é lido por ml/report.py para
    # o breakdown por ataque; o segundo registra a configuração efetiva.
    shutil.copy2(sdir / "timestamps.json", ddir / "timestamps.json")
    if (sdir / "run_config.yaml").exists():
        shutil.copy2(sdir / "run_config.yaml", ddir / "run_config.yaml")

    train, test = fuse(args.dst_scenario,
                       str(sdir / "train_raw.parquet"),
                       str(sdir / "test_raw.parquet"),
                       str(ddir))
    labeled = apply_labels(str(ddir / "test_features.parquet"),
                           str(ddir / "timestamps.json"),
                           str(ddir / "labeled.parquet"))

    seed = EXP.get("seed", 42) + args.dst_round
    det = AnomalyDetector(args.dst_scenario, seed=seed).fit(train)
    scores, preds, latency, fit_time = det.predict(test)
    labeled = labeled.copy()
    labeled["score"] = scores
    labeled["pred"] = preds
    labeled["latency_infer"] = latency
    labeled.to_parquet(ddir / "labeled_pred.parquet")

    metrics = evaluate(str(ddir / "labeled_pred.parquet"), str(ddir / "metrics.csv"))
    metrics.update(scenario=args.dst_scenario, round=args.dst_round, seed=seed,
                   fit_time_s=round(fit_time, 3), infer_latency_s=round(latency, 4),
                   derived_from=f"{args.src_scenario}/round{args.src_round}")
    pd.Series(metrics).to_csv(ddir / "metrics.csv", header=True)

    if not args.no_overhead:
        try:
            collect_overhead(args.dst_scenario, ddir / "overhead.csv")
        except Exception as exc:  # noqa: BLE001 - overhead é acessório
            print(f"[derive] overhead não coletado: {exc}", flush=True)

    print(f"[derive] CONCLUÍDO {args.dst_scenario} rodada={args.dst_round} "
          f"derivado de {args.src_scenario}/round{args.src_round} -> {ddir}", flush=True)


if __name__ == "__main__":
    main()
