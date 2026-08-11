#!/usr/bin/env python3
"""Modelo de detecção de anomalias: IsolationForest.

Treina no baseline (janela de treino) e pontua a janela de teste.
Retorna predições binárias (1=anomalia) e escores de anomalia.
"""
import numpy as np
from sklearn.ensemble import IsolationForest

from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG = yaml.safe_load((ROOT / "pipeline" / "config.yaml").read_text())


class AnomalyDetector:
    def __init__(self, scenario: str, config: dict | None = None):
        self.scenario = scenario
        self.cfg = config or CONFIG["experiment"]
        feats = CONFIG["scenarios"][scenario]["features"]
        self.feature_cols = [f"{c}_z" for c in feats]
        self.model = IsolationForest(
            n_estimators=self.cfg["model"]["n_estimators"],
            max_features=self.cfg["model"]["max_features"],
            contamination=self.cfg["contamination"],
            random_state=self.cfg["model"]["random_state"],
            n_jobs=-1,
        )
        self._fit_time = None

    def fit(self, X_train):
        import time
        t0 = time.perf_counter()
        self.model.fit(X_train[self.feature_cols].values)
        self._fit_time = time.perf_counter() - t0
        return self

    def predict(self, X_test):
        """Retorna (scores, predicoes) - predicao 1 = anomalia."""
        import time
        vals = X_test[self.feature_cols].values
        t0 = time.perf_counter()
        scores = self.model.decision_function(vals)
        preds = self.model.predict(vals)
        latency = time.perf_counter() - t0
        return scores, (preds == -1).astype(int), latency, self._fit_time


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
