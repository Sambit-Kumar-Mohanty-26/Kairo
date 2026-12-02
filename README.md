<div align="center">

  <h1>Kairo</h1>
  <p><strong>Network intelligence, explained.</strong></p>
  <p>An explainable, payload-free, privacy-conscious network intrusion detection and prevention platform built for modern security teams.</p>

  <p>
    <a href="#-why-kairo">Why Kairo</a> •
    <a href="#-architecture">Architecture</a> •
    <a href="#-the-two-stage-ml-cascade">Detection Engine</a> •
    <a href="#-quickstart">Quickstart</a> •
    <a href="#-privacy--zero-payload-guarantee">Privacy Model</a> •
    <a href="#-benchmarks">Benchmarks</a>
  </p>

  <p>
    <a href="https://github.com/Sambit-Kumar-Mohanty-26/Kairo"><img src="https://img.shields.io/badge/GitHub-Repository-181717?style=flat-square&logo=github" alt="GitHub Repository" /></a>
    <img src="https://img.shields.io/badge/License-MIT-blue.svg?style=flat-square" alt="License" />
    <img src="https://img.shields.io/badge/Next.js-16-black?style=flat-square&logo=next.js" alt="Next.js" />
    <img src="https://img.shields.io/badge/TypeScript-5.7-3178C6?style=flat-square&logo=typescript&logoColor=white" alt="TypeScript" />
    <img src="https://img.shields.io/badge/Python-3.11+-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python" />
    <img src="https://img.shields.io/badge/XGBoost-Cascade-FF6600?style=flat-square" alt="XGBoost" />
    <img src="https://img.shields.io/badge/PostgreSQL-Neon-4169E1?style=flat-square&logo=postgresql&logoColor=white" alt="PostgreSQL" />
    <img src="https://img.shields.io/badge/Inference-37.7k%20flows%2Fsec-success?style=flat-square" alt="Throughput" />
  </p>

</div>

---

## ⚡ Overview

**Kairo** bridges the gap between fragile rule-based firewalls and opaque "black-box" cloud intrusion detectors.

Traditional signature tools (Snort, Suricata) struggle against previously unseen behavioral attacks and encrypted traffic, while cloud security systems require you to ship private customer data off-premises and provide vague, unexplainable alerts.

Kairo takes a fundamentally different approach:
* **4-Layer Hybrid Defense Engine:** Integrates deterministic Behavioral Invariants (Layer 1), Unsupervised Anomaly Baselines (Layer 2), Two-Stage Pretrained ML Cascade (Layer 3), and IP/CIDR Threat Reputation (Layer 4).
* **Payload-Free Flow Intelligence:** Monitors network traffic without ever reading packet payloads, URLs, hostnames, or credentials.
* **Explainable Detection:** Replaces arbitrary risk scores with statistical evidence. Every alert includes the top-5 weighted features that caused the detection and layer attribution.
* **Multi-Domain Validation:** Evaluated across distinct enterprise and cloud environments (CICIDS2017 on-prem, UNSW-NB15 university, CSE-CIC-IDS2018 AWS Cloud), with exploratory prototyping on IoT and defense telemetry.
* **Durable Edge Operations:** Sensors buffer telemetry locally in an SQLite Write-Ahead Log (WAL), surviving network cuts and server restarts with bounded-loss durable buffering within configured capacity.
* **Resilient Distributed Ingestion:** Bounded asynchronous worker pool with edge backpressure shedding (HTTP 429), circuit breaking, and dead-letter queue (DLQ) isolation.
* **Local Edge Aggregator:** Fronts 200+ edge sensors per LAN with sub-2ms 202 acks, Gzip stream compression (-74.56%), and a 500MB offline WAL queue.
* **Interactive Dataset Inspector & Validation Lab:** In-dashboard laboratory to test, visualize feature drift, and benchmark unknown external datasets directly from the UI.
* **Cryptographic Model Governance:** SHA-256 pre-deserialization validation, versioned model lifecycle registry, automated candidate SLO gates, split-traffic canary routing, and automated rollback under candidate failure.
* **Defense-in-Depth Authentication:** Role-Based Access Control (RBAC) paired with HttpOnly, SameSite=Lax refresh cookies to prevent XSS credential harvesting.
* **Operator Feedback Loop:** Analyst triage actions (marking alerts as resolved or false positives) automatically generate cryptographically verified training labels for continuous model refinement.

