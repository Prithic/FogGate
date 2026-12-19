# FogGate — 2m50s Competition Demo Script

**Target Duration:** 2 minutes 50 seconds (strictly under 3:00).
**Setup before recording:**
- Start AWS ExtendDB 1.0: `docker compose up -d extenddb`
- Start backend connected to ExtendDB 1.0 (`FOGGATE_DB_ENDPOINT=http://127.0.0.1:18080`, `FOGGATE_DB_LABEL=extenddb_1_0`, `FOGGATE_ENABLE_DEV_ROUTES=1`)
- Start frontend: `cd frontend && npm run dev -- --host 127.0.0.1 --port 5173`
- Open `http://127.0.0.1:5173/` at 1280×800.

---

## 0:00–0:20 — The Human Problem & Stopping-Distance Deficit
- **Screen:** `SIMULATION` mode open (clearly labeled `SIMULATED_TEST mode`).
- **Say:**
  "On North India's Yamuna Expressway in winter fog, a posted speed limit tells you nothing about whether you can actually stop in time. At 75 km/h on a damp road, simplified stopping distance is 115.29 metres — so in 40-metre dense fog, you have a 75-metre visibility deficit. FogGate is an experimental, local-first decision-support prototype built around one invariant: **when visibility drops, uncertainty must never become permission.**"

## 0:20–0:50 — Real Weather Evidence, Provenance & Limitations
- **Action:** Click `LIVE` mode in the top bar.
- **Screen:** Point to `METAR · VIDP`, `METAR · VIAG`, and the 4 `OPEN-METEO` waypoints (`Noida Zero Point`, `Jewar`, `Mathura`, `Agra Kuberpur`), plus station distances and reading ages.
- **Say:**
  "In Live mode, FogGate fetches real Aviation Weather Center METAR observations for Delhi and Agra alongside Open-Meteo estimates for all four corridor waypoints. Notice every record carries explicit provenance, reading age, and Haversine distance to the nearest waypoint — because airport METAR is never highway ground truth, and source divergence is surfaced instead of hidden."

## 0:50–1:25 — Explainable Risk & Cedar Policy Denial
- **Action:** Switch back to `SIMULATION`. Click **Create SIMULATION Trip**, then **Evaluate 40m Fog**, then click **REQUEST_REVIEW**.
- **Screen:** Highlight `RISK: HIGH_RISK`, `403 POLICY_DENIED` banner, and the **Cedar Policy Decision Inspector** (`DENY`, `cedarpy==4.12.2`, `determining_policies: policy2`).
- **Say:**
  "Every state transition goes through external Cedar policies evaluated against authoritative backend state — never trusting frontend flags. When we request a review during dense fog, Cedar explicitly denies it under `policy2` and logs the explanation. FogGate never certifies a road as safe."

## 1:25–2:05 — Real ExtendDB 1.0 20-Thread Race & Durable Idempotency
- **Action:** Click **20-Thread Race**, then click **ACKNOWLEDGE_RISK**, then click **Replay Last Request (Same Key)**.
- **Screen:** Highlight `PERSISTENT · extenddb_1_0`, Concurrency Race panel (`committed: 1`, `conditional_conflict: 19`, `"Verified against persistent database."`), `replayed=true`, and the Transactional Audit Timeline.
- **Say:**
  "Behind the API is real AWS ExtendDB 1.0 running locally on SQLite. Firing 20 synchronized competing requests commits exactly one transition and rejects 19 conditional conflicts — zero unexpected errors, zero partial writes. Replaying the last request with the same idempotency key returns `replayed=true` without duplicating any audit event. And our integration suite proves a newer hazard evaluation invalidates outdated reviews and blocks stale human acknowledgments."

## 2:05–2:35 — Offline Resilience & Restart Recovery
- **Action:** Copy the current `trip_id`, run `docker compose restart extenddb` in terminal, click **New Trip**, paste the `trip_id` into **Reopen**, and click **Reopen**.
- **Screen:** Show the exact persisted trip version (`v4`), decision (`HELD`), and full 4-entry audit history restored after container restart.
- **Say:**
  "When connectivity drops, FogGate separates `OFFLINE` from `STALE`, keeps original observation timestamps, and fails closed. And after restarting the ExtendDB container, reopening our trip by ID restores the full versioned state and immutable audit trail."

## 2:35–2:50 — Benchmark, Architecture & Close
- **Screen:** Briefly show `README.md` verified evidence table and `evidence/benchmarks/metar_vs_open_meteo.json`.
- **Say:**
  "Everything runs locally at ₹0 cloud spend: Python 3.12, Cedar, AWS ExtendDB 1.0, React, 140+ automated tests, and honest matched METAR-vs-model benchmarks. FogGate — when visibility drops, uncertainty must never become permission."
