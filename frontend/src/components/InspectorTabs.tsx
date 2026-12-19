import { useState } from "react";
import {
  Activity,
  BarChart3,
  CheckCircle2,
  Database,
  History,
  Lock,
  Radio,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
} from "lucide-react";
import type {
  Assessment,
  AuditEvent,
  BenchmarkReport,
  ConcurrencyDemoResult,
  IdempotencyReceipt,
  PolicyOutcome,
  TripRecord,
} from "../api";

interface InspectorTabsProps {
  assessment: Assessment | null;
  trip: TripRecord | null;
  audit: AuditEvent[];
  lastPolicy: PolicyOutcome | null;
  lastReceipt: IdempotencyReceipt | null;
  raceResult: ConcurrencyDemoResult | null;
  benchmark: BenchmarkReport | null;
  busy: boolean;
  canReplay: boolean;
  reopenId: string;
  onReopenIdChange: (v: string) => void;
  onReopenTrip: () => void;
  onReplayLast: () => void;
  onRunRace: () => void;
}

type TabKey = "evidence" | "engineering" | "benchmark";

export function InspectorTabs({
  assessment,
  trip,
  audit,
  lastPolicy,
  lastReceipt,
  raceResult,
  benchmark,
  busy,
  canReplay,
  reopenId,
  onReopenIdChange,
  onReopenTrip,
  onReplayLast,
  onRunRace,
}: InspectorTabsProps) {
  const [tab, setTab] = useState<TabKey>("engineering");

  const tabs: { id: TabKey; label: string; icon: typeof Radio; count?: number }[] = [
    {
      id: "engineering",
      label: "Engineering & Ledger",
      icon: Lock,
      count: audit.length,
    },
    {
      id: "evidence",
      label: "Evidence Provenance",
      icon: Radio,
      count: (assessment?.observations.length ?? 0) + (assessment?.forecasts.length ?? 0),
    },
    {
      id: "benchmark",
      label: "METAR vs. Model Benchmark",
      icon: BarChart3,
      count: benchmark?.matched_exact_samples,
    },
  ];

  return (
    <section
      aria-label="Detailed Evidence, Engineering, and Benchmark Inspectors"
      className="rounded-xl border border-graphite-700 bg-graphite-900"
    >
      <h2 className="sr-only">Evidence, Engineering, and Benchmark Inspectors</h2>
      {/* Tab Bar */}
      <div
        role="tablist"
        aria-label="Inspector sections"
        className="flex flex-wrap gap-1 border-b border-graphite-700 px-4 pt-3"
      >
        {tabs.map((t) => {
          const Icon = t.icon;
          const active = tab === t.id;
          return (
            <button
              key={t.id}
              role="tab"
              type="button"
              aria-selected={active}
              onClick={() => setTab(t.id)}
              className={`inline-flex items-center gap-2 rounded-t-lg border-b-2 px-3.5 py-2.5 text-xs font-semibold transition ${
                active
                  ? "border-fg-amber bg-graphite-800/80 text-fg-text"
                  : "border-transparent text-fg-muted hover:text-fg-text"
              }`}
            >
              <Icon className="h-3.5 w-3.5" aria-hidden="true" />
              {t.label}
              {t.count !== undefined && (
                <span className="rounded bg-graphite-950 px-1.5 py-0.5 font-mono text-[10px] text-fg-muted">
                  {t.count}
                </span>
              )}
            </button>
          );
        })}
      </div>

      <div className="p-5">
        {/* TAB 1: ENGINEERING & LEDGER */}
        {tab === "engineering" && (
          <div className="grid gap-6 lg:grid-cols-12">
            {/* Left: Cedar Policy + 20-Thread Race + Replay/Reopen */}
            <div className="space-y-5 lg:col-span-6">
              {/* Cedar Policy Decision */}
              <div className="rounded-lg border border-graphite-700 bg-graphite-950 p-4">
                <div className="mb-2.5 flex items-center justify-between">
                  <h3 className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-fg-muted">
                    <Lock className="h-3.5 w-3.5" aria-hidden="true" />
                    Cedar Policy Authorization
                  </h3>
                  {lastPolicy && (
                    <span
                      className={`rounded border px-2 py-0.5 font-mono text-[11px] font-semibold ${
                        lastPolicy.allowed
                          ? "border-fg-green/40 bg-emerald-950/40 text-fg-green"
                          : "border-fg-red/40 bg-red-950/50 text-fg-red"
                      }`}
                    >
                      {lastPolicy.decision}
                    </span>
                  )}
                </div>
                {lastPolicy ? (
                  <div className="space-y-2 text-xs">
                    <p className="text-fg-text">{lastPolicy.explanation}</p>
                    <div className="flex flex-wrap gap-3 font-mono text-[11px] text-fg-muted">
                      <span>engine: {lastPolicy.implementation}</span>
                      <span>
                        policies:{" "}
                        {lastPolicy.determining_policies.length > 0
                          ? lastPolicy.determining_policies.join(", ")
                          : "[] (default deny)"}
                      </span>
                    </div>
                  </div>
                ) : (
                  <p className="text-xs text-fg-muted">
                    Execute an evaluation or dispatcher action to inspect live Cedar policy
                    decisions and determining policy IDs.
                  </p>
                )}
              </div>

              {/* ExtendDB 20-Thread Concurrency Race & Idempotency */}
              <div className="rounded-lg border border-graphite-700 bg-graphite-950 p-4">
                <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                  <h3 className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-fg-muted">
                    <Database className="h-3.5 w-3.5" aria-hidden="true" />
                    ExtendDB Transactional Proofs
                  </h3>
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      onClick={onRunRace}
                      disabled={busy || !trip}
                      className="inline-flex items-center gap-1.5 rounded border border-graphite-600 bg-graphite-800 px-2.5 py-1 text-xs font-medium text-fg-text hover:bg-graphite-700 disabled:opacity-40"
                    >
                      <Activity className="h-3.5 w-3.5" aria-hidden="true" />
                      Run 20-Thread Race
                    </button>
                    <button
                      type="button"
                      onClick={onReplayLast}
                      disabled={busy || !canReplay}
                      className="inline-flex items-center gap-1.5 rounded border border-graphite-600 bg-graphite-800 px-2.5 py-1 text-xs font-medium text-fg-text hover:bg-graphite-700 disabled:opacity-40"
                    >
                      <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                      Replay Last Request
                    </button>
                  </div>
                </div>

                {lastReceipt && (
                  <div className="mb-3 flex flex-wrap items-center gap-2 rounded border border-graphite-700 bg-graphite-900 px-3 py-2 font-mono text-[11px] text-fg-muted">
                    <span>key={lastReceipt.idempotency_key}</span>
                    <span>·</span>
                    <span>v{lastReceipt.resulting_version}</span>
                    <span>·</span>
                    <span
                      className={
                        lastReceipt.replayed ? "font-semibold text-fg-green" : "text-fg-text"
                      }
                    >
                      replayed={String(lastReceipt.replayed)}
                    </span>
                  </div>
                )}

                {raceResult ? (
                  <div className="space-y-2.5 text-xs">
                    <div className="flex items-center justify-between font-mono text-[11px]">
                      <span className="text-fg-text">
                        Race v{raceResult.target_version} → v{raceResult.final_version} (
                        {raceResult.threads} threads)
                      </span>
                      <span className="text-fg-green">{raceResult.storage_backend}</span>
                    </div>
                    <div className="grid grid-cols-3 gap-2 font-mono text-center">
                      <div className="rounded border border-fg-green/40 bg-emerald-950/30 p-2">
                        <div className="text-lg font-bold tabular-nums text-fg-green">
                          {raceResult.outcomes.committed ?? 0}
                        </div>
                        <div className="text-[10px] text-fg-muted">Committed</div>
                      </div>
                      <div className="rounded border border-fg-amber/40 bg-amber-950/30 p-2">
                        <div className="text-lg font-bold tabular-nums text-fg-amber">
                          {(raceResult.outcomes.conditional_conflict ?? 0) +
                            (raceResult.outcomes.policy_denied_stale ?? 0)}
                        </div>
                        <div className="text-[10px] text-fg-muted">Rejected (Stale)</div>
                      </div>
                      <div className="rounded border border-graphite-700 bg-graphite-900 p-2">
                        <div className="text-lg font-bold tabular-nums text-fg-text">
                          {Object.entries(raceResult.outcomes)
                            .filter(
                              ([k]) =>
                                !["committed", "conditional_conflict", "policy_denied_stale"].includes(
                                  k,
                                ),
                            )
                            .reduce((acc, [, v]) => acc + v, 0)}
                        </div>
                        <div className="text-[10px] text-fg-muted">Unexpected</div>
                      </div>
                    </div>
                    <p className="text-[11px] text-fg-muted">{raceResult.note}</p>
                  </div>
                ) : (
                  <p className="text-xs text-fg-muted">
                    Create a trip, then launch 20 synchronized writers against the active ledger to
                    verify conditional version enforcement.
                  </p>
                )}

                {/* Reopen Persisted Trip by ID */}
                <div className="mt-4 flex gap-2 border-t border-graphite-700 pt-3">
                  <label htmlFor="reopen-trip-input" className="sr-only">
                    Reopen persisted trip ID
                  </label>
                  <input
                    id="reopen-trip-input"
                    type="text"
                    value={reopenId}
                    onChange={(e) => onReopenIdChange(e.target.value)}
                    placeholder="Reopen persisted trip ID (e.g. trip-xxxx)"
                    className="flex-1 rounded border border-graphite-700 bg-graphite-900 px-3 py-1.5 font-mono text-xs text-fg-text placeholder:text-fg-muted/60"
                  />
                  <button
                    type="button"
                    onClick={onReopenTrip}
                    disabled={busy || !reopenId.trim()}
                    className="inline-flex items-center gap-1.5 rounded border border-graphite-600 bg-graphite-800 px-3 py-1.5 font-mono text-xs text-fg-text hover:bg-graphite-700 disabled:opacity-40"
                  >
                    <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                    Reopen
                  </button>
                </div>
              </div>
            </div>

            {/* Right: Transactional Audit Timeline */}
            <div className="rounded-lg border border-graphite-700 bg-graphite-950 p-4 lg:col-span-6">
              <div className="mb-3 flex items-center justify-between">
                <h3 className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-fg-muted">
                  <History className="h-3.5 w-3.5" aria-hidden="true" />
                  Committed Audit Timeline ({audit.length})
                </h3>
                <span className="font-mono text-[10px] text-fg-muted">
                  Append-only · Rejected actions are not persisted
                </span>
              </div>
              <div className="max-h-80 space-y-2.5 overflow-y-auto pr-1 text-xs">
                {[...audit].reverse().map((ev) => (
                  <div
                    key={ev.event_id}
                    className="rounded-lg border border-graphite-700 bg-graphite-900 p-3"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono font-semibold text-fg-text">
                        v{ev.version} · {ev.action}
                      </span>
                      <span className="rounded bg-graphite-800 px-1.5 py-0.5 font-mono text-[10px] text-fg-green">
                        {ev.policy_decision}
                      </span>
                    </div>
                    <div className="mt-1 font-mono text-[11px] text-fg-muted">
                      {ev.decision_before ?? "∅"} → <strong className="text-fg-text">{ev.decision_after}</strong>{" "}
                      · {ev.principal}
                    </div>
                    <div className="mt-1 truncate font-mono text-[10px] text-fg-muted/80">
                      idem={ev.idempotency_key} · sha256={ev.payload_hash.slice(0, 12)}…
                    </div>
                  </div>
                ))}
                {audit.length === 0 && (
                  <p className="text-fg-muted">
                    No committed audit events yet. Start a trip assessment or reopen a persisted trip
                    ID.
                  </p>
                )}
              </div>
            </div>
          </div>
        )}

        {/* TAB 2: EVIDENCE PROVENANCE */}
        {tab === "evidence" && (
          <div className="space-y-4">
            {assessment?.sources_conflict && (
              <div className="flex items-start gap-2.5 rounded-lg border border-fg-amber/40 bg-amber-950/30 p-3 text-xs text-fg-amber">
                <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                <div>
                  <strong>Source disagreement detected:</strong>{" "}
                  {assessment.conflict_details.join(" · ")}
                </div>
              </div>
            )}

            <div className="grid gap-4 lg:grid-cols-2">
              <div className="space-y-2.5">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-fg-muted">
                  Airport METAR Observations (Proxy — Not Highway Ground Truth)
                </h3>
                {(assessment?.observations ?? []).map((o) => (
                  <div
                    key={`${o.station_icao}-${o.observed_at_utc}`}
                    className="rounded-lg border border-graphite-700 bg-graphite-950 p-3 text-xs"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono font-semibold text-fg-text">{o.station_icao}</span>
                      <span className="rounded bg-graphite-800 px-2 py-0.5 font-mono text-[10px] text-fg-amber">
                        {o.provenance}
                      </span>
                    </div>
                    <div className="mt-1.5 font-mono text-[11px] text-fg-muted">
                      vis={o.effective_visibility_m ?? "MISSING"} m ({o.visibility_qualifier}) ·
                      age={o.age_minutes.toFixed(1)} min · {o.distance_to_nearest_waypoint_km.toFixed(1)} km
                      to {o.nearest_waypoint_id}
                    </div>
                    {o.flags.length > 0 && (
                      <div className="mt-1 text-[11px] text-fg-amber">{o.flags.join(" · ")}</div>
                    )}
                  </div>
                ))}
                {(!assessment || assessment.observations.length === 0) && (
                  <p className="text-xs text-fg-muted">No METAR observations available.</p>
                )}
              </div>

              <div className="space-y-2.5">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-fg-muted">
                  Open-Meteo Corridor Waypoints (Gridded NWP Estimates)
                </h3>
                {(assessment?.forecasts ?? []).map((f) => (
                  <div
                    key={`${f.waypoint_id}-${f.valid_at_utc}`}
                    className="rounded-lg border border-graphite-700 bg-graphite-950 p-3 text-xs"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono font-semibold text-fg-text">
                        {f.waypoint_name}
                      </span>
                      <span className="rounded bg-graphite-800 px-2 py-0.5 font-mono text-[10px] text-fg-muted">
                        {f.provenance}
                      </span>
                    </div>
                    <div className="mt-1.5 font-mono text-[11px] text-fg-muted">
                      vis={f.visibility_m !== null ? `${f.visibility_m.toFixed(0)} ${f.visibility_unit}` : "MISSING"}{" "}
                      · freshness={f.freshness} · units_validated={f.units_validated ? "yes" : "no"}
                    </div>
                  </div>
                ))}
                {(!assessment || assessment.forecasts.length === 0) && (
                  <p className="text-xs text-fg-muted">No corridor forecast waypoints available.</p>
                )}
              </div>
            </div>
          </div>
        )}

        {/* TAB 3: MATCHED BENCHMARK & VALIDATION */}
        {tab === "benchmark" && (
          <div>
            {benchmark ? (
              <div className="space-y-4">
                <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                  <div className="rounded-lg border border-graphite-700 bg-graphite-950 p-3.5">
                    <div className="text-[11px] uppercase tracking-wider text-fg-muted">
                      Matched Real Samples
                    </div>
                    <div className="mt-1 font-mono text-2xl font-bold tabular-nums text-fg-text">
                      {benchmark.matched_exact_samples}
                    </div>
                    <div className="mt-0.5 font-mono text-[11px] text-fg-muted">
                      VIDP: {benchmark.station_sample_counts.VIDP ?? 0} · VIAG:{" "}
                      {benchmark.station_sample_counts.VIAG ?? 0}
                    </div>
                  </div>

                  <div className="rounded-lg border border-graphite-700 bg-graphite-950 p-3.5">
                    <div className="text-[11px] uppercase tracking-wider text-fg-muted">
                      Mean Absolute Error
                    </div>
                    <div className="mt-1 font-mono text-2xl font-bold tabular-nums text-fg-amber">
                      {benchmark.mean_absolute_error_m !== null
                        ? `${benchmark.mean_absolute_error_m.toFixed(0)} m`
                        : "N/A"}
                    </div>
                    <div className="mt-0.5 font-mono text-[11px] text-fg-muted">
                      Median AE: {benchmark.median_absolute_error_m?.toFixed(0) ?? "N/A"} m
                    </div>
                  </div>

                  <div className="rounded-lg border border-graphite-700 bg-graphite-950 p-3.5">
                    <div className="text-[11px] uppercase tracking-wider text-fg-muted">
                      Signed Bias (Model − Obs)
                    </div>
                    <div className="mt-1 font-mono text-2xl font-bold tabular-nums text-fg-red">
                      {benchmark.signed_bias_model_minus_obs_m !== null
                        ? `+${benchmark.signed_bias_model_minus_obs_m.toFixed(0)} m`
                        : "N/A"}
                    </div>
                    <div className="mt-0.5 text-[11px] text-fg-muted">
                      Model consistently overestimated visibility
                    </div>
                  </div>

                  <div className="rounded-lg border border-graphite-700 bg-graphite-950 p-3.5">
                    <div className="text-[11px] uppercase tracking-wider text-fg-muted">
                      Low-Vis Threshold Misses
                    </div>
                    <div className="mt-1 font-mono text-2xl font-bold tabular-nums text-fg-red">
                      {benchmark.low_visibility_threshold_disagreements.below_500m?.obs_below_model_above ??
                        0}{" "}
                      /{" "}
                      {benchmark.low_visibility_threshold_disagreements.below_1000m?.obs_below_model_above ??
                        0}
                    </div>
                    <div className="mt-0.5 text-[11px] text-fg-muted">
                      &lt;500m / &lt;1000m missed by NWP model
                    </div>
                  </div>
                </div>

                <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-graphite-700 bg-graphite-950 px-4 py-3 text-xs text-fg-muted">
                  <span className="inline-flex min-w-0 flex-wrap items-center gap-2">
                    <CheckCircle2 className="h-4 w-4 shrink-0 text-fg-green" aria-hidden="true" />
                    <span>
                      CSV rows persisted at{" "}
                      <code className="break-all text-fg-text">{benchmark.rows_csv}</code> ·
                      independent recalculation verified:{" "}
                      <strong className="text-fg-green">
                        {String(benchmark.independent_csv_recalculation_verified)}
                      </strong>
                    </span>
                  </span>
                  <span className="font-mono text-[11px]">
                    Matching: {benchmark.timestamp_matching_method}
                  </span>
                </div>

                <ul className="list-disc space-y-1 pl-5 text-xs text-fg-muted">
                  {benchmark.limitations.map((lim) => (
                    <li key={lim}>{lim}</li>
                  ))}
                </ul>
              </div>
            ) : (
              <p className="text-xs text-fg-muted">
                Benchmark artifact not loaded. Run <code>python scripts/benchmark.py</code> to
                generate matched METAR-vs-Open-Meteo evidence.
              </p>
            )}
          </div>
        )}
      </div>
    </section>
  );
}
