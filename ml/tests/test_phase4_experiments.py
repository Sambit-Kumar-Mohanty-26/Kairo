"""Phase 4 Verification Tests: Springer Core Experimental Suite."""

from __future__ import annotations

import numpy as np
import pytest
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from kairo_ml.anomaly import UnsupervisedBaselineEngine
from kairo_ml.cascade import Cascade
from kairo_ml.experiments.ablation import run_ablation
from kairo_ml.experiments.baselines import run_baselines
from kairo_ml.experiments.contamination import run_contamination_study
from kairo_ml.experiments.explainability_eval import run_explainability_benchmark
from kairo_ml.experiments.few_shot import run_few_shot_curve


def _make_synthetic_art_and_data():
    rng = np.random.RandomState(42)
    X = rng.normal(size=(160, 6)).astype(np.float32)
    y = np.array([0] * 80 + [1] * 40 + [2] * 40)
    X[y == 1] += 3.0
    X[y == 2] -= 3.0

    pipe = Pipeline([
        ("scale", StandardScaler()),
        ("cascade", Cascade(seed=42, normal=0, namer="xgb")),
    ])
    pipe.fit(X, y)

    scaler = pipe.named_steps["scale"]
    cascade = pipe.named_steps["cascade"]
    art = {
        "features": [f"f{i}" for i in range(6)],
        "classes": ["Normal", "DDoS", "Port Scan"],
        "metrics": {"tag": "exp-test"},
        "_mean": scaler.mean_.astype(np.float32),
        "_scale": np.sqrt(scaler.var_ + 1e-12).astype(np.float32),
        "_gi": np.full(6, 1.0 / 6.0, dtype=np.float32),
        "_gate_booster": cascade.gate_.get_booster(),
        "_namer_booster": cascade.namer_.get_booster(),
        "_cascade_normal": cascade.normal,
        "_cascade_thresh": cascade.THRESHOLD,
        "_cascade_cols": [list(cascade.classes_).index(c) for c in cascade.attack_classes_],
        "model": pipe,
    }
    return art, X, y


def test_ablation_and_few_shot_and_explainability_and_contamination():
    art, X, y = _make_synthetic_art_and_data()
    classes = art["classes"]
    y_str = np.array([classes[i] for i in y])
    flows = [{f"f{j}": float(row[j]) for j in range(6)} for row in X]

    anom = UnsupervisedBaselineEngine(contamination=0.05, random_state=42, threshold=0.80)
    anom.fit_baseline(X[y == 0], source="observed_traffic")

    # 1. 7-Row Ablation
    ab_rows = run_ablation(flows, y_str, art, anom)
    assert len(ab_rows) == 7
    assert ab_rows[-1]["configuration"] == "Complete Kairo (4-Layer)"

    # 2. Few-shot curve
    with pytest.raises(ValueError, match="benign and attack"):
        run_few_shot_curve(flows, (y != 0).astype(int), art)
    fs_rows = run_few_shot_curve(flows, (y != 0).astype(int), art, fractions=(0.0, 0.10),
                                 seeds=(42, 43), split_families=y_str, purge_gap=2)
    assert fs_rows[0]["target_only_lr_f1_mean"] is None
    assert len(fs_rows) == 2
    assert fs_rows[0]["target_label_pct"] == 0.0
    assert fs_rows[1]["target_label_pct"] == 10.0

    # Shuffle before splitting so both train and test contain all 3 classes
    perm = np.random.RandomState(99).permutation(len(X))
    X, y = X[perm], y[perm]

    # 3. Baselines
    base_rows = run_baselines(X[:120], y[:120], X[120:], y[120:], normal_code=0, seed=42)
    assert len(base_rows) == 5

    # 4. Explainability vs TreeSHAP
    ex = run_explainability_benchmark(art, X, max_samples=60)
    assert ex["samples"] == 60
    assert 0.0 <= ex["top5_jaccard_overlap"] <= 1.0
    assert ex["kairo_us_per_flow"] >= 0.0

    # 5. Contamination study
    cont = run_contamination_study(
        np.vstack([X[y == 0]] * 15),
        np.vstack([X[y != 0]] * 15),
        contamination_rates=(0.0, 0.05),
        seeds=(42,),
        n_fit=200,
    )
    assert len(cont) == 2
