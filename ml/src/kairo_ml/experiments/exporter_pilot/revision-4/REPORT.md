# Revision 4 exporter pilot report

Revision 4 measured **segmentation-only alert disagreement** on one UNSW-NB15 capture. Both sides used the same packet-derived feature definitions and the same frozen research-v2 cascade and anomaly fallback. For each eligible NFStream unit, both sides saw the same shared packet ordinals with definitive reference labels. The NFStream side scored their union once. The CICFlowMeter side scored each contributing fragment individually and combined its alerts with logical OR. This isolates packet grouping and alert aggregation from differences in the exporters' native feature calculations.

A fragment is a CICFlowMeter row that contributes at least one labelled packet to the NFStream unit. For a one-fragment unit, the fragment and the union contain exactly the same packets in the same order. They produce identical model inputs and zero disagreement by construction.

| Benign units | Units | CIC-only alerts | NFStream-only alerts | Disagreement |
|---|---:|---:|---:|---:|
| One contributing fragment | 6,627 | 0 | 0 | 0.0000% |
| More than one contributing fragment | 7,046 | 4 | 0 | 0.0568% |
| All units | 13,673 | 4 | 0 | 0.0293% |

All four disagreements were CIC-only. At least one CIC fragment crossed the frozen alert decision after individual scoring, so the OR aggregation alerted while the merged NFStream unit cleared. The overall 95% minute-block bootstrap interval was 0.0000% to 0.0662%, using 16 occupied blocks. That interval applies to the overall rate. The fragmented-only rate above is descriptive.

## Attack-family fragmentation

Counts are descriptive. Attack units were counted from reference labels and packet membership without detector inference.

| Reference family | Eligible attack units | Units with more than one CIC fragment |
|---|---:|---:|
| Backdoor | 2 | 1 |
| DoS | 40 | 9 |
| Exploits | 327 | 73 |
| Fuzzers | 631 | 359 |
| Generic | 43 | 3 |
| Reconnaissance | 152 | 53 |
| Shellcode | 21 | 12 |
| Worms | 3 | 2 |
| **Total** | **1,219** | **512** |

## Timestamp provenance

The standalone protocol commit `79e8984` records the +1-second join used for revision 4. The +1-second diagnostic code and output were first committed **with the revision 4 results** in `6e30663`. Git therefore records the protocol before the results commit, while the diagnostic itself has no earlier committed snapshot against which its provenance can be checked. The global shift recovered interval membership for the previously missing packets but also displaced previously joined packets. The estimates apply to the units selected by the shifted join on this capture.

[Protocol](protocol.json) | [Frozen-model results and hashes](results.json) | [Benign pair ledger](benign-pairs.csv.gz) | [Fragmentation counts and input hashes](fragmentation.json) | [Timestamp diagnostic](../revision-3/join-and-merge-diagnostic.json)
