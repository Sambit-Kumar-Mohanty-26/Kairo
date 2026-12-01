"""Experiment 3: Standalone Model Baselines Comparison.

Compares Kairo's Two-Stage Cascade against standalone XGBoost, Random Forest,
Extra Trees, and MLP Neural Network trained on identical zero-leakage splits.
"""

from __future__ import annotations

import time
from typing import Any
import numpy as np
from sklearn.ensemble import ExtraTreesClassifier, RandomForestClassifier
from sklearn.metrics import f1_score
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
import xgboost as xgb

from ..cascade import Cascade


def run_baselines(
    X_train: np.ndarray,
    y_train: np.ndarray,
    X_test: np.ndarray,
    y_test: np.ndarray,
    normal_code: int = 0,
    seed: int = 42,
) -> list[dict[str, Any]]:
    models = {
        "Random Forest": Pipeline([
            ("scale", StandardScaler()),
            ("clf", RandomForestClassifier(n_estimators=100, n_jobs=-1, class_weight="balanced", random_state=seed)),
        ]),
        "Extra Trees": Pipeline([
            ("scale", StandardScaler()),
            ("clf", ExtraTreesClassifier(n_estimators=100, n_jobs=-1, class_weight="balanced", random_state=seed)),
        ]),
        "Standalone XGBoost": Pipeline([
            ("scale", StandardScaler()),
            ("clf", xgb.XGBClassifier(n_estimators=120, max_depth=6, learning_rate=0.1, n_jobs=-1, random_state=seed, eval_metric="mlogloss")),
        ]),
        "MLP Neural Net": Pipeline([
            ("scale", StandardScaler()),
            ("clf", MLPClassifier(hidden_layer_sizes=(64, 32), max_iter=150, random_state=seed)),
        ]),
        "Kairo Two-Stage Cascade": Pipeline([
            ("scale", StandardScaler()),
            ("clf", Cascade(seed=seed, normal=0, namer="xgb")),
        ]),
    }

    # Remap arbitrary sparse class codes to dense [0..K-1] for XGBoost compatibility
    uniq = sorted(set(y_train.tolist()) | set(y_test.tolist()))
    remap = {normal_code: 0}
    next_id = 1
    for c in uniq:
        if c not in remap:
            remap[c] = next_id
            next_id += 1
    y_tr_dense = np.array([remap[int(c)] for c in y_train])
    y_te_dense = np.array([remap[int(c)] for c in y_test])

    labels_present = sorted(list(set(y_te_dense)))
    results = []
    for name, pipe in models.items():
        t_fit = time.perf_counter()
        pipe.fit(X_train, y_tr_dense)
        fit_s = time.perf_counter() - t_fit

        t_pred = time.perf_counter()
        y_pred = pipe.predict(X_test)
        pred_ms = (time.perf_counter() - t_pred) * 1000.0

        macro_f1 = float(f1_score(y_te_dense, y_pred, labels=labels_present, average="macro", zero_division=0))
        true_att = y_te_dense != 0
        pred_att = y_pred != 0
        recall = float((true_att & pred_att).sum() / max(true_att.sum(), 1))
        fpr = float((~true_att & pred_att).sum() / max((~true_att).sum(), 1))

        results.append({
            "model": name,
            "macro_f1": round(macro_f1 * 100, 2),
            "attack_recall": round(recall * 100, 2) if true_att.any() else None,
            "fpr": round(fpr * 100, 3) if (~true_att).any() else None,
            "train_sec": round(fit_s, 2),
            "ms_per_1k_flows": round(pred_ms * 1000.0 / max(len(X_test), 1), 2),
        })

    return results
