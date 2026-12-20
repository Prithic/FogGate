# FogGate

**When visibility drops, uncertainty must never become permission.**

Physics-informed fog-risk assessment and fail-closed departure decision-support system for North India's Yamuna Expressway (Noida – Jewar – Mathura – Agra). Built as a solo, pure-software, ₹0-budget submission for [AWS × WeMakeDevs Winter Hacks 2026](https://www.wemakedevs.org/aws/winter) (December 17–20, 2026).

> **Safety notice:** FogGate is an **experimental decision-support prototype**, never a certified traffic-safety system, navigation service, or authorization to travel. Airport METAR observations (`VIDP`, `VIAG`) are proxies, not expressway ground truth; Open-Meteo outputs are gridded NWP estimates. No output should be interpreted as a guaranteed safe speed or safe departure window.

![FogGate Journey Workspace running against AWS ExtendDB 1.0](docs/assets/crisis-workspace.png)

*Live browser capture (`1440×900`) of FogGate's Journey workspace showing the illustrative 40 m simulated dense-fog scenario (`115.3 m` damp stopping distance vs. `40 m` visibility = `−75.3 m` deficit) and adaptive shared-scale stopping-distance ruler. Demo video: `[Pending final YouTube URL]`.*

| Evidence & Benchmark (`1280×800`) | Engineering & 20-Thread ExtendDB Race (`1280×800`) |
| --- | --- |
| ![Evidence Corridor Workspace](docs/assets/evidence-corridor.png) | ![Engineering 20-Thread ExtendDB Race](docs/assets/engineering-race.png) |

## Verified Capabilities & Measured Evidence

| Proof Area | Verified Result | Evidence |
| --- | --- | --- |
| **Stopping-Distance Physics** | 44/44 numerical, Citardauq inverse-quadratic, monotonicity, and NaN/Inf/edge-case tests passing (`75 km/h` → `62.85 m` dry, `115.29 m` damp; `40 m` fog → `-75.29 m` deficit). | [tests/test_physics.py](tests/test_physics.py) |
| **METAR & Open-Meteo Evidence Engine** | Prevailing visibility parser excluding RVR (`R05/P2000`), trends (`BECMG`/`TEMPO`), and `RMK`; 4-waypoint Open-Meteo ingestion; 90-min freshness & authoritative live risk refresh before review; fail-closed spatial uncertainty. | [tests/test_weather.py](tests/test_weather.py), [tests/test_evidence.py](tests/test_evidence.py), [weather_feeds_probe.json](evidence/feasibility/weather_feeds_probe.json) |
| **Matched METAR vs. NWP Benchmark** | **141 real matched observations (`VIDP`: 96, `VIAG`: 45; `2026-12-17T19:00Z`–`2026-12-19T18:30Z`):** Open-Meteo MAE `4,099.15 m`, median AE `3,860.0 m`, signed bias `+4,099.15 m` (consistent overestimation), **5/5 `< 500 m`** and **18/18 `< 1,000 m`** matched low-visibility observations missed by NWP model. Airport-vs-model only (not expressway ground truth). CSV rows persisted & independently recalculated. | [metar_vs_open_meteo.json](evidence/benchmarks/metar_vs_open_meteo.json), [metar_vs_open_meteo_rows.csv](evidence/benchmarks/metar_vs_open_meteo_rows.csv), [scripts/benchmark.py](scripts/benchmark.py) |
| **Cedar Policy Guardrails** | `cedarpy==4.12.2` with external `policies/departure.cedar`: 15/15 gate cases + 34 unit tests passing on Windows and Linux CI (default deny, version mismatch forbid, terminal `CANCELLED`, fail-closed on diagnostics errors). | [cedar_gate.json](evidence/feasibility/cedar_gate.json), [tests/test_policy.py](tests/test_policy.py) |
| **AWS ExtendDB 1.0 Transactions & 20-Thread Race** | Verified against real `extenddb/extenddb-dev:1.0.0` (`127.0.0.1:18080`, persistent SQLite `/var/lib/extenddb`): **1 committed, 19 conditional conflicts, 0 contention, 0 unexpected errors**, newer hazard defeating stale human ack, durable idempotency replay, and verified DB + app restart recovery. | [extenddb_gate.json](evidence/feasibility/extenddb_gate.json), [extenddb_persistence.json](evidence/feasibility/extenddb_persistence.json), [vertical_slice_proof.json](evidence/vertical_slice_proof.json) |
| **Corridor Intelligence Workspace** | React + TypeScript + Vite + Tailwind dark-graphite workspace verified in browser (`1280×800` desktop & `390×844` mobile, 0 console errors, 0 horizontal overflow) against `extenddb_1_0` with custom SVG logomark, interactive corridor schematic, stacked Reaction+Braking chart, Cedar/Race/Benchmark tabs, replay & reopen controls, and 2m50s demo script. | [frontend/](frontend/), [docs/demo-script.md](docs/demo-script.md), [docs/submission.md](docs/submission.md), [tests/test_extenddb_integration.py](tests/test_extenddb_integration.py) |

