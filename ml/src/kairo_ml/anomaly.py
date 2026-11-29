"""Layer 2: Unsupervised Local Baseline & Anomaly Detection Engine.

Learns the statistical normal baseline of a specific customer network
during passive observation without requiring labeled attack samples.
Uses Isolation Forests and optional Isotonic probability calibration to
detect statistical outliers.
"""

from __future__ import annotations

import logging
from typing import Any
import numpy as np
from sklearn.ensemble import IsolationForest
from sklearn.isotonic import IsotonicRegression

logger = logging.getLogger("kairo.ml.anomaly")


class UnsupervisedBaselineEngine:
    """Site-specific unsupervised anomaly baseline with passive observation support."""

    def __init__(
        self,
        contamination: float = 0.01,
        random_state: int = 42,
        threshold: float = 0.85,
        sensitivity: float = 12.0,
        min_observation_samples: int = 200,
    ) -> None:
        self.contamination = contamination
        self.random_state = random_state
        self.threshold = threshold
        self.sensitivity = sensitivity
        self.min_observation_samples = min_observation_samples
        self.model: IsolationForest | None = None
        self.calibrator: IsotonicRegression | None = None
        self.is_calibrated = False
        self.is_probability_calibrated = False
        self.baseline_source = "uninitialized"  # uninitialized | observed_traffic | bootstrap_prior
        self._observation_buffer: list[np.ndarray] = []
        self.n_samples_observed = 0

    def fit_baseline(self, X_normal: np.ndarray, *, source: str = "observed_traffic") -> None:
        """Calibrate Isolation Forest on a sample of local network traffic."""
        X_arr = np.asarray(X_normal, dtype=np.float32)
        if X_arr.ndim != 2 or len(X_arr) == 0:
            raise ValueError("X_normal must be a non-empty 2D array.")
        self.model = IsolationForest(
            n_estimators=100,
            contamination=self.contamination,
            random_state=self.random_state,
            n_jobs=-1,
        )
        self.model.fit(X_arr)
        self.is_calibrated = True
        self.baseline_source = source
        self.n_samples_observed = len(X_arr)
        logger.info("Layer 2 Isolation Forest calibrated (%s) on %d flows", source, len(X_arr))

    def observe_traffic(self, X_batch: np.ndarray) -> bool:
        """Accumulate real passive traffic and fit once min_observation_samples is reached."""
        X_arr = np.asarray(X_batch, dtype=np.float32)
        if X_arr.ndim != 2 or len(X_arr) == 0:
            return False
        self._observation_buffer.append(X_arr)
        total = sum(len(b) for b in self._observation_buffer)
        if total >= self.min_observation_samples:
            combined = np.vstack(self._observation_buffer)
            self._observation_buffer.clear()
            self.fit_baseline(combined, source="observed_traffic")
            return True
        return False

    def fit_calibrator(self, X_val: np.ndarray, y_val: np.ndarray) -> None:
        """Fit Isotonic Regression on held-out validation flows to map raw scores to probabilities."""
        if not self.is_calibrated or self.model is None:
            raise RuntimeError("Fit baseline before fitting probability calibrator.")
        raw = -self.model.decision_function(X_val)  # higher = more anomalous
        iso = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip")
        iso.fit(raw, np.asarray(y_val, dtype=np.float64))
        self.calibrator = iso
        self.is_probability_calibrated = True

    def calibrate_from_model(self, model_art: dict[str, Any] | None = None) -> bool:
        """Bootstrap prior from training scaler statistics when no site traffic is observed yet.

        Note: Explicitly marks baseline_source='bootstrap_prior' so callers and evaluations
        can distinguish a synthetic prior from genuine observed network traffic.
        """
        if model_art is None:
            from .infer import load
            try:
                model_art = load()
            except Exception as e:
                logger.debug("Deferred Layer 2 calibration: %s", e)
                model_art = None

        n_features = 20
        mean = None
        std = None
        if model_art:
            n_features = len(model_art.get("features", []))
            model = model_art.get("model")
            scaler = getattr(model, "named_steps", {}).get("scale", None) if model else None
            if scaler is not None and hasattr(scaler, "mean_") and hasattr(scaler, "var_"):
                mean = np.asarray(scaler.mean_, dtype=np.float32)
                std = np.sqrt(np.maximum(scaler.var_, 1e-6)).astype(np.float32)

        rng = np.random.RandomState(self.random_state)
        if mean is not None and std is not None:
            X_prior = rng.normal(loc=mean, scale=std * 0.4, size=(400, len(mean))).astype(np.float32)
        else:
            k = n_features if n_features > 0 else 20
            X_prior = rng.normal(loc=10.0, scale=1.0, size=(400, k)).astype(np.float32)

        self.fit_baseline(X_prior, source="bootstrap_prior")
        return True

    def score_flows(self, X: np.ndarray) -> np.ndarray:
        """Return anomaly score in [0.0, 1.0] (higher = more anomalous).

        Returns calibrated probabilities if fit_calibrator() was called, otherwise
        a monotonic logistic-squashed anomaly score (not a calibrated probability).
        """
        if len(X) == 0:
            return np.zeros(0, dtype=np.float32)

        if not self.is_calibrated or self.model is None:
            return np.zeros(len(X), dtype=np.float32)

        if hasattr(self.model, "n_features_in_") and self.model.n_features_in_ != X.shape[1]:
            return np.zeros(len(X), dtype=np.float32)

        try:
            raw_scores = self.model.decision_function(X)
            if self.calibrator is not None and self.is_probability_calibrated:
                return np.asarray(self.calibrator.predict(-raw_scores), dtype=np.float32)
            # Monotonic normalized anomaly score (bounded [0, 1])
            scores = 1.0 / (1.0 + np.exp(np.clip(raw_scores * self.sensitivity, -30.0, 30.0)))
            return scores.astype(np.float32)
        except Exception:
            return np.zeros(len(X), dtype=np.float32)

    def get_status(self) -> dict[str, Any]:
        return {
            "is_calibrated": self.is_calibrated,
            "baseline_source": self.baseline_source,
            "is_probability_calibrated": self.is_probability_calibrated,
            "threshold": self.threshold,
            "n_samples_observed": self.n_samples_observed,
        }


baseline_engine = UnsupervisedBaselineEngine()
