# FogGate Architecture

FogGate is a local-first, modular-monolith decision-support prototype for the 165 km Yamuna
Expressway corridor (Noida Zero Point – Jewar – Mathura – Agra Kuberpur).

## Dependency Boundaries

```text
frontend/ (React + TypeScript + Vite + Tailwind, local SVG schematic)
        |  HTTP JSON (/api -> 127.0.0.1:8080)
backend/handler.py (AWS SAM Lambda-compatible HTTP adapter)
        |
backend/service.py (Unified assessment pipeline, evidence expiry, trip lifecycle)
   |          |           |            |
weather.py  evidence.py  policy.py   ledger.py
                |                       |
            physics.py           AWS ExtendDB 1.0
          (pure, zero I/O)     (127.0.0.1:18080, SQLite)
```

- **Domain (`backend/physics.py`, `backend/evidence.py`):** Pure deterministic stopping-distance
  and fail-closed risk classification. Zero database, HTTP, or UI dependencies. Internal decision
  math remains unrounded; presentation rounding is isolated under `display`.
- **Infrastructure (`backend/weather.py`, `backend/ledger.py`):**
  - Resilient Aviation Weather Center METAR parsing (prevailing visibility only; excludes RVR,
    `BECMG`/`TEMPO` trends, and `RMK`; parses ICAO metres and fractional statute miles) + parallel
    4-waypoint Open-Meteo ingestion with strict unit validation.
  - `DynamoDBLedgerStore` verified against **AWS ExtendDB 1.0** (`extenddb/extenddb-dev:1.0.0`,
    loopback `127.0.0.1:18080`, persistent SQLite volume `/var/lib/extenddb`, SigV4 signing with
    region `us-east-1` and ExtendDB's documented public dev keypair).
  - `InMemoryLedgerStore` is strictly a unit-test double (`is_persistent = False`) and is never
    represented as verified database persistence.
- **Application (`backend/policy.py`, `backend/service.py`):**
  - Authoritative Cedar policy evaluation (`cedarpy==4.12.2` + `policies/departure.cedar`,
    default-deny, fail-closed even when Allow accompanies diagnostics errors).
  - Unified `_assess_corridor` pipeline shared by `GET /corridor/status` and
    `POST /trips/{id}/evaluate`.
  - Action-time and read-time evidence expiry recalculation against the configurable 90-minute
    threshold; newer hazards or expired evidence invalidate `REVIEW_REQUIRED`.
- **Presentation (`backend/handler.py`, `backend/dev_server.py`, `frontend/`):** Thin AWS SAM
  Lambda-compatible handler (`template.yaml`), loopback-only dev server, and dark-graphite
  crisis workspace with local SVG corridor rendering and zero external map tiles.

## Core Safety & State Invariants

1. Five separate dimensions: **mode** (`LIVE` / `REPLAY` / `SIMULATION`), **connectivity**
   (`ONLINE` / `OFFLINE` / `DEGRADED`), **freshness** (`FRESH` / `STALE` / `MISSING`),
   **risk** (`HIGH_RISK` / `INSUFFICIENT_EVIDENCE` / `LOWER_ESTIMATED_RISK`), and **dispatch**
   (`PLANNED` / `HELD` / `REVIEW_REQUIRED` / `CANCELLED`).
2. `OFFLINE`, `DEGRADED`, stale/expired evidence, unvalidated forecast units, unresolved source
   conflicts, upper-bound visibility, or incomplete corridor waypoint coverage never yield
   `LOWER_ESTIMATED_RISK` or allow `REQUEST_REVIEW`.
3. Fresh `HIGH_RISK` evidence is preserved even under missing, degraded, offline, or conflicting
   sources.
4. Human `ACKNOWLEDGE_RISK` records awareness only and never clears a hazard.
5. `CANCELLED` is strictly terminal.
6. Every state mutation atomically commits Trip State + Audit Event + Durable Idempotency Receipt
   (with SHA-256 canonical payload hash) via `TransactWriteItems`.