---

## 🎯 Why Kairo?

| Feature | Legacy Signature IDS *(Snort / Suricata)* | Black-Box Cloud Scanners *(GuardDuty / Darktrace)* | **Kairo** |
| :--- | :--- | :--- | :--- |
| **Encrypted Traffic Analysis** | ❌ Fails on encrypted TLS streams | ⚠️ Cloud-dependent metadata | ✅ **Full statistical flow analysis** |
| **Explainability** | ⚠️ Complex regex signature matches | ❌ Black-box anomaly score | ✅ **Mathematical evidence ranking** |
| **Data Privacy** | ⚠️ Can store raw payloads / pcaps | ❌ Ingests raw telemetry into proprietary cloud | ✅ **Zero payload collection by design** |
| **Edge Resilience** | ❌ Drops packets on link down | ⚠️ Memory-bound buffer | ✅ **Durable SQLite WAL with backoff** |
| **Model Transparency** | ❌ Static heuristic rules | ❌ Proprietary black-box algorithms | ✅ **Reproducible two-stage cascade** |
| **Operator Feedback** | ❌ Manual rule file tuning | ⚠️ Generic thumbs-up/down | ✅ **Audit-logged retraining labels** |

---

## 🏗️ Architecture

Kairo is built as an edge-to-cloud observability fabric comprising a distributed capture daemon, an Express/TypeScript API gateway, an accelerated ML inference engine, and a Next.js operator dashboard.

```mermaid
graph LR
    subgraph SENSOR["1. EDGE SENSOR & AGGREGATOR"]
        direction LR
        TAP["Network TAP / IF"] --> CAP["Packet Engine\n(Raw Sockets)"]
        CAP --> FLOW["Flow Engine\n(30 Features)"]
        FLOW --> WAL[("SQLite Buffer\n(WAL Queue)")]
        WAL --> AGG["Local Aggregator\n(Gzip & 500MB WAL)"]
    end

    subgraph CORE["2. CORE PLATFORM"]
        direction LR
        API["Express Gateway\n(Auth & Ingest)"]
        QUEUE["Async Queue\n& Circuit Breaker"]
        ML["ML Cascade\n& Model Registry"]
        DB[("PostgreSQL\n(Neon DB)")]
        API --> QUEUE
        QUEUE <--> ML
        QUEUE <--> DB
    end

    subgraph OPS["3. OPERATOR CONSOLE"]
        direction LR
        DASH["Console UI\n(Next.js 16)"]
        TRIAGE["Threat Triage\n& RBAC Guard"]
        DASH --> TRIAGE
    end

    WAL -.->|"Direct HTTPS"| API
    AGG -->|"HTTPS / Gzip (-74.56%)"| API
    API -->|"Telemetry"| DASH
    TRIAGE -.->|"Feedback"| DB
```

---

## 🧠 4-Layer Hybrid Defense-in-Depth Engine

To overcome the fundamental limitations of single ML models (which suffer from covariate shift across different network environments), Kairo adopts a **4-Layer Defense-in-Depth Pipeline**:

```text
Incoming Flow (30 Statistical Features + Flow Metadata)
                   │
                   ├──▶ [Layer 4: Threat Intelligence] ──────▶ Priority 1: Known C2 / Malicious CIDR Intercept
                   │    (In-memory IP/CIDR reputation lookup)
                   │
                   ├──▶ [Layer 1: Behavioral Invariants] ────▶ Priority 2: High Confidence Fast-Path
                   │    (Deterministic protocol & rate invariant rules)
                   │
                   ├──▶ [Layer 3: Pre-Trained Supervised ML] ─▶ Priority 3: Two-Stage Explainable Cascade
                   │    (Gate 01 Binary Sieve + Gate 02 Multi-Attack Namer)
                   │
                   └──▶ [Layer 2: Unsupervised Baseline] ────▶ Priority 4: Anomaly Fallback (P > 0.85)
                        (Passive Isolation Forest on local normal traffic)
                               │
                               ▼
                   [Hierarchical Priority Arbiter & Explainability]
                   (Top-5 Z-Score Feature Weights + Layer Attribution)
```