## Architecture

```text
React + TypeScript Crisis Workspace (local SVG, zero external tiles)
        │  HTTP JSON (/api → 127.0.0.1:8080)
AWS SAM Lambda-Compatible Handler (backend/handler.py, template.yaml)
        │
Orchestration Service (backend/service.py — unified LIVE/SIMULATION + evidence expiry)
   ├── Weather Ingestion (backend/weather.py — AWC METAR + 4-waypoint Open-Meteo)
   ├── Stopping-Distance Physics (backend/physics.py — pure, deterministic)
   ├── Fail-Closed Evidence & Risk (backend/evidence.py)
   ├── Cedar Authorization (backend/policy.py + policies/departure.cedar)
   └── Transactional Ledger (backend/ledger.py → AWS ExtendDB 1.0 on 127.0.0.1:18080)
```

See [docs/architecture.md](docs/architecture.md) and [docs/data-provenance.md](docs/data-provenance.md) for full invariants.

## Local Setup & Reproducibility

### Prerequisites
- Python 3.12 (`uv` recommended), Node.js 22+, Docker Desktop, AWS SAM CLI (optional for SAM validation/build).

### 1. Start AWS ExtendDB 1.0 (loopback-only, persistent SQLite)
```powershell
docker compose up -d extenddb
```
> **Security invariant:** ExtendDB is bound strictly to `127.0.0.1:18080`. Never expose development database endpoints to `0.0.0.0` or the public internet.

### 2. Install Python 3.12 dependencies & run tests
```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r backend\requirements.txt pytest==8.3.4 ruff==0.8.6
.\.venv\Scripts\ruff.exe check backend scripts tests
.\.venv\Scripts\ruff.exe format --check backend scripts tests
.\.venv\Scripts\pytest.exe -v
```

### 3. Run real ExtendDB 1.0 capability gate & integration tests
```powershell
.\.venv\Scripts\python.exe scripts\gate_extenddb.py --endpoint http://127.0.0.1:18080 --label extenddb --container foggate-extenddb
$env:FOGGATE_EXTENDDB_ENDPOINT="http://127.0.0.1:18080"
.\.venv\Scripts\pytest.exe -v tests\test_extenddb_integration.py
```

### 4. Run the full application locally (Backend + Frontend)
Terminal 1 (Backend wired to ExtendDB 1.0):
```powershell
$env:FOGGATE_DB_ENDPOINT="http://127.0.0.1:18080"
$env:FOGGATE_DB_TABLE="foggate_ledger"
$env:FOGGATE_DB_LABEL="extenddb_1_0"
$env:FOGGATE_ENABLE_DEV_ROUTES="1"
$env:PYTHONPATH="."
.\.venv\Scripts\python.exe backend\dev_server.py
```
Terminal 2 (Frontend):
```powershell
cd frontend
npm ci
npm run dev -- --host 127.0.0.1 --port 5173
```
Open `http://127.0.0.1:5173/`.

## Known Limitations
- **Historical Replay (`REPLAY` mode):** Explicitly marked **UNAVAILABLE** in this release; fails closed to `INSUFFICIENT_EVIDENCE` and never silently falls back to `SIMULATED_TEST`.
- **AWS SAM Lambda container runtime:** `sam validate --lint` passes (`template.yaml` valid); `cedarpy` is verified on Windows and Linux GitHub Actions CI, while `sam local start-api` end-to-end Lambda container invocation remains pending completion of the large `sam build --use-container` base image pull.
- **External feed latency:** Live Open-Meteo requests use bounded timeouts (`10s`); transient upstream timeouts degrade connectivity honestly (`DEGRADED` / `OFFLINE`) and fail closed rather than fabricating estimates.

## AI-Assisted Development Disclosure
- **OpenAI ChatGPT:** Architecture design review, independent security/correctness audits across Phase 0–3, and documentation review.
- **Google Gemini:** Independent concept and architecture review.
- **Google Antigravity (Gemini):** Implementation assistance across backend modules, Cedar policies, ExtendDB/concurrency verification scripts, React frontend, and automated tests. All test outputs, database transactions, and browser verifications were executed directly against local runtimes.
- **AI-Generated Illustrative Asset:** `frontend/src/assets/expressway-fog-illustrative.jpg` was generated via Google Antigravity's image generator (Nano Banana) solely as an explicitly labeled illustrative backdrop for `SIMULATION` mode (`"Illustrative 40 m fog scene · Not live camera or calibrated visibility"`). It is never displayed in `LIVE` mode and never implies measured roadside conditions.
