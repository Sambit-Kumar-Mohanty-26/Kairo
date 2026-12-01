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

All evaluation runs below use a single frozen two-stage cascade (`research-frozen-cicids2017`) trained strictly on chronological 70% CICIDS2017 partitions (with train-only `77 -> 30` feature selection), persisted in [`ml/artifacts/experiments/springer_results.json`](ml/artifacts/experiments/springer_results.json):

| Dataset | Environment & Split Protocol | Evaluated Flows | ML-Only (Zero-Shot / Test) | Complete 4-Layer Hybrid | 1% Target-Label Logit-Residual F1 | Verifiable Artifact File |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| **CICIDS2017 (Balanced)** | Chronological 30% held-out (50-row purge) | 26,748 flows | **92.99% Macro-F1** (`0.267%` FPR) | **92.60% Macro-F1** (`0.783%` FPR) | N/A (source domain) | [`springer_results.json`](ml/artifacts/experiments/springer_results.json) |
| **CICIDS2017 (Uncapped)** | Full chronological 30% tail (natural prevalence) | 847,953 flows | **87.24% Macro-F1** (`0.167%` FPR) | **80.12% Macro-F1** (`0.600%` FPR) | N/A (source domain) | [`springer_results.json`](ml/artifacts/experiments/springer_results.json) |
| **UNSW-NB15** | Chronological block (70% pool -> 30% future) | 21,185 flows | `5.20%` Binary F1 | `5.23%` Binary F1 | **97.88% ± 0.45%** *(5 seeds)* | [`springer_results.json`](ml/artifacts/experiments/springer_results.json) |
| **CSE-CIC-IDS2018** | Chronological block (70% pool -> 30% future) | 17,095 flows | `11.60%` Macro-F1 (`0.0%` Bin F1) | `11.01%` Macro-F1 | **72.05% ± 9.90%** *(84.42% at 10–15%)* | [`springer_results.json`](ml/artifacts/experiments/springer_results.json) |

> **Note on Exploratory Datasets (ToN-IoT & NSL-KDD):**  
> ToN-IoT and NSL-KDD (`KDDTest+`) were prototyped via standalone evaluation scripts (`ml/src/kairo_ml/eval_ton_iot.py` and `eval_nsl_kdd.py`) mapping disparate external schemas to Kairo's taxonomy. They serve as exploratory proof-of-concept scripts and are not part of Kairo's native 30-feature production artifact suite.

#### Key Empirical Findings (Verified & Honest Trade-Offs):
1. **In-Domain Hybrid vs. ML-Only (Balanced & Uncapped):** On chronological CICIDS2017, `ML Only` outperforms `Complete 4-Layer` on both balanced (`92.99%` vs. `92.60%` Macro-F1; `0.267%` vs. `0.783%` FPR) and uncapped natural-prevalence (`847,953` flows: `87.24%` vs. `80.12%` Macro-F1; `0.167%` vs. `0.600%` FPR) splits because static rules add minor false positives in-domain.
2. **Cross-Domain Covariate Shift & Chronological Few-Shot Recovery:** Zero-shot supervised ML collapses on shifted domains (`0.0%` Binary F1 on CSE-CIC-IDS2018, `5.20%` on UNSW-NB15). Under a strict **chronological future-block split** (past 70% pool, 50-flow purge gap, future 30% test, 5 seeds), Kairo's logit-space residual adapter recovers Binary Attack F1 to **72.05% ± 9.90%** at 1% and **84.42%** at 10–15% on CSE-CIC-IDS2018 (outperforming target-only RF/XGB at `63.70%`), and **97.88% ± 0.45%** (1%) to **99.27% ± 0.06%** (15%) on UNSW-NB15 while keeping base cascade weights frozen.
3. **Interactive Validation Lab:**
   The operator console includes a built-in **Dataset Inspector (`/dashboard/inspector`)** enabling security teams to drag-and-drop external network PCAPs/CSVs, visualize Kolmogorov-Smirnov feature drift, and benchmark detection performance.

---

## 🧪 Testing & Quality Assurance

Kairo maintains automated test suites across every layer of the architecture (**42 ML unit & integration tests passing**):

```bash
# Test complete ML pipeline, short-circuiting, logit-adaptation & provenance (42/42 passing)
python -m pytest ml/tests -q

# Regenerate all zero-leakage multi-domain tables and hardware benchmarks
PYTHONPATH=ml/src python -m kairo_ml.experiments.run_all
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
