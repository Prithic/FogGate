# FogGate — Final 2m50s Competition Demo Script & Click Sequence

**Target Duration:** 2 minutes 45 seconds – 2 minutes 50 seconds (strictly under 3:00).
**Recording Resolution:** `1440×900` or `1280×800` browser window at 100% zoom.

## Pre-Recording Launch Checklist
1. Start Docker Desktop and run: `docker compose up -d extenddb`
2. Terminal 1 (Backend wired to AWS ExtendDB 1.0):
   ```powershell
   $env:FOGGATE_DB_ENDPOINT="http://127.0.0.1:18080"
   $env:FOGGATE_DB_TABLE="foggate_ledger"
   $env:FOGGATE_DB_LABEL="extenddb_1_0"
   $env:FOGGATE_ENABLE_DEV_ROUTES="1"
   $env:PYTHONPATH="."
   .\.venv\Scripts\python.exe backend\dev_server.py
   ```
3. Terminal 2 (Frontend):
   ```powershell
   cd frontend
   npm run dev -- --host 127.0.0.1 --port 5173
   ```
4. Open `http://127.0.0.1:5173/` in Chrome/Edge (starts on **Journey** in **Simulation** mode).

---

## 0:00–0:25 — Hook & The Winter Fog Stopping-Distance Deficit
- **On screen:** **Journey** tab, **Simulation** mode (atmospheric 40 m fog hero + `0–140 m` ruler visible above the fold).
- **Click:** None yet — let the first screen breathe for 3 seconds.
- **Narration:**
  > "When visibility drops, uncertainty must never become permission. Every winter on North India's Yamuna Expressway, dense fog drops visibility to 40 metres while speed limits stay 75 to 100 kilometres per hour. At 75 km/h on a damp road, modeled stopping distance is 115.3 metres — 52.1 metres of reaction plus 63.2 metres of braking — leaving a 75.3-metre visibility deficit. FogGate is a local-first, fail-closed departure decision-support prototype built with AWS ExtendDB 1.0 and AWS Cedar."

## 0:25–0:55 — Live Weather Evidence & Empirical NWP Benchmark
- **Click 1:** Click **Live** in the top-right mode toggle (notice the simulated fog image disappears immediately and switches to a neutral dark canvas).
- **Click 2:** Click **Evidence** in the top nav. Scroll briefly past the offline NW→SE Yamuna Expressway schematic, real METAR (`VIDP`, `VIAG`) & 4-waypoint Open-Meteo records, down to the **141-Sample Benchmark**.
- **Narration:**
  > "In Live mode, the simulated fog backdrop disappears so we never confuse simulated scenes with live weather. Under Evidence, FogGate combines real Aviation Weather Center METAR observations for Delhi and Agra with four Open-Meteo corridor waypoints — always labeling airport METAR as a proxy, never highway ground truth. And our 48-hour benchmark across 141 real matched observations explains why: the NWP forecast model overestimated visibility by over 4 kilometres on average and missed all 5 sub-500-metre fog events."

## 0:55–1:30 — Authoritative AWS Cedar Policy Denial
- **Click 1:** Click **Simulation** in the top-right mode toggle, then click **Journey** in the top nav.
- **Click 2:** Click **Start Trip Assessment** (creates `v1`, `PLANNED`).
- **Click 3:** Click **Evaluate 40 m Fog** (advances to `v2`, `HIGH_RISK`).
- **Click 4:** Click **Request Review** → plain-language alert appears: `"Action blocked by Cedar safety policy."`
- **Click 5:** Click **Engineering** in the top nav → point to **Cedar Policy Evaluation: `DENY · cedarpy==4.12.2` · `policy2`**.
- **Narration:**
  > "Now let's test the safety guardrails. I start a trip assessment and evaluate the 40-metre dense-fog scenario. When a dispatcher tries to request a review during high risk, FogGate blocks it in plain English. Under Engineering, you can see AWS Cedar evaluated our external `departure.cedar` policy against authoritative backend state and denied it under `policy2`. FogGate never authorizes travel."

## 1:30–2:10 — Real AWS ExtendDB 1.0 20-Thread Race & Durable Idempotency
- **On screen:** **Engineering** tab (`extenddb_1_0 (persistent SQLite)`).
- **Click 1:** Click **Run 20-Thread Race** → 20-slot visual matrix fills with **1 green committed slot + 19 amber conditional-conflict slots**, `v2 → v3`, `0 unexpected errors`, Audit History updates to `3`.
- **Click 2:** Click **Replay Last Request** → receipt updates to **`replayed=true`** in green while Audit History stays at `3`.
- **Narration:**
  > "Every state change commits Trip State, Audit Event, and an Idempotency Receipt atomically in local AWS ExtendDB 1.0. Clicking Run 20-Thread Race fires 20 barrier-synchronized writers at the same version: exactly 1 commits, 19 fail with conditional conflicts, zero unexpected errors, and zero partial writes. Replaying the last request with the same idempotency key returns `replayed=true` with no duplicate audit entry. And our ExtendDB integration suite proves a newer hazard evaluation invalidates an earlier review and rejects stale human actions."

## 2:10–2:35 — Persisted Trip Recovery Across Database Restart
- **Click 1:** Copy the active `trip-xxxxxxxx` ID from the Engineering header.
- **Terminal (brief split or quick command):** `docker compose restart extenddb`
- **Click 2:** In **Engineering**, paste the `trip_id` into **Reopen persisted trip ID** and click **Reopen** → exact version (`v3`), `HELD` state, and full 3-entry append-only Audit History reappear from SQLite.
- **Narration:**
  > "Even if we restart the AWS ExtendDB container, reopening our trip by ID restores the exact versioned decision state and immutable audit trail from local SQLite persistence."

## 2:35–2:50 — Close
- **On screen:** Switch back to **Journey** (`Simulation` mode hero).
- **Narration:**
  > "Pure software, zero cloud spend, 142 passing tests including real ExtendDB 1.0 integration tests, AWS Cedar guardrails, and honest empirical benchmarks. FogGate — when visibility drops, uncertainty must never become permission."
