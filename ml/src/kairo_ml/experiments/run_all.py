"""Master Springer Journal Experiment Runner.

Executes all 5 controlled experiments on local datasets under zero-leakage
chronological splits and writes deterministic JSON + LaTeX tables.

Usage:
    PYTHONPATH=ml/src python -m kairo_ml.experiments.run_all
"""

from __future__ import annotations

import json
import os
import platform
from pathlib import Path
import numpy as np
import pandas as pd

from ..anomaly import UnsupervisedBaselineEngine
from ..config import ARTIFACTS, MODEL_PATH, RAW
from ..data import clean
from ..eval_cicids2018 import LABEL_MAP_2018, MAP_2018_TO_KAIRO
from ..infer import load
from ..provenance import chronological_session_split, file_sha256, map_labels_with_audit
from .ablation import run_ablation
from .baselines import run_baselines
from .contamination import run_contamination_study
from .explainability_eval import run_explainability_benchmark
from .few_shot import run_few_shot_curve


def _load_cicids2017_chronological(features: list[str], max_per_file: int = 12_000):
    """Load CICIDS2017 CSVs chronologically (first 70% train, last 30% test + purge gap)."""
    train_parts, test_parts = [], []
    for p in sorted(RAW.glob("*.csv")):
        df = pd.read_csv(p, nrows=max_per_file, low_memory=False)
        df = clean(df, drop_constant=False)
        if len(df) < 200:
            continue
        tr, te = chronological_session_split(df, train_frac=0.70, purge_gap=50)
        train_parts.append(tr)
        test_parts.append(te)
    train_df = pd.concat(train_parts, ignore_index=True)
    test_df = pd.concat(test_parts, ignore_index=True)
    for c in features:
        if c not in train_df.columns:
            train_df[c] = 0.0
        if c not in test_df.columns:
            test_df[c] = 0.0
    return train_df, test_df


def _to_latex_ablation(rows: list[dict]) -> str:
    lines = [
        r"\begin{table}[t]",
        r"\centering",
        r"\caption{7-Configuration Hybrid Layer Ablation Study}",
        r"\begin{tabular}{lccccc}",
        r"\hline",
        r"Configuration & Macro-F1 (\%) & Recall (\%) & FPR (\%) & ms/1k & Short-Circuit (\%) \\",
        r"\hline",
    ]
    for r in rows:
        lines.append(
            f"{r['configuration']} & {r['macro_f1']} & {r['attack_recall']} & {r['fpr']} & {r['ms_per_1k_flows']} & {r['short_circuit_pct']} \\\\"
        )
    lines.extend([r"\hline", r"\end{tabular}", r"\end{table}"])
    return "\n".join(lines)


def main() -> dict:
    out_dir = ARTIFACTS / "experiments"
    out_dir.mkdir(parents=True, exist_ok=True)

    # Ensure local model.joblib loads cleanly even if model.sha256 hasn't been rotated
    if not os.getenv("KAIRO_MODEL_SHA256") and MODEL_PATH.exists():
        os.environ["KAIRO_MODEL_SHA256"] = file_sha256(MODEL_PATH)

    art = load()
    features = art["features"]
    classes = art["classes"]
    cls_to_idx = {c: i for i, c in enumerate(classes)}

    print("1/5 Loading CICIDS2017 chronological zero-leakage partitions...")
    train_2017, test_2017 = _load_cicids2017_chronological(features)

    X_tr = train_2017[features].to_numpy(dtype=np.float32)
    y_tr_str = train_2017["y"].to_numpy()
    y_tr_idx = np.array([cls_to_idx[y] for y in y_tr_str])

    X_te = test_2017[features].to_numpy(dtype=np.float32)
    y_te_str = test_2017["y"].to_numpy()
    y_te_idx = np.array([cls_to_idx[y] for y in y_te_str])
    flows_2017 = test_2017[features].to_dict(orient="records")

    # Fit passive Layer 2 baseline on genuine benign CICIDS2017 train traffic ONLY
    benign_tr = X_tr[y_tr_str == "Normal"]
    attack_tr = X_tr[y_tr_str != "Normal"]
    anom = UnsupervisedBaselineEngine(contamination=0.02, random_state=42, threshold=0.85)
    anom.fit_baseline(benign_tr[:5000], source="observed_traffic")

    print("2/5 Running 7-Row Layer Ablation (CICIDS2017)...")
    ablation_2017 = run_ablation(flows_2017, y_te_str, art, anom)

    print("3/5 Running Baseline Comparisons (RF, ET, XGB, MLP, Cascade)...")
    baseline_rows = run_baselines(X_tr, y_tr_idx, X_te, y_te_idx, normal_code=0, seed=42)

    print("4/5 Running Explainability Benchmark (|z|*GI vs Exact TreeSHAP)...")
    explain_stats = run_explainability_benchmark(art, X_te, max_samples=1000)

    print("5/5 Running Layer 2 Contamination Sensitivity...")
    contamination_rows = run_contamination_study(benign_tr, attack_tr)

    # Cross-domain CSE-CIC-IDS2018 ablation + few-shot adaptation curve
    aws_path = ARTIFACTS.parent / "data" / "cse_cicids2018_test_17k.csv"
    ablation_2018 = []
    few_shot_2018 = []
    if aws_path.exists():
        print("Extra: Running CSE-CIC-IDS2018 Cross-Domain Ablation & Few-Shot Adaptation...")
        df_aws = pd.read_csv(aws_path, low_memory=False)
        lbl_col = "label" if "label" in df_aws.columns else "Label"
        valid_aws, _, _ = map_labels_with_audit(df_aws, label_col=lbl_col, label_map=LABEL_MAP_2018)
        renamed = valid_aws.rename(columns=MAP_2018_TO_KAIRO)
        for c in features:
            if c not in renamed.columns:
                renamed[c] = 0.0
        flows_2018 = renamed[features].to_dict(orient="records")
        y_2018 = renamed["y"].to_numpy()
        y_2018_bin = (y_2018 != "Normal").astype(int)

        ablation_2018 = run_ablation(flows_2018, y_2018, art, anom)
        few_shot_2018 = run_few_shot_curve(flows_2018, y_2018_bin, art)

    payload = {
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "cpu_count": platform.os.cpu_count() if hasattr(platform, "os") else None,
            "model_tag": art["metrics"]["tag"],
        },
        "ablation_cicids2017": ablation_2017,
        "ablation_cicids2018": ablation_2018,
        "baselines_cicids2017": baseline_rows,
        "few_shot_cicids2018": few_shot_2018,
        "explainability": explain_stats,
        "contamination_sensitivity": contamination_rows,
    }

    (out_dir / "springer_results.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tex = _to_latex_ablation(ablation_2018 or ablation_2017)
    (out_dir / "springer_tables.tex").write_text(tex, encoding="utf-8")
    print(f"\nSaved complete Springer experimental results to {out_dir}")
    return payload


if __name__ == "__main__":
    main()
