"""Master Hybrid Engine: 4-Layer Staged Conditional Intrusion Detection.

Executes layers in strict priority & computational cost order with true
short-circuiting (early exit) so resolved flows bypass downstream stages:
- Stage 1 (Layer 4): Global Threat Intelligence & IP Reputation (O(1) lookup)
- Stage 2 (Layer 1): Deterministic Behavioral Invariants (lightweight rules)
- Stage 3 (Layer 3): Pre-Trained Two-Stage Cascade ML (Gate -> Namer)
- Stage 4 (Layer 2): Unsupervised Local Baseline & Anomaly Engine
"""

from __future__ import annotations

from typing import Any, Mapping
import numpy as np

from .config import risk_of
from .infer import load, severity_of
from .rules import evaluate_behavioral_invariants
from .threat_intel import threat_intel
from .anomaly import baseline_engine
from .adapt import registry as adapt_registry


def _cascade_predict_proba(art: dict[str, Any], x_matrix: np.ndarray) -> tuple[np.ndarray, bool]:
    """Compute exact cascade class probabilities matching CascadeClassifier.predict_proba.

    Returns (probabilities, ml_available).
    """
    classes = art["classes"]
    n_flows = len(x_matrix)
    n_classes = len(classes)

    gate_b = art.get("_gate_booster")
    namer_b = art.get("_namer_booster")
    model_obj = art.get("model")

    if gate_b is not None and namer_b is not None:
        mean = art["_mean"]
        scale = art["_scale"]
        x_scaled = (x_matrix - mean) / scale

        p_gate = gate_b.inplace_predict(x_scaled)
        p_attack = p_gate[:, 1] if p_gate.ndim == 2 else p_gate
        gate_thresh = float(art.get("_cascade_thresh", 0.5))
        passed = p_attack > gate_thresh

        normal_idx = int(art.get("_cascade_normal", 0))
        cols = art.get("_cascade_cols", [i for i in range(n_classes) if i != normal_idx])

        out_prob = np.empty((n_flows, n_classes), dtype=np.float64)
        out_prob[:, normal_idx] = 1.0 - p_attack
        if cols:
            out_prob[:, cols] = (p_attack / len(cols))[:, None]
            if np.any(passed):
                share = namer_b.inplace_predict(x_scaled[passed])
                if share.ndim == 1 and len(cols) == 2:
                    share = np.column_stack([1.0 - share, share])
                elif share.ndim == 1:
                    share = share[:, None]
                out_prob[np.ix_(passed, cols)] = share * p_attack[passed][:, None]
        return out_prob, True

    if model_obj is not None:
        if hasattr(model_obj, "predict_proba"):
            return np.asarray(model_obj.predict_proba(x_matrix), dtype=np.float64), True
        preds = np.asarray(model_obj.predict(x_matrix), dtype=int)
        out_prob = np.zeros((n_flows, n_classes), dtype=np.float64)
        for idx, cls_idx in enumerate(preds):
            if 0 <= cls_idx < n_classes:
                out_prob[idx, cls_idx] = 1.0  # preserve predicted class via argmax
        return out_prob, True

    return np.zeros((n_flows, n_classes), dtype=np.float64), False


