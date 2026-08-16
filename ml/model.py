#!/usr/bin/env python3
"""Modelo de detecção de anomalias: IsolationForest (single ou ensemble).

Cenários A (eBPF) e B (mesh): um único IsolationForest sobre as features
z-score do cenário, com threshold = quantil (contamination) dos scores de
treino (mesma calibração do ensemble, para comparação justa entre cenários).

Cenário hybrid: ensemble de dois IsolationForest independentes — um sobre
as features L3/L4 (eBPF) e outro sobre as features L7 (mesh), conforme
`scenarios.hybrid.ensemble` no config. Um ponto é anomalia se QUALQUER
sub-modelo o marcar (OR), com threshold por sub-modelo = quantil
(contamination) dos scores de treino. O score combinado é o mínimo entre
os scores dos sub-modelos (o plano mais "anômalo").

Retorna predições binárias (1=anomalia) e escores de anomalia.
"""
import numpy as np
from sklearn.ensemble import IsolationForest

from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG = yaml.safe_load((ROOT / "pipeline" / "config.yaml").read_text())


def _make_if(cfg: dict) -> IsolationForest:
    return IsolationForest(
        n_estimators=cfg["model"]["n_estimators"],
        max_features=cfg["model"]["max_features"],
        contamination=cfg["contamination"],
        random_state=cfg["model"]["random_state"],
        n_jobs=-1,
    )


class AnomalyDetector:
    def __init__(self, scenario: str, config: dict | None = None):
        self.scenario = scenario
        self.cfg = config or CONFIG["experiment"]
        feats = CONFIG["scenarios"][scenario]["features"]
        self.feature_cols = [f"{c}_z" for c in feats]
        ens = CONFIG["scenarios"][scenario].get("ensemble")
        self.groups = []
        if ens:
            for sub in ens:
                sub_feats = CONFIG["scenarios"][sub]["features"]
                self.groups.append([f"{c}_z" for c in sub_feats])
        self.models: list[IsolationForest] = []
        self._thresholds: list[float] = []
        self._fit_time = None

    def fit(self, X_train):
        import time
        t0 = time.perf_counter()
        if self.groups:
            for group in self.groups:
                model = _make_if(self.cfg)
                model.fit(X_train[group].values)
                scores = model.decision_function(X_train[group].values)
                thr = np.percentile(scores, self.cfg["contamination"] * 100)
                self.models.append(model)
                self._thresholds.append(float(thr))
        else:
            model = _make_if(self.cfg).fit(X_train[self.feature_cols].values)
            scores = model.decision_function(X_train[self.feature_cols].values)
            self.models.append(model)
            self._thresholds.append(float(np.percentile(scores, self.cfg["contamination"] * 100)))
        self._fit_time = time.perf_counter() - t0
        return self

    def predict(self, X_test):
        """Retorna (scores, predicoes) - predicao 1 = anomalia."""
        import time
        t0 = time.perf_counter()
        if self.groups:
            scores = np.full(len(X_test), np.inf)
            preds = np.zeros(len(X_test), dtype=int)
            for model, group, thr in zip(self.models, self.groups, self._thresholds):
                s = model.decision_function(X_test[group].values)
                scores = np.minimum(scores, s)
                preds |= (s < thr).astype(int)
        else:
            vals = X_test[self.feature_cols].values
            scores = self.models[0].decision_function(vals)
            preds = (scores < self._thresholds[0]).astype(int)
        latency = time.perf_counter() - t0
        return scores, preds, latency, self._fit_time


if __name__ == "__main__":
    import sys
    import pandas as pd

    scen = sys.argv[1]
    train_f, test_f = sys.argv[2], sys.argv[3]
    train = pd.read_parquet(train_f)
    test = pd.read_parquet(test_f)
    det = AnomalyDetector(scen).fit(train)
    scores, preds, latency, fit_time = det.predict(test)
    test = test.copy()
    test["score"] = scores
    test["pred"] = preds
    test.to_parquet(sys.argv[4])
    print(f"[model] fit={fit_time:.2f}s inferência={latency:.3f}s "
          f"anomalias={preds.sum()} ({100 * preds.mean():.1f}%)")
