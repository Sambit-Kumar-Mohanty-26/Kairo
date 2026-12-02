"""Historical few-shot comparison using fixed row blocks and optional family stratification."""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence
import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score
from sklearn.preprocessing import StandardScaler
import xgboost as xgb

from ..adapt import TenantAdapter
from ..hybrid import _cascade_predict_proba


def _ci95(vals: list[float]) -> float:
    if len(vals) <= 1:
        return 0.0
    return 1.96 * float(np.std(vals, ddof=1)) / math.sqrt(len(vals))


def family_block_split(families, test_frac=0.30, purge_gap=50):
    """Diagnostic split for an ordered, class-clustered CSV without timestamps."""
    families = np.asarray(families)
    benign = np.isin(np.char.lower(families.astype(str)), ["benign", "normal", "0", "false"])
    if not benign.any() or benign.all():
        raise ValueError("Within-family block diagnostics require benign and attack classes")
    pool, test = [], []
    for family in np.unique(families):
        ids = np.flatnonzero(families == family)
        cut = int(len(ids) * (1 - test_frac))
        if cut == 0 or cut + purge_gap >= len(ids):
            raise ValueError(f"Insufficient rows for a purged block of {family}")
        pool.extend(ids[:cut])
        test.extend(ids[cut + purge_gap:])
    return np.sort(pool), np.sort(test)


def run_few_shot_curve(
    flows: list[Mapping[str, Any]],
    y_binary: np.ndarray,
    art: dict[str, Any],
    fractions: Sequence[float] = (0.0, 0.01, 0.05, 0.10, 0.15),
    seeds: Sequence[int] = (42, 43, 44, 45, 46),
    test_frac: float = 0.30,
    purge_gap: int = 50,
    split_families: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """Measure adaptation on fixed row blocks, optionally grouped by raw family."""
    features = art["features"]
    normal_idx = int(art.get("_cascade_normal", 0))
    n = len(flows)

    x_matrix = np.asarray(
        [[float(f.get(c, 0.0)) for c in features] for f in flows],
        dtype=np.float32,
    )
    x_matrix = np.nan_to_num(x_matrix, nan=0.0, posinf=1e6, neginf=-1e6)
    flows = [dict(zip(features, row.tolist())) for row in x_matrix]
    probs, _ = _cascade_predict_proba(art, x_matrix)
    p_attack_base = np.clip(1.0 - probs[:, normal_idx], 1e-4, 1.0 - 1e-4)

    # Row-position diagnostic. These CSVs have no timestamps.
    split_pt = int(n * (1.0 - test_frac))
    test_start = min(n - 1, split_pt + purge_gap)
    pool_idx = np.arange(0, split_pt)
    test_idx = np.arange(test_start, n)
    if split_families is not None:
        if len(split_families) != n:
            raise ValueError("Split labels must identify every input row")
        pool_idx, test_idx = family_block_split(split_families, test_frac, purge_gap)
    y_test = y_binary[test_idx]
    if set(np.unique(y_test)) != {0, 1}:
        raise ValueError("Detection evaluation requires benign and attack test rows")

    summary = []
    for frac in fractions:
        f1s, recs, fprs = [], [], []
        lr_f1s, rf_f1s, xgb_f1s = [], [], []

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

                    scaler = StandardScaler()
                    X_ad = scaler.fit_transform(x_matrix[adapt_idx])
                    X_te = scaler.transform(x_matrix[test_idx])

                    lr_clf = LogisticRegression(max_iter=500, C=1.0, random_state=seed)
                    lr_clf.fit(X_ad, y_binary[adapt_idx])
                    lr_f1s.append(float(f1_score(y_test, lr_clf.predict(X_te), zero_division=0)))

                    rf_clf = RandomForestClassifier(n_estimators=100, n_jobs=-1, random_state=seed)
                    rf_clf.fit(X_ad, y_binary[adapt_idx])
                    rf_f1s.append(float(f1_score(y_test, rf_clf.predict(X_te), zero_division=0)))

                    xgb_clf = xgb.XGBClassifier(
                        n_estimators=100, max_depth=4, learning_rate=0.1,
                        n_jobs=-1, random_state=seed, eval_metric="logloss",
                    )
                    xgb_clf.fit(X_ad, y_binary[adapt_idx])
                    xgb_f1s.append(float(f1_score(y_test, xgb_clf.predict(X_te), zero_division=0)))
                else:
                    eval_pred = (p_attack_base[test_idx] >= 0.5).astype(int)
            else:
                eval_pred = (p_attack_base[test_idx] >= 0.5).astype(int)
            f1s.append(float(f1_score(y_test, eval_pred, zero_division=0)))
            att = y_test == 1
            recs.append(float((att & (eval_pred == 1)).sum() / max(att.sum(), 1)))
            fprs.append(float((~att & (eval_pred == 1)).sum() / max((~att).sum(), 1)))

        summary.append({
            "target_label_pct": round(frac * 100, 1),
            "f1_mean": round(float(np.mean(f1s)) * 100, 2),
            "f1_std": round(float(np.std(f1s)) * 100, 2),
            "f1_ci95": round(_ci95(f1s) * 100, 2),
            "recall_mean": round(float(np.mean(recs)) * 100, 2),
            "recall_std": round(float(np.std(recs)) * 100, 2),
            "fpr_mean": round(float(np.mean(fprs)) * 100, 3),
            "fpr_std": round(float(np.std(fprs)) * 100, 3),
            "target_only_lr_f1_mean": round(float(np.mean(lr_f1s)) * 100, 2) if lr_f1s else None,
            "target_only_lr_f1_ci95": round(_ci95(lr_f1s) * 100, 2) if len(lr_f1s) > 1 else None,
            "target_only_rf_f1_mean": round(float(np.mean(rf_f1s)) * 100, 2) if rf_f1s else None,
            "target_only_rf_f1_ci95": round(_ci95(rf_f1s) * 100, 2) if len(rf_f1s) > 1 else None,
            "target_only_xgb_f1_mean": round(float(np.mean(xgb_f1s)) * 100, 2) if xgb_f1s else None,
            "target_only_xgb_f1_ci95": round(_ci95(xgb_f1s) * 100, 2) if len(xgb_f1s) > 1 else None,
        })

    return summary
