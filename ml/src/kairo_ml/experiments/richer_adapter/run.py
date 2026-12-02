"""Run the locked richer-adapter development benchmark."""
import argparse
import json
import platform
from pathlib import Path
from time import perf_counter

import joblib
import numpy as np
import pandas as pd
import scipy
from scipy.stats import t
import sklearn
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import train_test_split
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
import xgboost

from ...adapt import TenantAdapter
from ...config import ARTIFACTS
from ...eval_cicids2018 import MAP_2018_TO_KAIRO
from ...generalize import RENAME, UNSW_FAMILY
from ...hybrid import _cascade_predict_proba
from ..few_shot import family_block_split
from ..frozen_audit import metrics, without_test_duplicates
from ..persist_research import digest
from ..replay_report import matrix, verify
from .adapters import LeafAdapter, ResidualXGB, SplineResidual, f1, fit_threshold

PROTOCOL = Path(__file__).with_name("protocol.json")
PAIRS = [("D","target_xgb_fixed"), ("D","target_xgb_tuned"), ("B","B0"),
         ("C","C0"), ("S","S0"), ("D","A")]


def read(path):
    return json.loads(path.read_bytes())


def write(path, data):
    temp = path.with_suffix(path.suffix+".tmp")
    temp.write_bytes((json.dumps(data, indent=2, allow_nan=False)+"\n").encode())
    temp.replace(path)


def load_inputs(root):
    reference = root/"artifacts/experiments/research-v2"
    audit = read(reference/"audit.json")
    inputs = {}

    def checked(path, expected):
        verify(path, expected)
        inputs[path.relative_to(root).as_posix()] = expected

    inputs["artifacts/experiments/research-v2/audit.json"] = digest(reference/"audit.json")
    checksum = reference/"audit.sha256"
    if checksum.exists():
        checked(reference/"audit.json", checksum.read_text().split()[0])
    for name, checksum in audit["data_sha256"].items():
        checked(root/name, checksum)
    checked(reference/"fit.json", audit["fit_manifest_sha256"])
    fit = read(reference/"fit.json")
    for name, checksum in fit["artifacts"].items():
        checked(reference/name, checksum)
    checked(reference/audit["source_test_ids"], audit["source_test_ids_sha256"])
    checked(reference/audit["few_shot_summary"]["file"], audit["few_shot_summary"]["sha256"])
    refs = {}
    for name, entry in (("2018-corrected",audit["cic2018"]["few_shot_corrected"]),
                        ("2018-legacy",audit["cic2018"]["few_shot_legacy"]),
                        ("unsw",audit["unsw"]["few_shot"])):
        path = reference/entry["manifest"]
        checked(path, entry["sha256"])
        refs[name] = read(path)
        for row in refs[name]["positive_budget_runs"]:
            for model in row["models"].values():
                checked(path.parent/model["file"], model["sha256"])
    return joblib.load(reference/"cascade.joblib"), refs, inputs


def target_frames(root):
    data = pd.read_csv(root/"data/cse_cicids2018_test_17k.csv")
    labels = data.pop("label")
    pool, test = family_block_split(labels)
    yield "2018-corrected", data.rename(columns=MAP_2018_TO_KAIRO), labels, without_test_duplicates(data,pool,test), test
    data = pd.read_csv(root/"data/unsw/Data.csv").rename(columns=RENAME)
    codes = pd.read_csv(root/"data/unsw/Label.csv").iloc[:,0]
    if len(data) != len(codes) or not codes.isin(UNSW_FAMILY).all():
        raise ValueError("UNSW data/label mismatch")
    ids = sorted(i for _, group in codes.groupby(codes)
                 for i in group.sample(min(3000,len(group)),random_state=42).index)
    data, labels = data.loc[ids], codes.loc[ids].map(UNSW_FAMILY)
    cut = int(.7*len(data))
    test = np.arange(cut+50,len(data))
    yield "unsw",data,labels,without_test_duplicates(data,np.arange(cut),test),test


