"""Master Springer Journal Experiment Runner (Zero-Leakage Frozen Research Model).

1. Loads full CICIDS2017 capture-day CSVs (no head-row truncation) and splits each
   file chronologically (70% train / 50-row purge gap / 30% test).
2. Fits feature selection, StandardScaler, and a fresh Two-Stage Cascade model
   STRICTLY on the chronological training partition (zero test leakage).
3. Evaluates that exact frozen research model on:
   - CICIDS2017 held-out chronological test partition (ablation, baselines, TreeSHAP, contamination)
   - UNSW-NB15 cross-domain transfer (zero-shot ablation + 0-15% logit-residual few-shot)
   - CSE-CIC-IDS2018 cross-domain transfer (zero-shot ablation + 0-15% logit-residual few-shot)
4. Saves deterministic JSON + LaTeX tables.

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
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from ..anomaly import UnsupervisedBaselineEngine
from ..cascade import Cascade
from ..config import ARTIFACTS, CLASSES, RAW
from ..data import cap, clean
from ..eval_cicids2018 import LABEL_MAP_2018, MAP_2018_TO_KAIRO
from ..generalize import RENAME as UNSW_RENAME, UNSW as UNSW_DIR, UNSW_LABELS
from ..provenance import chronological_session_split, map_labels_with_audit
from ..selection import select
from .ablation import CONFIGS, _eval_config, run_ablation
from .baselines import run_baselines
from .contamination import run_contamination_study
from .explainability_eval import run_explainability_benchmark
from .few_shot import run_few_shot_curve


def _load_cicids2017_full_chronological(
    train_cap_per_class: int = 12_000,
    test_cap_per_class: int = 6_000,
    seed: int = 42,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, dict]:
    """Read ALL rows of all 8 CICIDS2017 CSVs, split chronologically per file."""
    train_parts, test_parts, test_uncapped_parts = [], [], []
    total_raw_rows = 0
    total_finite_rows = 0

    for p in sorted(RAW.glob("*.csv")):
        df_raw = pd.read_csv(p, low_memory=False)
        total_raw_rows += len(df_raw)
        df_clean = clean(df_raw, drop_constant=False)
        total_finite_rows += len(df_clean)
        if len(df_clean) < 200:
            continue
        tr, te = chronological_session_split(df_clean, train_frac=0.70, purge_gap=50)
        train_parts.append(cap(tr, min(train_cap_per_class, len(tr)), seed=seed))
        test_parts.append(cap(te, min(test_cap_per_class, len(te)), seed=seed))
        test_uncapped_parts.append(te)

    train_df = cap(pd.concat(train_parts, ignore_index=True), train_cap_per_class, seed=seed)
    test_df = cap(pd.concat(test_parts, ignore_index=True), test_cap_per_class, seed=seed)
    test_uncapped_df = pd.concat(test_uncapped_parts, ignore_index=True)

    # Align numeric columns present in both partitions
    common_cols = sorted(
        set(train_df.select_dtypes(include=[np.number]).columns)
        & set(test_df.select_dtypes(include=[np.number]).columns)
    )
    train_df = train_df[common_cols + ["y"]].fillna(0.0)
    test_df = test_df[common_cols + ["y"]].fillna(0.0)
    test_uncapped_df = test_uncapped_df[common_cols + ["y"]].fillna(0.0)

    prov = {
        "dataset": "CICIDS2017",
        "sampling_note": "full_8_files_chronological_70_30_with_50row_purge",
        "total_raw_rows": total_raw_rows,
        "total_finite_rows": total_finite_rows,
        "train_rows": int(len(train_df)),
        "test_rows_balanced": int(len(test_df)),
        "test_rows_uncapped": int(len(test_uncapped_df)),
        "train_class_counts": {str(k): int(v) for k, v in train_df["y"].value_counts().items()},
        "test_class_counts_balanced": {str(k): int(v) for k, v in test_df["y"].value_counts().items()},
        "test_class_counts_uncapped": {str(k): int(v) for k, v in test_uncapped_df["y"].value_counts().items()},
    }
    return train_df, test_df, test_uncapped_df, prov


def _train_frozen_research_model(
    train_df: pd.DataFrame, k: int = 30, seed: int = 42
) -> tuple[dict, list[str], dict]:
    """Fit feature selection, scaler, and Cascade strictly on train_df."""
    all_num = [c for c in train_df.columns if c != "y"]
    features, sel_trace = select(train_df[all_num], train_df["y"], k=k, seed=seed)

    cls_to_idx = {c: i for i, c in enumerate(CLASSES)}
    X_tr = train_df[features].to_numpy(dtype=np.float32)
    y_tr = np.array([cls_to_idx[y] for y in train_df["y"]])

    pipe = Pipeline([
        ("scale", StandardScaler()),
        ("cascade", Cascade(seed=seed, normal=0, namer="xgb")),
    ])
    pipe.fit(X_tr, y_tr)

    scaler = pipe.named_steps["scale"]
    cascade = pipe.named_steps["cascade"]
    gate_fi = getattr(cascade.gate_, "feature_importances_", None)
    gi = np.asarray(gate_fi, dtype=np.float32) if gate_fi is not None else np.full(len(features), 1.0 / len(features), dtype=np.float32)

    art = {
        "features": features,
        "classes": list(CLASSES),
        "metrics": {"tag": "research-frozen-cicids2017"},
        "_mean": scaler.mean_.astype(np.float32),
        "_scale": np.sqrt(scaler.var_ + 1e-12).astype(np.float32),
        "_gi": gi,
        "_gate_booster": cascade.gate_.get_booster(),
        "_namer_booster": cascade.namer_.get_booster() if hasattr(cascade.namer_, "get_booster") else None,
        "_cascade_normal": cascade.normal,
        "_cascade_thresh": cascade.THRESHOLD,
        "_cascade_cols": [list(cascade.classes_).index(c) for c in cascade.attack_classes_],
        "model": pipe,
    }
    return art, features, sel_trace


def _load_unsw_sample(features: list[str], max_rows: int = 30_000, seed: int = 42) -> tuple[list[dict], np.ndarray, np.ndarray, dict] | None:
    data_p = UNSW_DIR / "Data.csv"
    lbl_p = UNSW_DIR / "Label.csv"
    if not data_p.exists() or not lbl_p.exists():
        return None
    df_d = pd.read_csv(data_p, low_memory=False)
    df_l = pd.read_csv(lbl_p, low_memory=False)
    df_d["raw_code"] = df_l.iloc[:, 0].values
    df_d = df_d.rename(columns=UNSW_RENAME)

    # Stratified sample across all raw UNSW families, then restore original chronological capture order
    rng_sample = df_d.groupby("raw_code", group_keys=False).apply(
        lambda g: g.sample(min(len(g), max(500, max_rows // 10)), random_state=seed),
        include_groups=True,
    ).sort_index().reset_index(drop=True)

    for c in features:
        if c not in rng_sample.columns:
            rng_sample[c] = 0.0
    rng_sample[features] = rng_sample[features].replace([np.inf, -np.inf], np.nan).fillna(0.0)

    y_bin = (rng_sample["raw_code"].to_numpy() != 0).astype(int)
    y_str = np.array([UNSW_LABELS.get(int(code)) or "UnseenAttack" for code in rng_sample["raw_code"]])
    flows = rng_sample.drop(columns=["raw_code"]).to_dict(orient="records")
    prov = {
        "dataset": "UNSW-NB15",
        "total_raw_rows": int(len(df_d)),
        "evaluated_stratified_rows": int(len(rng_sample)),
        "binary_attack_pct": round(float(np.mean(y_bin)) * 100, 2),
    }
    return flows, y_str, y_bin, prov


def _to_latex_ablation(rows: list[dict], caption: str) -> str:
    lines = [
        r"\begin{table}[t]",
        r"\centering",
        f"\\caption{{{caption}}}",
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

    print("1/6 Loading FULL CICIDS2017 files with chronological zero-leakage splits...")
    train_2017, test_2017, test_uncapped_2017, prov_2017 = _load_cicids2017_full_chronological()

    print("2/6 Training frozen research Cascade model strictly on chronological train partition...")
    art, features, sel_trace = _train_frozen_research_model(train_2017, k=30, seed=42)

    cls_to_idx = {c: i for i, c in enumerate(CLASSES)}
    X_tr = train_2017[features].to_numpy(dtype=np.float32)
    y_tr_str = train_2017["y"].to_numpy()
    y_tr_idx = np.array([cls_to_idx[y] for y in y_tr_str])

    X_te = test_2017[features].to_numpy(dtype=np.float32)
    y_te_str = test_2017["y"].to_numpy()
    y_te_idx = np.array([cls_to_idx[y] for y in y_te_str])
    flows_2017 = test_2017.drop(columns=["y"]).to_dict(orient="records")

    # Fit passive Layer 2 Anomaly baseline on train benign + Isotonic calibration on validation slice
    benign_tr = X_tr[y_tr_str == "Normal"]
    attack_tr = X_tr[y_tr_str != "Normal"]
    anom = UnsupervisedBaselineEngine(contamination=0.02, random_state=42, threshold=0.80)
    anom.fit_baseline(benign_tr[:min(5000, len(benign_tr) // 2)], source="observed_traffic")
    X_cal = np.vstack([benign_tr[-1000:], attack_tr[-1000:]])
    y_cal = np.array([0] * min(1000, len(benign_tr[-1000:])) + [1] * min(1000, len(attack_tr[-1000:])))
    anom.fit_calibrator(X_cal, y_cal)

    print("3/6 Running 7-Row Layer Ablation & 5-Model Baselines (CICIDS2017 held-out test)...")
    ablation_2017 = run_ablation(flows_2017, y_te_str, art, anom)
    baseline_rows = run_baselines(X_tr, y_tr_idx, X_te, y_te_idx, normal_code=0, seed=42)

    print("3b/6 Running Uncapped Natural-Prevalence Evaluation (CICIDS2017 full chronological 30% tail)...")
    from ..threat_intel import ThreatIntelEngine
    intel_clean = ThreatIntelEngine(auto_load_cache=False)
    flows_uncapped = test_uncapped_2017.drop(columns=["y"]).to_dict(orient="records")
    y_uncapped_str = test_uncapped_2017["y"].to_numpy()
    ablation_2017_uncapped = [
        _eval_config(flows_uncapped, y_uncapped_str, art, anom, intel_clean, CONFIGS[0]),  # ML Only
        _eval_config(flows_uncapped, y_uncapped_str, art, anom, intel_clean, CONFIGS[-1]), # Complete Kairo
    ]

    print("4/6 Running Explainability Benchmark (|z|*GI vs Exact TreeSHAP)...")
    explain_stats = run_explainability_benchmark(art, X_te, max_samples=1000)

    print("5/6 Running Layer 2 Contamination Sensitivity (0% to 5%)...")
    contamination_rows = run_contamination_study(benign_tr, attack_tr)

    # Cross-Domain 1: CSE-CIC-IDS2018
    aws_path = ARTIFACTS.parent / "data" / "cse_cicids2018_test_17k.csv"
    ablation_2018, few_shot_2018 = [], []
    if aws_path.exists():
        print("6a/6 Running CSE-CIC-IDS2018 Cross-Domain Ablation & Few-Shot Adaptation...")
        df_aws = pd.read_csv(aws_path, low_memory=False)
        lbl_col = "label" if "label" in df_aws.columns else "Label"
        valid_aws, _, _ = map_labels_with_audit(df_aws, label_col=lbl_col, label_map=LABEL_MAP_2018)
        renamed = valid_aws.rename(columns=MAP_2018_TO_KAIRO)
        for c in features:
            if c not in renamed.columns:
                renamed[c] = 0.0
        flows_2018 = renamed.drop(columns=[lbl_col, "y", "raw_label"]).to_dict(orient="records")
        y_2018 = renamed["y"].to_numpy()
        y_2018_bin = (y_2018 != "Normal").astype(int)
        ablation_2018 = run_ablation(flows_2018, y_2018, art, anom)
        few_shot_2018 = run_few_shot_curve(flows_2018, y_2018_bin, art, split_families=valid_aws[lbl_col])

    # Cross-Domain 2: UNSW-NB15
    ablation_unsw, few_shot_unsw, prov_unsw = [], [], {}
    unsw_data = _load_unsw_sample(features)
    if unsw_data is not None:
        print("6b/6 Running UNSW-NB15 Cross-Domain Ablation & Few-Shot Adaptation...")
        flows_unsw, y_unsw_str, y_unsw_bin, prov_unsw = unsw_data
        # Evaluate mapped classes only for multi-class Macro-F1; binary F1 uses all classes
        ablation_unsw = run_ablation(flows_unsw, y_unsw_str, art, anom)
        few_shot_unsw = run_few_shot_curve(flows_unsw, y_unsw_bin, art)

    payload = {
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "cpu_count": os.cpu_count(),
            "model_tag": art["metrics"]["tag"],
            "anomaly_calibrated_prob": anom.is_probability_calibrated,
            "anomaly_baseline_source": anom.baseline_source,
        },
        "provenance": {
            "cicids2017": prov_2017,
            "unsw_nb15": prov_unsw,
            "feature_selection": sel_trace,
        },
        "ablation_cicids2017": ablation_2017,
        "ablation_cicids2017_uncapped": ablation_2017_uncapped,
        "ablation_cicids2018": ablation_2018,
        "ablation_unsw_nb15": ablation_unsw,
        "baselines_cicids2017": baseline_rows,
        "few_shot_cicids2018": few_shot_2018,
        "few_shot_unsw_nb15": few_shot_unsw,
        "explainability": explain_stats,
        "contamination_sensitivity": contamination_rows,
    }

    (out_dir / "springer_results.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tex = "\n\n".join([
        _to_latex_ablation(ablation_2017, "7-Configuration Hybrid Layer Ablation (CICIDS2017 Held-Out Test)"),
        _to_latex_ablation(ablation_2018, "7-Configuration Hybrid Layer Ablation (CSE-CIC-IDS2018 Zero-Shot)") if ablation_2018 else "",
        _to_latex_ablation(ablation_unsw, "7-Configuration Hybrid Layer Ablation (UNSW-NB15 Zero-Shot)") if ablation_unsw else "",
    ])
    (out_dir / "springer_tables.tex").write_text(tex, encoding="utf-8")
    print(f"\nSaved complete zero-leakage Springer experimental results to {out_dir}")
    return payload


if __name__ == "__main__":
    import argparse
    from datetime import datetime, timezone

    parser = argparse.ArgumentParser(description="Run the versioned research evaluation")
    parser.add_argument("--version-dir", type=Path, help="New directory for frozen weights and manifests")
    parser.add_argument("--legacy-tables", action="store_true", help="Regenerate the historical aggregate-only tables")
    args = parser.parse_args()
    if args.legacy_tables:
        main()
    else:
        from .persist_research import train
        from .frozen_audit import main as evaluate
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        version = args.version_dir or ARTIFACTS / "experiments" / f"research-{stamp}"
        train(version)
        evaluate(version)
