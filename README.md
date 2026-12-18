# FogGate

**Physics-informed fog-risk assessment and fail-closed departure decision support for North India's winter expressways.**

> **Status: Planning / initial implementation.** Built as a solo, software-only submission for [Winter Hacks 2026](https://www.wemakedevs.org/aws/winter) (WeMakeDevs × AWS Builder Center), December 17–20, 2026. Features and results below are **planned, not yet implemented or verified**.

## The problem

During winter fog, a highway's posted speed limit may not reflect the distance a driver needs to perceive a hazard and stop. FogGate aims to make this gap visible to people planning an early-morning trip, without pretending that airport observations are highway measurements or that a model can certify a journey as safe.

**Initial focus:** the Yamuna Expressway corridor (Noida–Mathura–Agra). No physical sensors or hardware required.

## What we are building

1. **Evidence-aware weather ingestion.** Combine nearby airport METAR observations with Open-Meteo corridor forecasts; display source, timestamp, observation age, station distance, units and missing-data flags. Cache successful observations for offline inspection.
2. **Explainable stopping-distance model.** Compare available visibility evidence with a simplified level-road reaction-plus-braking distance model under explicitly stated dry/damp assumptions. Results are estimates, **not safe-speed instructions**.
3. **Fail-closed risk assessment.** Keep weather risk separate from trip workflow state. Stale, unavailable or conflicting data cannot automatically clear a hold.
4. **Auditable policy decisions.** Evaluate state-transition permissions with Cedar where compatible; otherwise use a tested deterministic policy implementation. A policy decision never certifies a departure as safe.
5. **Transactional decision ledger.** Use AWS ExtendDB (or DynamoDB Local fallback) to implement conditional version updates, immutable audit entries and durable idempotency receipts. Prove that a stale write cannot overwrite a newer risk assessment.
6. **Single-screen crisis workspace.** An offline-capable dark-mode interface with a corridor diagram, stopping-distance comparison, provenance, decision history and reproducible failure demonstrations.

## Planned architecture

```text
METAR / Open-Meteo
        |
   Python weather + evidence normalizer
        |
   Stopping-distance and risk engine
        |
  Cedar policy (tested fallback if needed)
        |
  AWS SAM local API + transactional ledger
        |
  ExtendDB / DynamoDB Local
        |
  React + TypeScript crisis workspace
```

**Intended stack:** Python 3.12, Boto3, AWS SAM CLI, Cedar (`cedarpy`, compatibility pending), AWS ExtendDB 1.0 (transaction checks pending), React, TypeScript, Vite, pytest and GitHub Actions. All runtime components are intended to work locally at zero cloud spend.

## Planned engineering evidence

- Exact numerical physics regression tests and edge-case checks.
- METAR/Open-Meteo parsing and provenance tests, including visibility units and missing reports.
- Tests distinguishing offline connectivity from stale observations.
- Concurrent stale-write attempts, duplicate request replay and inventory-free transaction auditing.
- Persistent state after a local backend restart.
- Honest matched-observation analysis, including disagreements and missing samples.
- A reproducible, under-three-minute demonstration video.

**No passing tests, accuracy metrics, working deployment or validated race-condition results are claimed yet.** Results will be linked here when measured.

## Safety and data limitations

FogGate is an **experimental decision-support prototype**, not a certified traffic-safety system, navigation service or authorization to travel. METAR describes conditions at airports, not directly on the expressway; forecast grids are model estimates. Reaction time, tyre grip, road grade, surface conditions and vehicle braking capability can vary. No output should be interpreted as a guaranteed safe speed or safe departure window.

## Development and reproducibility

Setup commands, architecture notes, fixtures, benchmark methods, tests and demo instructions will be added as the implementation lands. Synthetic test scenarios will be explicitly labeled and kept separate from real external observations. The local ExtendDB development endpoint must **never** be exposed to the public internet.

## AI-assisted development disclosure

OpenAI ChatGPT has been used for architecture review, planning and README drafting. Google Gemini has been used for independent concept and architecture review. Any additional AI-assisted code, documentation or tools used during implementation will be disclosed here and in the hackathon write-up.

## Scope

Solo project · pure software · ₹0 out-of-pocket target · fresh implementation for Winter Hacks 2026.

**Future scope:** optional ingestion from verified roadside visibility sensors; not part of this submission.