def score(labels, predictions):
    y = labels != "Benign"
    result = metrics(y, predictions)
    control = metrics(y, np.ones_like(y))["f1"]
    return dict(**result, balanced_accuracy=(result["recall"]+100-result["fpr"])/2,
                always_attack_f1=control, gain_pp=result["f1"]-control,
                family_recall={str(name):float(100*np.mean(predictions[labels==name]==y[labels==name]))
                               for name in sorted(set(labels))})


def baseline(name, seed, config=(4,100), tuned=False):
    if name == "target_lr":
        learner = LogisticRegression(max_iter=500,random_state=seed)
    elif name == "target_rf":
        learner = RandomForestClassifier(n_estimators=100,n_jobs=2,random_state=seed)
    else:
        settings = {"reg_lambda":5,"min_child_weight":1,"tree_method":"hist"} if tuned else {}
        learner = xgboost.XGBClassifier(max_depth=config[0],n_estimators=config[1],learning_rate=.1,
                                        random_state=seed,n_jobs=1 if tuned else 2,**settings)
    return make_pipeline(StandardScaler(),learner)


def split_inner(y, seed):
    if np.bincount(y.astype(int), minlength=2).min() < 2:
        return None
    try:
        fit, val = train_test_split(np.arange(len(y)),test_size=.25,stratify=y,random_state=seed+1000)
    except ValueError:
        return None
    return (fit,val) if np.bincount(y[val].astype(int),minlength=2).min() >= 4 else None


def evaluate_cell(cell, ds, protocol):
    ids, test, seed = cell["fit"], ds["test"], cell["seed"]
    x, y, z, leaves = (ds[k][ids] for k in ("x","y","z","leaves"))
    inner = split_inner(y,seed)
    results = cell["results"]
    chosen, timing = {}, {}
    test_x,test_z,test_leaves = (ds[k][test] for k in ("x","z","leaves"))
    for arm, grid_name in (("B","tree"),("B0","tree"),("C","leaf"),("C0","leaf"),
                           ("S","spline"),("S0","spline"),("target_xgb_tuned","tuned_target_xgb")):
        def make(config, arm=arm):
            if arm in ("B","B0"):
                return ResidualXGB(config,seed,arm=="B")
            if arm in ("C","C0"):
                return LeafAdapter(config,arm=="C")
            if arm in ("S","S0"):
                return SplineResidual(config,ds["continuous"],arm=="S")
            return baseline(arm,seed,config,tuned=True)

        def fit_model(config, xx, yy, zz, ll, arm=arm, make=make):
            model = make(config)
            return model.fit(xx,yy) if arm=="target_xgb_tuned" else model.fit(xx,yy,zz,ll)

        def probabilities(model, xx, zz, ll, arm=arm):
            return model.predict_proba(xx)[:,1] if arm=="target_xgb_tuned" else model.predict(xx,zz,ll)

        start=perf_counter()
        config=protocol["defaults"][grid_name]
        validation=None
        best=-1.
        val_coverage=None
        if inner is not None:
            tr,va=inner
            for candidate in protocol["grids"][grid_name]:
                model=fit_model(candidate,x[tr],y[tr],z[tr],leaves[tr])
                probs=probabilities(model,x[va],z[va],leaves[va])
                rank=f1(y[va],probs>=.5)
                if rank>best:
                    config,validation,best=candidate,probs,rank
                    if arm=="C":
                        val_coverage=model.leaf_coverage(leaves[va])
        timing[arm]=perf_counter()-start
        start=perf_counter()
        model=fit_model(config,x,y,z,leaves)
        refit=perf_counter()-start
        probs=probabilities(model,test_x,test_z,test_leaves)
        threshold=fit_threshold(validation,y[inner[1]]) if arm=="target_xgb_tuned" and inner else .5
        result=score(ds["labels"][test],probs>=threshold)
        result.update(config=config,threshold=threshold,search_seconds=timing[arm],
                      refit_seconds=refit,size=int(model.size if hasattr(model,"size") else config[1]),
                      validation_f1=None if inner is None else 100*best)
        if hasattr(model,"converged"):
            result["optimizer_converged"]=model.converged
        if arm=="C":
            result.update(leaf_coverage_inner_validation=val_coverage,leaf_coverage_test=model.leaf_coverage(test_leaves))
        results[arm]=result
        chosen[arm]=(best,validation,probs)
    winner=max(("B","C","S"),key=lambda arm:chosen[arm][0])
    _,validation,probs=chosen[winner]
    threshold=fit_threshold(validation,y[inner[1]]) if inner else .5
    results["D"]=dict(**score(ds["labels"][test],probs>=threshold), family=winner,
                      config=results[winner]["config"],threshold=threshold,size=results[winner]["size"],
                      search_seconds=sum(timing[a] for a in ("B","C","S")),refit_seconds=results[winner]["refit_seconds"])
    for name in ("target_lr","target_rf","target_xgb_fixed"):
        start=perf_counter()
        model=baseline(name,seed).fit(x,y)
        refit=perf_counter()-start
        learner=model.steps[-1][1]
        size=learner.coef_.size+learner.intercept_.size if name=="target_lr" else learner.n_estimators
        results[name]=dict(**score(ds["labels"][test],model.predict(test_x).astype(bool)),
                           search_seconds=0.,refit_seconds=refit,size=int(size))
    for name,value in (("always_attack",True),("always_benign",False)):
        results[name]=score(ds["labels"][test],np.full(len(test),value))
    cell["inner_fit_ids"]=None if inner is None else ds["row_ids"][ids[inner[0]]].tolist()
    cell["inner_validation_ids"]=None if inner is None else ds["row_ids"][ids[inner[1]]].tolist()


