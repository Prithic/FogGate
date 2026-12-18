# FogGate — Repository Engineering Instructions (`AGENTS.md`)

## 1. Mission & Competition Constraints

- **Project:** FogGate — *When visibility drops, uncertainty must never become permission.*
- **Scope:** Local-first, physics-informed fog-risk assessment and fail-closed departure decision-support system for the **Yamuna Expressway** (Noida–Jewar–Mathura–Agra).
- **Event:** AWS × WeMakeDevs Winter Hacks 2026 (Dec 17–20, 2026). Solo submission by Prithic P.
- **Hard Constraints:**
  - Pure software only (no hardware/IoT sensors).
  - Strictly ₹0 out-of-pocket; do not provision paid cloud resources.
  - All code must be fresh and written during the competition window.
  - Authentic Git history with meaningful conventional commits; never force-push `main`, never backdate commits, never fabricate benchmarks or test results.
  - Never expose local ExtendDB / DynamoDB Local endpoints beyond loopback (`127.0.0.1`).
  - Explicitly disclose all AI tools and models used in `README.md`.

## 2. Safety & Domain Invariants (Non-Negotiable)

- FogGate is an **experimental decision-support prototype**, never a certified road-safety system, navigation app, or authorization to travel.
- **Never** label inverse stopping-distance outputs as "recommended safe speed" or claim a departure is "safe".
- Maintain four strictly separate state dimensions:
  - **Connectivity:** `ONLINE`, `OFFLINE`, `DEGRADED`
  - **Evidence freshness:** `FRESH`, `STALE`, `MISSING` (default freshness threshold: 90 min, configurable, labeled as prototype policy assumption)
  - **Risk:** `HIGH_RISK`, `INSUFFICIENT_EVIDENCE`, `LOWER_ESTIMATED_RISK`
  - **Dispatch decision:** `PLANNED`, `HELD`, `REVIEW_REQUIRED`, `CANCELLED`
- **Fail-closed rules:**
  - Missing, stale, offline, or invalid evidence must never yield `LOWER_ESTIMATED_RISK` or permit `REQUEST_REVIEW`.
  - `OFFLINE` does not automatically mean `STALE`; cached observations retain original observation timestamps.
  - Re-fetching an old observation must never reset its age.
  - Future observation timestamps beyond explicit tolerance must be rejected or flagged.
  - Human `ACKNOWLEDGE_RISK` records awareness only; it never removes a hazard or grants permission to travel.
  - A newer hazard assessment must invalidate outdated review decisions.
- **Data provenance tags** (mandatory on every displayed/stored weather record):
  - `LIVE_OBSERVATION`, `LIVE_FORECAST`, `HISTORICAL_REPLAY`, `CACHED_OBSERVATION`, `SIMULATED_TEST`
  - Never misrepresent historical replay or simulated data as live, and never silently fall back from historical replay to simulated data.
  - Never describe airport METAR observations (`VIDP`, `VIAG`) as highway ground truth.

## 3. Physics Model Contract

Simplified level-road stopping-distance equation:

`d = v * reaction_time + v^2 / (2 * gravity * friction)`

- `v` in m/s, `gravity = 9.81 m/s²`.
- Dry illustrative profile: `reaction_time = 1.5 s`, `friction = 0.70`.
- Damp illustrative profile: `reaction_time = 2.5 s`, `friction = 0.35`.
- Reference check at 75 km/h: ~62.85 m (dry), ~115.29 m (damp).
- Must be pure, deterministic, numerically stable, and validate against NaN/Inf/negative/invalid inputs.

## 4. Architecture & Locked Stack

- **Backend:** Python 3.12, AWS SAM CLI / Lambda-compatible handlers, `boto3`, `requests`, `pytest`, `ruff`.
- **Policy:** External `.cedar` files via `cedarpy` (or tested deterministic Python fallback if compatibility gate fails — disclosed transparently). Default deny, fail closed on errors.
- **Database:** AWS ExtendDB 1.0 (`extenddb/extenddb-dev:1.0.0`, persistent SQLite volume, loopback-only) or DynamoDB Local fallback if transaction gate fails. Every state mutation atomically updates Trip State + Audit Event + Durable Idempotency Receipt (with canonical request payload hash) via `TransactWriteItems` with conditional version checks.
- **Frontend:** React, TypeScript, Vite, Tailwind CSS, local SVG corridor strip, Vitest, Playwright where feasible. Dark-mode crisis workspace; offline-capable with zero external map tiles or stock imagery.
- **Out of scope (do not add):** Rust app code, microservices, Kubernetes, chatbots/LLMs, blockchain, auth/login walls, payments, additional highway corridors, hardware.

## 5. Verification & Evidence Standards

- Every engineering claim must be backed by executed commands and saved outputs under `evidence/`.
- Separate live external API probes from deterministic unit/integration tests in CI.
- Always write source and config files in UTF-8 without BOM.
- Run `ruff check`, `ruff format --check`, and `pytest` before committing backend changes; run TypeScript checks, `vitest`, and `vite build` before committing frontend changes.
