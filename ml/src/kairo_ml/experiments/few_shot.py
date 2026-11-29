"""Experiment 2: Cross-Domain Few-Shot Adaptation Curves (0% to 15%).

Evaluates TenantAdapter recovery on shifted target domains across 5 random seeds
without modifying the frozen base cascade weights.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence
import numpy as np
from sklearn.metrics import f1_score

from ..adapt import TenantAdapter
from ..config import risk_of
from ..hybrid import _cascade_predict_proba


def run_few_shot_curve(
    flows: list[Mapping[str, Any]],
    y_binary: np.ndarray,
    art: dict[str, Any],
    fractions: Sequence[float] = (0.0, 0.01, 0.05, 0.10, 0.15),
    seeds: Sequence[int] = (42, 43, 44, 45, 46),
) -> list[dict[str, Any]]:
    """Measure binary attack F1, recall, and FPR as target-domain feedback grows."""
    features = art["features"]
    classes = art["classes"]
    n = len(flows)

    x_matrix = np.asarray(
        [[float(f.get(c, 0.0)) for c in features] for f in flows],
        dtype=np.float32,
    )
    x_matrix = np.nan_to_num(x_matrix, nan=0.0, posinf=1e6, neginf=-1e6)
    probs, _ = _cascade_predict_proba(art, x_matrix)
    pred_idx = np.argmax(probs, axis=1)
    pred_conf = np.max(probs, axis=1)
    base_risks = np.array([
        risk_of(classes[int(i)], float(c)) for i, c in zip(pred_idx, pred_conf)
    ])

    summary = []
    for frac in fractions:
        f1s, recs, fprs = [], [], []
        for seed in seeds:
            rng = np.random.RandomState(seed)
            perm = rng.permutation(n)
            k_adapt = int(n * frac)
            adapt_idx = perm[:k_adapt]
            eval_idx = perm[k_adapt:] if k_adapt < n else perm

            if k_adapt >= 4 and len(set(y_binary[adapt_idx])) == 2:
                adapter = TenantAdapter(alpha=0.8)
                adapter.fit([flows[i] for i in adapt_idx], y_binary[adapt_idx].tolist(), max_iter=150, lr=0.1)
                eval_pred = np.array([
                    1 if adapter.adjust_risk(int(base_risks[i]), flows[i]) >= 65 else 0
                    for i in eval_idx
                ])
            else:
                eval_pred = np.array([
                    1 if classes[int(pred_idx[i])] != "Normal" else 0
                    for i in eval_idx
                ])

            y_ev = y_binary[eval_idx]
            f1s.append(float(f1_score(y_ev, eval_pred, zero_division=0)))
            att = y_ev == 1
            recs.append(float((att & (eval_pred == 1)).sum() / max(att.sum(), 1)))
            fprs.append(float((~att & (eval_pred == 1)).sum() / max((~att).sum(), 1)))

        summary.append({
            "target_label_pct": round(frac * 100, 1),
            "f1_mean": round(float(np.mean(f1s)) * 100, 2),
            "f1_std": round(float(np.std(f1s)) * 100, 2),
            "recall_mean": round(float(np.mean(recs)) * 100, 2),
            "recall_std": round(float(np.std(recs)) * 100, 2),
            "fpr_mean": round(float(np.mean(fprs)) * 100, 3),
            "fpr_std": round(float(np.std(fprs)) * 100, 3),
        })

    return summary
