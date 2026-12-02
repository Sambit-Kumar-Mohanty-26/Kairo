# Richer adapter experiment

Run from the repository root with CPython **3.13.1**. Install the pinned
experiment environment in a virtual environment, then choose a new output directory.

```text
python -m pip install -r ml/src/kairo_ml/experiments/richer_adapter/requirements.txt
python ml/src/kairo_ml/experiments/richer_adapter/rerun.py --out ml/artifacts/experiments/richer-adapter-replay
```

The rerun verifies the archived data and artifact hashes, reconstructs the
ordered label draws, reproduces the historical adapter, and runs the locked
accuracy comparisons. It then measures update and retrain costs and writes
them to the new output directory's `cost/` subdirectory. The input corpus
and frozen research-v2 model artifacts must already be present under `ml/data`
and `ml/artifacts/experiments/research-v2`. All expected input paths and
checksums are recorded in the archived audit and the linked fit and run
manifests. An integrity mismatch stops the run.

To rerun only the cost benchmark with the archived accuracy configurations:

```text
python ml/src/kairo_ml/experiments/richer_adapter/rerun.py --cost-only --out ml/artifacts/experiments/richer-adapter-cost-replay
```

The benchmark compares the linear tenant adapter, the selected shallow
residual XGBoost refit, and a fresh 100-tree target-only XGBoost fit on the same
label IDs. Timings include frozen-margin inference for both adapters and
exclude model selection, file I/O, and serialization. Sizes compare portable
per-tenant model state with the same in-memory serialization protocol.
Retained and peak Python allocation deltas are reported separately and
exclude native XGBoost memory. The frozen cascade is shared across tenants.
Wall-clock timings and allocation deltas vary by host.

The target splits are diagnostic and have already been inspected. See the
[accuracy report](../../../../artifacts/experiments/richer-adapter-v2/REPORT.md)
and [cost report](../../../../artifacts/experiments/richer-adapter-v2-cost/REPORT.md).