def hybrid_predict_with_stats(
    flows: list[Mapping[str, Any]],
    model_art: dict | None = None,
    site_calibrated: bool = False,
    tenant_id: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Execute 4-layer staged hybrid prediction and return (verdicts, stage_stats)."""
    if not flows:
        return [], {
            "total": 0,
            "resolved_l4": 0,
            "resolved_l1": 0,
            "evaluated_l3": 0,
            "evaluated_l2": 0,
        }

    art = model_art if model_art is not None else load()
    features = art["features"]
    classes = art["classes"]
    tag = art["metrics"]["tag"]

    n_total = len(flows)
    results: list[dict[str, Any] | None] = [None] * n_total
    stats = {
        "total": n_total,
        "resolved_l4": 0,
        "resolved_l1": 0,
        "evaluated_l3": 0,
        "evaluated_l2": 0,
    }

    # ---- Stage 1 (Layer 4): Threat Intelligence O(1) lookup ----
    after_l4_indices: list[int] = []
    for i, f in enumerate(flows):
        src_ip = str(f.get("source_ip", f.get("IPV4_SRC_ADDR", "")))
        dst_ip = str(f.get("target_ip", f.get("IPV4_DST_ADDR", "")))
        intel_hit = threat_intel.check_ip(src_ip) or threat_intel.check_ip(dst_ip)
        if intel_hit:
            attack = intel_hit["attack"]
            conf = float(intel_hit["confidence"])
            risk = risk_of(attack, conf)
            results[i] = {
                "attack": attack,
                "confidence": round(conf, 4),
                "risk": risk,
                "severity": severity_of(risk),
                "layer": "Layer 4 (Threat Intelligence)",
                "evidence": intel_hit["evidence"],
                "model": f"{tag}:hybrid-4layer",
            }
            stats["resolved_l4"] += 1
        else:
            after_l4_indices.append(i)

    # ---- Stage 2 (Layer 1): Behavioral Invariants (short-circuits ML) ----
    unresolved_indices: list[int] = []
    for i in after_l4_indices:
        rule_hit = evaluate_behavioral_invariants(flows[i])
        if rule_hit:
            attack = rule_hit["attack"]
            conf = float(rule_hit["confidence"])
            risk = risk_of(attack, conf)
            results[i] = {
                "attack": attack,
                "confidence": round(conf, 4),
                "risk": risk,
                "severity": severity_of(risk),
                "layer": "Layer 1 (Behavioral Invariant)",
                "evidence": rule_hit["evidence"],
                "model": f"{tag}:hybrid-4layer",
            }
            stats["resolved_l1"] += 1
        else:
            unresolved_indices.append(i)

    # ---- Stage 3 (Layer 3): Pre-Trained ML Cascade on remaining flows ONLY ----
    if unresolved_indices:
        stats["evaluated_l3"] = len(unresolved_indices)
        x_matrix = np.asarray(
            [[float(flows[i].get(c, 0.0)) for c in features] for i in unresolved_indices],
            dtype=np.float32,
        )
        x_matrix = np.nan_to_num(x_matrix, nan=0.0, posinf=1e6, neginf=-1e6)

        out_prob, ml_available = _cascade_predict_proba(art, x_matrix)
        ml_pred_idx = np.argmax(out_prob, axis=1)
        ml_conf = np.max(out_prob, axis=1)

        # ---- Stage 4 (Layer 2): Unsupervised Anomaly ONLY on Normal / Unavailable flows ----
        normal_positions = [
            pos for pos, idx in enumerate(ml_pred_idx)
            if (not ml_available) or (classes[int(idx)] == "Normal")
        ]
        anomaly_map: dict[int, float] = {}
        if normal_positions:
            stats["evaluated_l2"] = len(normal_positions)
            x_normal_candidates = x_matrix[normal_positions]
            scores = baseline_engine.score_flows(x_normal_candidates)
            for pos, score in zip(normal_positions, scores):
                anomaly_map[pos] = float(score)

        for pos, orig_idx in enumerate(unresolved_indices):
            if ml_available:
                attack = classes[int(ml_pred_idx[pos])]
                conf = float(ml_conf[pos])
                layer = "Layer 3 (Pretrained ML Cascade)"
                evidence: dict[str, Any] = {"ml_confidence": round(conf, 4)}
            else:
                attack = "Normal"
                conf = 0.0
                layer = "Layer 3 (Model Unavailable - Degraded)"
                evidence = {"degraded": True, "ml_available": False}

            if pos in anomaly_map and anomaly_map[pos] > baseline_engine.threshold:
                attack = "Anomaly"
                conf = anomaly_map[pos]
                layer = "Layer 2 (Unsupervised Baseline Anomaly)"
                evidence = {
                    "anomaly_score": round(conf, 4),
                    "calibrated_prob": baseline_engine.is_probability_calibrated,
                    "baseline_source": baseline_engine.baseline_source,
                }

            risk = risk_of(attack, conf) if (ml_available or attack == "Anomaly") else 0

            # Apply tenant-specific logit-space residual adapter calibration
            if tenant_id and ml_available and attack != "Anomaly":
                adapter = adapt_registry.get(tenant_id)
                if adapter is not None:
                    base_risk = risk
                    normal_idx = int(art.get("_cascade_normal", 0))
                    p_attack_base = float(1.0 - out_prob[pos, normal_idx])
                    p_adapted = adapter.predict_proba(flows[orig_idx], base_prob=p_attack_base)
                    risk = int(max(0, min(100, round(p_adapted * 100.0))))
                    evidence["tenant_adapted"] = True
                    evidence["base_risk"] = base_risk
                    evidence["adapter_version"] = adapter.version
                    if attack != "Normal" and p_adapted < 0.5:
                        evidence["suppressed_by_adapter"] = True
                        evidence["original_attack"] = attack
                        attack = "Normal"
                        conf = round(1.0 - p_adapted, 4)
                    elif attack == "Normal" and p_adapted >= 0.5:
                        evidence["promoted_by_adapter"] = True
                        attack = "Malicious (Adapted)"
                        conf = round(p_adapted, 4)

            results[orig_idx] = {
                "attack": attack,
                "confidence": round(conf, 4),
                "risk": risk,
                "severity": severity_of(risk),
                "layer": layer,
                "evidence": evidence,
                "model": f"{tag}:hybrid-4layer",
            }

    return [r for r in results if r is not None], stats


def hybrid_predict(
    flows: list[Mapping[str, Any]],
    model_art: dict | None = None,
    site_calibrated: bool = False,
    tenant_id: str | None = None,
) -> list[dict[str, Any]]:
    """Execute 4-layer staged hybrid prediction across incoming flows."""
    results, _ = hybrid_predict_with_stats(
        flows,
        model_art=model_art,
        site_calibrated=site_calibrated,
        tenant_id=tenant_id,
    )
    return results
