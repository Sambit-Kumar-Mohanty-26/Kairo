"""Replay research-v2 artifacts and enrich their reports without fitting any model."""
import argparse
import gzip
import hashlib
import json
from collections import defaultdict
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.metrics import f1_score

from ..adapt import TenantAdapter
from ..config import ARTIFACTS, LABEL_MAP, canon_label
from ..data import cap
from ..eval_cicids2018 import MAP_2018_TO_KAIRO, RESEARCH_ALIASES
from ..generalize import RENAME, UNSW_FAMILY
from ..hybrid import _cascade_predict_proba
from ..rules import evaluate_behavioral_invariants
from .frozen_audit import RULE_FIELDS, metrics
from .persist_research import digest


def verify(path, expected):
    if digest(path) != expected:
        raise ValueError(f"SHA-256 mismatch: {path}")


def matrix(frame, features):
    values = frame.reindex(columns=features, fill_value=0).to_numpy(dtype=np.float32)
    return np.nan_to_num(values, nan=0, posinf=1e6, neginf=-1e6)


def diagnostic(labels, pred, previous):
    y = np.asarray(labels != "Benign")
    measured = metrics(y, pred)
    for field in ("tp", "fp", "tn", "fn"):
        if measured[field] != previous[field]:
            raise ValueError(f"Replay disagrees on {field}")
    control = metrics(y, np.ones_like(y))["f1"]
    return dict(**measured, always_attack_f1=control, gain_pp=measured["f1"]-control,
                balanced_accuracy=(measured["recall"]+100-measured["fpr"])/2,
                family_recall={str(f):100*float(np.mean((pred==y)[labels==f]))
                               for f in sorted(set(labels))})


def replay_target(folder, reference, frame, labels, art, expected_ids):
    path = folder/"runs.json"
    verify(path, reference["sha256"])
    runs = json.loads(path.read_bytes())
    ids = runs["test_ids"]
    if hashlib.sha256(np.asarray(ids,dtype="<i8").tobytes()).hexdigest() != expected_ids:
        raise ValueError("Different target test IDs")
    labels = labels.loc[ids]
    x = matrix(frame.loc[ids], art["features"])
    probs, ok = _cascade_predict_proba(art, x)
    if not ok:
        raise ValueError("Cascade unavailable")
    base = np.clip(1-probs[:,art["_cascade_normal"]],1e-4,1-1e-4)
    records = [dict(zip(art["features"], row.tolist())) for row in x]
    runs["zero_budget"]["base_gate"] = diagnostic(labels,base>=.5,runs["zero_budget"]["base_gate"])
    groups = defaultdict(list)
    for row in runs["positive_budget_runs"]:
        for name, model in row["models"].items():
            weight = folder/model["file"]
            verify(weight, model["sha256"])
            if name == "adapter":
                adapter = TenantAdapter.from_json(weight.read_text())
                pred = np.array([adapter.predict_proba(r,base_prob=float(b)) >= .5 for r,b in zip(records,base)])
            else:
                pred = joblib.load(weight).predict(x).astype(bool)
            model["metrics"] = diagnostic(labels,pred,model["metrics"])
            groups[row["pct_of_pool"],name].append(model["metrics"])
    summary = []
    for (budget,name), rows in groups.items():
        mean = {k:float(np.mean([r[k] for r in rows])) for k in
                ("f1","always_attack_f1","gain_pp","balanced_accuracy","fpr","recall")}
        summary.append(dict(budget_pct=budget, model=name, seeds=len(rows), **mean,
                            family_recall={f:float(np.mean([r["family_recall"][f] for r in rows]))
                                           for f in rows[0]["family_recall"]}))
    reference.pop("mean_adapter_f1",None)
    reference["seed_means"] = summary
    return path, runs


def source_report(df):
    y = df.y.to_numpy()
    result = {"classes":df.y.value_counts().to_dict(), "rows":len(y)}
    for method in ("ml","hybrid","projected_hybrid"):
        pred = df[method].to_numpy()
        result[method] = dict(macro_f1=100*f1_score(y,pred,labels=sorted(set(y)),average="macro"),
                              **metrics(y!="Normal",pred!="Normal"))
    return result


def replay_source(folder, audit, fit, art, anomaly, root):
    with gzip.open(folder/audit["source_test_ids"],"rt") as f:
        ids = json.load(f)
    source_fits = defaultdict(list)
    for identifier in fit["cascade_fit"]["ids"]:
        file, row = identifier.rsplit(":",1)
        source_fits[file].append(int(row))
    train, tails, balanced_parts = [], [], []
    aliases = list(RESEARCH_ALIASES.values())
    for file, test in ids.items():
        key = "data/raw/"+file
        raw = pd.read_csv(root/key,low_memory=False)
        raw.columns = raw.columns.str.strip()
        train.append(raw.loc[source_fits[file],aliases])
        tail = raw.loc[test]
        labels = tail.Label.map(canon_label).map(LABEL_MAP)
        if labels.isna().any():
            raise ValueError(f"Unknown label in {file}")
        x = matrix(tail, art["features"])
        probs, ok = _cascade_predict_proba(art,x)
        if not ok:
            raise ValueError("Cascade unavailable")
        pred = np.asarray(art["classes"])[probs.argmax(axis=1)]
        fallback = np.array(pred,dtype=object)
        normal = pred=="Normal"
        fallback[normal] = np.where(anomaly.score_flows(x[normal])>anomaly.threshold,"Anomaly","Normal")
        result = pd.DataFrame(dict(y=labels,ml=pred,row_id=[f"{file}:{i}" for i in test]))
        for name, fields in [("hybrid",RULE_FIELDS),("projected_hybrid",[c for c in RULE_FIELDS if c in art["features"]])]:
            hybrid = fallback.copy()
            for i,row in enumerate(tail[fields].itertuples(index=False,name=None)):
                hit = evaluate_behavioral_invariants(dict(zip(fields,row)))
                if hit:
                    hybrid[i] = hit["attack"]
            result[name] = hybrid
        expected = audit["cic2017"][key]["hybrid"]
        counts = metrics(labels.to_numpy()!="Normal",result.hybrid.to_numpy()!="Normal")
        if any(expected[k]!=counts[k] for k in ("tp","fp","fn","tn")):
            raise ValueError(f"Source replay differs on {file}")
        tails.append(result)
        balanced_parts.append(cap(result,min(len(result),6000),seed=42))
    balanced = cap(pd.concat(balanced_parts,ignore_index=True),6000,seed=42)
    audit["source_comparison"] = dict(balanced=source_report(balanced),uncapped=source_report(pd.concat(tails)),
        balanced_ids=balanced.row_id.tolist(), uncapped_ids=audit["source_test_ids"],
        sampling="Source tail IDs from the frozen manifest. Balanced uses cap(seed=42) per class per file then globally, limit 6000. Pooled macro-F1 uses mapped true classes present. Projected hybrid replays rules on ML-selected fields.",
        features=art["features"], data_sha256=fit["source_sha256"], fit_manifest="fit.json")
    return pd.concat(train)


