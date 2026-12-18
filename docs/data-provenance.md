# FogGate Data Provenance, Spatial Uncertainty, and Conflict Rules

## 1. Provenance Taxonomy

Every weather record ingested, cached, replayed, or simulated in FogGate carries one explicit provenance tag:

| Tag | Meaning |
| --- | --- |
| `LIVE_OBSERVATION` | Real-time airport METAR retrieved from Aviation Weather Center (`VIDP`, `VIAG`). |
| `LIVE_FORECAST` | Gridded NWP model estimate retrieved from Open-Meteo for Yamuna Expressway waypoints. |
| `HISTORICAL_REPLAY` | Archived real observations/forecasts replayed with original timestamps preserved. |
| `CACHED_OBSERVATION` | Previously retrieved observation served from local persistent storage; original `observed_at_utc` is NEVER reset. |
| `SIMULATED_TEST` | Synthetic scenario (e.g. 40 m dense-fog proof) used strictly for testing/demonstration. Never mixed with live or historical replay. |

## 2. METAR Visibility Parsing Rules

- **Prevailing visibility only:** Trend forecast groups (`BECMG`, `TEMPO`, `FM`, `PROB`, `NOSIG`, `INTER`) and remarks (`RMK`) are truncated before visibility extraction.
- **Runway Visual Range (RVR) exclusion:** Tokens matching `R\d{2}[LRC]?/...` (e.g. `R05/P2000`) are explicitly excluded from prevailing visibility.
- **Unit honesty:** Aviation Weather Center JSON `visib` is in **statute miles**, not metres. FogGate parses ICAO 4-digit metric visibility directly from `rawOb` and converts statute miles via `1 SM = 1609.344 m` only for SM tokens or fallback.
- **Lower-bound qualifiers:** `CAVOK` and `9999` are stored as `10000 m` with `is_lower_bound = true`, never treated as exact point measurements.
- **Directional minimums:** If a directional group (e.g., `0400NE`) reports lower visibility than prevailing visibility, FogGate exposes it and applies the conservative minimum during hazard evaluation.

## 3. Spatial Uncertainty & Source Conflicts

- Airport METAR stations (`VIDP` ~28.5 km from Noida Zero Point, `VIAG` ~5.3 km from Agra Kuberpur) are **never** described as direct Yamuna Expressway surface measurements.
- A single distant airport (> 50 km corridor radius) or a single nearby station without multi-waypoint corridor forecast coverage **cannot** produce `LOWER_ESTIMATED_RISK`; the engine fails closed to `INSUFFICIENT_EVIDENCE`.
- Fresh hazard evidence (`visibility < modeled stopping distance`) is **always preserved** as `HIGH_RISK` even when another source is missing, degraded, or offline.
- When airport METAR visibility and Open-Meteo corridor forecast visibility diverge by `>= 2.0x` (or disagree across the stopping-distance threshold), `sources_conflict = true` is surfaced alongside explicit conflict details.
