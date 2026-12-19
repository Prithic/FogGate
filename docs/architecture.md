# FogGate Architecture

FogGate is a local-first, modular-monolith decision-support prototype for the 165 km Yamuna
Expressway corridor (Noida Zero Point - Jewar - Mathura - Agra Kuberpur).

## Dependency Boundaries

```text
frontend/ (React + TypeScript + Vite + Tailwind)
        |  HTTP JSON (/api -> 127.0.0.1:8080)
backend/handler.py (AWS SAM Lambda-compatible adapter)
        |
backend/service.py (Trip lifecycle & use-case orchestration)
   |          |           |            |
weather.py  evidence.py  policy.py   ledger.py
                |
            physics.py (pure, zero I/O)
```

- **Domain (`backend/physics.py`, `backend/evidence.py`):** Pure deterministic stopping-distance
  and fail-closed risk classification. Zero database, HTTP, or UI dependencies.
- **Infrastructure (`backend/weather.py`, `backend/ledger.py`):** External feed normalization
  (Aviation Weather Center METAR, Open-Meteo), Haversine distance to nearest sampled waypoint,
  transactional persistence protocol (`LedgerStore`), `DynamoDBLedgerStore` (ExtendDB 1.0 /
  DynamoDB Local), `FileEvidenceCache`, and `InMemoryLedgerStore` (unit-test double only).
- **Application (`backend/policy.py`, `backend/service.py`):** Authoritative Cedar policy
  evaluation (`cedarpy` + `policies/departure.cedar`, default-deny, fail-closed on diagnostics
  errors) and atomic trip lifecycle orchestration.
- **Presentation (`backend/handler.py`, `backend/dev_server.py`, `frontend/`):** Thin SAM
  Lambda-compatible handler (`template.yaml`), loopback-only dev server, and dark-graphite
  crisis workspace with local SVG corridor rendering and zero external map tiles.

## Core Safety & State Invariants

1. Four separate dimensions: **mode** (`LIVE` / `REPLAY` / `SIMULATION`), **connectivity**
   (`ONLINE` / `OFFLINE` / `DEGRADED`), **freshness** (`FRESH` / `STALE` / `MISSING`), and
   **risk** (`HIGH_RISK` / `INSUFFICIENT_EVIDENCE` / `LOWER_ESTIMATED_RISK`).
2. `OFFLINE`, `DEGRADED`, stale valid time, stale/missing forecast retrieval time, unvalidated
   forecast units, unresolved source conflicts, upper-bound visibility, or incomplete corridor
   waypoint coverage never yield `LOWER_ESTIMATED_RISK`.
3. Fresh `HIGH_RISK` evidence is preserved even under missing, degraded, offline, or conflicting
   sources.
4. Human `ACKNOWLEDGE_RISK` records awareness only and never clears a hazard.
5. `CANCELLED` is strictly terminal.
6. Every state mutation updates Trip State + Audit Event + Durable Idempotency Receipt atomically.
