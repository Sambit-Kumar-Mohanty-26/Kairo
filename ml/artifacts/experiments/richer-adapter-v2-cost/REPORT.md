# Per-tenant update cost

Each arm used the same ordered labelled fit rows in all 40 dataset, budget and seed combinations. A and B include inference with the already loaded frozen cascade on those rows. B reuses the configuration selected by the locked accuracy experiment. The from-scratch comparator fits the historical target-only pipeline (scaler and 100 XGBoost rounds) on the same labels. Each draw uses five warm in-process timings per arm with garbage collection outside the timer, followed by a separate memory-instrumented fit. The table shows medians across draws of the within-draw timing medians.

| Target | Label budget | Labelled flows | Linear update (ms) | Residual XGB update (ms) | XGB from scratch (ms) | Linear / residual / full state (KiB) |
|---|---:|---:|---:|---:|---:|---:|
| 2018-corrected | 1% | 87 | 12.41 | 55.48 | 163.25 | 1.60 / 26.50 / 91.54 |
| 2018-corrected | 5% | 439 | 29.90 | 63.63 | 177.83 | 1.60 / 27.25 / 101.46 |
| 2018-corrected | 10% | 878 | 41.94 | 108.61 | 195.73 | 1.60 / 51.42 / 105.31 |
| 2018-corrected | 15% | 1317 | 52.15 | 125.18 | 213.03 | 1.60 / 51.99 / 108.17 |
| unsw | 1% | 137 | 17.34 | 97.05 | 166.18 | 1.60 / 46.94 / 87.81 |
| unsw | 5% | 689 | 39.23 | 114.48 | 192.10 | 1.60 / 46.96 / 97.92 |
| unsw | 10% | 1379 | 59.31 | 124.21 | 238.16 | 1.60 / 46.96 / 111.32 |
| unsw | 15% | 2069 | 75.68 | 136.17 | 241.77 | 1.60 / 46.97 / 114.06 |

Timing excludes configuration search, disk I/O, model loading and serialization. Per-tenant state size is the byte length of an in-memory protocol-5 pickle. It measures portable state size. It is not total resident RAM. The shared frozen cascade is excluded. Retained and peak Python allocation deltas are also available in the CSV and exclude native XGBoost allocations.

Across the eight cells, the from-scratch-to-update time ratio was 3.19x to 13.15x for the linear adapter, and 1.68x to 2.94x for residual trees. Ratios below 1 favor the from-scratch fit. The from-scratch model's portable state was 55.0x to 71.5x larger than the linear adapter's, and 1.9x to 3.7x the residual adapter's size. Combine these measurements with the accuracy results when making an operational trade-off claim.

[Summary](summary.csv) | [Per-draw measurements](runs.csv) | [Machine, input and output hashes](manifest.json) | [Accuracy report](../richer-adapter-v2/REPORT.md)

## Committed-source provenance

The table above preserves the original measurements. An independent replay used the exact Git blobs from commit `1e63343` for the runner, cost code, accuracy runner, adapters, protocol and dependency list. It reproduced all 120 dataset, budget, seed and arm rows and their label counts. Serialized sizes agreed on 120 of 120 rows. Elapsed time and Python allocation measurements are independent observations. The manifest preserves the original checkout hashes alongside the committed-source hashes and links both measurement sets.

[Committed replay measurements](committed-replay/runs.csv) | [Committed replay summary](committed-replay/summary.csv) | [Replay manifest](committed-replay/manifest.json)