def publish_summary(folder, audit):
    rows = []
    for target, ref in [("2018-corrected", audit["cic2018"]["few_shot_corrected"]),
                        ("2018-legacy", audit["cic2018"]["few_shot_legacy"]),
                        ("unsw", audit["unsw"]["few_shot"])]:
        for row in ref["seed_means"]:
            record = {k:v for k,v in row.items() if k != "family_recall"}
            rows.append({"dataset_schema":target, **record,
                         **{"recall_"+k:v for k,v in row["family_recall"].items()}})
    path = folder/"few-shot-summary.csv"
    pd.DataFrame(rows).to_csv(path,index=False,float_format="%.6f",lineterminator="\n")
    audit["few_shot_summary"] = {"file":path.name,"sha256":digest(path)}
    audit["cic2018"]["zero_shot_validity"] = "Invalid evidence for raw-network transfer: mirror values are scaled and inverse transformation parameters are unavailable."
    audit["source_comparison"]["coverage"] = {"ML":"all 30 saved features", "rules":"all 9 rule fields", "IP intelligence":"unavailable"}


def update(folder):
    audit_path = folder/"audit.json"
    audit = json.loads(audit_path.read_bytes())
    root = ARTIFACTS.parent
    for key, hash_value in audit["data_sha256"].items():
        verify(root/key,hash_value)
    verify(folder/"fit.json",audit["fit_manifest_sha256"])
    fit = json.loads((folder/"fit.json").read_bytes())
    for key, hash_value in fit["artifacts"].items():
        verify(folder/key,hash_value)
    art = joblib.load(folder/"cascade.joblib")
    data = pd.read_csv(root/audit["cic2018"]["file"])
    labels = data.pop("label")
    corrected = data.rename(columns=MAP_2018_TO_KAIRO)
    old = corrected.drop(columns=list(RESEARCH_ALIASES.values()))
    pending = []
    target = audit["cic2018"]
    for prefix, frame in [("legacy",old),("corrected",corrected)]:
        ref = target["few_shot_"+prefix]
        pending.append(replay_target(folder/("2018-"+prefix),ref,frame,labels,art,target["after"]["test"]["row_ids_sha256"]))
    unsw = audit["unsw"]
    paths = [root/key for key in unsw["files"]]
    pending.append(replay_target(folder/"unsw",unsw["few_shot"],pd.read_csv(paths[0]).rename(columns=RENAME),
                                 pd.read_csv(paths[1]).iloc[:,0].map(UNSW_FAMILY),art,unsw["test"]["row_ids_sha256"]))
    test_ids = pending[1][1]["test_ids"]
    target["gate_evidence"] = {}
    for name,frame in [("legacy",old),("corrected",corrected)]:
        p,_ = _cascade_predict_proba(art,matrix(frame.loc[test_ids],art["features"]))
        attack = 1-p[:,art["_cascade_normal"]]
        target["gate_evidence"][name] = dict(min=float(attack.min()),median=float(np.median(attack)),max=float(attack.max()),
            gate_threshold=float(art["_cascade_thresh"]),passed=int((attack>art["_cascade_thresh"]).sum()))
    training = replay_source(folder,audit,fit,art,joblib.load(folder/"anomaly.joblib"),root)
    for alias,col in RESEARCH_ALIASES.items():
        for name,values in [("source_fit",training[col]),("scaled_mirror",data[alias]),("scaled_test",data.loc[test_ids,alias])]:
            target["aliases"][alias][name] = dict(min=float(values.min()),median=float(values.median()),max=float(values.max()))
    audit["no_timestamps"] = "Within-family block diagnostics. Neither target table has timestamps. UNSW samples within family then splits the pooled file order."
    audit["diagnostic_metrics"] = "Percent. Balanced accuracy averages attack recall and benign specificity. Family recall is binary detection within each attack family and specificity for Benign. Gain is attack F1 minus always-attack F1 in percentage points. Seed means average the same test IDs."
    audit["source_test_ids_sha256"] = digest(folder/audit["source_test_ids"])
    for (path, runs), ref in zip(pending,[target["few_shot_legacy"],target["few_shot_corrected"],unsw["few_shot"]]):
        path.write_bytes(json.dumps(runs).encode())
        ref["sha256"] = digest(path)
    publish_summary(folder, audit)
    audit_path.write_bytes((json.dumps(audit,indent=2,allow_nan=False)+"\n").encode())


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("version",type=Path)
    update(parser.parse_args().version)
