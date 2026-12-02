"""Measure in-memory tenant update and from-scratch target retraining costs."""
import csv
import gc
import json
import os
import pickle
import platform
import statistics
from pathlib import Path
from time import perf_counter
import tracemalloc

import numpy as np
from threadpoolctl import threadpool_info

from ...adapt import TenantAdapter
from ...config import ARTIFACTS
from ...hybrid import _cascade_predict_proba
from ..persist_research import digest
from .adapters import ResidualXGB
from .run import baseline, load_inputs, matrix, prepare, read, write


ARMS = ("linear_update", "residual_xgb_update", "target_xgb_retrain")


def measure(fit, repeat):
    seconds = []
    for _ in range(repeat):
        gc.collect()
        start = perf_counter()
        model = fit()
        seconds.append(perf_counter()-start)
        del model
    # Keep memory instrumentation out of the latency measurement. Python
    # allocator accounting excludes native XGBoost allocations.
    gc.collect()
    tracemalloc.start()
    try:
        before, _ = tracemalloc.get_traced_memory()
        model = fit()
        gc.collect()
        current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return dict(ms=1000*statistics.median(seconds),
                retained_python_bytes=max(0,current-before),
                peak_python_bytes=max(0,peak-before),
                serialized_bytes=len(pickle.dumps(model,protocol=5)))


def run_cost(out, experiment, repeats=5):
    if repeats < 1:
        raise ValueError("Expected at least one repeat")
    root = ARTIFACTS.parent
    out.mkdir(parents=True, exist_ok=False)
    art, refs, inputs = load_inputs(root)
    datasets = prepare(art, refs, root, perf_counter()+2700)
    rows = []
    experiment_hashes = {}
    for name, ds in datasets.items():
        reference = experiment/name/"runs.json"
        experiment_hashes[name] = digest(reference)
        cells = read(reference)["cells"]
        optional = {(r["budget"],r["seed"]):r for r in cells}
        for cell in ds["cells"]:
            ids, seed, budget = cell["fit"], cell["seed"], cell["budget"]
            saved = optional[budget,seed]
            if cell["fit_ids"]!=saved["fit_ids"]:
                raise ValueError("Cost and accuracy fits differ")
            x,y = ds["x"][ids],ds["y"][ids]
            config = saved["results"]["B"]["config"]

            def fit_linear():
                records = [dict(zip(art["features"],row.tolist())) for row in x]
                probs, ok = _cascade_predict_proba(art,x)
                if not ok:
                    raise ValueError("Frozen cascade unavailable")
                p = np.clip(1-probs[:,art["_cascade_normal"]],1e-4,1-1e-4)
                model = TenantAdapter(alpha=1.0)
                model.fit(records,y.tolist(),base_probs=p.tolist(),max_iter=300,lr=.15)
                return model

            def fit_residual():
                probs, ok = _cascade_predict_proba(art,x)
                if not ok:
                    raise ValueError("Frozen cascade unavailable")
                p = np.clip(1-probs[:,art["_cascade_normal"]],1e-4,1-1e-4)
                return ResidualXGB(config,seed,True).fit(x,y,np.log(p/(1-p)))

            fits = (fit_linear,fit_residual,lambda: baseline("target_xgb_fixed",seed).fit(x,y))
            order = np.random.RandomState(seed+budget).permutation(len(fits))
            for i in order:
                result = measure(fits[i],repeats)
                rows.append(dict(dataset=name,budget=budget,seed=seed,labels=len(ids),
                                 arm=ARMS[i],**result))
            print(f"{name} {budget}% seed {seed}: cost measured",flush=True)
    summary = []
    for name in datasets:
        for budget in (1,5,10,15):
            subset=[r for r in rows if r["dataset"]==name and r["budget"]==budget]
            for arm in ARMS:
                sample=[r for r in subset if r["arm"]==arm]
                summary.append(dict(dataset=name,budget=budget,arm=arm,labels=sample[0]["labels"],
                                    **{k:statistics.median(r[k] for r in sample) for k in
                                       ("ms","retained_python_bytes","peak_python_bytes","serialized_bytes")}))
    for filename,data in (("runs.csv",rows),("summary.csv",summary)):
        with (out/filename).open("w",encoding="utf-8",newline="") as stream:
            writer=csv.DictWriter(stream,fieldnames=list(data[0]),lineterminator="\n")
            writer.writeheader()
            writer.writerows(data)
    write(out/"manifest.json",dict(
        inputs=inputs,accuracy_run_hashes=experiment_hashes,repeats=repeats,code_sha256=digest(Path(__file__)),
        outputs={n:digest(out/n) for n in ("runs.csv","summary.csv")},
        machine=dict(platform=platform.platform(),processor=platform.processor(),logical_cpus=os.cpu_count(),
                     python=platform.python_version(),threadpools=threadpool_info()),
        timing="Warm in-process wall-clock update on identical historical label IDs. A and B include frozen margin inference on fit rows; A includes record materialization. Fixed XGB fits a fresh scaler and 100 trees. Model config is fixed during timing. No file IO, validation search, or deserialization in the timed region.",
        memory="Protocol-5 in-memory pickle byte length is portable retained state size, not process RSS. Python allocator retained/peak byte deltas exclude native allocations and are recorded separately. Shared frozen cascade and input arrays are outside per-tenant state.",
        aggregation="Median repeat latency within each draw, then median across the five draws. Memory is one separate instrumented fit per draw."))
