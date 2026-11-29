"""Dataset Provenance, Exclusion Auditing & Zero-Leakage Splitting (Phase 3).

Provides reproducible dataset manifests (SHA-256, raw/clean row counts,
dropped NaN/Inf counts, excluded label audit) and strictly leak-free
chronological / day-based train-test splitting where scalers and feature
selectors are fitted exclusively on the training partition.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd
from sklearn.preprocessing import StandardScaler

from .config import LABEL_MAP, LEAKY, canon_label


def file_sha256(path: Path, chunk_bytes: int = 1 << 20) -> str:
    """Compute SHA-256 digest of a dataset file for provenance tracking."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(chunk_bytes):
            h.update(chunk)
    return h.hexdigest()


def map_labels_with_audit(
    df: pd.DataFrame,
    label_col: str,
    label_map: Mapping[str, str] = LABEL_MAP,
    benign_names: Sequence[str] = ("BENIGN", "Benign", "Normal", "normal"),
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    """Split a dataframe into closed-set mapped rows and open-set unseen attack rows.

    Nothing is silently discarded: every unmapped label and its exact count
    is recorded in the returned audit dictionary.
    """
    raw_series = df[label_col].astype(str).map(canon_label)
    raw_counts = raw_series.value_counts().to_dict()

    mapped = raw_series.map(label_map)
    is_mapped = mapped.notna()
    is_benign = raw_series.isin({canon_label(b) for b in benign_names})

    closed_df = df[is_mapped].copy()
    closed_df["y"] = mapped[is_mapped].values
    closed_df["raw_label"] = raw_series[is_mapped].values

    # Unmapped non-benign rows represent genuine Open-Set / unseen attack families
    open_mask = (~is_mapped) & (~is_benign) & raw_series.notna() & (raw_series != "")
    open_df = df[open_mask].copy()
    open_df["y"] = "UnseenAttack"
    open_df["raw_label"] = raw_series[open_mask].values

    excluded_counts = raw_series[~is_mapped].value_counts().to_dict()
    audit = {
        "total_input_rows": int(len(df)),
        "closed_set_rows": int(len(closed_df)),
        "open_set_unseen_rows": int(len(open_df)),
        "raw_label_distribution": {str(k): int(v) for k, v in raw_counts.items()},
        "closed_set_distribution": {
            str(k): int(v) for k, v in closed_df["y"].value_counts().to_dict().items()
        },
        "excluded_or_open_set_labels": {str(k): int(v) for k, v in excluded_counts.items()},
    }
    return closed_df, open_df, audit


def chronological_session_split(
    df: pd.DataFrame,
    train_frac: float = 0.70,
    purge_gap: int = 50,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Chronological block split preserving capture order with a purge gap.

    Avoids random row-level shuffling across bursty flows, preventing
    temporal/session leakage between train and test partitions.
    """
    n = len(df)
    if n <= purge_gap + 2:
        raise ValueError(f"Dataframe too small ({n} rows) for purge_gap={purge_gap}.")
    train_end = int(n * train_frac)
    test_start = min(n - 1, train_end + purge_gap)
    train_df = df.iloc[:train_end].copy()
    test_df = df.iloc[test_start:].copy()
    return train_df, test_df


def fit_leak_free_scaler(
    X_train: pd.DataFrame | np.ndarray,
    X_test: pd.DataFrame | np.ndarray,
) -> tuple[np.ndarray, np.ndarray, StandardScaler]:
    """Fit StandardScaler strictly on X_train, then transform both X_train and X_test."""
    scaler = StandardScaler()
    X_tr_scaled = scaler.fit_transform(np.asarray(X_train, dtype=np.float64))
    X_te_scaled = scaler.transform(np.asarray(X_test, dtype=np.float64))
    return X_tr_scaled, X_te_scaled, scaler


def build_directory_provenance(
    dataset_name: str,
    files: Sequence[Path],
    label_col: str = "Label",
    label_map: Mapping[str, str] = LABEL_MAP,
    compute_hashes: bool = True,
    sampling_note: str = "full_files",
) -> dict[str, Any]:
    """Generate a complete, publication-ready provenance manifest for a dataset."""
    file_entries = []
    total_raw = 0
    total_finite = 0
    total_dropped_inf_nan = 0
    closed_counts: dict[str, int] = {}
    excluded_counts: dict[str, int] = {}

    for p in sorted(files):
        df = pd.read_csv(p, low_memory=False)
        df = df.rename(columns=lambda c: str(c).strip())
        df = df.drop(columns=[c for c in LEAKY if c in df.columns], errors="ignore")
        raw_n = len(df)
        total_raw += raw_n

        num_cols = df.select_dtypes(include=[np.number]).columns
        df[num_cols] = df[num_cols].replace([np.inf, -np.inf], np.nan)
        df_finite = df.dropna(subset=num_cols, how="any")
        finite_n = len(df_finite)
        dropped_n = raw_n - finite_n
        total_finite += finite_n
        total_dropped_inf_nan += dropped_n

        _, _, audit = map_labels_with_audit(df_finite, label_col=label_col, label_map=label_map)
        for k, v in audit["closed_set_distribution"].items():
            closed_counts[k] = closed_counts.get(k, 0) + v
        for k, v in audit["excluded_or_open_set_labels"].items():
            excluded_counts[k] = excluded_counts.get(k, 0) + v

        entry: dict[str, Any] = {
            "filename": p.name,
            "bytes": int(p.stat().st_size),
            "raw_rows": raw_n,
            "finite_rows": finite_n,
            "dropped_nan_inf": dropped_n,
        }
        if compute_hashes:
            entry["sha256"] = file_sha256(p)
        file_entries.append(entry)

    return {
        "dataset": dataset_name,
        "sampling_note": sampling_note,
        "file_count": len(file_entries),
        "total_raw_rows": total_raw,
        "total_finite_rows": total_finite,
        "total_dropped_nan_inf": total_dropped_inf_nan,
        "closed_set_distribution": closed_counts,
        "excluded_or_open_set_labels": excluded_counts,
        "files": file_entries,
    }


def save_provenance(manifest: Mapping[str, Any], out_path: Path) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return out_path
