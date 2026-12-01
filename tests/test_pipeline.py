"""Testes locais do pipeline MOSAIC, sem acesso a Kubernetes ou Prometheus."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ml.evaluate import evaluate
from ml.derive_scenario import inherit_integrity
from ml.model import AnomalyDetector
from ml.wilcoxon import wilcoxon_pair
from pipeline.fuse import fuse
from pipeline.label import label


def _raw_frame(rows=30):
    index = pd.date_range("2026-01-01", periods=rows, freq="15s", tz="UTC")
    data = {
        "fwd_bytes": np.linspace(100, 200, rows),
        "fwd_count": np.linspace(10, 20, rows),
        "flows": np.linspace(20, 40, rows),
        "syn": np.linspace(1, 4, rows),
        "tw": np.linspace(2, 5, rows),
        "orphan": np.linspace(0, 3, rows),
    }
    return pd.DataFrame(data, index=index)


def test_fuse_creates_standardized_features(tmp_path):
    train = _raw_frame()
    test = _raw_frame()
    train_path, test_path = tmp_path / "train.parquet", tmp_path / "test.parquet"
    train.to_parquet(train_path)
    test.to_parquet(test_path)

    fused_train, fused_test = fuse("A", str(train_path), str(test_path), str(tmp_path))

    assert len(fused_train) == len(train)
    assert len(fused_test) == len(test)
    assert all(f"{name}_z" in fused_train for name in train.columns)
    assert (tmp_path / "train_features.parquet").exists()


def test_label_marks_samples_that_overlap_attack_window(tmp_path):
    frame = _raw_frame(4)
    features = tmp_path / "test_features.parquet"
    output = tmp_path / "labeled.parquet"
    frame.to_parquet(features)
    start = frame.index[1].timestamp()
    timestamps = tmp_path / "timestamps.json"
    timestamps.write_text(json.dumps([{"technique": "nmap", "start": start, "end": start + 20}]))

    labeled = label(str(features), str(timestamps), str(output))

    assert labeled["label"].tolist() == [0, 1, 1, 0]
    assert output.exists()


def test_detector_and_evaluator_return_consistent_metrics(tmp_path):
    train = _raw_frame(40)
    test = _raw_frame(12)
    train_path, test_path = tmp_path / "train.parquet", tmp_path / "test.parquet"
    train.to_parquet(train_path)
    test.to_parquet(test_path)
    fused_train, fused_test = fuse("A", str(train_path), str(test_path), str(tmp_path))

    detector = AnomalyDetector("A", seed=7).fit(fused_train)
    scores, predictions, _, _ = detector.predict(fused_test)
    evaluated = fused_test.copy()
    evaluated["label"] = [0] * 6 + [1] * 6
    evaluated["pred"] = predictions
    evaluated["score"] = scores
    labeled_path, metrics_path = tmp_path / "labeled_pred.parquet", tmp_path / "metrics.csv"
    evaluated.to_parquet(labeled_path)

    metrics = evaluate(str(labeled_path), str(metrics_path))

    assert metrics["n"] == 12
    assert metrics["tp"] + metrics["fn"] == 6
    assert metrics_path.exists()


def test_hybrid_uses_single_feature_fusion_by_default(tmp_path):
    rows = 40
    index = pd.date_range("2026-01-01", periods=rows, freq="15s", tz="UTC")
    columns = [
        "fwd_bytes", "fwd_count", "flows", "syn", "tw", "orphan",
        "rps", "rate_2xx", "rate_4xx", "rate_5xx", "p95",
    ]
    train = pd.DataFrame(
        {col: np.linspace(i + 1, i + 2, rows) for i, col in enumerate(columns)}, index=index
    )
    train_path, test_path = tmp_path / "train.parquet", tmp_path / "test.parquet"
    train.to_parquet(train_path)
    train.to_parquet(test_path)
    fused_train, _ = fuse("hybrid", str(train_path), str(test_path), str(tmp_path))

    detector = AnomalyDetector("hybrid", seed=7).fit(fused_train)

    assert len(detector._thresholds) == 1
    assert len(detector.models) == 1


def test_hybrid_or_remains_available_as_comparison_baseline(tmp_path):
    rows = 40
    index = pd.date_range("2026-01-01", periods=rows, freq="15s", tz="UTC")
    columns = [
        "fwd_bytes", "fwd_count", "flows", "syn", "tw", "orphan",
        "rps", "rate_2xx", "rate_4xx", "rate_5xx", "p95",
    ]
    train = pd.DataFrame(
        {col: np.linspace(i + 1, i + 2, rows) for i, col in enumerate(columns)}, index=index
    )
    train_path, test_path = tmp_path / "train.parquet", tmp_path / "test.parquet"
    train.to_parquet(train_path)
    train.to_parquet(test_path)
    fused_train, _ = fuse("hybrid", str(train_path), str(test_path), str(tmp_path))

    detector = AnomalyDetector("hybrid", seed=7, fusion_strategy="or").fit(fused_train)

    assert len(detector._thresholds) == 2
    assert len(detector.models) == 2


def test_wilcoxon_requires_aligned_pairs():
    assert wilcoxon_pair(np.array([0.1]), np.array([0.2]), "A vs B") is None
    result = wilcoxon_pair(np.array([0.1, 0.2, 0.3]), np.array([0.2, 0.3, 0.4]), "A vs B")
    assert result["n_rodadas"] == 3


def test_derived_scenario_inherits_approved_integrity(tmp_path):
    source = tmp_path / "hybrid" / "round1"
    target = tmp_path / "B" / "round1"
    source.mkdir(parents=True)
    target.mkdir(parents=True)
    (source / "integrity.txt").write_text("APROVADO\n")

    inherit_integrity(source, target, "hybrid", 1)

    assert (target / "integrity.txt").read_text() == "APROVADO\nDerivada de hybrid/round1.\n"
