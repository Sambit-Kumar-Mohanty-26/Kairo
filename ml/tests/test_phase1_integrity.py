"""Phase 1 Verification Tests: Inference Integrity, Short-Circuiting & Calibration."""

from __future__ import annotations

import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from kairo_ml.anomaly import UnsupervisedBaselineEngine, baseline_engine
from kairo_ml.cascade import Cascade
from kairo_ml.hybrid import _cascade_predict_proba, hybrid_predict_with_stats


class _SpyModel:
    """Tracks exact number of rows passed to predict_proba to prove short-circuiting."""

    def __init__(self, probs_per_row: list[float]):
        self.called_with_rows = 0
        self._probs = probs_per_row

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        self.called_with_rows += len(X)
        out = np.zeros((len(X), len(self._probs)), dtype=np.float64)
        for i in range(len(X)):
            out[i] = self._probs
        return out


def test_short_circuiting_skips_ml_for_resolved_flows():
    # Ensure baseline_engine does not fire unexpectedly
    baseline_engine.is_calibrated = False

    spy = _SpyModel([0.82, 0.18])
    art = {
        "features": ["Destination Port", "Flow Packets/s", "Fwd Packets/s", "Bwd Packets/s", "Bwd Packet Length Max"],
        "classes": ["Normal", "DDoS"],
        "metrics": {"tag": "spy-test"},
        "_mean": np.zeros(5, dtype=np.float32),
        "_scale": np.ones(5, dtype=np.float32),
        "_gate_booster": None,
        "_namer_booster": None,
        "model": spy,
    }

    flows = [
        # Flow 0: Layer 4 Threat Intel hit -> must NOT reach ML
        {"source_ip": "198.51.100.25", "Destination Port": 80, "Flow Packets/s": 10.0},
        # Flow 1: Layer 1 Behavioral Invariant (volumetric flood) -> must NOT reach ML
        {"source_ip": "10.0.0.5", "Destination Port": 80, "Flow Packets/s": 5000.0, "Fwd Packets/s": 3000.0, "Bwd Packets/s": 0.0, "Bwd Packet Length Max": 0.0},
        # Flow 2: Normal flow -> MUST reach ML
        {"source_ip": "10.0.0.8", "Destination Port": 443, "Flow Packets/s": 12.0, "Fwd Packets/s": 6.0, "Bwd Packets/s": 6.0, "Bwd Packet Length Max": 1400.0, "Flow Duration": 2_000_000},
    ]

    verdicts, stats = hybrid_predict_with_stats(flows, model_art=art)

    assert stats["total"] == 3
    assert stats["resolved_l4"] == 1
    assert stats["resolved_l1"] == 1
    assert stats["evaluated_l3"] == 1
    assert spy.called_with_rows == 1, f"ML should only run on 1 unresolved flow, ran on {spy.called_with_rows}"
    assert verdicts[0]["layer"] == "Layer 4 (Threat Intelligence)"
    assert verdicts[1]["layer"] == "Layer 1 (Behavioral Invariant)"
    assert verdicts[2]["layer"] == "Layer 3 (Pretrained ML Cascade)"
    assert abs(verdicts[2]["confidence"] - 0.82) < 1e-4


def test_no_hardcoded_confidence_when_model_unavailable():
    baseline_engine.is_calibrated = False
    art = {
        "features": ["f1", "f2"],
        "classes": ["Normal", "DDoS"],
        "metrics": {"tag": "no-ml"},
        "_mean": np.zeros(2, dtype=np.float32),
        "_scale": np.ones(2, dtype=np.float32),
        "_gate_booster": None,
        "_namer_booster": None,
        "model": None,
    }
    verdicts, _ = hybrid_predict_with_stats([{"f1": 1.0, "f2": 2.0}], model_art=art)
    v = verdicts[0]
    assert v["confidence"] == 0.0
    assert v["risk"] == 0
    assert v["layer"] == "Layer 3 (Model Unavailable - Degraded)"
    assert v["evidence"]["degraded"] is True


def test_cascade_probability_equivalence_between_standard_and_fast_path():
    rng = np.random.RandomState(42)
    X = rng.normal(size=(120, 6)).astype(np.float32)
    # 3 classes: 0=Normal, 1=DDoS, 2=Port Scan
    y = np.array([0] * 60 + [1] * 30 + [2] * 30)
    X[y == 1] += 3.0
    X[y == 2] -= 3.0

    pipe = Pipeline([
        ("scale", StandardScaler()),
        ("cascade", Cascade(seed=42, normal=0, namer="xgb")),
    ])
    pipe.fit(X, y)

    scaler = pipe.named_steps["scale"]
    cascade = pipe.named_steps["cascade"]
    mean = scaler.mean_.astype(np.float32)
    scale = np.sqrt(scaler.var_ + 1e-12).astype(np.float32)

    art = {
        "features": [f"f{i}" for i in range(6)],
        "classes": ["Normal", "DDoS", "Port Scan"],
        "metrics": {"tag": "equiv-test"},
        "_mean": mean,
        "_scale": scale,
        "_gate_booster": cascade.gate_.get_booster(),
        "_namer_booster": cascade.namer_.get_booster(),
        "_cascade_normal": cascade.normal,
        "_cascade_thresh": cascade.THRESHOLD,
        "_cascade_cols": [list(cascade.classes_).index(c) for c in cascade.attack_classes_],
        "model": pipe,
    }

    X_test = rng.normal(size=(25, 6)).astype(np.float32)
    X_test[:8] += 3.0
    X_test[8:16] -= 3.0

    expected_probs = pipe.predict_proba(X_test)
    fast_probs, ml_ok = _cascade_predict_proba(art, X_test)

    assert ml_ok is True
    assert np.allclose(expected_probs, fast_probs, atol=1e-5)
    assert np.array_equal(np.argmax(expected_probs, axis=1), np.argmax(fast_probs, axis=1))


def test_anomaly_passive_observation_and_isotonic_calibration():
    engine = UnsupervisedBaselineEngine(contamination=0.05, random_state=42, min_observation_samples=100)
    assert engine.baseline_source == "uninitialized"

    rng = np.random.RandomState(42)
    # Feed passive traffic in 2 batches of 50
    assert engine.observe_traffic(rng.normal(loc=5.0, scale=0.5, size=(50, 4))) is False
    assert engine.is_calibrated is False
    assert engine.observe_traffic(rng.normal(loc=5.0, scale=0.5, size=(50, 4))) is True
    assert engine.is_calibrated is True
    assert engine.baseline_source == "observed_traffic"
    assert engine.n_samples_observed == 100

    # Fit isotonic calibrator on validation split
    X_val = np.vstack([
        rng.normal(loc=5.0, scale=0.5, size=(50, 4)),
        rng.normal(loc=25.0, scale=1.0, size=(50, 4)),
    ])
    y_val = np.array([0] * 50 + [1] * 50)
    engine.fit_calibrator(X_val, y_val)

    assert engine.is_probability_calibrated is True
    p_norm = engine.score_flows(rng.normal(loc=5.0, scale=0.5, size=(10, 4)))
    p_anom = engine.score_flows(rng.normal(loc=25.0, scale=1.0, size=(10, 4)))
    assert np.mean(p_norm) < 0.2
    assert np.mean(p_anom) > 0.8
