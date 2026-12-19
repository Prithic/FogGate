import { useEffect, useRef, useState } from "react";
import {
  api,
  uidKey,
  type Assessment,
  type AuditEvent,
  type ConcurrencyDemoResult,
  type CorridorStatusResponse,
  type IdempotencyReceipt,
  type Mode,
  type PolicyOutcome,
  type TripRecord,
} from "./api";

type ReplayableRequest =
  | { kind: "create"; mode: Mode; idempotencyKey: string }
  | {
      kind: "evaluate";
      mode: Mode;
      tripId: string;
      expectedVersion: number;
      scenario: "simulated_40m" | "live";
      idempotencyKey: string;
    }
  | {
      kind: "decision";
      mode: Mode;
      tripId: string;
      expectedVersion: number;
      action: "HOLD" | "ACKNOWLEDGE_RISK" | "REQUEST_REVIEW" | "CANCEL";
      idempotencyKey: string;
    };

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
  const [loadingStatus, setLoadingStatus] = useState(false);
  const [trip, setTrip] = useState<TripRecord | null>(null);
  const [audit, setAudit] = useState<AuditEvent[]>([]);
  const [lastPolicy, setLastPolicy] = useState<PolicyOutcome | null>(null);
  const [lastReceipt, setLastReceipt] = useState<IdempotencyReceipt | null>(null);
  const [lastReplayable, setLastReplayable] = useState<ReplayableRequest | null>(null);
  const [reopenId, setReopenId] = useState("");
  const [lastError, setLastError] = useState<string | null>(null);
  const [raceResult, setRaceResult] = useState<ConcurrencyDemoResult | null>(null);
  const [busy, setBusy] = useState(false);

  // Monotonic sequence & active mode ref prevent stale async responses from leaking across modes
  const statusSeqRef = useRef(0);
  const modeRef = useRef<Mode>(mode);
  modeRef.current = mode;

  const handleModeSwitch = (nextMode: Mode) => {
    if (nextMode === mode) return;
    modeRef.current = nextMode;
    setMode(nextMode);
    // Isolate incompatible assessments and trip state across modes
    setStatus(null);
    setTrip(null);
    setAudit([]);
    setLastPolicy(null);
    setLastReceipt(null);
    setLastReplayable(null);
    setRaceResult(null);
    setLastError(null);
  };

  useEffect(() => {
    const seq = ++statusSeqRef.current;
    const controller = new AbortController();
    setLoadingStatus(true);
    setLastError(null);

    void (async () => {
      try {
        const res = await api.getCorridorStatus(mode, 75, controller.signal);
        if (seq !== statusSeqRef.current) return;
        setLoadingStatus(false);
        if (res.ok) {
          setStatus(res.data);
        } else {
          setLastError(`${res.error.error_code}: ${res.error.message}`);
        }
      } catch (err) {
        if (seq !== statusSeqRef.current) return;
        setLoadingStatus(false);
        if (!(err instanceof DOMException && err.name === "AbortError")) {
          setLastError(`NETWORK_ERROR: ${err instanceof Error ? err.message : String(err)}`);
        }
      }
    })();

    return () => controller.abort();
  }, [mode]);

  const reloadAuthoritativeTrip = async (tripId: string, expectedMode?: Mode) => {
    const [tripRes, auditRes] = await Promise.all([api.getTrip(tripId), api.getAudit(tripId)]);
    if (expectedMode && modeRef.current !== expectedMode) return;
    if (tripRes.ok) {
      if (tripRes.data.trip.mode !== modeRef.current) return;
      setTrip(tripRes.data.trip);
    }
    if (auditRes.ok) setAudit(auditRes.data.events);
  };

  const handleResetTrip = () => {
    setTrip(null);
    setAudit([]);
    setLastPolicy(null);
    setLastReceipt(null);
    setLastReplayable(null);
    setRaceResult(null);
    setLastError(null);
  };

  const handleReopenTrip = async () => {
    const trimmed = reopenId.trim();
    if (!trimmed) return;
    setBusy(true);
    setLastError(null);
    const [tripRes, auditRes] = await Promise.all([api.getTrip(trimmed), api.getAudit(trimmed)]);
    setBusy(false);
    if (!tripRes.ok) {
      setLastError(`${tripRes.error.error_code}: ${tripRes.error.message}`);
      return;
    }
    const loaded = tripRes.data.trip;
    modeRef.current = loaded.mode;
    setMode(loaded.mode);
    setTrip(loaded);
    setAudit(auditRes.ok ? auditRes.data.events : []);
    setLastPolicy(null);
    setLastReceipt(null);
    setLastReplayable(null);
    setRaceResult(null);
    setReopenId("");
  };

  const handleCreateTrip = async () => {
    if (mode === "REPLAY") return;
    const capturedMode = mode;
    const key = uidKey("create");
    setBusy(true);
    setLastError(null);
    setLastPolicy(null);
    setLastReceipt(null);
    setRaceResult(null);
    const res = await api.createTrip(capturedMode, 75, key);
    if (modeRef.current !== capturedMode) return;
    setBusy(false);
    if (res.ok) {
      setTrip(res.data.trip);
      setLastReceipt(res.data.receipt);
      setLastReplayable({ kind: "create", mode: capturedMode, idempotencyKey: key });
      await reloadAuthoritativeTrip(res.data.trip.trip_id, capturedMode);
    } else {
      setLastError(`${res.error.error_code}: ${res.error.message}`);
    }
  };

  const handleEvaluate = async () => {
    if (!trip || trip.mode === "REPLAY") return;
    const capturedMode = trip.mode;
    const scenario = capturedMode === "LIVE" ? "live" : "simulated_40m";
    const key = uidKey("eval");
    const expectedVersion = trip.version;
    setBusy(true);
    setLastError(null);
    const res = await api.evaluateTrip(trip.trip_id, expectedVersion, scenario, key);
    if (modeRef.current !== capturedMode) return;
    setBusy(false);
    if (res.ok) {
      setTrip(res.data.trip);
      if (res.data.policy) setLastPolicy(res.data.policy);
      setLastReceipt(res.data.receipt);
      setLastReplayable({
        kind: "evaluate",
        mode: capturedMode,
        tripId: trip.trip_id,
        expectedVersion,
        scenario,
        idempotencyKey: key,
      });
      await reloadAuthoritativeTrip(res.data.trip.trip_id, capturedMode);
    } else {
      if (res.error.details && "determining_policies" in res.error.details) {
        setLastPolicy(res.error.details as unknown as PolicyOutcome);
      }
      setLastError(`${res.error.error_code}: ${res.error.message}`);
      if (res.status === 409) {
        await reloadAuthoritativeTrip(trip.trip_id, capturedMode);
      }
    }
  };

  const handleDecision = async (
    action: "HOLD" | "ACKNOWLEDGE_RISK" | "REQUEST_REVIEW" | "CANCEL",
  ) => {
    if (!trip) return;
    const capturedMode = trip.mode;
    const key = uidKey(action.toLowerCase());
    const expectedVersion = trip.version;
    setBusy(true);
    setLastError(null);
    const res = await api.decideTrip(trip.trip_id, expectedVersion, action, "", key);
    if (modeRef.current !== capturedMode) return;
    setBusy(false);
    if (res.ok) {
      setTrip(res.data.trip);
      if (res.data.policy) setLastPolicy(res.data.policy);
      setLastReceipt(res.data.receipt);
      setLastReplayable({
        kind: "decision",
        mode: capturedMode,
        tripId: trip.trip_id,
        expectedVersion,
        action,
        idempotencyKey: key,
      });
      await reloadAuthoritativeTrip(res.data.trip.trip_id, capturedMode);
    } else {
      if (res.error.details && "determining_policies" in res.error.details) {
        setLastPolicy(res.error.details as unknown as PolicyOutcome);
      }
      setLastError(`${res.error.error_code}: ${res.error.message}`);
      if (res.status === 409) {
        await reloadAuthoritativeTrip(trip.trip_id, capturedMode);
      }
    }
  };

  const handleReplayLast = async () => {
    if (!lastReplayable) return;
    const capturedMode = lastReplayable.mode;
    setBusy(true);
    setLastError(null);
    if (lastReplayable.kind === "create") {
      const res = await api.createTrip(capturedMode, 75, lastReplayable.idempotencyKey);
      if (modeRef.current !== capturedMode) return;
      setBusy(false);
      if (res.ok) {
        setTrip(res.data.trip);
        setLastReceipt(res.data.receipt);
        await reloadAuthoritativeTrip(res.data.trip.trip_id, capturedMode);
      } else {
        setLastError(`${res.error.error_code}: ${res.error.message}`);
      }
      return;
    }
    if (lastReplayable.kind === "evaluate") {
      const res = await api.evaluateTrip(
        lastReplayable.tripId,
        lastReplayable.expectedVersion,
        lastReplayable.scenario,
        lastReplayable.idempotencyKey,
      );
      if (modeRef.current !== capturedMode) return;
      setBusy(false);
      if (res.ok) {
        setTrip(res.data.trip);
        setLastReceipt(res.data.receipt);
        await reloadAuthoritativeTrip(res.data.trip.trip_id, capturedMode);
      } else {
        setLastError(`${res.error.error_code}: ${res.error.message}`);
      }
      return;
    }
    const res = await api.decideTrip(
      lastReplayable.tripId,
      lastReplayable.expectedVersion,
      lastReplayable.action,
      "",
      lastReplayable.idempotencyKey,
    );
    if (modeRef.current !== capturedMode) return;
    setBusy(false);
    if (res.ok) {
      setTrip(res.data.trip);
      setLastReceipt(res.data.receipt);
      await reloadAuthoritativeTrip(res.data.trip.trip_id, capturedMode);
    } else {
      setLastError(`${res.error.error_code}: ${res.error.message}`);
    }
  };

  const handleConcurrencyDemo = async () => {
    if (!trip) return;
    const capturedMode = trip.mode;
    setBusy(true);
    setLastError(null);
    const res = await api.runConcurrencyDemo(trip.trip_id, 20);
    if (modeRef.current !== capturedMode) return;
    setBusy(false);
    if (res.ok) {
      setRaceResult(res.data);
      // Always reload complete authoritative trip + audit state after concurrency test
      await reloadAuthoritativeTrip(trip.trip_id, capturedMode);
    } else {
      setLastError(`${res.error.error_code}: ${res.error.message}`);
      if (res.status === 409) {
        await reloadAuthoritativeTrip(trip.trip_id, capturedMode);
      }
    }
  };

  // Only show trip assessment if trip belongs to current mode
  const compatibleTrip = trip && trip.mode === mode ? trip : null;
  const activeAssessment: Assessment | null =
    compatibleTrip?.last_assessment ?? status?.assessment ?? null;

  // Never replace missing weather or physics numbers with invented constants
  const visM = activeAssessment?.minimum_fresh_visibility_m ?? null;
  const dampStopM = activeAssessment?.display.modeled_stopping_distance_m ?? null;
  const dryStopM = status?.physics.dry?.display.stopping_distance_m ?? null;
  const marginM = activeAssessment?.display.visibility_margin_m ?? null;
  const maxBarM = Math.max(visM ?? 0, dampStopM ?? 0, dryStopM ?? 0, 140);

  const storageLabel = status
    ? `${status.storage_is_persistent ? "PERSISTENT" : "IN-MEMORY"} · ${status.storage_backend}`
    : "CONNECTING…";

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
                onClick={() => handleModeSwitch(m)}
                className={`rounded border px-3 py-1.5 font-mono text-xs font-medium transition ${
                  mode === m
                    ? m === "SIMULATION"
                      ? "border-amber-500 bg-amber-950/70 text-amber-200"
                      : "border-slate-400 bg-slate-800 text-white"
                    : "border-graphite-700 bg-graphite-800 text-slate-400 hover:text-slate-200"
                }`}
              >
                {m === "REPLAY" ? "REPLAY (UNAVAILABLE)" : m}
              </button>
            ))}
            <span
              className={`rounded border px-2.5 py-1.5 font-mono text-xs ${
                status?.storage_is_persistent
                  ? "border-emerald-700/70 bg-emerald-950/50 text-emerald-300"
                  : "border-amber-700/70 bg-amber-950/50 text-amber-300"
              }`}
            >
              {storageLabel}
            </span>
            {activeAssessment && (
              <>
                <span className="rounded border border-graphite-700 bg-graphite-800 px-2.5 py-1.5 font-mono text-xs text-slate-300">
                  CONN: {activeAssessment.connectivity}
                </span>
                <span className="rounded border border-graphite-700 bg-graphite-800 px-2.5 py-1.5 font-mono text-xs text-slate-300">
                  EVIDENCE: {compatibleTrip?.effective_freshness ?? activeAssessment.freshness}
                </span>
              </>
            )}
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl space-y-6 px-6 py-6">
        {/* First-Screen Executive Summary: Decision, Reason, Evidence, Trustworthiness */}
        <section className="grid gap-3 rounded-xl border border-graphite-700 bg-graphite-900 p-4 sm:grid-cols-2 lg:grid-cols-4">
          <div className="rounded-lg border border-graphite-700 bg-graphite-950 p-3">
            <div className="text-[11px] uppercase tracking-wider text-slate-400">
              Recorded Decision
            </div>
            <div className="mt-1 font-mono text-sm font-semibold text-slate-100">
              {compatibleTrip ? `${compatibleTrip.decision} (v${compatibleTrip.version})` : "NO TRIP RECORDED"}
            </div>
            <div className="mt-1 font-mono text-[11px] text-slate-400">
              Risk: {compatibleTrip?.effective_risk ?? activeAssessment?.risk ?? "LOADING"}
            </div>
          </div>

          <div className="rounded-lg border border-graphite-700 bg-graphite-950 p-3">
            <div className="text-[11px] uppercase tracking-wider text-slate-400">
              Why Held / Reviewed
            </div>
            <p className="mt-1 line-clamp-2 text-xs text-slate-200">
              {lastPolicy?.explanation ??
                activeAssessment?.rationale[0] ??
                "Awaiting authoritative backend corridor assessment."}
            </p>
          </div>

          <div className="rounded-lg border border-graphite-700 bg-graphite-950 p-3">
            <div className="text-[11px] uppercase tracking-wider text-slate-400">
              Supporting Evidence
            </div>
            <div className="mt-1 font-mono text-xs text-slate-200">
              Vis: {visM !== null ? `${visM.toFixed(0)} m` : "MISSING"} vs Stop:{" "}
              {dampStopM !== null ? `${dampStopM.toFixed(1)} m` : "N/A"}
            </div>
            <div className="mt-1 font-mono text-[11px] text-slate-400">
              METAR: {activeAssessment?.observations.length ?? 0} · Waypoints:{" "}
              {activeAssessment?.covered_forecast_waypoints.length ?? 0}/4
            </div>
          </div>

          <div className="rounded-lg border border-graphite-700 bg-graphite-950 p-3">
            <div className="text-[11px] uppercase tracking-wider text-slate-400">
              Recency & Trust
            </div>
            <div className="mt-1 font-mono text-xs text-slate-200">
              {activeAssessment?.connectivity ?? "—"} ·{" "}
              {compatibleTrip?.effective_freshness ?? activeAssessment?.freshness ?? "—"}
            </div>
            <div className="mt-1 font-mono text-[11px] text-slate-400">
              Review Eligible: {compatibleTrip?.review_valid ? "YES" : "NO"} ·{" "}
              {activeAssessment?.sources_conflict ? "CONFLICT" : "NO CONFLICT"}
            </div>
          </div>
        </section>

        {mode === "SIMULATION" && (
          <div className="rounded-lg border border-amber-700/60 bg-amber-950/30 px-4 py-2.5 text-xs text-amber-200">
            <strong>SIMULATED_TEST mode:</strong> Displaying explicitly labeled illustrative 40 m
            dense-fog scenario. Never mixed with LIVE_OBSERVATION or HISTORICAL_REPLAY data.
          </div>
        )}

        {mode === "REPLAY" && (
          <div className="rounded-lg border border-slate-700 bg-graphite-900 px-4 py-2.5 text-xs text-slate-300">
            <strong>HISTORICAL_REPLAY unavailable:</strong> Archived corridor replay fixtures are
            not loaded in this release. FogGate fails closed to INSUFFICIENT_EVIDENCE and never
            silently falls back to simulated data.
          </div>
        )}

        {status?.source_failures && status.source_failures.length > 0 && (
          <div className="rounded-lg border border-amber-700/60 bg-amber-950/30 px-4 py-2.5 text-xs text-amber-200">
            <strong>Source warnings:</strong> {status.source_failures.join(" · ")}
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
              {loadingStatus ? (
                <span className="font-mono text-xs text-slate-400">LOADING…</span>
              ) : (
                activeAssessment && (
                  <span
                    className={`rounded border px-2.5 py-1 font-mono text-xs font-semibold ${riskClasses(
                      activeAssessment.risk,
                    )}`}
                  >
                    {activeAssessment.risk}
                  </span>
                )
              )}
            </div>

            <svg
              viewBox="0 0 640 165"
              className="w-full rounded-lg border border-graphite-700 bg-graphite-950"
              role="img"
              aria-label="Yamuna Expressway corridor from Noida Zero Point to Agra Kuberpur"
            >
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
                <text
                  x="85"
                  y="39"
                  textAnchor="middle"
                  className="fill-slate-300 font-mono text-[10px]"
                >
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
                    style={{
                      width: `${visM !== null ? Math.min((visM / maxBarM) * 100, 100) : 0}%`,
                    }}
                  />
                </div>
              </div>

              <div>
                <div className="mb-1 flex justify-between text-xs">
                  <span className="text-slate-400">Damp Model Stopping (t=2.5s, μ=0.35)</span>
                  <span className="font-mono font-semibold text-red-300">
                    {dampStopM !== null ? `${dampStopM.toFixed(2)} m` : "N/A"}
                  </span>
                </div>
                <div className="h-3 overflow-hidden rounded bg-graphite-800">
                  <div
                    className="h-full bg-red-600"
                    style={{
                      width: `${dampStopM !== null ? Math.min((dampStopM / maxBarM) * 100, 100) : 0}%`,
                    }}
                  />
                </div>
              </div>

              <div>
                <div className="mb-1 flex justify-between text-xs">
                  <span className="text-slate-400">Dry Reference (t=1.5s, μ=0.70)</span>
                  <span className="font-mono text-slate-300">
                    {dryStopM !== null ? `${dryStopM.toFixed(2)} m` : "N/A"}
                  </span>
                </div>
                <div className="h-3 overflow-hidden rounded bg-graphite-800">
                  <div
                    className="h-full bg-slate-500"
                    style={{
                      width: `${dryStopM !== null ? Math.min((dryStopM / maxBarM) * 100, 100) : 0}%`,
                    }}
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
            <div className="mb-4 flex items-center justify-between gap-2">
              <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-300">
                Trip Lifecycle & Dispatcher Controls
              </h2>
              {compatibleTrip && (
                <div className="flex items-center gap-2">
                  <span className="rounded border border-graphite-600 bg-graphite-800 px-2 py-0.5 font-mono text-xs text-slate-300">
                    {compatibleTrip.trip_id} · v{compatibleTrip.version}
                  </span>
                  <button
                    onClick={handleResetTrip}
                    disabled={busy}
                    className="rounded border border-graphite-600 bg-graphite-800 px-2 py-0.5 font-mono text-xs text-slate-300 hover:bg-graphite-700"
                  >
                    New Trip
                  </button>
                </div>
              )}
            </div>

            {!compatibleTrip ? (
              <div className="space-y-3">
                <button
                  onClick={() => void handleCreateTrip()}
                  disabled={busy || mode === "REPLAY"}
                  className="w-full rounded-lg border border-amber-600/70 bg-amber-950/60 px-4 py-2.5 text-sm font-medium text-amber-100 transition hover:bg-amber-900/60 disabled:opacity-40"
                >
                  {mode === "REPLAY"
                    ? "Historical Replay Unavailable"
                    : `Create ${mode} Trip (Noida → Agra, 75 km/h)`}
                </button>
                <div className="flex gap-2">
                  <input
                    type="text"
                    value={reopenId}
                    onChange={(e) => setReopenId(e.target.value)}
                    placeholder="Reopen persisted trip ID (e.g. trip-xxxx)"
                    className="flex-1 rounded border border-graphite-700 bg-graphite-950 px-3 py-1.5 font-mono text-xs text-slate-200 placeholder:text-slate-500"
                  />
                  <button
                    onClick={() => void handleReopenTrip()}
                    disabled={busy || !reopenId.trim()}
                    className="rounded border border-graphite-600 bg-graphite-800 px-3 py-1.5 font-mono text-xs text-slate-200 hover:bg-graphite-700 disabled:opacity-40"
                  >
                    Reopen
                  </button>
                </div>
              </div>
            ) : (
              <div className="space-y-4">
                <div className="flex flex-wrap items-center gap-2">
                  <span
                    className={`rounded border px-2.5 py-1 font-mono text-xs font-semibold ${decisionClasses(
                      compatibleTrip.decision,
                    )}`}
                  >
                    DECISION: {compatibleTrip.decision}
                  </span>
                  <span
                    className={`rounded border px-2.5 py-1 font-mono text-xs font-semibold ${riskClasses(
                      compatibleTrip.effective_risk ?? compatibleTrip.risk,
                    )}`}
                  >
                    RISK: {compatibleTrip.effective_risk ?? compatibleTrip.risk}
                  </span>
                  <span className="rounded border border-graphite-600 bg-graphite-800 px-2 py-1 font-mono text-[11px] text-slate-300">
                    EXPIRED: {compatibleTrip.evidence_expired ? "YES" : "NO"}
                    {compatibleTrip.evidence_age_minutes != null
                      ? ` (${compatibleTrip.evidence_age_minutes.toFixed(1)}m)`
                      : ""}
                  </span>
                  <span className="rounded border border-graphite-600 bg-graphite-800 px-2 py-1 font-mono text-[11px] text-slate-300">
                    REVIEW VALID: {compatibleTrip.review_valid ? "YES" : "NO"}
                  </span>
                  {compatibleTrip.risk_acknowledged && (
                    <span className="rounded border border-slate-600 bg-slate-800 px-2 py-1 font-mono text-xs text-slate-300">
                      ACK RECORDED (HAZARD REMAINS)
                    </span>
                  )}
                </div>

                <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
                  <button
                    onClick={() => void handleEvaluate()}
                    disabled={busy || compatibleTrip.decision === "CANCELLED"}
                    className="rounded border border-amber-600/60 bg-amber-950/50 px-3 py-2 text-xs font-medium text-amber-200 hover:bg-amber-900/50 disabled:opacity-40"
                  >
                    {compatibleTrip.mode === "LIVE" ? "Evaluate Live Feeds" : "Evaluate 40m Fog"}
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

                <div className="flex flex-wrap items-center gap-2 pt-1">
                  <button
                    onClick={() => void handleReplayLast()}
                    disabled={busy || !lastReplayable}
                    className="rounded border border-graphite-600 bg-graphite-950 px-2.5 py-1.5 font-mono text-[11px] text-slate-300 hover:bg-graphite-800 disabled:opacity-40"
                  >
                    Replay Last Request (Same Key)
                  </button>
                  {lastReceipt && (
                    <span className="rounded border border-graphite-700 bg-graphite-950 px-2 py-1 font-mono text-[11px] text-slate-300">
                      receipt: {lastReceipt.idempotency_key} · replayed=
                      <strong className={lastReceipt.replayed ? "text-emerald-300" : "text-slate-200"}>
                        {String(lastReceipt.replayed)}
                      </strong>
                    </span>
                  )}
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

        {/* Provenance Inspector (METAR + Open-Meteo) + Audit Timeline */}
        <section className="grid gap-6 lg:grid-cols-12">
          <div className="rounded-xl border border-graphite-700 bg-graphite-900 p-5 lg:col-span-6">
            <h2 className="mb-3 text-sm font-semibold uppercase tracking-wider text-slate-300">
              Weather Provenance Inspector (METAR + Open-Meteo)
            </h2>
            <div className="space-y-2 text-xs">
              {(activeAssessment?.observations ?? []).map((o) => (
                <div
                  key={`${o.station_icao}-${o.observed_at_utc}`}
                  className="rounded border border-graphite-700 bg-graphite-950 p-3"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-mono font-semibold text-slate-200">
                      METAR · {o.station_icao}
                    </span>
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

              {(activeAssessment?.forecasts ?? []).map((f) => (
                <div
                  key={`${f.waypoint_id}-${f.valid_at_utc}`}
                  className="rounded border border-graphite-700 bg-graphite-950 p-3"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-mono font-semibold text-slate-200">
                      OPEN-METEO · {f.waypoint_name}
                    </span>
                    <span className="rounded bg-graphite-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                      {f.provenance}
                    </span>
                  </div>
                  <div className="mt-1 font-mono text-slate-400">
                    vis={f.visibility_m !== null ? `${f.visibility_m.toFixed(0)} ${f.visibility_unit}` : "MISSING"}{" "}
                    · units_ok={f.units_validated ? "yes" : "no"} · freshness={f.freshness}
                  </div>
                </div>
              ))}

              {activeAssessment &&
                activeAssessment.observations.length === 0 &&
                activeAssessment.forecasts.length === 0 && (
                  <p className="text-slate-500">No observations or forecasts available for this mode.</p>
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
