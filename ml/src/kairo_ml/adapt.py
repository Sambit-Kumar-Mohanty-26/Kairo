"""Tenant Site-Specific Continuous Adaptation Engine (Logit-Space Residual Adapter).

Solves cross-network covariate shift across enterprise deployments without
modifying frozen base cascade weights (Zero Catastrophic Forgetting).

Formulation:
    p_adapted = sigmoid(logit(p_base) + w_t^T z + b_t)
where p_base is the frozen base cascade's binary attack probability, z are
standardized flow features, and (w_t, b_t) are L2-regularized tenant parameters
trained on analyst triage feedback. This allows both suppressing false positives
and recovering missed cross-domain attacks.
"""

from __future__ import annotations

import json
import math
from typing import Any, Mapping, Sequence
import numpy as np


def _sigmoid(x: float) -> float:
    x_c = max(-30.0, min(30.0, x))
    if x_c >= 0:
        z = math.exp(-x_c)
        return 1.0 / (1.0 + z)
    z = math.exp(x_c)
    return z / (1.0 + z)


def _logit(p: float) -> float:
    p_c = max(1e-4, min(1.0 - 1e-4, float(p)))
    return math.log(p_c / (1.0 - p_c))


class TenantAdapter:
    """Logit-space residual adapter for an individual organization/tenant."""

    def __init__(
        self,
        weights: dict[str, float] | None = None,
        bias: float = 0.0,
        alpha: float = 1.0,
        feature_means: dict[str, float] | None = None,
        feature_stds: dict[str, float] | None = None,
        version: int = 1,
    ):
        self.weights = weights or {}
        self.bias = bias
        self.alpha = max(0.1, min(2.0, alpha))
        self.feature_means = feature_means or {}
        self.feature_stds = feature_stds or {}
        self.version = version

    def fit(
        self,
        samples: Sequence[Mapping[str, Any]],
        labels: Sequence[int],
        base_probs: Sequence[float] | None = None,
        l2_reg: float = 1.0,
        max_iter: int = 250,
        lr: float = 0.1,
    ) -> dict[str, Any]:
        """Fit logit-space residual parameters (w_t, b_t) from analyst feedback.

        labels: 0 for BENIGN (False Positive), 1 for MALICIOUS (Confirmed Attack).
        base_probs: optional base model attack probabilities P(attack | x) used as
                    fixed logit offset during training.
        """
        if not samples or len(samples) != len(labels):
            raise ValueError("Samples and labels must be non-empty and of equal length.")

        feature_keys = sorted(
            {k for s in samples for k in s.keys() if isinstance(s.get(k), (int, float))}
        )
        if not feature_keys:
            raise ValueError("No numeric features found in feedback samples.")

        n = len(samples)
        d = len(feature_keys)
        X = np.zeros((n, d), dtype=np.float64)
        for i, s in enumerate(samples):
            for j, f in enumerate(feature_keys):
                v = s.get(f, 0.0)
                X[i, j] = float(v) if isinstance(v, (int, float)) and not math.isnan(v) else 0.0

        y = np.array(labels, dtype=np.float64)

        if base_probs is not None:
            p_b = np.clip(np.asarray(base_probs, dtype=np.float64), 1e-4, 1.0 - 1e-4)
            base_logits = np.log(p_b / (1.0 - p_b))
        else:
            base_logits = np.zeros(n, dtype=np.float64)

        means = X.mean(axis=0)
        stds = X.std(axis=0)
        stds[stds < 1e-6] = 1.0
        X_norm = (X - means) / stds

        w = np.array([self.weights.get(f, 0.0) for f in feature_keys], dtype=np.float64)
        b = self.bias

        for _ in range(max_iter):
            logits = base_logits + (X_norm @ w + b)
            preds = 1.0 / (1.0 + np.exp(-np.clip(logits, -20.0, 20.0)))
            errors = preds - y

            grad_w = (X_norm.T @ errors) / n + (l2_reg / n) * w
            grad_b = np.mean(errors)

            w -= lr * grad_w
            b -= lr * grad_b

        final_preds = (
            1.0 / (1.0 + np.exp(-np.clip(base_logits + X_norm @ w + b, -20.0, 20.0)))
        ) >= 0.5
        acc = float(np.mean(final_preds == (y >= 0.5)))

        self.weights = {f: float(w[j]) for j, f in enumerate(feature_keys)}
        self.bias = float(b)
        self.feature_means = {f: float(means[j]) for j, f in enumerate(feature_keys)}
        self.feature_stds = {f: float(stds[j]) for j, f in enumerate(feature_keys)}
        self.version += 1

        return {
            "version": self.version,
            "samples": n,
            "false_positives": int(np.sum(y == 0)),
            "true_positives": int(np.sum(y == 1)),
            "accuracy": acc,
            "features_adapted": len(feature_keys),
        }

    def predict_proba(self, features: Mapping[str, Any], base_prob: float = 0.5) -> float:
        """Compute logit-residual adapted attack probability in [0.0, 1.0]."""
        if not self.weights:
            return float(base_prob)

        dot = 0.0
        for f, weight in self.weights.items():
            val = features.get(f)
            if val is not None and isinstance(val, (int, float)) and not math.isnan(val):
                m = self.feature_means.get(f, 0.0)
                s = self.feature_stds.get(f, 1.0)
                dot += weight * ((float(val) - m) / s)

        residual_logit = (dot + self.bias) * self.alpha
        return _sigmoid(_logit(base_prob) + residual_logit)

    def adjust_risk(self, base_risk: int, features: Mapping[str, Any], base_prob: float | None = None) -> int:
        """Calibrate risk score [0..100] via logit-space residual probability."""
        if not self.weights:
            return base_risk
        p_b = float(base_prob) if base_prob is not None else max(1e-3, min(0.999, base_risk / 100.0))
        p_adapted = self.predict_proba(features, base_prob=p_b)
        return int(max(0, min(100, round(p_adapted * 100.0))))

    def to_json(self) -> str:
        return json.dumps({
            "version": self.version,
            "alpha": self.alpha,
            "bias": self.bias,
            "weights": self.weights,
            "feature_means": self.feature_means,
            "feature_stds": self.feature_stds,
        })

    @classmethod
    def from_json(cls, json_str: str) -> TenantAdapter:
        data = json.loads(json_str)
        return cls(
            weights=data.get("weights", {}),
            bias=data.get("bias", 0.0),
            alpha=data.get("alpha", 1.0),
            feature_means=data.get("feature_means", {}),
            feature_stds=data.get("feature_stds", {}),
            version=data.get("version", 1),
        )


class TenantAdapterRegistry:
    """In-memory cache of tenant adapters for real-time inference."""

    def __init__(self):
        self._adapters: dict[str, TenantAdapter] = {}

    def get(self, tenant_id: str) -> TenantAdapter | None:
        return self._adapters.get(tenant_id)

    def set(self, tenant_id: str, adapter: TenantAdapter) -> None:
        self._adapters[tenant_id] = adapter

    def clear(self) -> None:
        self._adapters.clear()


registry = TenantAdapterRegistry()
