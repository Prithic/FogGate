import { useEffect, useRef, useState } from "react";
import { ShieldAlert } from "lucide-react";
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
import { EngineeringView } from "./components/EngineeringView";
import { EvidenceView } from "./components/EvidenceView";
import { FogGateLogo } from "./components/FogGateLogo";
import { JourneyView } from "./components/JourneyView";
import { formatFriendlyError, summarizeSourceWarnings, type FriendlyError } from "./errors";

type WorkspaceTab = "journey" | "evidence" | "engineering";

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
  const [workspace, setWorkspace] = useState<WorkspaceTab>("journey");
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

  return (
    <div className="min-h-screen bg-graphite-950 text-fg-text">
      {/* Ultra-Minimal Concept A Hairline Top Bar */}
      <header className="sticky top-0 z-20 border-b border-graphite-800/90 bg-graphite-950/90 backdrop-blur-sm">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-6 py-3.5 sm:px-10">
          {/* Brand */}
          <div className="flex items-center gap-2.5">
            <FogGateLogo className="h-7 w-7 shrink-0" />
            <span className="text-base font-semibold tracking-tight text-fg-text">FogGate</span>
          </div>

          {/* 3 Quiet Workspace Links */}
          <nav aria-label="Primary workspaces" className="flex items-center gap-6">
            {(
              [
                { id: "journey", label: "Journey" },
                { id: "evidence", label: "Evidence" },
                { id: "engineering", label: "Engineering" },
              ] as const
            ).map((item) => {
              const active = workspace === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setWorkspace(item.id)}
                  aria-current={active ? "page" : undefined}
                  className={`relative py-1 text-sm font-medium transition ${
                    active ? "text-fg-text" : "text-fg-muted hover:text-fg-text"
                  }`}
                >
                  {item.label}
                  {active && (
                    <span
                      aria-hidden="true"
                      className="absolute inset-x-0 -bottom-[15px] h-0.5 bg-fg-text"
                    />
                  )}
                </button>
              );
            })}
          </nav>

          {/* Clean Mode Toggle (Historical Replay documented as unavailable) */}
          <div
            role="group"
            aria-label="Operating mode"
            className="inline-flex items-center rounded-lg border border-graphite-700 bg-graphite-900 p-0.5 text-xs"
          >
            {(["SIMULATION", "LIVE"] as Mode[]).map((m) => (
              <button
                key={m}
                type="button"
                onClick={() => handleModeSwitch(m)}
                aria-pressed={mode === m}
                className={`rounded-md px-3 py-1 font-medium transition ${
                  mode === m
                    ? "bg-graphite-800 text-fg-text"
                    : "text-fg-muted hover:text-fg-text"
                }`}
              >
                {m === "SIMULATION" ? "Simulation" : "Live"}
              </button>
            ))}
          </div>
        </div>
      </header>

      {/* Inline Plain-Language Alert / Source Warning Strip (Only when active) */}
      {(friendlyError || sourceWarning) && (
        <div className="border-b border-graphite-800 bg-graphite-900/70">
          <div className="mx-auto max-w-6xl space-y-2 px-6 py-3 sm:px-10">
            {friendlyError && (
              <div role="alert" className="flex items-start gap-2.5 text-xs text-fg-red">
                <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                <div>
                  <strong className="font-semibold text-fg-text">{friendlyError.title}.</strong>{" "}
                  <span className="text-fg-text/90">{friendlyError.guidance}</span>
                  <details className="mt-1">
                    <summary className="cursor-pointer font-mono text-[11px] text-fg-muted hover:text-fg-text">
                      Technical details
                    </summary>
                    <p className="mt-0.5 font-mono text-[11px] text-fg-muted">
                      {friendlyError.technical}
                    </p>
                  </details>
                </div>
              </div>
            )}
            {sourceWarning && (
              <div role="status" className="text-xs text-fg-amber">
                <span>{sourceWarning.summary}</span>
                <details className="mt-1">
                  <summary className="cursor-pointer font-mono text-[11px] text-fg-muted hover:text-fg-text">
                    Source diagnostics ({sourceWarning.details.length})
                  </summary>
                  <ul className="mt-1 list-disc space-y-0.5 pl-4 font-mono text-[11px] text-fg-muted">
                    {sourceWarning.details.map((d) => (
                      <li key={d}>{d}</li>
                    ))}
                  </ul>
                </details>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Active Workspace */}
      <main>
        {workspace === "journey" && (
          <JourneyView
            mode={mode}
            loadingStatus={loadingStatus}
            busy={busy}
            assessment={activeAssessment}
            trip={compatibleTrip}
            dampPhysics={status?.physics.damp ?? null}
            dryPhysics={status?.physics.dry ?? null}
            lastPolicy={lastPolicy}
            onCreateTrip={() => void handleCreateTrip()}
            onEvaluate={() => void handleEvaluate()}
            onDecision={(action) => void handleDecision(action)}
            onResetTrip={handleResetTrip}
          />
        )}

        {workspace === "evidence" && (
          <EvidenceView assessment={activeAssessment} benchmark={benchmark} />
        )}

        {workspace === "engineering" && (
          <EngineeringView
            trip={compatibleTrip}
            audit={audit}
            lastPolicy={lastPolicy}
            lastReceipt={lastReceipt}
            raceResult={raceResult}
            storageBackend={status?.storage_backend ?? "connecting"}
            storageIsPersistent={status?.storage_is_persistent ?? false}
            busy={busy}
            canReplay={lastReplayable !== null}
            reopenId={reopenId}
            onReopenIdChange={setReopenId}
            onReopenTrip={() => void handleReopenTrip()}
            onReplayLast={() => void handleReplayLast()}
            onRunRace={() => void handleConcurrencyDemo()}
          />
        )}
      </main>
    </div>
  );
}
