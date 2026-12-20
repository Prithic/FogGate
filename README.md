# FogGate

**When visibility drops, uncertainty must never become permission.**

FogGate is a local-first winter fog decision-support system for North India's Yamuna Expressway (Noida – Jewar – Mathura – Agra) that pairs stopping-distance physics, weather evidence, AWS Cedar policies, and AWS ExtendDB 1.0 to prevent outdated or uncertain data from clearing a departure hold. Built as a solo, pure-software, ₹0-budget submission for [AWS × WeMakeDevs Winter Hacks 2026](https://www.wemakedevs.org/aws/winter) (*FogGate — Smarter Departure Decisions in Winter Fog*).

> **[Watch Demo on YouTube (2:41)](https://youtu.be/LanQ-YA-u6U)** — live Chrome walkthrough against persistent AWS ExtendDB 1.0 and AWS Cedar, with previously recorded proof explicitly labeled.

[![Watch FogGate Demo on YouTube — Journey workspace showing the 40 m simulated dense-fog scenario](docs/assets/crisis-workspace.png)](https://youtu.be/LanQ-YA-u6U)

*Live browser capture (`1440×900`) of the **Journey** workspace in `SIMULATION` mode (`40 m` simulated visibility vs. `115.29 m` damp stopping distance = `−75.3 m` deficit). Fog background is explicitly labeled illustrative, never a live camera or calibrated visibility reading.*

---

## The Problem

During winter radiation fog on the Yamuna Expressway, visibility can drop to roughly **40 metres**. At a `75 km/h` reference speed on a damp road (`t = 2.5 s`, `μ = 0.35`), simplified level-road stopping distance is **115.29 metres** (`52.1 m` reaction + `63.2 m` braking) — creating a **75.29 m visibility deficit**. Posted speed limits alone do not tell a family or fleet dispatcher whether they can stop within what they can see.

## What Makes FogGate Different

Ordinary weather dashboards show a single visibility number and leave safety decisions to human guesswork. FogGate enforces a **fail-closed decision ledger**:

- **Five separate state dimensions:** Mode (`LIVE` / `SIMULATION`), Connectivity (`ONLINE` / `OFFLINE` / `DEGRADED`), Freshness (`FRESH` / `STALE` / `MISSING`), Risk (`HIGH_RISK` / `INSUFFICIENT_EVIDENCE` / `LOWER_ESTIMATED_RISK`), and Dispatch (`PLANNED` / `HELD` / `REVIEW_REQUIRED` / `CANCELLED`).
- **Missing or stale evidence never clears a hold:** Re-fetching an old observation never resets its age, and airport visibility never independently proves the expressway is clear.
- **UI cannot override policy or history:** External Cedar policies evaluate authoritative backend state, and transactional conditional writes reject outdated human decisions when newer fog evidence arrives.

## How It Works

1. **Observe & Calculate:** Ingests aviation weather observations (`VIDP`, `VIAG`) and 4-waypoint Open-Meteo forecasts (or the explicitly labeled `40 m` simulation), then computes unrounded stopping distance and visibility deficit (`backend/physics.py`, `backend/weather.py`, `backend/evidence.py`).
2. **Authorize (AWS Cedar):** Evaluates external `policies/departure.cedar` via `cedarpy==4.12.2` against backend-authoritative state — defaulting to **DENY** when evidence is hazardous, stale, offline, missing, or mismatched (`backend/policy.py`).
3. **Commit Atomically (AWS ExtendDB 1.0):** Persists **Trip State + Append-Only Audit Event + Durable SHA-256 Idempotency Receipt** together via `TransactWriteItems` with conditional version checks (`backend/ledger.py`).

## Verified Results

All numbers below are backed by executed tests and committed artifacts in this repository:

| Proof Area | Verified Result | Type | Evidence |
| --- | --- | --- | --- |
| **Automated Test Suite** | **142/142 passing** (`139` deterministic + `3` real AWS ExtendDB 1.0 integration tests), Ruff lint/format clean | Live test run | [tests/](tests/) |
| **Vertical-Slice Runtime Proof** | **8/8 sections passed** on real ExtendDB 1.0 (dual-feed probe, offline resilience, `40 m` simulation, Cedar denial, newer-hazard invalidation, 20-thread race, durable idempotency, restart recovery) | Previously recorded | [vertical_slice_proof.json](evidence/vertical_slice_proof.json) |
| **20-Thread Transaction Race** | **`1` committed, `19` conditional conflicts, `0` unexpected errors** (`v2 → v3`) against `extenddb/extenddb-dev:1.0.0` | Live & recorded | [extenddb_gate.json](evidence/feasibility/extenddb_gate.json), [extenddb_persistence.json](evidence/feasibility/extenddb_persistence.json) |
| **Cedar Policy Gate** | **15/15 gate cases** + **34 unit tests** passing on Windows and Linux CI (`policy2` denies `REQUEST_REVIEW` under `HIGH_RISK`) | Live & CI | [cedar_gate.json](evidence/feasibility/cedar_gate.json), [tests/test_policy.py](tests/test_policy.py) |
| **48-Hour Airport-vs-Model Benchmark** | **141 matched observations** (`VIDP`: 96, `VIAG`: 45; `2026-12-17T19:00Z`–`2026-12-19T18:30Z`): **`4,099.15 m` MAE**, **`3,860.0 m` median AE**, **`+4,099.15 m` signed bias**, **`5/5 < 500 m`** and **`18/18 < 1,000 m`** matched observations missed by Open-Meteo | Persisted CSV | [metar_vs_open_meteo_rows.csv](evidence/benchmarks/metar_vs_open_meteo_rows.csv), [metar_vs_open_meteo.json](evidence/benchmarks/metar_vs_open_meteo.json) |
| **Responsive UI Verification** | Verified at `1440×900`, `1280×800`, and `390×844` (`0` console errors, `0` horizontal overflow) | Live browser | [frontend/](frontend/) |

*Airport observations (`VIDP`, `VIAG`) are regional proxies compared against Open-Meteo's gridded model — not direct expressway ground truth or distinct fog events.*

## How AWS Technologies Are Used

FogGate runs open-source AWS technologies **locally at ₹0 spend** (not deployed managed AWS cloud services):

- **AWS ExtendDB 1.0 (`extenddb/extenddb-dev:1.0.0`):** Loopback-only (`127.0.0.1:18080`) persistent SQLite store (`/var/lib/extenddb`). Used for atomic `TransactWriteItems`, conditional version checks, SigV4 signing (`us-east-1`), durable idempotency replay, and verified restart recovery across `docker compose restart extenddb`.
- **AWS Cedar (`cedarpy==4.12.2`):** External declarative authorization policies (`policies/departure.cedar`) enforcing default-deny, principal restrictions, version-mismatch protection (including `APPLY_EVALUATION`), terminal `CANCELLED` state, and fail-closed error handling.
- **AWS SAM (`template.yaml`):** Handler (`backend/handler.py`) is Lambda-compatible and `template.yaml` passes `sam validate --lint`. End-to-end Lambda container runtime (`sam local start-api`) is explicitly **unverified** in this release.

## Evidence & Engineering Workspaces

| Evidence & 141-Sample Benchmark (`1280×800`) | Engineering & 20-Thread ExtendDB Race (`1280×800`) |
| --- | --- |
| ![Evidence Corridor Workspace](docs/assets/evidence-corridor.png) | ![Engineering 20-Thread ExtendDB Race](docs/assets/engineering-race.png) |

## Architecture

```text
React + TypeScript Workspace (local SVG, zero external map tiles)
        │  HTTP JSON (/api → 127.0.0.1:8080)
Lambda-Compatible Handler (backend/handler.py · AWS SAM template.yaml)
        │
Orchestration Service (backend/service.py)
   ├── Weather Ingestion (backend/weather.py — AWC METAR + 4-waypoint Open-Meteo)
   ├── Stopping-Distance Physics (backend/physics.py — pure, deterministic)
   ├── Fail-Closed Evidence & Risk (backend/evidence.py)
   ├── AWS Cedar Policy Engine (backend/policy.py + policies/departure.cedar)
   └── Transactional Ledger (backend/ledger.py → AWS ExtendDB 1.0 on 127.0.0.1:18080)
```

See [docs/architecture.md](docs/architecture.md) and [docs/data-provenance.md](docs/data-provenance.md) for invariants and data-provenance rules.

## Quick Start

**Prerequisites:** Python 3.12 (`uv` recommended), Node.js 22+, Docker Desktop.

```powershell
# 1. Start AWS ExtendDB 1.0 (loopback-only, persistent SQLite)
docker compose up -d extenddb

# 2. Install Python dependencies
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r backend\requirements.txt pytest==8.3.4 ruff==0.8.6

# 3. Terminal 1 — Start backend wired to ExtendDB 1.0
$env:FOGGATE_DB_ENDPOINT="http://127.0.0.1:18080"
$env:FOGGATE_DB_TABLE="foggate_ledger"
$env:FOGGATE_DB_LABEL="extenddb_1_0"
$env:FOGGATE_ENABLE_DEV_ROUTES="1"
$env:PYTHONPATH="."
.\.venv\Scripts\python.exe backend\dev_server.py

# 4. Terminal 2 — Start frontend
cd frontend
npm ci
npm run dev -- --host 127.0.0.1 --port 5173
```

Open `http://127.0.0.1:5173/` (starts on **Journey** in `SIMULATION` mode). Never bind ExtendDB or `dev_server.py` to `0.0.0.0`.

## Reproducibility & Tests

```powershell
# Lint, format, and full test suite (139 deterministic + 3 real ExtendDB integration tests)
.\.venv\Scripts\ruff.exe check backend scripts tests
.\.venv\Scripts\ruff.exe format --check backend scripts tests
$env:FOGGATE_EXTENDDB_ENDPOINT="http://127.0.0.1:18080"
.\.venv\Scripts\pytest.exe -v

# Standalone ExtendDB capability gate & frontend checks
.\.venv\Scripts\python.exe scripts\gate_extenddb.py --endpoint http://127.0.0.1:18080 --label extenddb --container foggate-extenddb
cd frontend; npx tsc --noEmit; npm run build
```

## Known Limitations & Safety Boundaries

- **Experimental prototype only:** Not a certified road-safety system, navigation app, or authorization to travel. Never label inverse stopping-distance bounds as "safe speeds."
- **Proxy data, not road ground truth:** Airport METAR observations (`VIDP`, `VIAG`) are regional proxies; Open-Meteo outputs are gridded NWP estimates. The 141-sample benchmark is limited to its 48-hour window.
- **Local database scope:** SQLite-backed ExtendDB 1.0 tests verify transactional semantics and restart persistence, not production distributed-cluster throughput.
- **AWS SAM runtime:** `template.yaml` is validated (`sam validate --lint`), while `sam local start-api` Lambda container runtime remains **unverified**.
- **Historical replay:** `REPLAY` mode is unavailable in this release and fails closed without falling back to simulated data.
- **Dev-only routes:** `POST /dev/trips/{id}/concurrency-demo` is strictly disabled unless `FOGGATE_ENABLE_DEV_ROUTES=1`.

## AI-Assisted Development Disclosures

- **OpenAI ChatGPT:** Architecture design review, independent security/correctness audits, and documentation review.
- **Google Gemini:** Independent concept and architecture review.
- **Google Antigravity (Gemini):** Implementation assistance across backend modules, Cedar policies, ExtendDB verification scripts, React frontend, and automated tests.
- **Nano Banana (image generation):** Generated `frontend/src/assets/expressway-fog-illustrative.jpg` (explicitly labeled illustrative backdrop shown only in `SIMULATION` mode, never `LIVE`) and the YouTube thumbnail (`Illustrative scene` labeled).
- **Microsoft Edge Neural TTS (`edge-tts`, `en-US-AndrewNeural`):** Demo video narration in `demo_video/FogGate_Demo_Final.mp4`.
- **Playwright & FFmpeg:** Automated recording and encoding of the actual running FogGate application (`02:41.40`, `1920×1080`, `30 fps`). Previously recorded verification evidence (`vertical_slice_proof.json` section 5) is explicitly labeled in the video.

## License & Attribution

Released under the [MIT License](LICENSE) (Copyright © 2026 Prithic P).
Weather feeds: [Aviation Weather Center](https://aviationweather.gov/data/api/) (METAR) and [Open-Meteo](https://open-meteo.com/en/docs).
Policy & database technologies: AWS Cedar (`cedarpy`) and AWS ExtendDB 1.0 (`extenddb/extenddb-dev:1.0.0`).
