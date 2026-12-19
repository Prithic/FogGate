import { Activity, RefreshCw, RotateCcw } from "lucide-react";
import type {
  AuditEvent,
  ConcurrencyDemoResult,
  IdempotencyReceipt,
  PolicyOutcome,
  TripRecord,
} from "../api";

interface EngineeringViewProps {
  trip: TripRecord | null;
  audit: AuditEvent[];
  lastPolicy: PolicyOutcome | null;
  lastReceipt: IdempotencyReceipt | null;
  raceResult: ConcurrencyDemoResult | null;
  storageBackend: string;
  storageIsPersistent: boolean;
  busy: boolean;
  canReplay: boolean;
  reopenId: string;
  onReopenIdChange: (v: string) => void;
  onReopenTrip: () => void;
  onReplayLast: () => void;
  onRunRace: () => void;
}

export function EngineeringView({
  trip,
  audit,
  lastPolicy,
  lastReceipt,
  raceResult,
  storageBackend,
  storageIsPersistent,
  busy,
  canReplay,
  reopenId,
  onReopenIdChange,
  onReopenTrip,
  onReplayLast,
  onRunRace,
}: EngineeringViewProps) {
  // Build exact per-request outcome slots from ACTUAL observed backend counts (never hardcoded)
  const raceSlots: Array<"committed" | "conflict" | "unexpected"> = [];
  if (raceResult) {
    const committed = raceResult.outcomes.committed ?? 0;
    const conflicts =
      (raceResult.outcomes.conditional_conflict ?? 0) +
      (raceResult.outcomes.policy_denied_stale ?? 0);
    const unexpected = Object.entries(raceResult.outcomes)
      .filter(([k]) => !["committed", "conditional_conflict", "policy_denied_stale"].includes(k))
      .reduce((acc, [, v]) => acc + v, 0);
    for (let i = 0; i < committed; i++) raceSlots.push("committed");
    for (let i = 0; i < conflicts; i++) raceSlots.push("conflict");
    for (let i = 0; i < unexpected; i++) raceSlots.push("unexpected");
  }

  return (
    <div className="mx-auto max-w-5xl space-y-12 px-6 py-10 sm:px-10">
      {/* Header */}
      <div className="space-y-2 border-b border-graphite-800 pb-6">
        <div className="font-mono text-xs uppercase tracking-widest text-fg-muted">
          Authoritative Backend Inspector
        </div>
        <h2 className="text-2xl font-semibold tracking-tight text-fg-text sm:text-3xl">
          Cedar Policy &amp; AWS ExtendDB 1.0 Ledger
        </h2>
        <p className="text-sm text-fg-muted">
          Storage:{" "}
          <span
            className={`font-mono ${storageIsPersistent ? "text-fg-green" : "text-fg-amber"}`}
          >
            {storageBackend} ({storageIsPersistent ? "persistent SQLite" : "in-memory test double"})
          </span>
          {trip && (
            <>
              {" "}
              · Active trip <span className="font-mono text-fg-text">{trip.trip_id}</span> (v
              {trip.version}, {trip.decision})
            </>
          )}
        </p>
      </div>

      {/* 1. Cedar Policy Authorization */}
      <section aria-label="Cedar policy decision" className="space-y-4 border-b border-graphite-800 pb-10">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h3 className="text-base font-semibold text-fg-text">Cedar Policy Evaluation</h3>
          {lastPolicy && (
            <span
              className={`font-mono text-xs font-semibold ${
                lastPolicy.allowed ? "text-fg-green" : "text-fg-red"
              }`}
            >
              {lastPolicy.decision} · {lastPolicy.implementation}
            </span>
          )}
        </div>
        {lastPolicy ? (
          <div className="space-y-3">
            <p className="max-w-3xl text-sm leading-relaxed text-fg-text">
              {lastPolicy.explanation}
            </p>
            <div className="flex flex-wrap gap-6 font-mono text-xs text-fg-muted">
              <span>
                Determining policies:{" "}
                <strong className="text-fg-text">
                  {lastPolicy.determining_policies.length > 0
                    ? lastPolicy.determining_policies.join(", ")
                    : "[] (default deny)"}
                </strong>
              </span>
              <span>Policy set: {lastPolicy.policy_version}</span>
            </div>
          </div>
        ) : (
          <p className="text-sm text-fg-muted">
            Run an evaluation or dispatcher decision on the Journey screen to inspect live Cedar
            authorization outcomes and determining policy IDs.
          </p>
        )}
      </section>

      {/* 2. 20-Thread Transactional Concurrency & Durable Idempotency */}
      <section aria-label="Transactional concurrency and idempotency" className="space-y-6 border-b border-graphite-800 pb-10">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h3 className="text-base font-semibold text-fg-text">
              20-Thread Conditional Transaction Race &amp; Replay
            </h3>
            <p className="mt-1 text-xs text-fg-muted">
              Fires 20 barrier-synchronized competing writes against the active version to verify
              optimistic concurrency control and atomic rollback.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              onClick={onRunRace}
              disabled={busy || !trip}
              className="inline-flex items-center gap-2 rounded-lg bg-fg-text px-4 py-2 text-xs font-semibold text-graphite-950 transition hover:bg-white disabled:cursor-not-allowed disabled:opacity-40"
            >
              <Activity className="h-3.5 w-3.5" aria-hidden="true" />
              Run 20-Thread Race
            </button>
            <button
              type="button"
              onClick={onReplayLast}
              disabled={busy || !canReplay}
              className="inline-flex items-center gap-2 rounded-lg border border-graphite-700 px-3.5 py-2 text-xs font-medium text-fg-text transition hover:border-graphite-600 hover:bg-graphite-900 disabled:cursor-not-allowed disabled:opacity-40"
            >
              <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
              Replay Last Request
            </button>
          </div>
        </div>

        {/* Observed 20-request slot visualizer */}
        {raceResult && (
          <div className="space-y-4 pt-2">
            <div className="grid grid-cols-10 gap-2 sm:grid-cols-[repeat(20,minmax(0,1fr))]">
              {raceSlots.map((slot, idx) => (
                <div
                  key={idx}
                  title={`Writer #${idx + 1}: ${slot}`}
                  className={`h-7 rounded transition-all ${
                    slot === "committed"
                      ? "bg-fg-green"
                      : slot === "conflict"
                        ? "bg-fg-amber/35 ring-1 ring-inset ring-fg-amber/60"
                        : "bg-fg-red"
                  }`}
                />
              ))}
            </div>
            <div className="flex flex-wrap items-baseline gap-8 font-mono tabular-nums">
              <div>
                <span className="text-2xl font-bold text-fg-green">
                  {raceResult.outcomes.committed ?? 0}
                </span>
                <span className="ml-2 text-xs text-fg-muted">committed</span>
              </div>
              <div>
                <span className="text-2xl font-bold text-fg-amber">
                  {(raceResult.outcomes.conditional_conflict ?? 0) +
                    (raceResult.outcomes.policy_denied_stale ?? 0)}
                </span>
                <span className="ml-2 text-xs text-fg-muted">conditional conflicts / stale</span>
              </div>
              <div>
                <span className="text-2xl font-bold text-fg-text">
                  {Object.entries(raceResult.outcomes)
                    .filter(
                      ([k]) =>
                        !["committed", "conditional_conflict", "policy_denied_stale"].includes(k),
                    )
                    .reduce((acc, [, v]) => acc + v, 0)}
                </span>
                <span className="ml-2 text-xs text-fg-muted">unexpected errors</span>
              </div>
              <div className="text-xs text-fg-muted">
                v{raceResult.target_version} → v{raceResult.final_version} · {raceResult.note}
              </div>
            </div>
          </div>
        )}

        {/* Idempotency receipt */}
        {lastReceipt && (
          <div className="flex flex-wrap items-center gap-4 border-t border-graphite-800/80 pt-4 font-mono text-xs text-fg-muted">
            <span>Last receipt:</span>
            <span className="text-fg-text">{lastReceipt.idempotency_key}</span>
            <span>v{lastReceipt.resulting_version}</span>
            <span className={lastReceipt.replayed ? "font-semibold text-fg-green" : "text-fg-text"}>
              replayed={String(lastReceipt.replayed)}
            </span>
          </div>
        )}

        {/* Reopen Persisted Trip by ID */}
        <div className="flex max-w-md items-center gap-2 pt-2">
          <label htmlFor="eng-reopen-id" className="sr-only">
            Reopen persisted trip ID
          </label>
          <input
            id="eng-reopen-id"
            type="text"
            value={reopenId}
            onChange={(e) => onReopenIdChange(e.target.value)}
            placeholder="Reopen persisted trip ID (e.g. trip-xxxx)"
            className="flex-1 rounded-lg border border-graphite-700 bg-graphite-900 px-3 py-2 font-mono text-xs text-fg-text placeholder:text-fg-muted/60"
          />
          <button
            type="button"
            onClick={onReopenTrip}
            disabled={busy || !reopenId.trim()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-graphite-700 px-3.5 py-2 font-mono text-xs text-fg-text hover:bg-graphite-900 disabled:opacity-40"
          >
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
            Reopen
          </button>
        </div>
      </section>

      {/* 3. Append-Only Committed Audit Timeline */}
      <section aria-label="Committed audit timeline" className="space-y-4">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h3 className="text-base font-semibold text-fg-text">
            Committed Audit History ({audit.length})
          </h3>
          <span className="text-xs text-fg-muted">
            Append-only · Rejected requests are never written to the audit log
          </span>
        </div>

        {audit.length > 0 ? (
          <div className="divide-y divide-graphite-800 border-t border-graphite-800">
            {[...audit].reverse().map((ev) => (
              <div
                key={ev.event_id}
                className="flex flex-col gap-1.5 py-3.5 sm:flex-row sm:items-baseline sm:justify-between"
              >
                <div className="space-y-0.5">
                  <div className="flex flex-wrap items-center gap-2.5 font-mono text-xs">
                    <span className="font-semibold text-fg-text">v{ev.version}</span>
                    <span className="text-fg-text">{ev.action}</span>
                    <span className="text-fg-muted">
                      {ev.decision_before ?? "∅"} → {ev.decision_after}
                    </span>
                    <span className="text-fg-green">{ev.policy_decision}</span>
                  </div>
                  <div className="font-mono text-[11px] text-fg-muted">
                    {ev.principal} · idem={ev.idempotency_key} · sha256={ev.payload_hash.slice(0, 12)}…
                  </div>
                </div>
                <div className="font-mono text-[11px] text-fg-muted">
                  {ev.created_at_utc.replace("T", " ").slice(0, 19)} UTC
                </div>
              </div>
            ))}
          </div>
        ) : (
          <p className="text-sm text-fg-muted">
            No committed transitions yet. Start a trip assessment on the Journey view or reopen a
            persisted trip ID above.
          </p>
        )}
      </section>
    </div>
  );
}
