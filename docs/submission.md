# FogGate — Winter Hacks 2026 Submission Write-Up

**Project Name:** FogGate
**Tagline:** *When visibility drops, uncertainty must never become permission.*
**Author:** Prithic P (Solo · Pure Software · ₹0 Spend)
**Event:** AWS × WeMakeDevs Winter Hacks 2026 (Bharat Builds Tour, Dec 17–20, 2026)
**Repository:** https://github.com/Prithic/FogGate
**Demo Video:** https://youtu.be/LanQ-YA-u6U *(2:41, real application walkthrough against persistent AWS ExtendDB 1.0; previously recorded proof explicitly labeled)*

## 1. The Winter Problem & Target User
Early-morning family travellers and fleet dispatchers planning departures along North India's Yamuna Expressway (Noida – Jewar – Mathura – Agra) face dense winter radiation fog where visibility can fall to ~40 metres. In our 75 km/h reference modeled scenario on a damp road (`t = 2.5 s`, `μ = 0.35`), simplified stopping distance is **115.29 m** — creating a **75.29 m visibility deficit** in 40 m fog.

Furthermore, our 48-hour empirical benchmark across **141 real matched METAR observations** (`VIDP`: 96, `VIAG`: 45; `2026-12-17T19:00Z` – `2026-12-19T18:30Z`) shows Open-Meteo's gridded NWP visibility model had a **4,099.15 m MAE**, **+4,099.15 m signed bias** (consistent overestimation), and missed **5/5 `< 500 m`** and **18/18 `< 1,000 m`** matched low-visibility observations. Airport observations are regional proxies, not direct expressway measurements — which is precisely why uncertain or conflicting weather evidence must fail closed rather than silently permitting departure.

## 2. Solution & Innovation
FogGate is a local-first, fail-closed departure decision-support prototype (never a certified road-safety system or authorization to travel). It enforces five independent state dimensions — **mode**, **connectivity**, **freshness**, **risk**, and **dispatch decision** — across a clean modular monolith:
1. **Evidence-Aware Weather Ingestion:** Resilient Aviation Weather Center METAR parser (prevailing visibility only; excludes RVR, `BECMG`/`TEMPO` trends, and `RMK`) + parallel 4-waypoint Open-Meteo ingestion with strict unit validation, Haversine station distances, 90-minute freshness expiry, and fail-closed offline cache preservation.
2. **Deterministic Stopping-Distance Physics:** Pure forward + Citardauq inverse-quadratic model (`44` unit tests, unrounded internal calculations; never labels inverse bounds as safe speeds).
3. **Authoritative Policy Guardrails (AWS Cedar):** External `policies/departure.cedar` evaluated via `cedarpy==4.12.2` against backend-authoritative state — default deny, version-mismatch forbid, terminal `CANCELLED` state, fail-closed on diagnostics errors, and authoritative live risk refresh before permitting `REQUEST_REVIEW`.
4. **Transactional Decision Ledger (AWS ExtendDB 1.0):** Local loopback-only `extenddb/extenddb-dev:1.0.0` (SQLite persistence at `/var/lib/extenddb`) committing Trip State + Append-Only Audit Event + Durable Idempotency Receipt (SHA-256 canonical payload hash) atomically via `TransactWriteItems`.
5. **Atmospheric Journey Workspace:** React + TypeScript + Tailwind interface with **Journey**, **Evidence**, and **Engineering** workspaces, adaptive shared-scale stopping-distance ruler, offline NW→SE corridor schematic, 20-slot ExtendDB concurrency visualizer, durable replay, and persisted trip reopening.

## 3. AWS Technology Usage
- **AWS ExtendDB 1.0 (`extenddb/extenddb-dev:1.0.0`):** Verified locally with real `TransactWriteItems`, conditional version checks, SigV4 signing (`us-east-1`), a real 20-thread barrier race (**1 committed, 19 conditional conflicts, 0 unexpected errors**), durable idempotency replay, newer-hazard invalidation defeating stale human actions, and full state/audit recovery across `docker compose restart extenddb`.
- **AWS Cedar (`cedarpy==4.12.2`):** External declarative policy engine enforcing fail-closed workflow authorization independently of frontend input (15/15 gate cases + 34 unit tests passing on Windows and Linux CI).
- **AWS SAM (`template.yaml`):** Template-validated (`sam validate --lint`); Lambda container runtime disclosed as unverified in this release.

## 4. Verified Results & Honest Limitations
- **142 passing automated tests** (139 deterministic + 3 real AWS ExtendDB 1.0 integration tests), **8/8 vertical-slice runtime proofs**, **141-sample CSV-recalculated benchmark**, and verified `1440×900`, `1280×800`, and `390×844` browser renders (0 console errors).
- **Limitations:** Experimental decision-support prototype only; airport METAR is not highway ground truth; local SQLite-backed ExtendDB tests do not establish production distributed-system throughput; AWS SAM is template-validated but runtime-unverified; historical replay mode is unavailable and fails closed.
- **Future Scope:** Optional integration with verified roadside visibility sensors and archived historical fog replay fixtures.

## 5. AI-Assisted Development Disclosure
- **OpenAI ChatGPT:** Architecture review, independent security/correctness audits, and documentation review.
- **Google Gemini:** Independent concept and architecture review.
- **Google Antigravity (Gemini):** Implementation assistance across backend, Cedar policies, ExtendDB verification scripts, React UI, and automated tests.
- **Nano Banana:** Generated the explicitly labeled illustrative `SIMULATION`-only fog scene (`expressway-fog-illustrative.jpg`) and YouTube thumbnail.
- **Microsoft Edge Neural TTS (`edge-tts`, `en-US-AndrewNeural`):** Narration audio in `demo_video/FogGate_Demo_Final.mp4`.
- **Playwright & FFmpeg:** Automated browser recording and encoding of the live application walkthrough (`02:41.40`); previously recorded proof (`vertical_slice_proof.json` section 5) is explicitly labeled.
