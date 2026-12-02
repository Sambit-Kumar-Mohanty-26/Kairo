# Richer adapter v2

Completed 40/40 cells. Both target populations are previously inspected, timestamp-free development diagnostics. The scaled 2018 mirror limits interpretation to this representation.

## Attack F1 on the locked target rows

| Dataset | Labels | D F1 | Fixed XGB F1 | Tuned XGB F1 | D - tuned XGB (pp, 95% interval) | Verdict |
|---|---:|---:|---:|---:|---:|---|
| 2018-corrected | 1% | 92.49 | 95.30 | 97.07 | -4.58 [-14.83, +5.67] | inconclusive |
| 2018-corrected | 5% | 91.40 | 99.52 | 95.01 | -3.61 [-12.08, +4.86] | inconclusive |
| 2018-corrected | 10% | 95.92 | 99.51 | 99.56 | -3.64 [-12.02, +4.74] | inconclusive |
| 2018-corrected | 15% | 96.24 | 99.63 | 99.62 | -3.39 [-12.05, +5.27] | inconclusive |
| unsw | 1% | 99.01 | 99.50 | 98.88 | +0.13 [-0.20, +0.45] | inconclusive |
| unsw | 5% | 99.57 | 99.63 | 99.61 | -0.04 [-0.26, +0.18] | inconclusive |
| unsw | 10% | 99.65 | 99.65 | 99.66 | -0.01 [-0.03, +0.01] | inconclusive |
| unsw | 15% | 99.65 | 99.70 | 99.68 | -0.02 [-0.07, +0.02] | inconclusive |

D selects a family and threshold using the labelled draw's inner validation rows. Tuned target XGBoost gets the same number of candidate fits and the same threshold search. Fixed XGBoost is the historical comparator.

## Paired differences in percentage points

| Dataset | Labels | B - B0 | C - C0 | S - S0 | D - fixed XGB | D - A |
|---|---:|---:|---:|---:|---:|---:|
| 2018-corrected | 1% | +0.08 [-0.20, +0.36] | +0.00 [+0.00, +0.00] | -1.88 [-6.86, +3.09] | -2.81 [-18.36, +12.75] | +5.68 [-1.08, +12.43] |
| 2018-corrected | 5% | -0.12 [-0.47, +0.23] | +0.00 [+0.00, +0.00] | -0.37 [-0.79, +0.05] | -8.11 [-17.07, +0.84] | +5.68 [-5.59, +16.95] |
| 2018-corrected | 10% | -0.50 [-1.42, +0.41] | +0.00 [+0.00, +0.00] | -0.43 [-0.78, -0.08] | -3.59 [-11.85, +4.67] | +9.75 [+1.92, +17.58] |
| 2018-corrected | 15% | -0.11 [-0.32, +0.09] | +0.00 [+0.00, +0.00] | -0.71 [-2.16, +0.75] | -3.39 [-12.14, +5.35] | +7.75 [-3.13, +18.62] |
| unsw | 1% | -0.01 [-0.19, +0.17] | +0.02 [-0.00, +0.05] | +0.30 [-0.12, +0.72] | -0.49 [-1.15, +0.17] | +0.10 [-0.62, +0.82] |
| unsw | 5% | -0.05 [-0.30, +0.20] | +0.02 [-0.01, +0.05] | -0.12 [-0.33, +0.08] | -0.06 [-0.29, +0.17] | +0.27 [+0.07, +0.46] |
| unsw | 10% | +0.20 [-0.27, +0.66] | +0.02 [-0.01, +0.04] | -0.04 [-0.23, +0.15] | -0.00 [-0.09, +0.09] | +0.21 [+0.13, +0.28] |
| unsw | 15% | -0.01 [-0.03, +0.01] | +0.01 [-0.02, +0.05] | +0.03 [-0.34, +0.39] | -0.04 [-0.08, -0.00] | +0.23 [+0.14, +0.32] |

