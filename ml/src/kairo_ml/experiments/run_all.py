"""Create a new research version. Use replay_report for inference-only reporting."""
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from ..cascade import Cascade
from ..config import ARTIFACTS, CLASSES
from ..selection import select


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


if __name__ == "__main__":
    import argparse
    from datetime import datetime, timezone
    from .persist_research import train
    from .frozen_audit import main as evaluate

    parser = argparse.ArgumentParser(description="Run the versioned research evaluation")
    parser.add_argument("--version-dir", type=Path, help="New directory for frozen weights and manifests")
    args = parser.parse_args()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    version = args.version_dir or ARTIFACTS / "experiments" / f"research-{stamp}"
    train(version)
    evaluate(version)
