"""Phase 5 Hardware-Backed System Benchmark Suite.

Measures and records reproducible systems metrics:
1. Hardware & runtime environment (CPU cores, OS, Python/XGBoost versions)
2. Hybrid 4-layer inference p50/p95/p99 latency & throughput (0% vs 40% short-circuit)
3. Wire-format JSON gzip bandwidth reduction
4. Durable edge queue persistence & recovery fidelity
"""

from __future__ import annotations

import gzip
import json
import os
import platform
import sys
import tempfile
import time
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ml" / "src"))
sys.path.insert(0, str(ROOT / "agent"))

from kairo_ml.anomaly import UnsupervisedBaselineEngine
from kairo_ml.config import ARTIFACTS, MODEL_PATH
from kairo_ml.hybrid import hybrid_predict_with_stats
from kairo_ml.infer import load
from kairo_ml.provenance import file_sha256
from durable_queue import DurableQueue


def _make_flows(features: list[str], n: int, short_circuit_frac: float) -> list[dict]:
    rng = np.random.RandomState(42)
    flows = []
    n_l4 = int(n * (short_circuit_frac / 2.0))
    n_l1 = int(n * (short_circuit_frac / 2.0))
    for i in range(n):
        f = {c: float(abs(rng.normal(100.0, 20.0))) for c in features}
        if i < n_l4:
            f["source_ip"] = "198.51.100.25"  # L4 Threat Intel hit
            f["target_ip"] = "10.0.0.5"
        elif i < n_l4 + n_l1:
            f["source_ip"] = "10.0.0.10"
            f["target_ip"] = "10.0.0.5"
            f["Destination Port"] = 80.0
            f["Flow Packets/s"] = 5000.0  # L1 Behavioral Rule hit
            f["Fwd Packets/s"] = 3000.0
            f["Bwd Packets/s"] = 0.0
            f["Bwd Packet Length Max"] = 0.0
        else:
            f["source_ip"] = "10.0.0.10"
            f["target_ip"] = "10.0.0.5"
            f["Destination Port"] = 443.0
            f["Flow Packets/s"] = 12.0
            f["Fwd Packets/s"] = 6.0
            f["Bwd Packets/s"] = 6.0
            f["Bwd Packet Length Max"] = 1400.0
            f["Flow Duration"] = 2_000_000.0
        flows.append(f)
    return flows


def _bench_batch(art: dict, flows: list[dict], iters: int = 30, warmup: int = 5) -> dict:
    for _ in range(warmup):
        hybrid_predict_with_stats(flows, model_art=art)

    latencies_ms = []
    last_stats = {}
    for _ in range(iters):
        t0 = time.perf_counter()
        _, last_stats = hybrid_predict_with_stats(flows, model_art=art)
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)

    arr = np.array(latencies_ms)
    mean_ms = float(np.mean(arr))
    return {
        "batch_size": len(flows),
        "iterations": iters,
        "p50_ms": round(float(np.percentile(arr, 50)), 3),
        "p95_ms": round(float(np.percentile(arr, 95)), 3),
        "p99_ms": round(float(np.percentile(arr, 99)), 3),
        "mean_ms": round(mean_ms, 3),
        "throughput_flows_per_sec": round(len(flows) * 1000.0 / max(mean_ms, 1e-6), 1),
        "last_stage_stats": last_stats,
    }


def main() -> dict:
    if not os.getenv("KAIRO_MODEL_SHA256") and MODEL_PATH.exists():
        os.environ["KAIRO_MODEL_SHA256"] = file_sha256(MODEL_PATH)

    art = load()
    features = art["features"]

    # Ensure Layer 2 baseline is initialized
    anom = UnsupervisedBaselineEngine(contamination=0.01, random_state=42)
    anom.calibrate_from_model(art)

    # 1. Inference latency & throughput benchmarks
    flows_50_ml = _make_flows(features, 50, short_circuit_frac=0.0)
    flows_50_sc = _make_flows(features, 50, short_circuit_frac=0.40)
    flows_1k_ml = _make_flows(features, 1000, short_circuit_frac=0.0)
    flows_1k_sc = _make_flows(features, 1000, short_circuit_frac=0.40)

    bench_50_ml = _bench_batch(art, flows_50_ml, iters=30, warmup=5)
    bench_50_sc = _bench_batch(art, flows_50_sc, iters=30, warmup=5)
    bench_1k_ml = _bench_batch(art, flows_1k_ml, iters=10, warmup=2)
    bench_1k_sc = _bench_batch(art, flows_1k_sc, iters=10, warmup=2)

    # 2. Gzip bandwidth reduction benchmark (100-flow ingest batch)
    batch_100 = _make_flows(features, 100, short_circuit_frac=0.0)
    raw_json = json.dumps({"flows": batch_100}).encode("utf-8")
    gz_json = gzip.compress(raw_json, compresslevel=6)
    reduction_pct = 100.0 * (1.0 - len(gz_json) / max(len(raw_json), 1))

    # 3. Durable edge queue persistence & recovery benchmark
    with tempfile.TemporaryDirectory(prefix="kairo-bench-q-", ignore_cleanup_errors=True) as tmpdir:
        q_path = Path(tmpdir) / "queue.db"
        q1 = DurableQueue(db_path=str(q_path), max_batches=100)
        for idx in range(50):
            q1.enqueue(f"batch-{idx}", batch_100[:10])
        del q1

        # Re-open from disk (simulating edge process restart)
        q2 = DurableQueue(db_path=str(q_path), max_batches=100)
        recovered = q2.peek(limit=100)
        for batch_id, _, _ in recovered:
            q2.acknowledge(batch_id)
        del q2

    report = {
        "hardware": {
            "platform": platform.platform(),
            "processor": platform.processor(),
            "cpu_logical_cores": os.cpu_count(),
            "python_version": platform.python_version(),
            "model_tag": art["metrics"]["tag"],
            "feature_count": len(features),
        },
        "inference_benchmarks": {
            "batch_50_no_short_circuit": bench_50_ml,
            "batch_50_40pct_short_circuit": bench_50_sc,
            "batch_1000_no_short_circuit": bench_1k_ml,
            "batch_1000_40pct_short_circuit": bench_1k_sc,
        },
        "telemetry_compression": {
            "flows": 100,
            "raw_bytes": len(raw_json),
            "gzip_bytes": len(gz_json),
            "bandwidth_reduction_pct": round(reduction_pct, 2),
        },
        "durable_edge_queue": {
            "batches_enqueued": 50,
            "batches_recovered_after_restart": len(recovered),
            "recovery_pct": round(100.0 * len(recovered) / 50.0, 1),
        },
    }

    out_path = ARTIFACTS / "experiments" / "system_benchmark.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    print(f"\nSaved system benchmark report to {out_path}")
    return report


if __name__ == "__main__":
    main()
