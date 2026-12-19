# FogGate — Winter Hacks 2026 Submission Write-Up

**Project:** FogGate — *Corridor Intelligence*
**Tagline:** *When visibility drops, uncertainty must never become permission.*
**Author:** Prithic P (Solo · Pure Software · ₹0 Cloud Spend)
**Event:** AWS × WeMakeDevs Winter Hacks 2026 (Bharat Builds Tour, Dec 17–20, 2026)

## 1. The Winter Problem
Every winter across North India's Yamuna Expressway (Noida – Jewar – Mathura – Agra), dense radiation fog drops visibility below 50 metres while posted highway speed limits remain 75–100 km/h. At 75 km/h on a damp road (t = 2.5 s, μ = 0.35), simplified stopping distance is **115.29 m** — creating a **75.29 m visibility deficit** in 40 m fog. Worse, our real 48-hour benchmark across **141 matched VIDP & VIAG observations** shows Open-Meteo's gridded NWP visibility model overestimated visibility by **+4,099.15 m** on average and missed **5/5 sub-500 m** and **18/18 sub-1,000 m** low-visibility events.

## 2. What FogGate Does
FogGate is a local-first, fail-closed departure decision-support prototype (never a certified road-safety system or authorization to travel). It combines:
1. **Evidence-Aware Weather Ingestion:** Resilient Aviation Weather Center METAR parsing (prevailing visibility only; excludes RVR, `BECMG`/`TEMPO` trends, and `RMK`) + parallel 4-waypoint Open-Meteo corridor ingestion with strict unit validation, Haversine station distances, and 90-minute freshness expiry.
2. **Pure Stopping-Distance Physics:** Deterministic forward + Citardauq inverse-quadratic calculations (`backend/physics.py`, 44 unit tests) keeping internal math unrounded.
3. **Authoritative Policy Guardrails (AWS Cedar):** External `policies/departure.cedar` evaluated via `cedarpy==4.12.2` against backend-authoritative state — default deny, version-mismatch forbid, terminal `CANCELLED` state, fail-closed on diagnostics errors, and live risk refresh before permitting `REQUEST_REVIEW`.
4. **Transactional Decision Ledger (AWS ExtendDB 1.0):** Local loopback-only `extenddb/extenddb-dev:1.0.0` (SQLite persistence at `/var/lib/extenddb`) committing Trip State + Append-Only Audit Event + Durable Idempotency Receipt (with SHA-256 canonical payload hash) atomically via `TransactWriteItems`.
5. **Corridor Intelligence Workspace:** Offline-capable React + TypeScript + Tailwind dark-graphite workspace with a custom SVG Yamuna Expressway schematic, stacked Reaction+Braking stopping-distance chart, live Cedar policy inspector, 20-thread ExtendDB race visualizer, idempotent replay, and trip reopen-by-ID.

## 3. How AWS Open-Source & Developer Tools Fit In
- **AWS ExtendDB 1.0 (`extenddb/extenddb-dev:1.0.0`):** Verified locally with real `TransactWriteItems`, conditional version checks, SigV4 signing, 20-thread barrier contention (**1 committed, 19 conditional conflicts, 0 unexpected errors**), durable idempotency replay, and verified SQLite survival across `docker compose restart extenddb`.
- **AWS Cedar (`cedarpy==4.12.2`):** External declarative policy engine enforcing fail-closed departure workflow authorization independently of frontend input.
- **AWS SAM (`template.yaml`):** Template validated via `sam validate --lint` (Lambda container runtime disclosed as unverified in this release).

## 4. Measured Engineering Evidence
- **142 passing automated tests** (139 deterministic + 3 real ExtendDB 1.0 integration tests)
- **15/15 Cedar policy gate cases** passing on Windows and Linux GitHub Actions CI
- **8/8 vertical-slice runtime proofs** verified against live AWS ExtendDB 1.0
- **141-sample matched METAR-vs-Open-Meteo benchmark** with persisted CSV rows and independent recalculation verification