def prepare(art, refs, root, deadline):
    datasets={}
    for name,frame,labels,pool,test in target_frames(root):
        ref=refs[name]
        if labels.index[pool].tolist()!=ref["pool_ids"] or labels.index[test].tolist()!=ref["test_ids"]:
            raise ValueError(f"{name}: ordered pool/test mismatch")
        x=matrix(frame,art["features"])
        probs,available=_cascade_predict_proba(art,x)
        if not available:
            raise ValueError("Frozen probabilities unavailable")
        p=np.clip(1-probs[:,art["_cascade_normal"]],1e-4,1-1e-4)
        z=np.log(p/(1-p))
        y=(labels.to_numpy()!="Benign")
        records=[dict(zip(art["features"],row.tolist())) for row in x]
        cells=[]
        for row in ref["positive_budget_runs"]:
            budget,seed=row["pct_of_pool"],row["seed"]
            ids=np.random.RandomState(seed).choice(pool,int(len(pool)*budget/100),replace=False)
            if labels.index[ids].tolist()!=row["fit_ids"]:
                raise ValueError(f"{name} {budget} {seed}: ordered fit mismatch")
            if perf_counter()>=deadline:
                raise TimeoutError("Time budget reached during reproduction")
            adapter=TenantAdapter(alpha=1.0)
            start=perf_counter()
            adapter.fit([records[i] for i in ids],y[ids].tolist(),base_probs=p[ids].tolist(),max_iter=300,lr=.15)
            elapsed=perf_counter()-start
            pred=np.array([adapter.predict_proba(records[i],base_prob=float(p[i]))>=.5 for i in test])
            reproduced=score(labels.to_numpy()[test],pred)
            expected=row["models"]["adapter"]["metrics"]
            if any(reproduced[k]!=expected[k] for k in ("tp","fp","fn","tn")):
                raise ValueError(f"{name} {budget} {seed}: legacy confusion counts differ")
            cells.append(dict(budget=budget,seed=seed,fit=ids,fit_ids=row["fit_ids"],fit_classes=row["fit_classes"],
                              results={"A":dict(**reproduced,search_seconds=0.,refit_seconds=elapsed,
                                                size=len(adapter.weights)+1)}))
        gate=score(labels.to_numpy()[test],p[test]>=.5)
        if any(gate[k]!=ref["zero_budget"]["base_gate"][k] for k in ("tp","fp","fn","tn")):
            raise ValueError(f"{name}: zero-budget gate mismatch")
        start=perf_counter()
        leaves=art["_gate_booster"].predict(xgboost.DMatrix((x-art["_mean"])/art["_scale"]),pred_leaf=True)
        leaf_seconds=perf_counter()-start
        excluded=("Destination Port","Flag","Init_Win","Down/Up Ratio")
        datasets[name]=dict(x=x,y=y,z=z,leaves=leaves,labels=labels.to_numpy(),row_ids=labels.index.to_numpy(),
                            cells=cells,test=test,leaf_seconds=leaf_seconds,gate=gate,ref=ref,
                            continuous=[i for i,f in enumerate(art["features"]) if not any(term in f for term in excluded)])
        print(f"{name}: reproduced all {len(cells)} legacy draws",flush=True)
    return datasets


