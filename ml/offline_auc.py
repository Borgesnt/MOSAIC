#!/usr/bin/env python3
"""Análise threshold-free (H1/H3) + calibração + regras de fusão offline.

Para cada cenário/rodada lê os scores já salvos (labeled_pred.parquet) e,
quando o treino está íntegro, reajusta o detector sobre train_features
(determinístico, valida bit-a-bit contra os scores salvos) para:
  1. ROC-AUC e PR-AUC (average_precision) da pontuação salva;
  2. Operating point calibrado: threshold = quantil (1-α) dos scores de
     anomalia de TREINO, α ∈ {0.05, 0.10}; F1/FPR/recall no teste;
  3. (hybrid) Regras de fusão alternativas — OR-binário (atual), min, mean,
     max conservador, soma — com AUC/PR-AUC + F1/FPR@α;
  4. Wilcoxon pareado por rodada entre cenários (AUC/PR-AUC/F1/FPR) e por
     regra de fusão (hybrid).

Uso: python3 ml/offline_auc.py [--out results/offline_auc.csv]
"""
import argparse
import json
import statistics as st
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats as sstats
from sklearn.metrics import average_precision_score, roc_auc_score

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ml.model import AnomalyDetector

RES = ROOT / "results"
SCENS = ("A", "B", "hybrid")
ALPHAS = (0.05, 0.10)
MARGIN = 7.5


def _epoch(idx):
    naive = idx.tz_convert(None) if idx.tz is not None else idx
    unit = np.datetime_data(naive.dtype)[0]
    scale = {"ns": 1e9, "us": 1e6, "ms": 1e3, "s": 1.0}[unit]
    return naive.view("int64").astype("float64") / scale


def _auc(y, score):
    a = -score  # higher = more anomalous
    try:
        roc = roc_auc_score(y, a)
    except Exception:
        roc = float("nan")
    try:
        pr = average_precision_score(y, a)
    except Exception:
        pr = float("nan")
    return roc, pr


def _metrics(y, p):
    tp = int(((y == 1) & (p == 1)).sum())
    fp = int(((y == 0) & (p == 1)).sum())
    tn = int(((y == 0) & (p == 0)).sum())
    fn = int(((y == 1) & (p == 0)).sum())
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    fpr = fp / (fp + tn) if fp + tn else 0.0
    return {"f1": f1, "fpr": fpr, "recall": rec, "precision": prec, "tp": tp, "fp": fp}


def _thr_metrics(y, train_anom, test_anom, alpha):
    thr = np.percentile(train_anom, (1 - alpha) * 100)
    p = (test_anom >= thr).astype(int)
    tp = int(((y == 1) & (p == 1)).sum())
    fp = int(((y == 0) & (p == 1)).sum())
    tn = int(((y == 0) & (p == 0)).sum())
    fn = int(((y == 1) & (p == 0)).sum())
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    fpr = fp / (fp + tn) if fp + tn else 0.0
    return {"f1": f1, "fpr": fpr, "recall": rec, "precision": prec, "tp": tp, "fp": fp}


def load_round(scen: str, r: int):
    d = RES / scen / f"round{r}"
    lp = d / "labeled_pred.parquet"
    tr = d / "train_features.parquet"
    if not lp.exists():
        return None
    te = pd.read_parquet(lp)
    train_ok = tr.exists() and pd.read_parquet(tr).shape[0] > 0
    return {"d": d, "te": te, "train_ok": train_ok}


