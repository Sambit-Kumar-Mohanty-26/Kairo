"""Experiment 2: Cross-Domain Few-Shot Adaptation Curves (0% to 15%).

Evaluates logit-space residual TenantAdapter recovery on a FIXED held-out
target test partition across 5 random seeds, compared against a target-only
L2 Logistic Regression baseline trained on the exact same few-shot samples.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score
from sklearn.preprocessing import StandardScaler

from ..adapt import TenantAdapter
from ..hybrid import _cascade_predict_proba


def run_few_shot_curve(
    flows: list[Mapping[str, Any]],
    y_binary: np.ndarray,
    art: dict[str, Any],
    fractions: Sequence[float] = (0.0, 0.01, 0.05, 0.10, 0.15),
    seeds: Sequence[int] = (42, 43, 44, 45, 46),
    test_frac: float = 0.30,
) -> list[dict[str, Any]]:
    """Measure binary attack F1, recall, and FPR on a fixed 30% target test set."""
    features = art["features"]
    normal_idx = int(art.get("_cascade_normal", 0))
    n = len(flows)

    x_matrix = np.asarray(
        [[float(f.get(c, 0.0)) for c in features] for f in flows],
        dtype=np.float32,
    )
    x_matrix = np.nan_to_num(x_matrix, nan=0.0, posinf=1e6, neginf=-1e6)
    probs, _ = _cascade_predict_proba(art, x_matrix)
    p_attack_base = np.clip(1.0 - probs[:, normal_idx], 1e-4, 1.0 - 1e-4)

    # Fixed independent target test split (last 30% after deterministic shuffle)
    split_rng = np.random.RandomState(42)
    all_idx = split_rng.permutation(n)
    n_test = max(1, int(n * test_frac))
    test_idx = all_idx[:n_test]
    pool_idx = all_idx[n_test:]
    y_test = y_binary[test_idx]

    summary = []
    for frac in fractions:
        f1s, recs, fprs = [], [], []
        lr_f1s = []
        for seed in seeds:
            rng = np.random.RandomState(seed)
            k_adapt = int(len(pool_idx) * frac)

            if k_adapt >= 4:
                adapt_idx = rng.choice(pool_idx, size=k_adapt, replace=False)
                if len(set(y_binary[adapt_idx])) == 2:
                    adapter = TenantAdapter(alpha=1.0)
                    adapter.fit(
                        [flows[i] for i in adapt_idx],
                        y_binary[adapt_idx].tolist(),
                        base_probs=p_attack_base[adapt_idx].tolist(),
                        max_iter=300,
                        lr=0.15,
                    )
                    eval_pred = np.array([
                        1 if adapter.predict_proba(flows[i], base_prob=float(p_attack_base[i])) >= 0.5 else 0
                        for i in test_idx
                    ])

                    # Target-only Logistic Regression baseline on exact same samples
                    scaler = StandardScaler()
                    X_ad = scaler.fit_transform(x_matrix[adapt_idx])
                    X_te = scaler.transform(x_matrix[test_idx])
                    lr_clf = LogisticRegression(max_iter=500, C=1.0, random_state=seed)
                    lr_clf.fit(X_ad, y_binary[adapt_idx])
                    lr_pred = lr_clf.predict(X_te)
                    lr_f1s.append(float(f1_score(y_test, lr_pred, zero_division=0)))
                else:
                    eval_pred = (p_attack_base[test_idx] >= 0.5).astype(int)
                    lr_f1s.append(0.0)
            else:
                eval_pred = (p_attack_base[test_idx] >= 0.5).astype(int)
                lr_f1s.append(float(f1_score(y_test, eval_pred, zero_division=0)))

            f1s.append(float(f1_score(y_test, eval_pred, zero_division=0)))
            att = y_test == 1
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
            "target_only_lr_f1_mean": round(float(np.mean(lr_f1s)) * 100, 2),
        })

    return summary