def summarize(out, runs):
    rows, paired, leaf_rows = [], [], []
    tables = ["| Dataset | Labels | D F1 | Fixed XGB F1 | Tuned XGB F1 | D - tuned XGB (pp, 95% interval) | Verdict |",
              "|---|---:|---:|---:|---:|---:|---|"]
    for name, run in runs.items():
        for budget in (1,5,10,15):
            cells=[c for c in run["cells"] if c["budget"]==budget]
            if not cells:
                continue
            for arm in cells[0]["results"]:
                values=[c["results"][arm] for c in cells]
                stats={k:float(np.mean([v[k] for v in values])) for k in
                       ("f1","recall","fpr","balanced_accuracy","always_attack_f1","gain_pp")}
                stats.update({k:float(np.mean([v[k] for v in values])) for k in ("search_seconds","refit_seconds")
                              if k in values[0]})
                stats.update({f"family_{k}":float(np.mean([v["family_recall"][k] for v in values]))
                              for k in values[0]["family_recall"]})
                rows.append(dict(dataset=name,budget=budget,arm=arm,seeds=len(cells),**stats))
            for c in cells:
                v=c["results"]["C"]
                leaf_rows.append(dict(dataset=name,budget=budget,seed=c["seed"],
                                      validation_coverage=v["leaf_coverage_inner_validation"],
                                      test_coverage=v["leaf_coverage_test"],
                                      dataset_shared_extraction_seconds=run["leaf_extraction_seconds"]))
            for left,right in PAIRS:
                diffs=np.array([c["results"][left]["f1"]-c["results"][right]["f1"] for c in cells])
                mean=float(diffs.mean())
                low=high=None
                verdict="partial"
                if len(diffs)==5:
                    radius=float(t.ppf(.975,4)*diffs.std(ddof=1)/np.sqrt(len(diffs)))
                    low,high=mean-radius,mean+radius
                    verdict="beats" if low>0 else "loses" if high<0 else "inconclusive"
                paired.append(dict(dataset=name,budget=budget,arm=left,comparator=right,
                                   mean_pp=mean,ci95_low=low,ci95_high=high,verdict=verdict,
                                   differences_pp=json.dumps(diffs.tolist())))
                if left=="D" and right=="target_xgb_tuned":
                    means=[np.mean([c["results"][a]["f1"] for c in cells]) for a in ("D","target_xgb_fixed",right)]
                    interval="partial" if low is None else f"{mean:+.2f} [{low:+.2f}, {high:+.2f}]"
                    tables.append(f"| {name} | {budget}% | {means[0]:.2f} | {means[1]:.2f} | {means[2]:.2f} | {interval} | {verdict} |")
    for filename,data in (("few-shot-summary-richer.csv",rows),("paired-tests.csv",paired),("leaf-coverage.csv",leaf_rows)):
        pd.DataFrame(data).to_csv(out/filename,index=False,lineterminator="\n")
    transfers=["| Dataset | Labels | B - B0 | C - C0 | S - S0 | D - fixed XGB | D - A |",
               "|---|---:|---:|---:|---:|---:|---:|"]
    keys=[(a,b) for a,b in PAIRS if (a,b)!=("D","target_xgb_tuned")]
    keys=keys[1:4]+keys[:1]+keys[4:]
    for name,budget in dict.fromkeys((p["dataset"],p["budget"]) for p in paired):
        entries={(p["arm"],p["comparator"]):p for p in paired if (p["dataset"],p["budget"])==(name,budget)}
        cells=[]
        for key in keys:
            p=entries[key]
            low,high=p["ci95_low"],p["ci95_high"]
            cells.append("partial" if low is None else f'{p["mean_pp"]:+.2f} [{low:+.2f}, {high:+.2f}]')
        transfers.append(f"| {name} | {budget}% | "+" | ".join(cells)+" |")
    total=sum(len(r["cells"]) for r in runs.values())
    report=[
        "# Richer adapter v2", "",
        f"Completed {total}/40 cells. Both target populations are previously inspected, timestamp-free development diagnostics. The scaled 2018 mirror limits interpretation to this representation.",
        "", "## Attack F1 on the locked target rows", "", *tables, "",
        "D selects a family and threshold using the labelled draw's inner validation rows. Tuned target XGBoost gets the same number of candidate fits and the same threshold search. Fixed XGBoost is the historical comparator.",
        "", "## Paired differences in percentage points", "", *transfers, "",
        "B vs B0 measures the contribution of the calibrated source margin. C vs C0 measures the added value of source leaves given the source margin. S vs S0 measures the source margin contribution to the spline. The 95% t-intervals describe five overlapping label draws on a fixed test population. They do not establish uncertainty across networks or equivalence.",
        "", "## Cost and coverage", "",
        "Per-arm search and refit time, solver convergence, thresholds and confusion counts are in the per-dataset run files. Leaf extraction is cached once per dataset and timed separately; validation coverage uses the inner fit vocabulary and test coverage uses the full labelled draw vocabulary.",
        "", "[All arms and metrics](few-shot-summary-richer.csv) | [Paired comparisons](paired-tests.csv) | [Leaf coverage](leaf-coverage.csv) | [Manifest](manifest.json)", "",
    ]
    (out/"REPORT.md").write_bytes("\n".join(report).encode())


