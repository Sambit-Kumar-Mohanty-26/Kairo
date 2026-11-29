"""Experiment 4: Explainability Faithfulness & Latency Benchmark.

Compares Kairo's statistical |z| * global_importance explanation ranking against
exact C++ TreeSHAP (XGBoost pred_contribs=True) on fidelity (Jaccard@5, Top-1
agreement, deletion probability drop) and compute latency.
"""

from __future__ import annotations

import time
from typing import Any
import numpy as np
import xgboost as xgb


def run_explainability_benchmark(
    art: dict[str, Any],
    X_raw: np.ndarray,
    max_samples: int = 1000,
) -> dict[str, Any]:
    X_sub = np.asarray(X_raw[:max_samples], dtype=np.float32)
    n = len(X_sub)
    mean = art["_mean"]
    scale = art["_scale"]
    gi = art["_gi"]
    gate_b = art.get("_gate_booster")
    if gate_b is None:
        raise RuntimeError("Gate booster required for TreeSHAP comparison.")

    x_scaled = (X_sub - mean) / scale

    # 1. Kairo |z| * GI attribution + timing
    t0 = time.perf_counter()
    z = np.abs(x_scaled)
    kairo_score = z * gi
    kairo_top5 = np.argsort(-kairo_score, axis=1)[:, :5]
    kairo_ms = (time.perf_counter() - t0) * 1000.0

    # 2. Exact C++ TreeSHAP via XGBoost pred_contribs=True + timing
    dmat = xgb.DMatrix(x_scaled)
    t1 = time.perf_counter()
    shap_vals = gate_b.predict(dmat, pred_contribs=True)[:, :-1]  # drop bias col
    shap_top5 = np.argsort(-np.abs(shap_vals), axis=1)[:, :5]
    shap_ms = (time.perf_counter() - t1) * 1000.0

    # 3. Agreement metrics
    jaccards = []
    top1_hits = 0
    for i in range(n):
        s_k = set(kairo_top5[i].tolist())
        s_s = set(shap_top5[i].tolist())
        jaccards.append(len(s_k & s_s) / max(len(s_k | s_s), 1))
        if kairo_top5[i, 0] == shap_top5[i, 0]:
            top1_hits += 1

    # 4. Deletion Faithfulness: mask top-3 features to training mean (x_scaled = 0)
    #    on flows predicted as attack (p_attack > 0.5) and measure mean |delta p|
    p_orig = gate_b.inplace_predict(x_scaled)
    if p_orig.ndim == 2:
        p_orig = p_orig[:, 1]
    att_mask = p_orig > 0.5
    if np.any(att_mask):
        x_del_kairo = x_scaled[att_mask].copy()
        x_del_shap = x_scaled[att_mask].copy()
        for idx, orig_row in enumerate(np.where(att_mask)[0]):
            x_del_kairo[idx, kairo_top5[orig_row, :3]] = 0.0
            x_del_shap[idx, shap_top5[orig_row, :3]] = 0.0
        p_k = gate_b.inplace_predict(x_del_kairo)
        p_s = gate_b.inplace_predict(x_del_shap)
        kairo_drop = float(np.mean(p_orig[att_mask] - p_k))
        shap_drop = float(np.mean(p_orig[att_mask] - p_s))
    else:
        kairo_drop = 0.0
        shap_drop = 0.0

    return {
        "samples": n,
        "kairo_total_ms": round(kairo_ms, 3),
        "treeshap_total_ms": round(shap_ms, 3),
        "kairo_us_per_flow": round((kairo_ms * 1000.0) / max(n, 1), 2),
        "treeshap_us_per_flow": round((shap_ms * 1000.0) / max(n, 1), 2),
        "speedup_factor": round(shap_ms / max(kairo_ms, 1e-6), 2),
        "top5_jaccard_overlap": round(float(np.mean(jaccards)), 4),
        "top1_match_rate": round(top1_hits / max(n, 1), 4),
        "kairo_top3_deletion_drop": round(kairo_drop, 4),
        "treeshap_top3_deletion_drop": round(shap_drop, 4),
    }
