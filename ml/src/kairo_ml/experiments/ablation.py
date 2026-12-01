"""Experiment 1: 7-Configuration Layer Ablation Study.

Evaluates every subset of {Rules (L1), Anomaly (L2), ML Cascade (L3), Threat Intel (L4)}
under identical flows, reporting Macro-F1, Binary Attack Recall, FPR, Latency, and
Short-Circuit Compute Savings.
"""

from __future__ import annotations

import time
from typing import Any, Mapping
import numpy as np
from sklearn.metrics import accuracy_score, f1_score

from ..anomaly import UnsupervisedBaselineEngine
from ..config import risk_of
from ..hybrid import _cascade_predict_proba
from ..rules import evaluate_behavioral_invariants
from ..threat_intel import ThreatIntelEngine


CONFIGS = [
    {"name": "Baseline A (ML Only)", "l1": False, "l2": False, "l3": True, "l4": False},
    {"name": "Baseline B (Rules Only)", "l1": True, "l2": False, "l3": False, "l4": False},
    {"name": "Baseline C (Anomaly Only)", "l1": False, "l2": True, "l3": False, "l4": False},
    {"name": "Hybrid A (Rules + ML)", "l1": True, "l2": False, "l3": True, "l4": False},
    {"name": "Hybrid B (Anomaly + ML)", "l1": False, "l2": True, "l3": True, "l4": False},
    {"name": "Hybrid C (Rules + Anomaly + ML)", "l1": True, "l2": True, "l3": True, "l4": False},
    {"name": "Complete Kairo (4-Layer)", "l1": True, "l2": True, "l3": True, "l4": True},
]


def _eval_config(
    flows: list[Mapping[str, Any]],
    y_true: np.ndarray,
    art: dict[str, Any],
    anomaly_engine: UnsupervisedBaselineEngine,
    intel_engine: ThreatIntelEngine,
    cfg: dict[str, Any],
) -> dict[str, Any]:
    features = art["features"]
    classes = art["classes"]
    n = len(flows)
    preds = ["Normal"] * n
    resolved = [False] * n
    ml_candidates: list[int] = []

    t0 = time.perf_counter()

    # Stage 1: L4 Threat Intel
    if cfg["l4"]:
        for i, f in enumerate(flows):
            src = str(f.get("source_ip", ""))
            dst = str(f.get("target_ip", ""))
            hit = intel_engine.check_ip(src) or intel_engine.check_ip(dst)
            if hit:
                preds[i] = hit["attack"]
                resolved[i] = True

    # Stage 2: L1 Behavioral Invariants
    for i, f in enumerate(flows):
        if resolved[i]:
            continue
        if cfg["l1"]:
            hit = evaluate_behavioral_invariants(f)
            if hit:
                preds[i] = hit["attack"]
                resolved[i] = True
                continue
        ml_candidates.append(i)

    # Stage 3 & 4: L3 ML Cascade + L2 Anomaly
    if ml_candidates and (cfg["l3"] or cfg["l2"]):
        x_sub = np.asarray(
            [[float(flows[i].get(c, 0.0)) for c in features] for i in ml_candidates],
            dtype=np.float32,
        )
        x_sub = np.nan_to_num(x_sub, nan=0.0, posinf=1e6, neginf=-1e6)

        if cfg["l3"]:
            probs, ml_ok = _cascade_predict_proba(art, x_sub)
            ml_idx = np.argmax(probs, axis=1)
            for pos, orig_i in enumerate(ml_candidates):
                preds[orig_i] = classes[int(ml_idx[pos])] if ml_ok else "Normal"

        if cfg["l2"]:
            norm_pos = [pos for pos, orig_i in enumerate(ml_candidates) if preds[orig_i] == "Normal"]
            if norm_pos:
                scores = anomaly_engine.score_flows(x_sub[norm_pos])
                for pos, score in zip(norm_pos, scores):
                    if float(score) > anomaly_engine.threshold:
                        preds[ml_candidates[pos]] = "Anomaly"

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    y_pred = np.array(preds)

    # Binary attack detection (any non-Normal vs Normal)
    true_att = y_true != "Normal"
    pred_att = y_pred != "Normal"
    recall = float((true_att & pred_att).sum() / max(true_att.sum(), 1))
    fpr = float((~true_att & pred_att).sum() / max((~true_att).sum(), 1))

    # Closed-set Macro-F1 across true classes present
    labels_present = sorted(list(set(y_true)))
    macro_f1 = float(f1_score(y_true, y_pred, labels=labels_present, average="macro", zero_division=0))
    binary_f1 = float(f1_score(true_att.astype(int), pred_att.astype(int), zero_division=0))
    acc = float(accuracy_score(y_true, y_pred))

    short_circuit_pct = 100.0 * (n - len(ml_candidates)) / max(n, 1)
    return {
        "configuration": cfg["name"],
        "macro_f1": round(macro_f1 * 100, 2),
        "binary_f1": round(binary_f1 * 100, 2) if (true_att | pred_att).any() else None,
        "accuracy": round(acc * 100, 2),
        "attack_recall": round(recall * 100, 2) if true_att.any() else None,
        "fpr": round(fpr * 100, 3) if (~true_att).any() else None,
        "total_ms": round(elapsed_ms, 2),
        "ms_per_1k_flows": round(elapsed_ms * 1000.0 / max(n, 1), 2),
        "short_circuit_pct": round(short_circuit_pct, 2),
    }


def run_ablation(
    flows: list[Mapping[str, Any]],
    y_true: np.ndarray,
    art: dict[str, Any],
    anomaly_engine: UnsupervisedBaselineEngine,
    intel_engine: ThreatIntelEngine | None = None,
) -> list[dict[str, Any]]:
    intel = intel_engine or ThreatIntelEngine(auto_load_cache=False)
    return [
        _eval_config(flows, y_true, art, anomaly_engine, intel, cfg)
        for cfg in CONFIGS
    ]