def main(out, time_limit):
    start=perf_counter()
    deadline=start+time_limit
    protocol=read(PROTOCOL)
    root=ARTIFACTS.parent
    out.mkdir(parents=True,exist_ok=False)
    runs={}
    inputs={}
    status="failed"
    error=None
    try:
        art,refs,inputs=load_inputs(root)
        datasets=prepare(art,refs,root,deadline)
        for name,ds in datasets.items():
            folder=out/name
            folder.mkdir()
            run=dict(pool_ids=ds["ref"]["pool_ids"],test_ids=ds["ref"]["test_ids"],
                     features=art["features"],missing=ds["ref"]["missing"],
                     test_class_counts=pd.Series(ds["labels"][ds["test"]]).value_counts().to_dict(),
                     zero_budget=ds["gate"],leaf_extraction_seconds=ds["leaf_seconds"],cells=[])
            runs[name]=run
            for cell in ds["cells"]:
                if perf_counter()>=deadline:
                    raise TimeoutError("Time budget reached")
                evaluate_cell(cell,ds,protocol)
                run["cells"].append({k:v for k,v in cell.items() if k!="fit"})
                write(folder/"runs.json",run)
                print(f"{name} {cell['budget']}% seed {cell['seed']}: complete",flush=True)
        status="complete"
    except TimeoutError as exc:
        status,error="partial",str(exc)
    except Exception as exc:
        error=f"{type(exc).__name__}: {exc}"
        raise
    finally:
        if runs:
            summarize(out,runs)
        write(out/"manifest.json",dict(status=status,error=error,elapsed_seconds=perf_counter()-start,
            code={p.name:digest(p) for p in (PROTOCOL,Path(__file__),PROTOCOL.with_name("adapters.py"))},
            inputs=inputs,outputs={p.relative_to(out).as_posix():digest(p) for p in sorted(out.rglob("*"))
                                   if p.is_file() and p.name!="manifest.json"},
            environment=dict(python=platform.python_version(),pandas=pd.__version__,numpy=np.__version__,
                             scipy=scipy.__version__,sklearn=sklearn.__version__,xgboost=xgboost.__version__),
            reproduction="All exact ordered IDs and all A/zero-budget confusion counts verified before richer arms." if runs else None,
            metric_scope=protocol["metrics"]))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,default=ARTIFACTS/"experiments/richer-adapter-v2")
    args=parser.parse_args()
    main(args.out,45*60)
