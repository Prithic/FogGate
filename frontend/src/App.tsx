import { useEffect, useState } from "react";
import {
  api,
  type Assessment,
  type AuditEvent,
  type ConcurrencyDemoResult,
  type CorridorStatusResponse,
  type Mode,
  type PolicyOutcome,
  type TripRecord,
} from "./api";

function riskClasses(risk: string): string {
  if (risk === "HIGH_RISK") return "bg-red-950/70 text-red-300 border-red-700/70";
  if (risk === "LOWER_ESTIMATED_RISK") return "bg-slate-800 text-slate-200 border-slate-600";
  return "bg-amber-950/70 text-amber-300 border-amber-700/70";
}

function decisionClasses(decision: string): string {
  if (decision === "HELD") return "bg-red-950/60 text-red-200 border-red-700/60";
  if (decision === "CANCELLED") return "bg-zinc-900 text-zinc-400 border-zinc-700";
  if (decision === "REVIEW_REQUIRED") return "bg-amber-950/60 text-amber-200 border-amber-600/60";
  return "bg-slate-800/80 text-slate-200 border-slate-600";
}

export default function App() {
  const [mode, setMode] = useState<Mode>("SIMULATION");
  const [status, setStatus] = useState<CorridorStatusResponse | null>(null);
  const [trip, setTrip] = useState<TripRecord | null>(null);
  const [audit, setAudit] = useState<AuditEvent[]>([]);
  const [lastPolicy, setLastPolicy] = useState<PolicyOutcome | null>(null);
  const [lastError, setLastError] = useState<string | null>(null);
  const [raceResult, setRaceResult] = useState<ConcurrencyDemoResult | null>(null);
  const [busy, setBusy] = useState(false);

  const loadStatus = async (targetMode: Mode) => {
    setLastError(null);
    const res = await api.getCorridorStatus(targetMode, 75);
    if (res.ok) {
      setStatus(res.data);
    } else {
      setLastError(`${res.error.error_code}: ${res.error.message}`);
    }
  };

  useEffect(() => {
    void loadStatus(mode);
  }, [mode]);

  const refreshAudit = async (tripId: string) => {
    const aud = await api.getAudit(tripId);
    if (aud.ok) setAudit(aud.data.events);
  };

  const handleCreateTrip = async () => {
    setBusy(true);
    setLastError(null);
    setLastPolicy(null);
    setRaceResult(null);
    const res = await api.createTrip(mode, 75);
    setBusy(false);
    if (res.ok) {
      setTrip(res.data.trip);
      await refreshAudit(res.data.trip.trip_id);
    } else {
      setLastError(`${res.error.error_code}: ${res.error.message}`);
    }
  };

  const handleEvaluate = async () => {
    if (!trip) return;
    setBusy(true);
    setLastError(null);
    const res = await api.evaluateTrip(trip.trip_id, trip.version);
    setBusy(false);
    if (res.ok) {
      setTrip(res.data.trip);
      setLastPolicy(res.data.policy);
      await refreshAudit(res.data.trip.trip_id);
    } else {
      if (res.error.details && "determining_policies" in res.error.details) {
        setLastPolicy(res.error.details as unknown as PolicyOutcome);
      }
      setLastError(`${res.error.error_code}: ${res.error.message}`);
    }
  };

  const handleDecision = async (
    action: "HOLD" | "ACKNOWLEDGE_RISK" | "REQUEST_REVIEW" | "CANCEL",
  ) => {
    if (!trip) return;
    setBusy(true);
    setLastError(null);
    const res = await api.decideTrip(trip.trip_id, trip.version, action);
    setBusy(false);
    if (res.ok) {
      setTrip(res.data.trip);
      if (res.data.policy) setLastPolicy(res.data.policy);
      await refreshAudit(res.data.trip.trip_id);
    } else {
      if (res.error.details && "determining_policies" in res.error.details) {
        setLastPolicy(res.error.details as unknown as PolicyOutcome);
      }
      setLastError(`${res.error.error_code}: ${res.error.message}`);
    }
  };

  const handleConcurrencyDemo = async () => {
    if (!trip) return;
    setBusy(true);
    setLastError(null);
    const res = await api.runConcurrencyDemo(trip.trip_id, 20);
    setBusy(false);
    if (res.ok) {
      setRaceResult(res.data);
      const latest = await api.getAudit(trip.trip_id);
      if (latest.ok) {
        setAudit(latest.data.events);
        setTrip((prev) =>
          prev && res.data.final_version !== null
            ? { ...prev, version: res.data.final_version }
            : prev,
        );
      }
    } else {
      setLastError(`${res.error.error_code}: ${res.error.message}`);
    }
  };

  const activeAssessment: Assessment | null = trip?.last_assessment ?? status?.assessment ?? null;
  const visM = activeAssessment?.minimum_fresh_visibility_m ?? null;
  const dampStopM = activeAssessment?.display.modeled_stopping_distance_m ?? 115.29;
  const dryStopM = status?.physics.dry?.display.stopping_distance_m ?? 62.85;
  const marginM = activeAssessment?.display.visibility_margin_m ?? null;
  const maxBarM = Math.max(visM ?? 0, dampStopM, dryStopM, 140);

  return (
    <div className="min-h-screen bg-graphite-950 text-slate-100">
      {/* Top Bar */}
      <header className="border-b border-graphite-700 bg-graphite-900/95 px-6 py-4">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4">
          <div>
            <div className="flex items-center gap-3">
              <span className="h-2.5 w-2.5 rounded-full bg-red-500" aria-hidden="true" />
              <h1 className="text-xl font-semibold tracking-tight text-slate-100">FogGate</h1>
              <span className="rounded border border-graphite-600 bg-graphite-800 px-2 py-0.5 font-mono text-xs text-slate-300">
                Yamuna Expressway · 165 km
              </span>
            </div>
            <p className="mt-1 text-xs text-slate-400">
              Experimental decision-support prototype — never certifies road safety or authorizes
              travel.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {(["SIMULATION", "LIVE", "REPLAY"] as Mode[]).map((m) => (
              <button
                key={m}
                onClick={() => setMode(m)}
                className={`rounded border px-3 py-1.5 font-mono text-xs font-medium transition ${
                  mode === m
                    ? m === "SIMULATION"
                      ? "border-amber-500 bg-amber-950/70 text-amber-200"
                      : "border-slate-400 bg-slate-800 text-white"
                    : "border-graphite-700 bg-graphite-800 text-slate-400 hover:text-slate-200"
                }`}
              >
                {m}
              </button>
            ))}
            {status && (
              <>
                <span className="rounded border border-graphite-700 bg-graphite-800 px-2.5 py-1.5 font-mono text-xs text-amber-300">
                  {status.storage_is_persistent ? "PERSISTENT DB" : "IN-MEMORY DOUBLE"}
                </span>
                <span className="rounded border border-graphite-700 bg-graphite-800 px-2.5 py-1.5 font-mono text-xs text-slate-300">
                  {activeAssessment?.connectivity ?? status.assessment.connectivity}
                </span>
                <span className="rounded border border-graphite-700 bg-graphite-800 px-2.5 py-1.5 font-mono text-xs text-slate-300">
                  {activeAssessment?.freshness ?? status.assessment.freshness}
                </span>
              </>
            )}
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl space-y-6 px-6 py-6">
        {mode === "SIMULATION" && (
          <div className="rounded-lg border border-amber-700/60 bg-amber-950/30 px-4 py-2.5 text-xs text-amber-200">
            <strong>SIMULATED_TEST mode:</strong> Displaying explicitly labeled illustrative 40 m
            dense-fog scenario. Never mixed with LIVE_OBSERVATION or HISTORICAL_REPLAY data.
          </div>
        )}

        {lastError && (
          <div className="rounded-lg border border-red-700/70 bg-red-950/40 px-4 py-3 text-sm text-red-200">
            <span className="font-mono font-semibold">{lastError}</span>
          </div>
        )}

        {/* Corridor SVG + Visibility vs Stopping Distance */}
        <section className="grid gap-6 lg:grid-cols-12">
          <div className="rounded-xl border border-graphite-700 bg-graphite-900 p-5 lg:col-span-7">
            <div className="mb-3 flex items-center justify-between">
              <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-300">
                Corridor Schematic (No External Tiles)
              </h2>
              {activeAssessment && (
                <span
                  className={`rounded border px-2.5 py-1 font-mono text-xs font-semibold ${riskClasses(
                    activeAssessment.risk,
                  )}`}
                >
                  {activeAssessment.risk}
                </span>
              )}
            </div>

            <svg
              viewBox="0 0 640 165"
              className="w-full rounded-lg border border-graphite-700 bg-graphite-950"
              role="img"
              aria-label="Yamuna Expressway corridor from Noida Zero Point to Agra Kuberpur"
            >
              {/* Corridor spine */}
              <line x1="60" y1="88" x2="580" y2="88" stroke="#334155" strokeWidth="6" />
              <line
                x1="60"
                y1="88"
                x2="580"
                y2="88"
                stroke={activeAssessment?.risk === "HIGH_RISK" ? "#dc2626" : "#d97706"}
                strokeWidth="2.5"
                strokeDasharray="10 6"
              />

              {/* Waypoints */}
              {[
                { label: "Noida Zero Pt", km: "0 km", x: 60 },
                { label: "Jewar", km: "48 km", x: 211 },
                { label: "Mathura", km: "115 km", x: 422 },
                { label: "Agra Kuberpur", km: "165 km", x: 580 },
              ].map((wp) => (
                <g key={wp.label}>
                  <circle
                    cx={wp.x}
                    cy="88"
                    r="7"
                    fill="#11161d"
                    stroke={activeAssessment?.risk === "HIGH_RISK" ? "#ef4444" : "#f59e0b"}
                    strokeWidth="2.5"
                  />
                  <text
                    x={wp.x}
                    y="114"
                    textAnchor="middle"
                    className="fill-slate-200 text-[11px] font-medium"
                  >
                    {wp.label}
                  </text>
                  <text
                    x={wp.x}
                    y="130"
                    textAnchor="middle"
                    className="fill-slate-500 font-mono text-[10px]"
                  >
                    {wp.km}
                  </text>
                </g>
              ))}

              {/* Airport METAR proxy markers */}
              <g>
                <rect
                  x="22"
                  y="20"
                  width="126"
                  height="30"
                  rx="4"
                  fill="#171e27"
                  stroke="#324052"
                />
                <text x="85" y="39" textAnchor="middle" className="fill-slate-300 font-mono text-[10px]">
                  VIDP · ~28.5 km
                </text>
                <line x1="60" y1="50" x2="60" y2="80" stroke="#475569" strokeDasharray="3 3" />
              </g>
              <g>
                <rect
                  x="492"
                  y="20"
                  width="126"
                  height="30"
                  rx="4"
                  fill="#171e27"
                  stroke="#324052"
                />
                <text
                  x="555"
                  y="39"
                  textAnchor="middle"
                  className="fill-slate-300 font-mono text-[10px]"
                >
                  VIAG · ~5.3 km
                </text>
                <line x1="580" y1="50" x2="580" y2="80" stroke="#475569" strokeDasharray="3 3" />
              </g>
            </svg>
            <p className="mt-2.5 text-xs text-slate-400">
              Airport distances are great-circle Haversine distances to the nearest sampled
              waypoint — not perpendicular expressway distance or roadside ground truth.
            </p>
          </div>

          <div className="rounded-xl border border-graphite-700 bg-graphite-900 p-5 lg:col-span-5">
            <h2 className="mb-4 text-sm font-semibold uppercase tracking-wider text-slate-300">
              Stopping Distance vs. Visibility (75 km/h)
            </h2>
            <div className="space-y-4">
              <div>
                <div className="mb-1 flex justify-between text-xs">
                  <span className="text-slate-400">Minimum Fresh Visibility</span>
                  <span className="font-mono font-semibold text-amber-300">
                    {visM !== null ? `${visM.toFixed(1)} m` : "MISSING"}
                  </span>
                </div>
                <div className="h-3 overflow-hidden rounded bg-graphite-800">
                  <div
                    className="h-full bg-amber-500"
                    style={{ width: `${visM !== null ? Math.min((visM / maxBarM) * 100, 100) : 0}%` }}
                  />
                </div>
              </div>

              <div>
                <div className="mb-1 flex justify-between text-xs">
                  <span className="text-slate-400">Damp Model Stopping (t=2.5s, μ=0.35)</span>
                  <span className="font-mono font-semibold text-red-300">{dampStopM.toFixed(2)} m</span>
                </div>
                <div className="h-3 overflow-hidden rounded bg-graphite-800">
                  <div
                    className="h-full bg-red-600"
                    style={{ width: `${Math.min((dampStopM / maxBarM) * 100, 100)}%` }}
                  />
                </div>
              </div>

              <div>
                <div className="mb-1 flex justify-between text-xs">
                  <span className="text-slate-400">Dry Reference (t=1.5s, μ=0.70)</span>
                  <span className="font-mono text-slate-300">{dryStopM.toFixed(2)} m</span>
                </div>
                <div className="h-3 overflow-hidden rounded bg-graphite-800">
                  <div
                    className="h-full bg-slate-500"
                    style={{ width: `${Math.min((dryStopM / maxBarM) * 100, 100)}%` }}
                  />
                </div>
              </div>

              <div className="flex items-center justify-between rounded-lg border border-graphite-700 bg-graphite-950 px-3 py-2">
                <span className="text-xs text-slate-400">Visibility Margin (Damp)</span>
                <span
                  className={`font-mono text-sm font-bold ${
                    marginM !== null && marginM < 0 ? "text-red-400" : "text-amber-300"
                  }`}
                >
                  {marginM !== null ? `${marginM > 0 ? "+" : ""}${marginM.toFixed(2)} m` : "N/A"}
                </span>
              </div>
            </div>
          </div>
        </section>

        {/* Trip Controls + Cedar Policy Inspector */}
        <section className="grid gap-6 lg:grid-cols-12">
          <div className="rounded-xl border border-graphite-700 bg-graphite-900 p-5 lg:col-span-6">
            <div className="mb-4 flex items-center justify-between">
              <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-300">
                Trip Lifecycle & Dispatcher Controls
              </h2>
              {trip && (
                <span className="rounded border border-graphite-600 bg-graphite-800 px-2 py-0.5 font-mono text-xs text-slate-300">
                  {trip.trip_id} · v{trip.version}
                </span>
              )}
            </div>

            {!trip ? (
              <button
                onClick={() => void handleCreateTrip()}
                disabled={busy}
                className="w-full rounded-lg border border-amber-600/70 bg-amber-950/60 px-4 py-2.5 text-sm font-medium text-amber-100 transition hover:bg-amber-900/60 disabled:opacity-50"
              >
                Create {mode} Trip (Noida → Agra, 75 km/h)
              </button>
            ) : (
              <div className="space-y-4">
                <div className="flex flex-wrap items-center gap-2">
                  <span
                    className={`rounded border px-2.5 py-1 font-mono text-xs font-semibold ${decisionClasses(
                      trip.decision,
                    )}`}
                  >
                    DECISION: {trip.decision}
                  </span>
                  <span
                    className={`rounded border px-2.5 py-1 font-mono text-xs font-semibold ${riskClasses(
                      trip.risk,
                    )}`}
                  >
                    RISK: {trip.risk}
                  </span>
                  {trip.risk_acknowledged && (
                    <span className="rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono text-xs text-slate-300">
                      ACK RECORDED (HAZARD REMAINS)
                    </span>
                  )}
                </div>

                <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
                  <button
                    onClick={() => void handleEvaluate()}
                    disabled={busy || trip.mode !== "SIMULATION"}
                    className="rounded border border-amber-600/60 bg-amber-950/50 px-3 py-2 text-xs font-medium text-amber-200 hover:bg-amber-900/50 disabled:opacity-40"
                  >
                    Evaluate 40m Fog
                  </button>
                  <button
                    onClick={() => void handleDecision("HOLD")}
                    disabled={busy}
                    className="rounded border border-red-700/70 bg-red-950/50 px-3 py-2 text-xs font-medium text-red-200 hover:bg-red-900/50 disabled:opacity-40"
                  >
                    HOLD
                  </button>
                  <button
                    onClick={() => void handleDecision("REQUEST_REVIEW")}
                    disabled={busy}
                    className="rounded border border-graphite-600 bg-graphite-800 px-3 py-2 text-xs font-medium text-slate-200 hover:bg-graphite-700 disabled:opacity-40"
                  >
                    REQUEST_REVIEW
                  </button>
                  <button
                    onClick={() => void handleDecision("ACKNOWLEDGE_RISK")}
                    disabled={busy}
                    className="rounded border border-graphite-600 bg-graphite-800 px-3 py-2 text-xs font-medium text-slate-200 hover:bg-graphite-700 disabled:opacity-40"
                  >
                    ACKNOWLEDGE_RISK
                  </button>
                  <button
                    onClick={() => void handleDecision("CANCEL")}
                    disabled={busy}
                    className="rounded border border-zinc-700 bg-zinc-900 px-3 py-2 text-xs font-medium text-zinc-300 hover:bg-zinc-800 disabled:opacity-40"
                  >
                    CANCEL (Terminal)
                  </button>
                  <button
                    onClick={() => void handleConcurrencyDemo()}
                    disabled={busy}
                    className="rounded border border-graphite-600 bg-graphite-800 px-3 py-2 text-xs font-medium text-slate-200 hover:bg-graphite-700 disabled:opacity-40"
                  >
                    20-Thread Race
                  </button>
                </div>

                {raceResult && (
                  <div className="rounded-lg border border-graphite-700 bg-graphite-950 p-3 text-xs">
                    <div className="font-mono font-semibold text-slate-200">
                      Concurrency Race (v{raceResult.target_version} → v{raceResult.final_version})
                    </div>
                    <pre className="mt-1 overflow-x-auto font-mono text-slate-400">
                      {JSON.stringify(raceResult.outcomes, null, 2)}
                    </pre>
                    <p className="mt-1 text-amber-300/90">{raceResult.note}</p>
                  </div>
                )}
              </div>
            )}
          </div>

          <div className="rounded-xl border border-graphite-700 bg-graphite-900 p-5 lg:col-span-6">
            <h2 className="mb-3 text-sm font-semibold uppercase tracking-wider text-slate-300">
              Cedar Policy Decision Inspector
            </h2>
            {lastPolicy ? (
              <div className="space-y-3 text-xs">
                <div className="flex items-center gap-2">
                  <span
                    className={`rounded border px-2 py-0.5 font-mono font-semibold ${
                      lastPolicy.allowed
                        ? "border-slate-500 bg-slate-800 text-slate-100"
                        : "border-red-700 bg-red-950/70 text-red-300"
                    }`}
                  >
                    {lastPolicy.decision}
                  </span>
                  <span className="font-mono text-slate-400">{lastPolicy.implementation}</span>
                  <span className="font-mono text-slate-500">{lastPolicy.policy_version}</span>
                </div>
                <p className="text-slate-300">{lastPolicy.explanation}</p>
                <div className="rounded border border-graphite-700 bg-graphite-950 p-2.5 font-mono text-slate-400">
                  determining_policies:{" "}
                  {lastPolicy.determining_policies.length > 0
                    ? lastPolicy.determining_policies.join(", ")
                    : "[] (default deny)"}
                </div>
              </div>
            ) : (
              <p className="text-xs text-slate-500">
                Execute an evaluation or dispatcher action to inspect live Cedar policy reasoning
                and determining policy IDs.
              </p>
            )}
          </div>
        </section>

        {/* Provenance Inspector + Audit Timeline */}
        <section className="grid gap-6 lg:grid-cols-12">
          <div className="rounded-xl border border-graphite-700 bg-graphite-900 p-5 lg:col-span-6">
            <h2 className="mb-3 text-sm font-semibold uppercase tracking-wider text-slate-300">
              Weather Provenance Inspector
            </h2>
            <div className="space-y-2 text-xs">
              {(activeAssessment?.observations ?? []).map((o) => (
                <div
                  key={`${o.station_icao}-${o.observed_at_utc}`}
                  className="rounded border border-graphite-700 bg-graphite-950 p-3"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-mono font-semibold text-slate-200">{o.station_icao}</span>
                    <span className="rounded bg-graphite-800 px-1.5 py-0.5 font-mono text-[10px] text-amber-300">
                      {o.provenance}
                    </span>
                  </div>
                  <div className="mt-1 font-mono text-slate-400">
                    vis={o.effective_visibility_m ?? "MISSING"}m ({o.visibility_qualifier}) · age=
                    {o.age_minutes.toFixed(1)}m · dist={o.distance_to_nearest_waypoint_km.toFixed(1)}
                    km to {o.nearest_waypoint_id}
                  </div>
                  {o.flags.length > 0 && (
                    <div className="mt-1 text-[11px] text-amber-300/90">{o.flags.join(" · ")}</div>
                  )}
                </div>
              ))}
              {activeAssessment && activeAssessment.observations.length === 0 && (
                <p className="text-slate-500">No observations available for this mode.</p>
              )}
            </div>
          </div>

          <div className="rounded-xl border border-graphite-700 bg-graphite-900 p-5 lg:col-span-6">
            <h2 className="mb-3 text-sm font-semibold uppercase tracking-wider text-slate-300">
              Transactional Audit Timeline ({audit.length})
            </h2>
            <div className="max-h-72 space-y-2 overflow-y-auto text-xs">
              {[...audit].reverse().map((ev) => (
                <div
                  key={ev.event_id}
                  className="rounded border border-graphite-700 bg-graphite-950 p-3"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono font-semibold text-slate-200">
                      v{ev.version} · {ev.action}
                    </span>
                    <span className="font-mono text-[10px] text-slate-400">
                      {ev.policy_decision}
                    </span>
                  </div>
                  <div className="mt-1 font-mono text-[11px] text-slate-400">
                    {ev.decision_before ?? "∅"} → {ev.decision_after} · {ev.principal}
                  </div>
                  <div className="mt-1 truncate font-mono text-[10px] text-slate-500">
                    idem={ev.idempotency_key} · hash={ev.payload_hash.slice(0, 12)}…
                  </div>
                </div>
              ))}
              {audit.length === 0 && (
                <p className="text-slate-500">Create a trip to begin the audit timeline.</p>
              )}
            </div>
          </div>
        </section>
      </main>
    </div>
  );
}
