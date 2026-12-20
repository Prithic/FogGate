# FogGate Architecture & Engineering Decisions

## ADR-001: Modular Monolith with Pure Domain Layer
- **Decision:** Keep all backend modules in `backend/` with strict inward dependencies.
- **Reason:** Simplifies verification, clean-clone reproducibility, and AWS SAM packaging within
  hackathon time constraints. No microservices or Kubernetes.

## ADR-002: Authoritative Cedar Policy Evaluation (`cedarpy`)
- **Decision:** Evaluate trip transitions via external `policies/departure.cedar` using
  `cedarpy==4.12.2`, failing closed on any diagnostics error even if Cedar returns `Allow`.
- **Verification:** 15/15 Cedar gate cases pass on both Windows 11 and Linux GitHub Actions CI.
- **Open check:** AWS SAM Lambda Linux container runtime verification pending SAM CLI install.

## ADR-003: Transactional Ledger Interface (`LedgerStore`)
- **Decision:** Define a narrow `LedgerStore` protocol implemented by both `DynamoDBLedgerStore`
  (atomic `TransactWriteItems` for ExtendDB 1.0 / DynamoDB Local) and `InMemoryLedgerStore`
  (unit-test double only, explicitly flagged `is_persistent = False`).
- **Reason:** Allows full application-level verification of idempotency, conditional version
  checks, hazard ordering, and Cedar integration while Docker Desktop daemon is stopped.
- **Open check:** Live ExtendDB 1.0 (`extenddb/extenddb-dev:1.0.0`) execution of
  `scripts/gate_extenddb.py` pending Docker Desktop startup.

## ADR-004: Explicit Mode & Provenance Isolation
- **Decision:** Enforce `LIVE`, `REPLAY`, and `SIMULATION` modes in both `evidence.py` and
  `service.py` so `SIMULATED_TEST` and `HISTORICAL_REPLAY` data can never contaminate `LIVE`
  assessments or live trip records.

## ADR-005: No Green "Safe" Semantics & Local SVG Corridor
- **Decision:** Use dark graphite with restrained amber/red hazard indicators and zero external
  map tiles in the React crisis workspace. Never use green to imply guaranteed road safety.

## ADR-006: Zero-Dependency Loopback Dev Server Wrapping `lambda_handler`
- **Decision:** `backend/dev_server.py` wraps `backend/handler.handle_request` on
  `127.0.0.1:8080` so the React UI drives the exact same Lambda-compatible code path locally
  without waiting for SAM CLI installation.