| Layer | Component | Core Mechanism | Training / Adaptation Need |
| :--- | :--- | :--- | :--- |
| **Layer 1** | **Behavioral Invariants** (`rules.py`) | Catches volumetric floods (`>4,000 pkts/s`), unreplied scans, and auth-port bursts (`<0.8s` duration on ports 22/23/3389). | **No Retraining Required** (deterministic protocol dynamics). |
| **Layer 2** | **Unsupervised Anomaly Baseline** (`anomaly.py`) | Learns local benign traffic distributions using `IsolationForest(contamination=0.01)` with sigmoid anomaly scaling ($P > 0.85$). | **Zero Labeled Attack Data** (passively observes local normal flows). |
| **Layer 3** | **Pre-Trained Foundation Cascade** (`cascade.py`) | Hierarchical XGBoost cascade (Gate 01 binary sieve + Gate 02 multi-class attack namer). | **Fast Convergence** (< 6s calibration for out-of-domain transfer). |
| **Layer 4** | **Threat Intelligence Engine** (`threat_intel.py`) | In-memory IP/CIDR reputation matcher pre-seeded with test IOCs, structured for STIX/TAXII threat feed ingestion. | **Config-Driven** (instant updates without model re-training). |

### Hierarchical Priority Arbiter (`hybrid.py`)
Rather than opaque voting, Kairo evaluates threats through a deterministic **preemption hierarchy**:
1. **Layer 4 Preemption:** If source or target IP matches known malicious IP/CIDR threat intelligence, immediate alert attributed to `Layer 4 (Threat Intelligence)`.
2. **Layer 1 Preemption:** If flow dynamics violate deterministic invariants (e.g. volumetric DDoS or authentication port burst), fast-path alert attributed to `Layer 1 (Behavioral Invariant)`.
3. **Layer 3 Cascade:** If no invariant triggers, the two-stage XGBoost cascade evaluates the flow, attributed to `Layer 3 (Pretrained ML Cascade)`.
4. **Layer 2 Fallback:** If Layer 3 classifies a flow as `Normal`, but Layer 2's unsupervised Isolation Forest calculates an anomaly probability $P > 0.85$, the flow is flagged as an outlier attributed to `Layer 2 (Unsupervised Baseline Anomaly)`.

### Layer 3 Cascade Architecture
```text
Flow Features (30 Stats)
          │
          ▼
   ┌──────────────────────────────┐
   │    Gate 01: Binary Gate      │ ──[ Benign (>95%) ]──▶ Log to Minute Rollup
   │ (Fast XGBoost Sieve < 0.1ms) │                        (No threat alert)
   └──────────────┬───────────────┘
                  │ Suspicious / Malicious
                  ▼
   ┌──────────────────────────────┐
   │    Gate 02: Attack Namer     │ ──▶ Attack Classification:
   │  (Specialized Attribution)   │     • DDoS          • Brute Force
   └──────────────┬───────────────┘     • DoS           • Web Attack
                  │                     • Port Scan     • Botnet
                  ▼
   ┌──────────────────────────────┐
   │   Explainability Engine      │ ──▶ Calculates Top-5 Feature Weights:
   │ (Z-Score x Model Importance) │     e.g., Fwd Packet Variance (42%)
   └──────────────────────────────┘           Flow Duration (28%)
```

### Statistical Feature Set
The engine measures **30 behavioral dimensions** derived from CICIDS2017 flow benchmarks:
* **Timing:** `flow_duration`, `fwd_iat_mean`, `fwd_iat_std`, `fwd_iat_max`, `bwd_iat_mean`, `bwd_iat_std`
* **Packet Volume:** `total_fwd_packets`, `total_backward_packets`, `total_length_of_fwd_packets`, `total_length_of_bwd_packets`
* **Packet Size Dispersion:** `fwd_packet_length_max`, `fwd_packet_length_min`, `fwd_packet_length_mean`, `fwd_packet_length_std`, `bwd_packet_length_mean`
* **Transport Dynamics:** `flow_bytes_s`, `flow_packets_s`, `packet_length_variance`, `init_win_bytes_forward`, `init_win_bytes_backward`
* **Flag Distributions:** `fwd_psh_flags`, `bwd_psh_flags`, `fwd_urg_flags`, `fin_flag_count`, `syn_flag_count`, `rst_flag_count`

