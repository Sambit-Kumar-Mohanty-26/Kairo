"""Experiment 5: Layer 2 Baseline Contamination Sensitivity.

Evaluates Isolation Forest degradation when passive startup observation
contains 0%, 1%, 2%, or 5% undetected attack contamination.
"""

from __future__ import annotations

from typing import Any, Sequence
import numpy as np

from ..anomaly import UnsupervisedBaselineEngine


def run_contamination_study(
    X_benign: np.ndarray,
    X_attack: np.ndarray,
    contamination_rates: Sequence[float] = (0.0, 0.01, 0.02, 0.05),
    seeds: Sequence[int] = (42, 43, 44, 45, 46),
    n_fit: int = 1000,
) -> list[dict[str, Any]]:
    if len(X_benign) < 20 or len(X_attack) < 20:
        raise ValueError(
            f"Insufficient samples for contamination study: benign={len(X_benign)}, attack={len(X_attack)}"
        )

    eff_fit = min(n_fit, len(X_benign) // 2)
    results = []
    for rate in contamination_rates:
        recalls, fprs = [], []
        for seed in seeds:
            rng = np.random.RandomState(seed)
            n_att_pollute = min(int(eff_fit * rate), len(X_attack) // 2)
            n_ben_fit = eff_fit - n_att_pollute

            ben_perm = rng.permutation(len(X_benign))
            att_perm = rng.permutation(len(X_attack))

            fit_ben = X_benign[ben_perm[:n_ben_fit]]
            test_ben = X_benign[ben_perm[n_ben_fit:min(len(X_benign), n_ben_fit + 1000)]]
            fit_att = X_attack[att_perm[:n_att_pollute]] if n_att_pollute > 0 else np.empty((0, X_benign.shape[1]))
            test_att = X_attack[att_perm[n_att_pollute:min(len(X_attack), n_att_pollute + 1000)]]

            if len(test_ben) == 0 or len(test_att) == 0:
                continue

            X_fit = np.vstack([fit_ben, fit_att]) if len(fit_att) else fit_ben
            engine = UnsupervisedBaselineEngine(contamination=0.02, random_state=seed, threshold=0.70)
            engine.fit_baseline(X_fit, source="observed_traffic")

            ben_scores = engine.score_flows(test_ben)
            att_scores = engine.score_flows(test_att)

            fprs.append(float(np.mean(ben_scores > engine.threshold)))
            recalls.append(float(np.mean(att_scores > engine.threshold)))

        results.append({
            "contamination_pct": round(rate * 100, 1),
            "outlier_recall_mean": round(float(np.mean(recalls)) * 100, 2) if recalls else 0.0,
            "outlier_recall_std": round(float(np.std(recalls)) * 100, 2) if recalls else 0.0,
            "fpr_mean": round(float(np.mean(fprs)) * 100, 2) if fprs else 0.0,
            "fpr_std": round(float(np.std(fprs)) * 100, 2) if fprs else 0.0,
        })
    return results
