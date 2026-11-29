"""Phase 3 Verification Tests: Dataset Provenance, Exclusion Audit & Zero-Leakage Splits."""

from __future__ import annotations

import numpy as np
import pandas as pd

from kairo_ml.provenance import (
    build_directory_provenance,
    chronological_session_split,
    fit_leak_free_scaler,
    map_labels_with_audit,
)


def test_map_labels_with_audit_tracks_closed_and_open_set():
    df = pd.DataFrame({
        "f1": [1.0, 2.0, 3.0, 4.0, 5.0],
        "Label": ["BENIGN", "DDoS", "Heartbleed", "Infiltration", "SSH-Patator"],
    })
    closed_df, open_df, audit = map_labels_with_audit(df, label_col="Label")

    assert len(closed_df) == 3  # BENIGN->Normal, DDoS, SSH-Patator->Brute Force
    assert set(closed_df["y"]) == {"Normal", "DDoS", "Brute Force"}
    assert len(open_df) == 2  # Heartbleed, Infiltration
    assert set(open_df["raw_label"]) == {"Heartbleed", "Infiltration"}
    assert audit["excluded_or_open_set_labels"]["Heartbleed"] == 1
    assert audit["excluded_or_open_set_labels"]["Infiltration"] == 1


def test_chronological_session_split_has_purge_gap_and_zero_overlap():
    df = pd.DataFrame({"seq": np.arange(1000), "y": ["Normal"] * 1000})
    train_df, test_df = chronological_session_split(df, train_frac=0.70, purge_gap=50)

    assert len(train_df) == 700
    assert len(test_df) == 250  # 1000 - 700 - 50
    assert train_df["seq"].max() == 699
    assert test_df["seq"].min() == 750
    assert set(train_df["seq"]).isdisjoint(set(test_df["seq"]))


def test_fit_leak_free_scaler_never_uses_test_statistics():
    X_train = np.array([[10.0, 20.0], [20.0, 40.0], [30.0, 60.0]])
    X_test_a = np.array([[100.0, 200.0]])
    X_test_b = np.array([[999999.0, -999999.0]])

    _, _, scaler_a = fit_leak_free_scaler(X_train, X_test_a)
    _, _, scaler_b = fit_leak_free_scaler(X_train, X_test_b)

    assert np.allclose(scaler_a.mean_, scaler_b.mean_)
    assert np.allclose(scaler_a.var_, scaler_b.var_)
    assert np.allclose(scaler_a.mean_, [20.0, 40.0])


def test_build_directory_provenance_manifest(tmp_path):
    csv_path = tmp_path / "sample_day.csv"
    pd.DataFrame({
        " Flow Bytes/s ": [100.0, np.inf, 200.0, 300.0],
        "Label": ["BENIGN", "BENIGN", "DDoS", "Heartbleed"],
    }).to_csv(csv_path, index=False)

    manifest = build_directory_provenance("TestNet", [csv_path], label_col="Label")
    assert manifest["total_raw_rows"] == 4
    assert manifest["total_dropped_nan_inf"] == 1
    assert manifest["total_finite_rows"] == 3
    assert manifest["closed_set_distribution"]["Normal"] == 1
    assert manifest["closed_set_distribution"]["DDoS"] == 1
    assert manifest["excluded_or_open_set_labels"]["Heartbleed"] == 1
    assert len(manifest["files"][0]["sha256"]) == 64
