import { useEffect, useRef, useState } from "react";
import { AlertTriangle, Ban, Check, Eye, Hand, Plus, ShieldAlert } from "lucide-react";
import {
  api,
  uidKey,
  type Assessment,
  type AuditEvent,
  type BenchmarkReport,
  type ConcurrencyDemoResult,
  type CorridorStatusResponse,
  type IdempotencyReceipt,
  type Mode,
  type PolicyOutcome,
  type TripRecord,
} from "./api";
import { CorridorMap } from "./components/CorridorMap";
import { DecisionHero } from "./components/DecisionHero";
import { FogGateLogo } from "./components/FogGateLogo";
import { InspectorTabs } from "./components/InspectorTabs";
import { StoppingDistanceChart } from "./components/StoppingDistanceChart";
import { formatFriendlyError, summarizeSourceWarnings, type FriendlyError } from "./errors";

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

export default function App() {
  const [mode, setMode] = useState<Mode>("SIMULATION");
  const [status, setStatus] = useState<CorridorStatusResponse | null>(null);
  const [benchmark, setBenchmark] = useState<BenchmarkReport | null>(null);
  const [loadingStatus, setLoadingStatus] = useState(false);
  const [trip, setTrip] = useState<TripRecord | null>(null);
  const [audit, setAudit] = useState<AuditEvent[]>([]);
  const [lastPolicy, setLastPolicy] = useState<PolicyOutcome | null>(null);
  const [lastReceipt, setLastReceipt] = useState<IdempotencyReceipt | null>(null);
  const [lastReplayable, setLastReplayable] = useState<ReplayableRequest | null>(null);
  const [reopenId, setReopenId] = useState("");
  const [friendlyError, setFriendlyError] = useState<FriendlyError | null>(null);
  const [raceResult, setRaceResult] = useState<ConcurrencyDemoResult | null>(null);
  const [busy, setBusy] = useState(false);

  const statusSeqRef = useRef(0);
  const modeRef = useRef<Mode>(mode);
  modeRef.current = mode;

  useEffect(() => {
    void (async () => {
      const res = await api.getBenchmark();
      if (res.ok) setBenchmark(res.data);
    })();
  }, []);

  const handleModeSwitch = (nextMode: Mode) => {
    if (nextMode === mode) return;
    modeRef.current = nextMode;
    setMode(nextMode);
    setStatus(null);
    setTrip(null);
    setAudit([]);
    setLastPolicy(null);
    setLastReceipt(null);
    setLastReplayable(null);
    setRaceResult(null);
    setFriendlyError(null);
  };

  useEffect(() => {
    const seq = ++statusSeqRef.current;
    const controller = new AbortController();
    setLoadingStatus(true);
    setFriendlyError(null);

    void (async () => {
      try {
        const res = await api.getCorridorStatus(mode, 75, controller.signal);
        if (seq !== statusSeqRef.current) return;
        setLoadingStatus(false);
        if (res.ok) {
          setStatus(res.data);
        } else {
          setFriendlyError(formatFriendlyError(res.error, res.status));
        }
      } catch (err) {
        if (seq !== statusSeqRef.current) return;
        setLoadingStatus(false);
        if (!(err instanceof DOMException && err.name === "AbortError")) {
          setFriendlyError({
            title: "Unable to reach FogGate backend",
            guidance:
              "Verify the local backend server and ExtendDB container are running. FogGate fails closed when authoritative state is unreachable.",
            technical: err instanceof Error ? err.message : String(err),
          });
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
    setFriendlyError(null);
  };

  const handleReopenTrip = async () => {
    const trimmed = reopenId.trim();
    if (!trimmed) return;
    setBusy(true);
    setFriendlyError(null);
    const [tripRes, auditRes] = await Promise.all([api.getTrip(trimmed), api.getAudit(trimmed)]);
    setBusy(false);
    if (!tripRes.ok) {
      setFriendlyError(formatFriendlyError(tripRes.error, tripRes.status));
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
    setFriendlyError(null);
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
      setFriendlyError(formatFriendlyError(res.error, res.status));
    }
  };

  const handleEvaluate = async () => {
    if (!trip || trip.mode === "REPLAY") return;
    const capturedMode = trip.mode;
    const scenario = capturedMode === "LIVE" ? "live" : "simulated_40m";
    const key = uidKey("eval");
    const expectedVersion = trip.version;
    setBusy(true);
    setFriendlyError(null);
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
      setFriendlyError(formatFriendlyError(res.error, res.status));
      if (res.status === 409) await reloadAuthoritativeTrip(trip.trip_id, capturedMode);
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
    setFriendlyError(null);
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
      setFriendlyError(formatFriendlyError(res.error, res.status));
      if (res.status === 409) await reloadAuthoritativeTrip(trip.trip_id, capturedMode);
    }
  };

  const handleReplayLast = async () => {
    if (!lastReplayable) return;
    const capturedMode = lastReplayable.mode;
    setBusy(true);
    setFriendlyError(null);
    const res =
      lastReplayable.kind === "create"
        ? await api.createTrip(capturedMode, 75, lastReplayable.idempotencyKey)
        : lastReplayable.kind === "evaluate"
          ? await api.evaluateTrip(
              lastReplayable.tripId,
              lastReplayable.expectedVersion,
              lastReplayable.scenario,
              lastReplayable.idempotencyKey,
            )
          : await api.decideTrip(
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
      setFriendlyError(formatFriendlyError(res.error, res.status));
    }
  };

  const handleConcurrencyDemo = async () => {
    if (!trip) return;
    const capturedMode = trip.mode;
    setBusy(true);
    setFriendlyError(null);
    const res = await api.runConcurrencyDemo(trip.trip_id, 20);
    if (modeRef.current !== capturedMode) return;
    setBusy(false);
    if (res.ok) {
      setRaceResult(res.data);
      await reloadAuthoritativeTrip(trip.trip_id, capturedMode);
    } else {
      setFriendlyError(formatFriendlyError(res.error, res.status));
      if (res.status === 409) await reloadAuthoritativeTrip(trip.trip_id, capturedMode);
    }
  };

  const compatibleTrip = trip && trip.mode === mode ? trip : null;
  const activeAssessment: Assessment | null =
    compatibleTrip?.last_assessment ?? status?.assessment ?? null;
  const sourceWarning = summarizeSourceWarnings(status?.source_failures ?? []);

  const handlePrimaryHeroAction = () => {
    if (!compatibleTrip) {
      void handleCreateTrip();
    } else if (!compatibleTrip.last_assessment || compatibleTrip.decision === "HELD") {
      void handleEvaluate();
    } else {
      void handleDecision("HOLD");
    }
  };

  return (
    <div className="min-h-screen bg-graphite-950 text-fg-text">
      {/* Top Navigation & Mode Identity */}
      <header className="border-b border-graphite-700 bg-graphite-900 px-4 py-3.5 sm:px-6">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <FogGateLogo className="h-9 w-9 shrink-0" />
            <div>
              <div className="flex items-center gap-2.5">
                <h1 className="text-lg font-bold tracking-tight text-fg-text">FogGate</h1>
                <span className="text-xs font-medium text-fg-muted">Corridor Intelligence</span>
              </div>
              <p className="text-[11px] text-fg-muted">
                When visibility drops, uncertainty must never become permission.
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div
              role="group"
              aria-label="Operating mode"
              className="inline-flex rounded-lg border border-graphite-700 bg-graphite-950 p-0.5"
            >
              {(["SIMULATION", "LIVE", "REPLAY"] as Mode[]).map((m) => (
                <button
                  key={m}
                  type="button"
                  onClick={() => handleModeSwitch(m)}
                  aria-pressed={mode === m}
                  className={`rounded-md px-3 py-1.5 font-mono text-xs font-semibold transition ${
                    mode === m
                      ? m === "SIMULATION"
                        ? "bg-amber-950/80 text-fg-amber"
                        : "bg-graphite-800 text-fg-text"
                      : "text-fg-muted hover:text-fg-text"
                  }`}
                >
                  {m === "REPLAY" ? "REPLAY (N/A)" : m}
                </button>
              ))}
            </div>

            {status && (
              <span
                className={`rounded-md border px-2.5 py-1.5 font-mono text-[11px] ${
                  status.storage_is_persistent
                    ? "border-fg-green/40 bg-emerald-950/30 text-fg-green"
                    : "border-fg-amber/40 bg-amber-950/30 text-fg-amber"
                }`}
              >
                {status.storage_is_persistent ? "PERSISTENT" : "IN-MEMORY"} ·{" "}
                {status.storage_backend}
              </span>
            )}

            {activeAssessment && (
              <span className="rounded-md border border-graphite-700 bg-graphite-800 px-2.5 py-1.5 font-mono text-[11px] text-fg-muted">
                {activeAssessment.connectivity} ·{" "}
                {compatibleTrip?.effective_freshness ?? activeAssessment.freshness}
              </span>
            )}
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl space-y-6 px-4 py-6 sm:px-6">
        {/* Explicit Mode & Warning Strips */}
        {mode === "SIMULATION" && (
          <div className="flex items-center gap-2.5 rounded-lg border border-fg-amber/40 bg-amber-950/25 px-4 py-2.5 text-xs text-fg-amber">
            <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>
              <strong>SIMULATED_TEST mode:</strong> Controlled 40 m dense-fog scenario for
              demonstration. Isolated from LIVE weather evidence.
            </span>
          </div>
        )}

        {mode === "REPLAY" && (
          <div className="rounded-lg border border-graphite-700 bg-graphite-900 px-4 py-2.5 text-xs text-fg-muted">
            <strong>Historical replay unavailable:</strong> Archived corridor replay fixtures are
            not loaded in this release. FogGate fails closed to INSUFFICIENT_EVIDENCE and never
            falls back to simulated data.
          </div>
        )}

        {sourceWarning && (
          <div
            role="status"
            className="rounded-lg border border-fg-amber/40 bg-amber-950/25 px-4 py-3 text-xs text-fg-amber"
          >
            <div className="font-medium">{sourceWarning.summary}</div>
            <details className="mt-1.5">
              <summary className="cursor-pointer font-mono text-[11px] text-fg-muted hover:text-fg-text">
                Expand technical source diagnostics ({sourceWarning.details.length})
              </summary>
              <ul className="mt-1.5 list-disc space-y-1 pl-4 font-mono text-[11px] text-fg-muted">
                {sourceWarning.details.map((d) => (
                  <li key={d}>{d}</li>
                ))}
              </ul>
            </details>
          </div>
        )}

        {friendlyError && (
          <div
            role="alert"
            className="rounded-lg border border-fg-red/50 bg-red-950/35 px-4 py-3 text-xs text-fg-red"
          >
            <div className="flex items-start gap-2.5">
              <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <div className="space-y-1">
                <div className="font-semibold text-fg-text">{friendlyError.title}</div>
                <p className="text-fg-red/90">{friendlyError.guidance}</p>
                <details className="pt-1">
                  <summary className="cursor-pointer font-mono text-[11px] text-fg-muted hover:text-fg-text">
                    Technical details
                  </summary>
                  <p className="mt-1 font-mono text-[11px] text-fg-muted">
                    {friendlyError.technical}
                  </p>
                </details>
              </div>
            </div>
          </div>
        )}

        {/* 1. Dominant First-Screen Decision Hero */}
        <DecisionHero
          mode={mode}
          loadingStatus={loadingStatus}
          busy={busy}
          assessment={activeAssessment}
          trip={compatibleTrip}
          lastPolicy={lastPolicy}
          onPrimaryAction={handlePrimaryHeroAction}
        />

        {/* 2. Dispatcher Action Strip (Shown when trip is active) */}
        {compatibleTrip && (
          <section
            aria-label="Dispatcher trip controls"
            className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-graphite-700 bg-graphite-900 px-5 py-3.5"
          >
            <div className="flex flex-wrap items-center gap-2 font-mono text-xs text-fg-muted">
              <span className="font-semibold text-fg-text">{compatibleTrip.trip_id}</span>
              <span>·</span>
              <span>v{compatibleTrip.version}</span>
              <span>·</span>
              <span>{compatibleTrip.departure_label}</span>
              {compatibleTrip.risk_acknowledged && (
                <span className="rounded border border-graphite-600 bg-graphite-800 px-2 py-0.5 text-[11px] text-fg-text">
                  Risk Acknowledged (Hazard Remains)
                </span>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => void handleEvaluate()}
                disabled={busy || compatibleTrip.decision === "CANCELLED"}
                className="inline-flex items-center gap-1.5 rounded-lg border border-fg-amber/50 bg-amber-950/40 px-3 py-1.5 text-xs font-semibold text-fg-amber hover:bg-amber-950/70 disabled:opacity-40"
              >
                <Eye className="h-3.5 w-3.5" aria-hidden="true" />
                {compatibleTrip.mode === "LIVE" ? "Evaluate Live" : "Evaluate 40m Fog"}
              </button>
              <button
                type="button"
                onClick={() => void handleDecision("HOLD")}
                disabled={busy || compatibleTrip.decision === "CANCELLED"}
                className="inline-flex items-center gap-1.5 rounded-lg border border-fg-red/50 bg-red-950/40 px-3 py-1.5 text-xs font-semibold text-fg-red hover:bg-red-950/70 disabled:opacity-40"
              >
                <Hand className="h-3.5 w-3.5" aria-hidden="true" />
                Hold
              </button>
              <button
                type="button"
                onClick={() => void handleDecision("REQUEST_REVIEW")}
                disabled={busy || compatibleTrip.decision === "CANCELLED"}
                title="Requires fresh, online, conflict-free evidence above stopping distance"
                className="inline-flex items-center gap-1.5 rounded-lg border border-graphite-600 bg-graphite-800 px-3 py-1.5 text-xs font-semibold text-fg-text hover:bg-graphite-700 disabled:opacity-40"
              >
                Request Review
              </button>
              <button
                type="button"
                onClick={() => void handleDecision("ACKNOWLEDGE_RISK")}
                disabled={busy || compatibleTrip.decision === "CANCELLED"}
                className="inline-flex items-center gap-1.5 rounded-lg border border-graphite-600 bg-graphite-800 px-3 py-1.5 text-xs font-medium text-fg-text hover:bg-graphite-700 disabled:opacity-40"
              >
                <Check className="h-3.5 w-3.5" aria-hidden="true" />
                Acknowledge Risk
              </button>
              <button
                type="button"
                onClick={() => void handleDecision("CANCEL")}
                disabled={busy || compatibleTrip.decision === "CANCELLED"}
                className="inline-flex items-center gap-1.5 rounded-lg border border-graphite-700 bg-graphite-950 px-3 py-1.5 text-xs font-medium text-fg-muted hover:text-fg-red disabled:opacity-40"
              >
                <Ban className="h-3.5 w-3.5" aria-hidden="true" />
                Cancel
              </button>
              <button
                type="button"
                onClick={handleResetTrip}
                disabled={busy}
                className="inline-flex items-center gap-1 rounded-lg border border-graphite-700 bg-graphite-950 px-2.5 py-1.5 text-xs text-fg-muted hover:text-fg-text"
              >
                <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                New
              </button>
            </div>
          </section>
        )}

        {/* 3. Asymmetric Corridor Map + Stopping-Distance Breakdown */}
        <section className="grid gap-6 lg:grid-cols-12">
          <div className="lg:col-span-7">
            <CorridorMap assessment={activeAssessment} />
          </div>
          <div className="lg:col-span-5">
            <StoppingDistanceChart
              assessment={activeAssessment}
              dampPhysics={status?.physics.damp ?? null}
              dryPhysics={status?.physics.dry ?? null}
            />
          </div>
        </section>

        {/* 4. Progressive-Disclosure Inspectors (Engineering, Evidence, Benchmark) */}
        <InspectorTabs
          assessment={activeAssessment}
          trip={compatibleTrip}
          audit={audit}
          lastPolicy={lastPolicy}
          lastReceipt={lastReceipt}
          raceResult={raceResult}
          benchmark={benchmark}
          busy={busy}
          canReplay={lastReplayable !== null}
          reopenId={reopenId}
          onReopenIdChange={setReopenId}
          onReopenTrip={() => void handleReopenTrip()}
          onReplayLast={() => void handleReplayLast()}
          onRunRace={() => void handleConcurrencyDemo()}
        />
      </main>
    </div>
  );
}
