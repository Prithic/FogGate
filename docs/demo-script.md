# FogGate — Final 2m45s–2m50s Competition Demo Script

**Target Duration:** 2 minutes 45 seconds – 2 minutes 50 seconds (strictly under 3:00).
**Browser Setup:** `1280×800` or `1440×900` at **100% zoom** (no bookmarks bar, clean window).

## Pre-Recording Commands
```powershell
# Terminal 1: Start AWS ExtendDB 1.0 + Backend
docker compose up -d extenddb
$env:FOGGATE_DB_ENDPOINT="http://127.0.0.1:18080"
$env:FOGGATE_DB_TABLE="foggate_ledger"
$env:FOGGATE_DB_LABEL="extenddb_1_0"
$env:FOGGATE_ENABLE_DEV_ROUTES="1"
$env:PYTHONPATH="."
.\.venv\Scripts\python.exe backend\dev_server.py

# Terminal 2: Start Frontend
cd frontend
npm run dev -- --host 127.0.0.1 --port 5173
```
Open `http://127.0.0.1:5173/` (starts on **Journey** in **Simulation** mode).

---

## 0:00–0:15 — Opening & Atmospheric Journey Screen
- **Screen:** **Journey** (`Simulation` mode, full atmospheric 40 m fog hero + `0–140 m` ruler visible above the fold).
- **Narration:**
  > "When visibility drops, uncertainty must never become permission. That's why I built FogGate — a local-first, fail-closed winter fog decision-support prototype for North India's Yamuna Expressway, powered by AWS Cedar and AWS ExtendDB 1.0."

## 0:15–0:45 — 40 m Controlled Fog Scenario vs. 115.3 m Modeled Stopping Distance
- **Screen:** Point cursor along the **StoppingDistanceRuler** (`40.0 m Available fresh visibility` vs `Reaction 52.1 m` + `Braking 63.2 m` = `115.29 m` damp stopping distance, `−75.3 m visibility deficit`).
- **Narration:**
  > "In our explicitly labeled 40-metre simulated dense-fog scenario, at a 75 km/h reference speed on a damp road, modeled stopping distance is 115.3 metres — 52.1 metres of reaction plus 63.2 metres of braking. Modeled stopping distance exceeds visibility by 75.3 metres. FogGate makes that physics gap unmistakable on the very first screen."

## 0:45–1:10 — Create & Evaluate Trip + AWS Cedar Policy Denial
- **Clicks:**
  1. Click **Start Trip Assessment** (`v1`, `PLANNED`).
  2. Click **Evaluate 40 m Fog** (`v2`, `HIGH_RISK`).
  3. Click **Request Review** → plain-language alert appears: `"Action blocked by Cedar safety policy."`
  4. Click **Engineering** in top nav → highlight **Cedar Policy Evaluation: `DENY · cedarpy==4.12.2` · `policy2`**.
- **Narration:**
  > "I start a trip assessment and evaluate the 40-metre scenario. When a dispatcher requests a review under high risk, FogGate blocks it in plain language. Under Engineering, AWS Cedar evaluated our external `departure.cedar` policy against authoritative backend state and denied it under `policy2`."

## 1:10–1:40 — Real AWS ExtendDB 1.0 20-Thread Race & Durable Idempotency
- **Screen:** **Engineering** tab (`extenddb_1_0 (persistent SQLite)`).
- **Clicks:**
  1. Click **Run 20-Thread Race** → 20-slot visual matrix shows **1 green committed slot + 19 amber conditional-conflict slots**, `0 unexpected errors`, `v2 → v3`, Audit History `3`.
  2. Click **Replay Last Request** → receipt shows **`replayed=true`** in green while Audit History stays at `3`.
- **Narration:**
  > "Every state change commits Trip State, Audit Event, and an Idempotency Receipt atomically in local AWS ExtendDB 1.0. Firing 20 barrier-synchronized writers against version 2 commits exactly 1 transition and rejects 19 conditional conflicts with zero unexpected errors. Replaying the last request returns `replayed=true` with no duplicate audit event. And our ExtendDB integration suite proves a newer hazard evaluation invalidates an earlier review and rejects stale human actions."

## 1:40–2:10 — Persisted Trip Recovery Across Container Restart
- **Clicks:**
  1. Copy `trip-xxxxxxxx` from Engineering header.
  2. Briefly run `docker compose restart extenddb` in terminal (or show pre-verified restart recovery).
  3. Paste `trip_id` into **Reopen persisted trip ID** and click **Reopen** → `v3`, `HELD`, and full 3-entry Audit History restore from SQLite.
- **Narration:**
  > "After restarting the AWS ExtendDB container, reopening our trip by ID restores the exact versioned state and append-only audit trail from SQLite."

## 2:10–2:35 — Live Weather Isolation, Corridor Schematic & 141-Sample Benchmark
- **Clicks:**
  1. Click **Live** in top-right mode toggle (note simulated fog image disappears immediately).
  2. Click **Evidence** in top nav → show offline NW→SE Corridor Schematic, METAR (`VIDP`, `VIAG`) & 4 Open-Meteo waypoints, and scroll to the **141-Sample Benchmark** (`4,099 m` MAE, `+4,099 m` signed bias, `5 / 18` matched low-visibility observations missed by the model).
- **Narration:**
  > "Switching to Live mode removes the simulated backdrop so we never misrepresent live conditions. Under Evidence, FogGate pairs airport METAR proxies with four Open-Meteo corridor waypoints — and our 48-hour benchmark across 141 real matched observations shows why: the forecast model overestimated visibility by 4,099 metres on average and missed 5 of 5 sub-500-metre and 18 of 18 sub-1,000-metre matched observations."

## 2:35–2:50 — Architecture, Honest Limitations & Closing
- **Click:** Return to **Journey** (`Simulation`).
- **Narration:**
  > "Pure software, zero cloud spend, 142 passing tests including real ExtendDB 1.0 integration tests, and honest disclosures — airport METAR is a proxy, not highway ground truth. FogGate does not certify a safe road. It prevents uncertain evidence and outdated decisions from silently becoming permission to proceed."

---

## YouTube Metadata & Thumbnail Guidance
- **Video Title:** `FogGate — Fail-Closed Winter Fog Decision Support (AWS ExtendDB 1.0 + AWS Cedar) | Winter Hacks 2026`
- **YouTube Description:** Include the GitHub repo URL, problem summary, timestamps (`0:00` Problem, `0:45` AWS Cedar Denial, `1:10` AWS ExtendDB 1.0 20-Thread Race, `2:10` Live Evidence & 141-Sample Benchmark), and honest prototype safety disclaimer. Set visibility to **Public** or **Unlisted** and verify playback in an incognito window.
- **Thumbnail:** Use the `1440×900` Journey hero screenshot (`docs/assets/crisis-workspace.png`) — `High Estimated Risk`, the atmospheric foggy expressway, and `40 m vs 115.3 m` are legible even at mobile thumbnail size.

## Recovery Instructions During Recording
- If a live Open-Meteo request times out during **Live** mode, lean into it! Say: *"Notice Open-Meteo timed out on a waypoint, so FogGate honestly failed closed to Insufficient Evidence instead of inventing numbers."*
- If you want a fresh trip on **Journey**, click **New** in the action bar (or switch modes and back).