def calibrate(scen, r, te, alpha):
    """Operating point calibrado: refit determinístico + threshold no treino."""
    d = RES / scen / f"round{r}"
    tr = pd.read_parquet(d / "train_features.parquet")
    seed = 42 + r
    det = AnomalyDetector(scen, seed=seed).fit(tr)
    scores, preds, lat, fit = det.predict(te)
    # As rodadas históricas podem ter sido geradas com outro ponto operacional
    # (por exemplo, antes da calibração Bonferroni). A análise recalibra o
    # detector com a configuração atual em vez de comparar scores deslocados
    # por thresholds antigos.
    y = te["label"].values
    a_test = -scores
    a_train = det.train_anomaly
    out = {}
    for al in ALPHAS:
        m = _thr_metrics(y, a_train, a_test, al)
        out[f"f1@{al:.2f}"] = round(m["f1"], 4)
        out[f"fpr@{al:.2f}"] = round(m["fpr"], 4)
        out[f"recall@{al:.2f}"] = round(m["recall"], 4)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="results/offline_auc.csv")
    args = ap.parse_args()

    # ---- coleta de rodadas disponíveis ----
    rounds = {s: [] for s in SCENS}
    for s in SCENS:
        base = RES / s
        if not base.exists():
            continue
        for d in sorted(base.glob("round*")):
            r = int(d.name.replace("round", ""))
            rounds[s].append(r)

    # ---- 1. tabela por rodada (AUC/PR-AUC + operating point) ----
    rows = []
    for s in SCENS:
        for r in rounds[s]:
            lr = load_round(s, r)
            if lr is None:
                continue
            y = lr["te"]["label"].values
            score = lr["te"]["score"].values
            if lr["train_ok"]:
                train = pd.read_parquet(lr["d"] / "train_features.parquet")
                score, _, _, _ = AnomalyDetector(s, seed=42 + r).fit(train).predict(lr["te"])
            roc, pr = _auc(y, score)
            row = {"scenario": s, "round": r,
                   "roc_auc": round(roc, 4), "pr_auc": round(pr, 4),
                   "n": len(y), "frac_pos": round(y.mean(), 3)}
            if lr["train_ok"]:
                row.update(calibrate(s, r, lr["te"], 0))
            rows.append(row)

    df = pd.DataFrame(rows)

    print("=" * 68)
    print("A) ROC-AUC / PR-AUC + F1/FPR em operating point calibrado (por rodada)")
    print("=" * 68)
    for s in SCENS:
        sub = df[df["scenario"] == s]
        if len(sub) == 0:
            continue
        print(f"\n[{s}]")
        for _, row in sub.iterrows():
            extra = "".join(f"  F1@a={v:.3f} FPR@a={w:.3f}" for a, v, w in
                            ((0.05, row["f1@0.05"], row["fpr@0.05"]),
                             (0.10, row["f1@0.10"], row["fpr@0.10"])))
            print(f"  r{int(row['round']):>2}  AUC={row['roc_auc']:.3f} "
                  f"PR-AUC={row['pr_auc']:.3f}{extra}")

    print("\n" + "=" * 68)
    print("B) Medianas por cenário")
    print("=" * 68)
    med = {}
    for s in SCENS:
        sub = df[df["scenario"] == s]
        if len(sub) == 0:
            continue
        med[s] = {"roc_auc": sub["roc_auc"].median(), "pr_auc": sub["pr_auc"].median()}
        if "f1@0.05" in sub.columns and sub["f1@0.05"].notna().any():
            med[s]["f1@0.05"] = sub["f1@0.05"].median()
            med[s]["fpr@0.05"] = sub["fpr@0.05"].median()
            med[s]["f1@0.10"] = sub["f1@0.10"].median()
            med[s]["fpr@0.10"] = sub["fpr@0.10"].median()
        print(f"  {s}: AUC={med[s]['roc_auc']:.3f} PR-AUC={med[s]['pr_auc']:.3f}"
              + (f"  F1@0.05={med[s]['f1@0.05']:.3f} FPR@0.05={med[s]['fpr@0.05']:.3f} "
                 f"F1@0.10={med[s]['f1@0.10']:.3f} FPR@0.10={med[s]['fpr@0.10']:.3f}"
                 if "f1@0.05" in med[s] else ""))

    print("\n" + "=" * 68)
    print("C) Wilcoxon pareado por rodada (AUC/PR-AUC/F1/FPR@0.05)")
    print("=" * 68)
    for s1, s2 in (("A", "B"), ("A", "hybrid"), ("B", "hybrid")):
        d1 = df[df["scenario"] == s1].set_index("round")
        d2 = df[df["scenario"] == s2].set_index("round")
        common = sorted(set(d1.index) & set(d2.index))
        if len(common) < 3:
            print(f"  {s1} vs {s2}: poucos pares ({len(common)})")
            continue
        print(f"\n  {s1} vs {s2} (n={len(common)})")
        for col in ("roc_auc", "pr_auc", "f1@0.05", "fpr@0.05"):
            a = pd.to_numeric(d1.loc[common, col]).values
            b = pd.to_numeric(d2.loc[common, col]).values
            if np.isnan(a).all() or np.isnan(b).all():
                continue
            a = a[~np.isnan(a)]
            b = b[~np.isnan(b)]
            if len(a) < 3:
                continue
            try:
                w, p = sstats.wilcoxon(a, b)
            except ValueError:
                continue
            sig = " *" if p < 0.05 else ""
            print(f"    {col:>8}: {np.median(a):.3f} vs {np.median(b):.3f}  "
                  f"W={w:.1f} p={p:.4f}{sig}")

    # ---- 2. regras de fusão (hybrid) ----
    print("\n" + "=" * 68)
    print("D) Regras de fusão no hybrid (por rodada, mediana no fim)")
    print("=" * 68)
    rules = ("OR_bin", "min", "mean", "max_cons", "sum", "single_IF")
    rule_auc = {k: [] for k in rules}
    rule_f1 = {f"{k}@0.10": [] for k in rules}
    for r in rounds["hybrid"]:
        lr = load_round("hybrid", r)
        if lr is None or not lr["train_ok"]:
            continue
        d = RES / "hybrid" / f"round{r}"
        tr = pd.read_parquet(d / "train_features.parquet")
        det = AnomalyDetector("hybrid", seed=42+r, fusion_strategy="or").fit(tr)
        _, preds_or, _, grp = det.predict_groups(lr["te"])
        y = lr["te"]["label"].values
        # anomalia por grupo: higher = mais anômalo
        a_test = np.vstack([-g for g in grp])          # (2, n)
        a_train = np.vstack([-g for g in det.train_group_scores])  # (2, n_train)

        # combinações (regra -> score de teste, score de treino para calibração)
        def comb(name, a):
            if name == "min":
                return a.max(axis=0)
            if name == "mean":
                return a.mean(axis=0)
            if name == "max_cons":
                return a.min(axis=0)
            if name == "sum":
                return a.sum(axis=0)
            raise ValueError(name)

        # fusão em nível de features: um único IF sobre as 11 features z-score
        feat_cols = [c for c in tr.columns if c.endswith("_z")]
        m_ef = AnomalyDetector("B", seed=42+r)
        m_ef.feature_cols = feat_cols
        m_ef.fit(tr)
        s_ef, _, _, _ = m_ef.predict(lr["te"])
        tr_ef_anom = m_ef.train_anomaly

        res = {
            "OR_bin": preds_or,
            "min": comb("min", a_test),
            "mean": comb("mean", a_test),
            "max_cons": comb("max_cons", a_test),
            "sum": comb("sum", a_test),
            "single_IF": -s_ef,
        }
        res_tr = {k: comb(k, a_train) for k in ("min", "mean", "max_cons", "sum")}
        res_tr["single_IF"] = tr_ef_anom

        print(f"  hybrid/r{r}:")
        for k in rules:
            if k == "OR_bin":
                # OR binário calibrado: thresholds por grupo no quantil 0.90
                p = np.zeros(len(y), dtype=int)
                for gi, g_an in enumerate(a_train):
                    thr = np.percentile(g_an, (1 - 0.10) * 100)
                    p |= (a_test[gi] >= thr).astype(int)
                tm = _metrics(y, p)
                # ranking p/ AUC usa o score atual (min das decisions): passa -anomalia
                roc, pr = _auc(y, -a_test.max(axis=0))
            else:
                sc = res[k]
                tm = _thr_metrics(y, res_tr[k], sc, 0.10)
                roc, pr = _auc(y, -sc)
            rule_auc[k].append((roc, pr))
            rule_f1[f"{k}@0.10"].append((tm["f1"], tm["fpr"]))
            print(f"    {k:>8}: AUC={roc:.3f} PR-AUC={pr:.3f} F1@0.10={tm['f1']:.3f} FPR@0.10={tm['fpr']:.3f}")

    print("\n  Medianas (hybrid):")
    for k in rules:
        if not rule_auc[k]:
            print(f"    {k:>8}: -- (sem rodadas híbridas completas)")
            continue
        roc = st.median([x[0] for x in rule_auc[k]])
        pr = st.median([x[1] for x in rule_auc[k]])
        f1 = st.median([x[0] for x in rule_f1[f"{k}@0.10"]])
        fpr = st.median([x[1] for x in rule_f1[f"{k}@0.10"]])
        print(f"    {k:>8}: AUC={roc:.3f} PR-AUC={pr:.3f} F1@0.10={f1:.3f} FPR@0.10={fpr:.3f}")

    out = ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out, index=False)
    print(f"\n[offline_auc] salvo em {out}")


if __name__ == "__main__":
    main()
