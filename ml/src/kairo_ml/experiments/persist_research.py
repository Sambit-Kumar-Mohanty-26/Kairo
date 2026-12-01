"""Persist a versioned refit of the historical source-only research pipeline."""
import argparse
import hashlib
import json
import platform
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn
import xgboost

from ..config import RAW
from ..data import cap, clean
from ..anomaly import UnsupervisedBaselineEngine
from .run_all import _train_frozen_research_model


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def train(out):
    out.mkdir(parents=True, exist_ok=False)
    parts, files = [], {}
    for path in sorted(RAW.glob("*.csv")):
        files[path.name] = digest(path)
        df = clean(pd.read_csv(path, low_memory=False), drop_constant=False)
        head = df.iloc[:int(len(df)*0.7)].copy()
        head["row_id"] = [f"{path.name}:{i}" for i in head.index]
        parts.append(cap(head,min(12000,len(head)),seed=42))
    source = cap(pd.concat(parts, ignore_index=True),12000,seed=42).set_index("row_id")
    train_df = source[sorted(source.select_dtypes(include=[np.number]).columns)+["y"]].fillna(0)
    print("Fitting research cascade",flush=True)
    art, features, trace = _train_frozen_research_model(train_df)
    joblib.dump(art,out/"cascade.joblib",compress=3)
    normal = train_df[train_df.y=="Normal"]
    attack = train_df[train_df.y!="Normal"]
    fit = normal.iloc[:min(5000,len(normal)//2)]
    cal = pd.concat([normal.tail(1000),attack.tail(1000)])
    anomaly = UnsupervisedBaselineEngine(contamination=0.02,random_state=42,threshold=0.80)
    anomaly.fit_baseline(fit[features].to_numpy(dtype=np.float32), source="observed_traffic")
    anomaly.fit_calibrator(cal[features].to_numpy(dtype=np.float32),(cal.y!="Normal").astype(int).to_numpy())
    joblib.dump(anomaly,out/"anomaly.joblib",compress=3)
    def partition(df):
        return dict(ids=df.index.tolist(), classes=df.y.value_counts().to_dict())
    manifest = dict(source_sha256=files, protocol="Clean each CSV, first floor(70%) rows, cap per family per file then globally at 12000 with seed 42. IDs are filename:zero-based original data row.",
        versions=dict(python=platform.python_version(),pandas=pd.__version__,numpy=np.__version__,sklearn=sklearn.__version__,xgboost=xgboost.__version__),
        cascade_fit=partition(train_df), anomaly_fit=partition(fit), anomaly_calibration=partition(cal),
        features=features, selection=trace, artifacts={p.name:digest(p) for p in out.glob("*.joblib")})
    (out/"fit.json").write_text(json.dumps(manifest),encoding="utf-8")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("out",type=Path)
    train(parser.parse_args().out)