B vs B0 measures the contribution of the calibrated source margin. C vs C0 measures the added value of source leaves given the source margin. S vs S0 measures the source margin contribution to the spline. The 95% t-intervals describe five overlapping label draws on a fixed test population. They do not establish uncertainty across networks or equivalence.

## Standalone residual trees and selector stability

| Dataset | Labels | B F1 | D F1 | Tuned XGB F1 |
|---|---:|---:|---:|---:|
| 2018-corrected | 1% | 97.66 | 92.49 | 97.07 |
| 2018-corrected | 5% | 98.38 | 91.40 | 95.01 |
| 2018-corrected | 10% | 98.98 | 95.92 | 99.56 |
| 2018-corrected | 15% | 99.41 | 96.24 | 99.62 |
| unsw | 1% | 98.87 | 99.01 | 98.88 |
| unsw | 5% | 99.57 | 99.57 | 99.61 |
| unsw | 10% | 99.65 | 99.65 | 99.66 |
| unsw | 15% | 99.65 | 99.65 | 99.68 |

D's 2018 deficit to tuned XGBoost partly reflects selection noise on the small inner validation splits. It does not measure the standalone methods' ceiling. At 1% labels, B scored 97.66% F1 against tuned XGBoost's 97.07%. D chose C at seeds 44 and 46, and its test F1 was 12.70 and 13.26 points below B on the same rows, respectively. At 5%, D retained B in the draw with the largest D-to-B deficit but chose a validation threshold of 0.825, which lowered test F1 by 15.73 points relative to B at 0.5. Also at 5%, seed 46 selected C at threshold 0.5, scoring 83.79% attack F1 against standalone B's 99.04%, a 15.25-point deficit. These are retrospective comparisons of already-declared arms. No model, selector or threshold was revised after scoring.

## Leaf-weight diagnosis

The leaf block worked as implemented. Every fit row had exactly one active leaf per tree before scaling. Every encoded fit column had support, and nonzero design entries were scaled by 1/sqrt(220). All C and C0 diagnostic refits converged. The diagnostic used the saved selected penalty and the original ordered fit and test IDs.

On 2018, all 227 to 230 leaf coefficients per fit were nonzero. Their L2 norms ranged from 0.034476 to 0.204121. There were only 3 to 7 distinct full leaf signatures per fit and 8 on the test rows. The absolute leaf-only logit contribution was at most 0.025590 on any test row. This is a finding of limited representation diversity and small fitted corrections under the specified ridge penalty. The experiment cannot attribute the small corrections to the penalty alone. On UNSW the norms ranged from 0.386315 to 2.536310, with 3,387 distinct test leaf signatures.

The 2018 C and C0 confusion counts agreed in every cell. Decision vectors agreed in 19 cells, and two individual decisions differed at 5% labels with seed 44 while preserving those counts. The probability vectors differed, with a maximum absolute difference across test rows and draws of 0.004736. The implementation remains unchanged. [Per-cell leaf norms and design diagnostics](leaf-weight-norms.csv)

## Committed-code replay

The full experiment was replayed from the exact Git blobs for the protocol, runner and adapters in commit 521e325. Scientific outputs reproduced exactly. The two run JSONs, summary CSV and leaf-coverage CSV had different raw hashes because elapsed wall-clock fields changed. Paired comparisons and the pre-update report were byte-identical. The original wall-clock observations are preserved and the manifest records both sets of replay hashes.

## Cost and coverage

Per-arm search and refit time, solver convergence, thresholds and confusion counts are in the per-dataset run files. Leaf extraction is cached once per dataset and timed separately; validation coverage uses the inner fit vocabulary and test coverage uses the full labelled draw vocabulary.

[All arms and metrics](few-shot-summary-richer.csv) | [Paired comparisons](paired-tests.csv) | [Leaf coverage](leaf-coverage.csv) | [Manifest](manifest.json)