---

## 🔒 Privacy & Zero-Payload Guarantee

Kairo is built from the ground up for strict zero-trust and compliance-driven environments (universities, hospitals, defense contractors, and financial institutions).

```text
               WHAT KAIRO OBSERVES             WHAT KAIRO DROPS AT THE WIRE
           ───────────────────────────       ───────────────────────────────
            ✓ Flow start & end times          ✗ Packet payload contents
            ✓ Source & target IP addresses    ✗ HTTP URLs, queries, or bodies
            ✓ Source & target ports           ✗ Passwords, cookies, or tokens
            ✓ Layer 4 protocol (TCP/UDP)      ✗ Usernames or session IDs
            ✓ Packet counts & wire bytes      ✗ Decrypted TLS streams
            ✓ Numerical timing variance       ✗ Uncompressed packet captures
```

* **No Disk Sniffing:** Packets are captured into volatile memory with `store=False`. Raw `.pcap` files are never written to the host filesystem.
* **Deterministic Feature Handoff:** Only a JSON object of statistical numbers leaves the edge node.

---

## 📦 Workspace Packages

| Directory | Package | Language / Stack | Purpose |
| :--- | :--- | :--- | :--- |
| [`agent/`](./agent) | **Kairo Sensor Daemon** | Python 3.11+ / Scapy / SQLite | Packet capture, flow reconstruction, local WAL buffer, and authenticated batch dispatch |
| [`agent/aggregator.py`](./agent/README.md#scaling-with-the-local-edge-aggregator-enterprise--multi-sensor) | **Local Edge Aggregator** | Python 3.11+ / SQLite / Gzip | LAN proxy for 200+ sensors, sub-2ms 202 acks, Gzip compression, and 500MB offline WAL buffer |
| [`api/`](./api) | **Core API Gateway** | TypeScript / Express / Prisma | Multi-tenant auth, RBAC middleware, async worker queue, circuit breaker, and audit logging |
| [`frontend/`](./frontend) | **Operator Dashboard** | Next.js 16 / React 19 / Tailwind | Real-time threat timeline, sensor fleet health drawer, attack analysis, and dark mode interface |
| [`ml/`](./ml) | **Inference Engine** | FastAPI / XGBoost / NumPy | Two-stage cascade, SHA-256 integrity, model lifecycle registry, and shift calibration harness |

---

## 🚀 Quickstart

### Prerequisites
* **Node.js:** >= 20.6
* **Python:** >= 3.11
* **PostgreSQL:** (local or [Neon](https://neon.tech))

### 1. Clone & Setup Inference Service

```bash
git clone https://github.com/Sambit-Kumar-Mohanty-26/Kairo.git
cd Kairo/ml

# Install dependencies and start ML service
pip install -r requirements.txt
KAIRO_ML_TOKEN=kairo-dev-token \
ALLOWED_ORIGINS=http://localhost:8000 \
python -m uvicorn kairo_ml.service:app --app-dir src --port 8001 --reload
```

### 2. Configure & Start API Gateway

```bash
cd ../api
cp .env.example .env

# Configure database & secrets in .env, then push schema:
npm install
npx prisma db push
npm run dev
```

### 3. Launch Operator Console

```bash
cd ../frontend
npm install
npm run dev
```

Open [http://localhost:3000](http://localhost:3000) in your browser, create an account, and visit your **Network Topology** to generate a sensor key (`ksk_...`).

### 4. Deploy an Edge Sensor

```bash
cd ../agent
pip install -r requirements.txt

# Run connectivity self-check:
python agent.py --url http://localhost:8000 --key ksk_your_sensor_key --check

# Start live passive monitoring:
python agent.py --url http://localhost:8000 --key ksk_your_sensor_key
```

*(On developer workstations without physical mirrored network taps, run `python simulate_traffic.py --url http://localhost:8000 --key ksk_...` to stream realistic test traffic and heartbeats).*

---

## 📊 Benchmarks & Performance

Engine benchmarks executed on Windows 11 (18-core Intel64, Python 3.13.1, [`ml/artifacts/experiments/system_benchmark.json`](ml/artifacts/experiments/system_benchmark.json)):

| Benchmark Stage | Implementation | Throughput / Latency |
| :--- | :--- | :--- |
| **Hybrid Batch Inference (50 flows)** | 4-Layer Staged Engine (0% short-circuit) | **37,730 flows/sec** (p50 `1.28 ms`, p95 `1.43 ms`) |
| **Hybrid Burst Inference (1k flows)** | 4-Layer Staged Engine (40% short-circuit) | **135,847 flows/sec** (p50 `7.17 ms`, p95 `8.04 ms`, `+25.0%` vs ML-only) |
| **Telemetry Transport** | Gzip compressed batch streaming (100 flows) | **74.56% bandwidth reduction** (`113,372 B -> 28,845 B`) |
| **Durable Edge Queue** | SQLite Write-Ahead Log (WAL) | **100.0% recovery** (`50/50` batches post-restart) |

### 🌐 Multi-Domain Benchmark Suite & Verifiable Artifacts

**CICIDS2017 source holdout.** Both evaluations use the frozen source cascade, the same source-calibrated anomaly detector, and disjoint fit and test row IDs. Macro-F1 is the unweighted mean over true families present. FPR is the fraction of benign flows flagged.

| CICIDS2017 test | Benign / attack | ML macro-F1 | Full-input hybrid macro-F1 | ML FPR | Hybrid FPR |
|---|---:|---:|---:|---:|---:|
| Class-capped | 6,000 / 20,748 | 92.99% | 91.09% | 0.267% | 9.817% |
| Uncapped | 760,262 / 87,691 | 87.24% | 71.45% | 0.167% | 7.872% |

The uncapped population contains the tails of all eight cleaned capture files after a 50-row gap. The balanced population caps each class per file and then globally at 6,000. The ML branch has all 30 selected features and rules have all nine inputs. The historical evaluation passed only the ML features to the rules, dropping `Fwd Packets/s`. Replaying that projection reproduces the historical hybrid macro-F1 of 92.60% balanced and 80.12% uncapped. Full-input hybrid FPR varies from 4.40% to 16.26% across files. The pooled FPR weights each file by its benign count. Data hashes, exact row IDs, family counts, coverage and metric definitions are in the [evaluation manifest](ml/artifacts/experiments/research-v2/audit.json) and [fit and calibration manifest](ml/artifacts/experiments/research-v2/fit.json).

**Within-family block diagnostics.** The 2018 sample uses a separate split per family. UNSW samples within family and applies one split in pooled original row order. Neither target CSV has timestamps. Attack prevalence on the actual test IDs is 69.26% for 2018 and 90.28% for UNSW. The table reports seed means for the corrected adapter. Gain is attack F1 minus the always-attack control, in percentage points. Balanced accuracy averages attack recall and benign specificity.

| Target | Labelled pool | Adapter attack F1 | Always-attack F1 | Gain (pp) | Balanced accuracy |
|---|---:|---:|---:|---:|---:|
| 2018 | 1% | 86.81% | 81.84% | +4.97 | 87.56% |
| 2018 | 5% | 85.72% | 81.84% | +3.88 | 86.59% |
| 2018 | 10% | 86.17% | 81.84% | +4.33 | 86.87% |
| 2018 | 15% | 88.49% | 81.84% | +6.65 | 88.72% |
| UNSW | 1% | 98.91% | 94.89% | +4.02 | 94.60% |
| UNSW | 5% | 99.30% | 94.89% | +4.41 | 95.84% |
| UNSW | 10% | 99.45% | 94.89% | +4.56 | 96.24% |
| UNSW | 15% | 99.43% | 94.89% | +4.53 | 96.05% |

At the 1% budget the 2018 adapter detected 17.86% of FTP brute-force flows, 99.40% of bots and 100% of both DDoS families. The UNSW adapter detected 97.25% of Generic attacks and correctly cleared 90.34% of benign flows. The [all-method results](ml/artifacts/experiments/research-v2/few-shot-summary.csv) include per-family recall and controls for each budget, including target-only learners and the legacy alias comparison. Per-seed metrics and fit IDs are in the linked run manifests inside the [audit](ml/artifacts/experiments/research-v2/audit.json).

**2018 measurement limitation.** Zero-shot scores from the scaled mirror are invalid as evidence of raw-network transfer. The original attack-only test is also invalid as detection evidence. Restoring the eight aliases changed scores inside the binary gate but no classification decisions. On the repaired test the maximum attack probability rose from 0.00642 to 0.00880, below the 0.50 gate threshold. The following summaries compare measurements before the source model's scaler with values as stored in the mirror.

| Mirror column | CICIDS2017 fit min / median / max | 2018 mirror min / median / max |
|---|---:|---:|
| `Pkt_Size_Avg` | 0 / 12.125 / 2,699 | 0 / 0 / 0.41507065 |
| `Fwd_Seg_Size_Avg` | 0 / 7 / 5,940.8571 | 0 / 0 / 0.04220381 |
| `Flow_IAT_Max` | -1 / 78,836 / 1.2e+08 | 0.13995378 / 0.13995378 / 0.14005348 |
| `Bwd_IAT_Max` | 0 / 0 / 1.19e+08 | 0 / 0 / 0.85276306 |
| `ACK_Flag_Cnt` | 0 / 0 / 1 | 0 / 0 / 1 |
| `PSH_Flag_Cnt` | 0 / 0 / 1 | 0 / 0 / 1 |
| `Fwd_PSH_Flags` | 0 / 0 / 1 | 0 / 0 / 1 |
| `Down/Up_Ratio` | 0 / 1 / 8 | 0 / 0.0125 / 0.7625 |

> **Note on Exploratory Datasets (ToN-IoT & NSL-KDD):**  
> ToN-IoT and NSL-KDD (`KDDTest+`) were prototyped via standalone evaluation scripts (`ml/src/kairo_ml/eval_ton_iot.py` and `eval_nsl_kdd.py`) mapping disparate external schemas to Kairo's taxonomy. They serve as exploratory proof-of-concept scripts and are not part of Kairo's native 30-feature production artifact suite.

#### Key Empirical Findings (Verified & Honest Trade-Offs):
1. **Frozen-rule finding.** On the CICIDS2017 tails, the rules added 0 true positives and 58,578 false positives over ML-only (55,603 volumetric and 2,975 authentication-port alerts). On 2018, the port-sweep rule added 98 false positives and no true positives. Only the volumetric rule added true positives on UNSW (938 additional true positives, 4 additional false positives). UNSW lacks destination port and both target tables lack IPs. The 2018 rules also expect physical units.
2. **Separate validation-only experiment, proposed.** Reserve a new labelled validation capture for comparing the current volumetric threshold with candidate thresholds at a prespecified false-alarm budget. Freeze the choice before evaluation on an untouched capture. Exclude all published test IDs from tuning.
3. **Interactive Validation Lab:**
   The operator console includes a built-in **Dataset Inspector (`/dashboard/inspector`)** enabling security teams to drag-and-drop external network PCAPs/CSVs, visualize Kolmogorov-Smirnov feature drift, and benchmark detection performance.

---

## 🧪 Testing & Quality Assurance

Kairo maintains automated test suites across every layer of the architecture (**ML unit and integration tests**):

```bash
# Test complete ML pipeline, short-circuiting, logit-adaptation & provenance
python -m pytest ml/tests -q

# Create a new version, then evaluate it using its saved source checkpoint
PYTHONPATH=ml/src python -m kairo_ml.experiments.persist_research ml/artifacts/experiments/research-next
PYTHONPATH=ml/src python -m kairo_ml.experiments.frozen_audit ml/artifacts/experiments/research-next
python scripts/benchmark_system.py

# Run cross-network covariate shift and threshold calibration analysis
cd ml && python -m kairo_ml.shift_analysis

# Run multi-dataset domain fusion benchmark (CICIDS2017 + UNSW-NB15)
cd ml && python -m kairo_ml.multi_dataset

# Test sensor SQLite queue, backoff logic, and recovery
cd ../agent && python test_queue.py

# Test local edge aggregator WAL buffer and concurrency
cd ../agent && python -m unittest test_aggregator.py

# Verify backend TypeScript compilation
cd ../api && npx tsc --noEmit

# Verify Next.js production build and page generation
cd ../frontend && npm run build
```

---

## 📄 License

Kairo is open-source software licensed under the [MIT License](LICENSE).
