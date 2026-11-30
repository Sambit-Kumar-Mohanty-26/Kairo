"""Layer 1: High-Precision Behavioral Network Invariant Rules Engine (Zero-Shot).

Deterministic network invariants calibrated to minimize false positives on
normal TCP/HTTP/SSH traffic while catching extreme volumetric floods and
unreplied port-sweep signatures. Confidences reflect heuristic rule tier
metadata rather than calibrated posterior probabilities.
"""

from __future__ import annotations

from typing import Any, Mapping

AUTH_PORTS = {21, 22, 23, 445, 3389, 1433, 3306, 5432}
WEB_PORTS = {80, 443, 8080, 8443, 8000}


def evaluate_behavioral_invariants(flow: Mapping[str, Any]) -> dict[str, Any] | None:
    """Evaluate a single flow against high-precision deterministic network invariants."""
    raw_port = float(flow.get("Destination Port", flow.get("Dst_Port", flow.get("L4_DST_PORT", 0))))
    dst_port = int(round(raw_port * 65535)) if 0.0 < raw_port <= 1.0 else int(raw_port)
    flow_dur = float(flow.get("Flow Duration", 0.0))  # microseconds
    flow_pkts_s = float(flow.get("Flow Packets/s", 0.0))
    fwd_pkts_s = float(flow.get("Fwd Packets/s", 0.0))
    bwd_pkts_s = float(flow.get("Bwd Packets/s", 0.0))
    bwd_pkt_len_max = float(flow.get("Bwd Packet Length Max", 0.0))
    fwd_pkt_len_max = float(flow.get("Fwd Packet Length Max", 0.0))
    init_win_fwd = float(flow.get("Init_Win_bytes_forward", 0.0))
    init_win_bwd = float(flow.get("Init_Win_bytes_backward", 0.0))

    # 1. Volumetric Floods: extreme sustained packet rate or high-rate unreplied forward flood
    #    (Avoids flagging 2-packet micro-ACKs or normal 0-byte TCP FIN/healthcheck closes on web ports.)
    if (flow_pkts_s > 20_000.0 and flow_dur > 500.0) or (
        fwd_pkts_s > 2500.0 and bwd_pkts_s == 0.0 and bwd_pkt_len_max == 0.0
    ):
        return {
            "attack": "DDoS",
            "confidence": 0.90,
            "confidence_type": "deterministic_rule_tier",
            "rule": "INVARIANT_VOLUMETRIC_FLOOD",
            "evidence": {"flow_pkts_s": flow_pkts_s, "fwd_pkts_s": fwd_pkts_s, "port": dst_port},
        }

    # 2. Port Scan: unreplied tiny SYN/probe on non-web ports with zero backward window
    if (bwd_pkts_s == 0.0 and bwd_pkt_len_max == 0.0) and init_win_fwd > 0 and init_win_bwd == 0:
        if dst_port not in WEB_PORTS and 0 < flow_dur < 150_000 and fwd_pkt_len_max <= 64:
            return {
                "attack": "Port Scan",
                "confidence": 0.88,
                "confidence_type": "deterministic_rule_tier",
                "rule": "INVARIANT_PORT_SWEEP_UNACKED",
                "evidence": {"dst_port": dst_port, "flow_dur_us": flow_dur, "bwd_len": bwd_pkt_len_max},
            }

    # 3. Brute Force: high-frequency bursts on authentication ports (requires active packet rate, not idle probes)
    if dst_port in AUTH_PORTS and 0 < flow_dur < 800_000:
        if bwd_pkt_len_max < 200 and fwd_pkt_len_max < 300 and (flow_pkts_s > 50.0 or (bwd_pkts_s == 0.0 and flow_dur >= 200_000)):
            return {
                "attack": "Brute Force",
                "confidence": 0.85,
                "confidence_type": "deterministic_rule_tier",
                "rule": "INVARIANT_AUTH_PORT_BURST",
                "evidence": {"port": dst_port, "flow_dur": flow_dur, "flow_pkts_s": flow_pkts_s},
            }

    # 4. Unreplied DoS Burst: high-payload short-burst flood with zero reply
    if 0 < flow_dur < 10_000 and fwd_pkt_len_max > 1000 and bwd_pkts_s == 0.0 and flow_pkts_s > 1000.0:
        return {
            "attack": "DoS",
            "confidence": 0.85,
            "confidence_type": "deterministic_rule_tier",
            "rule": "INVARIANT_DOS_UNREPLIED_BURST",
            "evidence": {"fwd_max": fwd_pkt_len_max, "flow_dur": flow_dur},
        }

    return None


def batch_evaluate_invariants(flows: list[Mapping[str, Any]]) -> list[dict[str, Any] | None]:
    """Batch rule evaluation for high-throughput ingestion."""
    return [evaluate_behavioral_invariants(f) for f in flows]
