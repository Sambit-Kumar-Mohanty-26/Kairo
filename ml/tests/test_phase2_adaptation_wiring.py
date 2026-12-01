"""Phase 2 Verification Tests: End-to-End Closed-Loop Tenant Adaptation Wiring."""

from __future__ import annotations

import os
import tempfile
import numpy as np
import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

os.environ.setdefault("KAIRO_ARTIFACTS", tempfile.mkdtemp(prefix="kairo-phase2-"))
os.environ.setdefault("KAIRO_ML_TOKEN", "test-token")
os.environ.setdefault("ALLOWED_ORIGINS", "http://localhost:3000")

from kairo_ml.adapt import registry as adapt_registry  # noqa: E402
from kairo_ml.anomaly import baseline_engine  # noqa: E402
from kairo_ml.hybrid import hybrid_predict  # noqa: E402
from kairo_ml.service import (  # noqa: E402
    ML_TOKEN,
    AdaptCalibrateRequest,
    AdaptLoadRequest,
    adapt_calibrate,
    adapt_load,
    require_ml_auth,
)


class _DummyAttackModel:
    """Simulates a base ML model that flags high-byte backup flows as DDoS (false positive)."""

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        out = np.zeros((len(X), 2), dtype=np.float64)
        for i, row in enumerate(X):
            if row[1] > 1_000_000:
                out[i] = [0.08, 0.92]  # predicts DDoS with 0.92 conf -> base risk 90
            else:
                out[i] = [0.95, 0.05]
        return out


def test_ml_auth_guard_enforced_on_adapt_routes():
    with pytest.raises(HTTPException) as exc:
        require_ml_auth(None)
    assert exc.value.status_code == 401

    with pytest.raises(HTTPException) as exc_bad:
        require_ml_auth(HTTPAuthorizationCredentials(scheme="Bearer", credentials="wrong-secret"))
    assert exc_bad.value.status_code == 401

    # Valid token passes cleanly
    require_ml_auth(HTTPAuthorizationCredentials(scheme="Bearer", credentials=ML_TOKEN))


def test_end_to_end_tenant_adaptation_wiring_and_isolation():
    adapt_registry.clear()
    baseline_engine.is_calibrated = False

    art = {
        "features": ["duration", "bytes_in", "dest_port"],
        "classes": ["Normal", "DDoS"],
        "metrics": {"tag": "phase2-test"},
        "_mean": np.zeros(3, dtype=np.float32),
        "_scale": np.ones(3, dtype=np.float32),
        "_gate_booster": None,
        "_namer_booster": None,
        "model": _DummyAttackModel(),
    }

    backup_flow = {"duration": 120.0, "bytes_in": 5_000_000.0, "dest_port": 8443.0}

    # 1. Before adaptation: base model flags backup flow as high-risk DDoS
    pre = hybrid_predict([backup_flow], model_art=art, tenant_id="org-bank-001")[0]
    assert pre["attack"] == "DDoS"
    assert pre["risk"] >= 80

    # 2. Calibrate via /v1/adapt/calibrate handler using analyst triage feedback
    fp_samples = [
        {"duration": 115.0 + i, "bytes_in": 4_800_000.0 + i * 10000, "dest_port": 8443.0}
        for i in range(15)
    ]
    tp_samples = [
        {"duration": 0.2, "bytes_in": 1200.0, "dest_port": 80.0}
        for _ in range(15)
    ]
    # 2a. Without a loaded base model, default allow_unanchored_fallback=False must fail closed (503)
    with pytest.raises(HTTPException) as exc_fail_closed:
        adapt_calibrate(
            AdaptCalibrateRequest(
                tenant_id="org-bank-001",
                samples=fp_samples + tp_samples,
                labels=[0] * 15 + [1] * 15,
            )
        )
    assert exc_fail_closed.value.status_code == 503

    # 2b. With explicit allow_unanchored_fallback=True (isolated test without model.joblib), calibration succeeds
    body = adapt_calibrate(
        AdaptCalibrateRequest(
            tenant_id="org-bank-001",
            samples=fp_samples + tp_samples,
            labels=[0] * 15 + [1] * 15,
            allow_unanchored_fallback=True,
        )
    )
    assert body["ok"] is True
    assert body["metrics"]["samples"] == 30
    weights_json = body["weights_json"]

    # 3. After adaptation: bank-001 sees suppressed false positive (< 50 risk, Normal)
    post_bank = hybrid_predict([backup_flow], model_art=art, tenant_id="org-bank-001")[0]
    assert post_bank["evidence"]["tenant_adapted"] is True
    assert post_bank["risk"] < 50
    assert post_bank["evidence"]["suppressed_by_adapter"] is True
    assert post_bank["attack"] == "Normal"

    # 3b. Missed attack promotion: base model says Normal (0.05), adapter promotes to Malicious
    missed_attack_flow = {"duration": 0.2, "bytes_in": 1200.0, "dest_port": 80.0}
    pre_missed = hybrid_predict([missed_attack_flow], model_art=art, tenant_id="org-other-999")[0]
    assert pre_missed["attack"] == "Normal"
    post_promoted = hybrid_predict([missed_attack_flow], model_art=art, tenant_id="org-bank-001")[0]
    assert post_promoted["evidence"]["promoted_by_adapter"] is True
    assert post_promoted["attack"] == "Malicious (Adapted)"
    assert post_promoted["risk"] >= 50

    # 4. Tenant Isolation: another org without adapter still gets unadapted base verdict
    post_other = hybrid_predict([backup_flow], model_art=art, tenant_id="org-other-999")[0]
    assert post_other["attack"] == "DDoS"
    assert post_other["risk"] >= 80
    assert "tenant_adapted" not in post_other["evidence"]

    # 5. Hydrate persisted adapter into fresh registry via /v1/adapt/load handler
    adapt_registry.clear()
    load_body = adapt_load(
        AdaptLoadRequest(tenant_id="org-bank-001", weights_json=weights_json)
    )
    assert load_body["ok"] is True
    post_reloaded = hybrid_predict([backup_flow], model_art=art, tenant_id="org-bank-001")[0]
    assert post_reloaded["risk"] == post_bank["risk"]
    assert post_reloaded["attack"] == "Normal"
