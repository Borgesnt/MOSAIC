#!/usr/bin/env python3
"""Modelo de detecção de anomalias: IsolationForest com fusão por features.

    Cenários A (eBPF) e B (mesh): um único IsolationForest sobre as features
    z-score do cenário, calibrado no ponto operacional ``target_fpr``.

O cenário hybrid usa, por padrão, um único IsolationForest sobre todas as
features L3/L4 e L7. A regra OR de dois modelos é mantida apenas para a
comparação experimental, selecionável por ``fusion_strategy="or"``.

Para reprodutibilidade entre rodadas, a semente pode ser fixada por
construtor (`seed`); por padrão usa `model.random_state` do config.

Retorna predições binárias (1=anomalia) e escores de anomalia.
"""
from pathlib import Path

import numpy as np
import yaml
from sklearn.ensemble import IsolationForest

ROOT = Path(__file__).resolve().parent.parent
CONFIG = yaml.safe_load((ROOT / "pipeline" / "config.yaml").read_text())


class AnomalyDetector:
    def __init__(self, scenario: str, config: dict | None = None, seed: int | None = None,
                 fusion_strategy: str | None = None):
        self.scenario = scenario
        self.cfg = config or CONFIG["experiment"]
        feats = CONFIG["scenarios"][scenario]["features"]
        self.feature_cols = [f"{c}_z" for c in feats]
        scenario_cfg = CONFIG["scenarios"][scenario]
        ens = scenario_cfg.get("fusion_groups")
        self.fusion_strategy = fusion_strategy or scenario_cfg.get("fusion_strategy", "single_if")
        self.groups = []
        if ens:
            for sub in ens:
                sub_feats = CONFIG["scenarios"][sub]["features"]
                self.groups.append([f"{c}_z" for c in sub_feats])
        self.seed = seed if seed is not None else int(self.cfg["model"]["random_state"])
        self.models: list[IsolationForest] = []
        self._thresholds: list[float] = []
        # scores (decision_function) de treino por grupo: usados na calibração
        # offline do threshold (operating point) e na análise AUC/PR-AUC.
        self.train_group_scores: list[np.ndarray] = []
        self._fit_time = None

    def _make_if(self) -> IsolationForest:
        return IsolationForest(
            n_estimators=self.cfg["model"]["n_estimators"],
            max_features=self.cfg["model"]["max_features"],
            contamination=self.cfg["contamination"],
            random_state=self.seed,
            n_jobs=-1,
        )

    def fit(self, X_train):
        import time
        t0 = time.perf_counter()
        groups = self.groups if self.fusion_strategy == "or" else [self.feature_cols]
        self.models, self._thresholds, self.train_group_scores = [], [], []
        for group in groups:
            model = self._make_if().fit(X_train[group].values)
            dec = model.decision_function(X_train[group].values)
            target_fpr = float(self.cfg.get("target_fpr", self.cfg["contamination"]))
            group_alpha = target_fpr / len(groups)
            thr = np.percentile(dec, group_alpha * 100)
            self.models.append(model)
            self._thresholds.append(float(thr))
            self.train_group_scores.append(dec)
        self._fit_time = time.perf_counter() - t0
        return self

    def _predict_impl(self, X_test):
        import time
        t0 = time.perf_counter()
        groups = self.groups if self.fusion_strategy == "or" else [self.feature_cols]
        n = len(X_test)
        scores = np.full(n, np.inf)
        preds = np.zeros(n, dtype=int)
        per_group_dec = []
        for model, group, thr in zip(self.models, groups, self._thresholds):
            dec = model.decision_function(X_test[group].values)
            scores = np.minimum(scores, dec)
            preds |= (dec < thr).astype(int)
            per_group_dec.append(dec)
        latency = time.perf_counter() - t0
        return scores, preds, latency, per_group_dec

    def predict(self, X_test):
        """Retorna (scores, predicoes, latency, fit_time) - predicao 1 = anomalia."""
        scores, preds, latency, _ = self._predict_impl(X_test)
        return scores, preds, latency, self._fit_time

    def predict_groups(self, X_test):
        """Score combinado (min), pred (OR), latência e scores por grupo.

        Útil para análise offline de regras de fusão alternativas.
        Retorna (scores, preds, latency, per_group_decisions).
        """
        return self._predict_impl(X_test)

    @property
    def train_anomaly(self) -> np.ndarray:
        """Score de anomalia combinado de treino (-min das decisions)."""
        return -np.min(np.vstack(self.train_group_scores), axis=0)


if __name__ == "__main__":
    import sys

    import pandas as pd
    tr = pd.read_parquet(sys.argv[1])
    te = pd.read_parquet(sys.argv[2])
    det = AnomalyDetector(sys.argv[3]).fit(tr)
    s, p, lat, ft = det.predict(te)
    pd.DataFrame({"score": s, "pred": p}).to_csv(sys.argv[4])
