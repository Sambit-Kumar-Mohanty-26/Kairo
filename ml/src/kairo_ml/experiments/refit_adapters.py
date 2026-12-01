"""Re-evaluate the versioned source-only cascade with labelled target budgets."""
import json
from pathlib import Path

import joblib
import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from xgboost import XGBClassifier

from ..adapt import TenantAdapter
from ..hybrid import _cascade_predict_proba
from .persist_research import digest


def adapted(out, art, frame, labels, benign, pool, test, metric, baselines=True):
    out.mkdir(parents=True, exist_ok=False)
    cols = art["features"]
    x = frame.reindex(columns=cols,fill_value=0).to_numpy(dtype=np.float32)
    np.nan_to_num(x,copy=False,nan=0,posinf=1e6,neginf=-1e6)
    records = [dict(zip(cols,row.tolist())) for row in x]
    probs, available = _cascade_predict_proba(art,x)
    assert available
    base = np.clip(1-probs[:,art["_cascade_normal"]],1e-4,1-1e-4)
    y = labels.to_numpy()!=benign
    assert set(y[test])=={False,True} and not np.intersect1d(pool,test).size
    rows = []
    for pct in (1,5,10,15):
        for seed in range(42,47):
            ids = np.random.RandomState(seed).choice(pool, int(len(pool)*pct/100),replace=False)
            row = dict(pct_of_pool=pct,seed=seed,fit_ids=labels.index[ids].tolist(),
                       fit_classes=labels.iloc[ids].value_counts().to_dict(),models={})
            if len(set(y[ids]))<2:
                row["unavailable"]="single class in fit sample"
                rows.append(row)
                continue
            adapter=TenantAdapter(alpha=1.0)
            adapter.fit([records[i] for i in ids],y[ids].tolist(),base_probs=base[ids].tolist(),max_iter=300,lr=0.15)
            path=out/f"adapter-{pct}-{seed}.json"
            path.write_text(adapter.to_json(),encoding="utf-8")
            restored=TenantAdapter.from_json(path.read_text())
            pred=np.array([restored.predict_proba(records[i],base_prob=float(base[i])) >= .5 for i in test])
            row["models"]["adapter"]=dict(file=path.name,sha256=digest(path),metrics=metric(y[test],pred))
            if baselines:
                for name, clf in [
                    ("lr",LogisticRegression(max_iter=500,random_state=seed)),
                    ("rf",RandomForestClassifier(n_estimators=100,random_state=seed,n_jobs=2)),
                    ("xgb",XGBClassifier(n_estimators=100,max_depth=4,learning_rate=.1,random_state=seed,n_jobs=2))]:
                    model=make_pipeline(StandardScaler(),clf).fit(x[ids],y[ids])
                    path=out/f"{name}-{pct}-{seed}.joblib"
                    joblib.dump(model,path,compress=3)
                    row["models"][name]=dict(file=path.name,sha256=digest(path),metrics=metric(y[test],model.predict(x[test]).astype(bool)))
            rows.append(row)
    result=dict(test_ids=labels.index[test].tolist(),pool_ids=labels.index[pool].tolist(),
                features=cols,missing=sorted(set(cols)-set(frame)),positive_budget_runs=rows,
                zero_budget=dict(base_gate=metric(y[test],base[test]>=.5),target_only=None),
                decisions="adapter and base gate use attack probability >=0.5; target-only use classifier.predict",
                base_fit_manifest="../fit.json", calibration="Only listed target fit IDs; no test calibration")
    (out/"runs.json").write_text(json.dumps(result),encoding="utf-8")
    return dict(manifest=out.name+"/runs.json",sha256=digest(out/"runs.json"),
                mean_adapter_f1={pct:float(np.mean([r["models"]["adapter"]["metrics"]["f1"] for r in rows if r["pct_of_pool"]==pct and r["models"]])) for pct in (1,5,10,15)})
