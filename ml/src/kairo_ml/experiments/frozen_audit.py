"""Score a saved research version. Output paths are relative to its directory."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from ..config import ARTIFACTS, RAW
from ..data import clean
from ..eval_cicids2018 import LABEL_MAP_2018, MAP_2018_TO_KAIRO, RESEARCH_ALIASES
from sklearn.metrics import f1_score
from ..generalize import RENAME, UNSW, UNSW_FAMILY
from ..rules import evaluate_behavioral_invariants
from .few_shot import family_block_split

from .persist_research import digest
from .refit_adapters import adapted
from ..hybrid import _cascade_predict_proba
RULES = ["INVARIANT_VOLUMETRIC_FLOOD", "INVARIANT_PORT_SWEEP_UNACKED",
         "INVARIANT_AUTH_PORT_BURST", "INVARIANT_DOS_UNREPLIED_BURST"]
RULE_FIELDS = ["Destination Port", "Flow Duration", "Flow Packets/s", "Fwd Packets/s",
               "Bwd Packets/s", "Bwd Packet Length Max", "Fwd Packet Length Max",
               "Init_Win_bytes_forward", "Init_Win_bytes_backward"]


def population(labels, benign):
    return {
        "records": len(labels), "benign": int((labels == benign).sum()),
        "attack": int((labels != benign).sum()), "families": labels.value_counts().to_dict(),
        "row_ids_sha256": hashlib.sha256(np.asarray(labels.index, dtype="<i8").tobytes()).hexdigest(),
    }


def metrics(y, pred):
    tp, fp = int((y & pred).sum()), int((~y & pred).sum())
    fn, tn = int((y & ~pred).sum()), int((~y & ~pred).sum())
    def rate(n, d):
        return round(100 * n / d, 6) if d else None
    assert tp + fp + fn + tn == len(y)
    return dict(tp=tp, fp=fp, fn=fn, tn=tn, f1=rate(2*tp, 2*tp+fp+fn),
                recall=rate(tp, tp+fn), fpr=rate(fp, fp+tn))


def score(art, frame, labels, benign):
    assert frame.index.equals(labels.index)
    y = labels.to_numpy() != benign
    x = frame.reindex(columns=art["features"], fill_value=0).to_numpy(dtype=np.float32)
    np.nan_to_num(x, copy=False, nan=0, posinf=1e6, neginf=-1e6)
    prob, available = _cascade_predict_proba(art,x)
    assert available
    pred = np.asarray(art["classes"])[prob.argmax(axis=1)] != "Normal"
    hits = []
    for row in frame.itertuples(index=False, name=None):
        hit = evaluate_behavioral_invariants(dict(zip(frame.columns, row)))
        hits.append(hit["rule"] if hit else "")
    hits = np.array(hits)
    added = {}
    for name in RULES:
        flipped = ~pred & (hits == name)
        added[name] = dict(tp=int((flipped & y).sum()), fp=int((flipped & ~y).sum()))
    combined = metrics(y, pred | (hits != ""))
    ml = metrics(y, pred)
    for count in ("tp", "fp"):
        assert sum(v[count] for v in added.values()) == combined[count] - ml[count]
    cascade_or_rules = pred | (hits != "")
    active = ~cascade_or_rules
    hybrid = cascade_or_rules.copy()
    anomaly = art["audit_anomaly"]
    hybrid[active] = anomaly.score_flows(x[active]) > anomaly.threshold
    return dict(hybrid=metrics(y,hybrid), test=population(labels, benign), ml_missing=sorted(set(art["features"])-set(frame)),
                rule_missing=sorted(set(RULE_FIELDS)-set(frame)), ml=ml, rules_plus_ml=combined,
                always_attack=metrics(y, np.ones_like(y)), always_benign=metrics(y, np.zeros_like(y)),
                rule_added=added)


def alias_comparison(art, data, labels, test):
    """Score both schemas using the same frozen bytes and identical rows."""
    reports = {}
    for name, ids in [("whole_csv", np.arange(len(data))), ("mixed_test", test)]:
        truth = labels.iloc[ids].map(LABEL_MAP_2018)
        if truth.isna().any():
            raise ValueError("Unmapped family in alias comparison")
        report = {"population": population(labels.iloc[ids], "Benign")}
        predictions = []
        for schema, mapping in [("legacy", {k:v for k,v in MAP_2018_TO_KAIRO.items() if k not in RESEARCH_ALIASES}),
                                ("corrected", MAP_2018_TO_KAIRO)]:
            frame = data.iloc[ids].rename(columns=mapping)
            x = frame.reindex(columns=art["features"], fill_value=0).to_numpy(dtype=np.float32)
            np.nan_to_num(x, copy=False, nan=0, posinf=1e6, neginf=-1e6)
            probs, ok = _cascade_predict_proba(art,x)
            assert ok
            pred = np.asarray(art["classes"])[probs.argmax(axis=1)]
            predictions.append(pred)
            report[schema] = dict(
                missing=sorted(set(art["features"])-set(frame)),
                macro_f1=100*f1_score(truth,pred,labels=sorted(set(truth)),average="macro"),
                binary=metrics(truth.to_numpy()!="Normal",pred!="Normal"),
            )
        report["changed_decisions"] = int((predictions[0]!=predictions[1]).sum())
        reports[name] = report
    reports["macro_f1_definition"] = "Percent, unweighted mean of per-family F1 over mapped true families present."
    return reports


def without_test_duplicates(frame, pool, test):
    hashes = pd.util.hash_pandas_object(frame,index=False).to_numpy()
    return pool[~np.isin(hashes[pool],hashes[test])]


def complete_manifest(result):
    result["alias_sources"] = {
        "dictionary": "https://www.unb.ca/cic/datasets/ids-2018.html",
        "mirror": "https://huggingface.co/datasets/abluva/CSE-CIC-IDS2018-V2",
        "UNB_table_3_identifiers": dict(Pkt_Size_Avg="pkt_size_avg", Fwd_Seg_Size_Avg="fw_seg_avg",
            Flow_IAT_Max="fl_iat_max", Bwd_IAT_Max="bw_iat_max", ACK_Flag_Cnt="ack_cnt",
            PSH_Flag_Cnt="pst_cnt", Fwd_PSH_Flags="fw_psh_flag", **{"Down/Up_Ratio":"down_up_ratio"}),
    }
    source_rows = result["cic2017"].values()
    result["cic2017_totals"] = {
        "population": {key:sum(row["test"][key] for row in source_rows) for key in ("benign","attack")},
        "rule_added": {rule:{key:sum(row["rule_added"][rule][key] for row in source_rows)
                             for key in ("tp","fp")} for rule in RULES},
    }


def main(out):
    fit_path = out/"fit.json"
    fit = json.loads(fit_path.read_text())
    for name, expected in fit["artifacts"].items():
        assert digest(out/name) == expected
    art = joblib.load(out/"cascade.joblib")
    art["audit_anomaly"] = joblib.load(out/"anomaly.joblib")
    sources = {}
    def register(path):
        key = path.relative_to(ARTIFACTS.parent).as_posix()
        sources[key] = digest(path)
        return key
    result = dict(
        data_sha256=sources, source_fit_manifest="fit.json", fit_manifest_sha256=digest(fit_path),
        model_sha256=fit["artifacts"]["cascade.joblib"], model_features=art["features"],
        calibration="Source-only anomaly calibration per fit.json. Target fits listed separately per adapter.",
        model_identity="versioned CICIDS2017-only research refit",
        metric_definitions="Percent. Attack = any non-benign family. ML uses multiclass argmax. F1=2TP/(2TP+FP+FN), recall=TP/(TP+FN), FPR=FP/(FP+TN); null for zero denominator. Added TP/FP counts only ML-benign rows flipped by the first matching frozen rule.",
        rule_fields=RULE_FIELDS, rules_sha256=digest(Path(__file__).parents[1]/"rules.py"),
        controls_coverage="no features", id_encoding="zero-based original CSV data row positions, sorted, little-endian signed int64",
        limitations="IPs unavailable; threat-intel stage cannot resolve records. Hybrid includes first-hit rules, cascade and source-calibrated anomaly fallback. Rules previously tuned with CIC2017/2018 exposure.",
    )
    path = RAW.parent / "cse_cicids2018_test_17k.csv"
    data = pd.read_csv(path)
    labels = data.pop("label")
    pool, test = family_block_split(labels)
    pool = without_test_duplicates(data,pool,test)
    cut = int(len(data)*0.70)
    old = labels.iloc[cut+50:]
    frame = data.rename(columns=MAP_2018_TO_KAIRO)
    legacy = data.rename(columns={k:v for k,v in MAP_2018_TO_KAIRO.items() if k not in RESEARCH_ALIASES})
    selected = art["features"]
    result["cic2018"] = dict(
        file=register(path), split="Within each raw family in file order, first floor(70%) pool, discard next 50, remainder test; exclude pool rows exactly matching test measurement vectors. Diagnostic only; timestamps and session IDs unavailable.",
        old_split="first floor(70%) across file, skip 50, remaining rows; invalid detection evidence",
        old_pool=population(labels.iloc[:cut], "Benign"), old_test=population(old, "Benign"),
        old_controls={k:metrics((old != "Benign").to_numpy(), np.full(len(old),v)) for k,v in [("always_attack",True),("always_benign",False)]},
        pool=population(labels.iloc[pool], "Benign"), after=score(art,frame.iloc[test],labels.iloc[test],"Benign"),
        before=score(art,legacy.iloc[test],labels.iloc[test],"Benign")["ml"],
        alias_definitions="UNB IDS-2018 Table 3 and Abluva CSE-CIC-IDS2018-V2 CSV headers. The mirror scales values. Physical-unit conversion parameters unavailable.",
        aliases={k:dict(canonical=v,minimum=float(data[k].min()),maximum=float(data[k].max())) for k,v in RESEARCH_ALIASES.items()},
        legacy_model_missing=sorted(set(art["features"])-set(legacy)),
        research_features=selected, research_before_missing=sorted(set(selected)-set(legacy)),
        research_after_missing=sorted(set(selected)-set(frame)),
        unit_limit="Alias-only diagnostic on scaled values. Rule thresholds expect physical units.",
    )
    result["cic2018"]["alias_comparison"] = alias_comparison(art,data,labels,test)
    result["cic2018"]["few_shot_legacy"] = adapted(out/"2018-legacy",art,legacy,labels,"Benign",pool,test,metrics,baselines=False)
    result["cic2018"]["few_shot_corrected"] = adapted(out/"2018-corrected",art,frame,labels,"Benign",pool,test,metrics)
    data_path, label_path = UNSW/"Data.csv", UNSW/"Label.csv"
    data = pd.read_csv(data_path).rename(columns=RENAME)
    labels = pd.read_csv(label_path).iloc[:,0]
    assert len(data)==len(labels) and labels.isin(UNSW_FAMILY).all()
    ids = sorted(i for _, group in labels.groupby(labels) for i in group.sample(min(3000,len(group)), random_state=42).index)
    data = data.loc[ids]
    labels = labels.loc[ids].map(UNSW_FAMILY)
    cut = int(.7*len(data))
    test = np.arange(cut+50,len(data))
    pool = without_test_duplicates(data,np.arange(cut),test)
    result["unsw"] = dict(files=[register(data_path),register(label_path)],
        split="Within each raw family sample min(3000,n) without replacement, pandas seed 42 per family; sort original indices. First floor(70%) pool, 50-row gap, tail used for every detector and control. Exclude exact measurement duplicates of test from pool.",
        unit_limit="Destination port absent; existing rule implementation defaults to zero. Partial-input diagnostic only.",
        pool=population(labels.iloc[pool],"Benign"), **score(art,data.iloc[test],labels.iloc[test],"Benign"))
    result["unsw"]["few_shot"] = adapted(out/"unsw",art,data,labels,"Benign",pool,test,metrics)
    result["cic2017"] = {}
    test_ids = {}
    for path in sorted(RAW.glob("*.csv")):
        data = clean(pd.read_csv(path, low_memory=False), drop_constant=False)
        tail = data.iloc[int(len(data)*0.70)+50:].copy()
        labels = tail.pop("y")
        test_ids[path.name] = labels.index.tolist()
        result["cic2017"][register(path)] = score(art,tail,labels,"Normal")
    result["cic2017_split"] = "Per source CSV clean mapped finite rows, skip first floor(70%) plus 50, use remaining rows. Source fit and held-out row IDs are disjoint."
    fit_ids = set(fit["cascade_fit"]["ids"])
    for name, ids in test_ids.items():
        assert fit_ids.isdisjoint(f"{name}:{i}" for i in ids)
    with gzip.open(out/"source-test-ids.json.gz","wt",encoding="utf-8") as stream:
        json.dump(test_ids,stream)
    result["source_test_ids"] = "source-test-ids.json.gz"
    complete_manifest(result)
    (out/"audit.json").write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    from .replay_report import update
    update(out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("version",type=Path)
    main(parser.parse_args().version)
