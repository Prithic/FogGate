import { CheckCircle2, ShieldAlert } from "lucide-react";
import type { Assessment, BenchmarkReport } from "../api";
import { CorridorMap } from "./CorridorMap";

interface EvidenceViewProps {
  assessment: Assessment | null;
  benchmark: BenchmarkReport | null;
}

export function EvidenceView({ assessment, benchmark }: EvidenceViewProps) {
  const below500 = benchmark?.low_visibility_threshold_disagreements.below_500m;
  const below1000 = benchmark?.low_visibility_threshold_disagreements.below_1000m;

  return (
    <div className="mx-auto max-w-6xl space-y-12 px-6 py-10 sm:px-10">
      {/* Header */}
      <div className="space-y-2 border-b border-graphite-800 pb-6">
        <div className="font-mono text-xs uppercase tracking-widest text-fg-muted">
          Corridor Weather &amp; Validation
        </div>
        <h2 className="text-2xl font-semibold tracking-tight text-fg-text sm:text-3xl">
          Geographic Coverage, Provenance &amp; Model Bias
        </h2>
        <p className="max-w-3xl text-sm text-fg-muted">
          Airport METAR stations (VIDP, VIAG) are regional proxies, not direct expressway
          measurements. Open-Meteo provides gridded NWP estimates across four corridor waypoints.
        </p>
      </div>

      {/* 1. Map-First Corridor Schematic (Concept B principles, 100% offline local SVG) */}
      <section aria-label="Corridor geographic schematic">
        <CorridorMap assessment={assessment} />
      </section>

      {/* 2. Source Disagreement Callout (if active) */}
      {assessment?.sources_conflict && (
        <div className="flex items-start gap-3 border-l-2 border-fg-amber pl-4 text-sm text-fg-amber">
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <div>
            <strong className="font-semibold">Source disagreement detected:</strong>{" "}
            <span className="text-fg-text">{assessment.conflict_details.join(" · ")}</span>
          </div>
        </div>
      )}

      {/* 3. Borderless Two-Column Evidence Ledger (METAR vs Open-Meteo) */}
      <section
        aria-label="Active weather evidence records"
        className="grid gap-10 border-t border-graphite-800 pt-10 lg:grid-cols-2"
      >
        {/* METAR Observations */}
        <div className="space-y-4">
          <div>
            <h3 className="text-base font-semibold text-fg-text">Airport METAR Observations</h3>
            <p className="text-xs text-fg-muted">
              Prevailing visibility only (RVR, BECMG/TEMPO trends, and RMK excluded)
            </p>
          </div>
          <div className="divide-y divide-graphite-800 border-t border-graphite-800">
            {(assessment?.observations ?? []).map((o) => (
              <div key={`${o.station_icao}-${o.observed_at_utc}`} className="py-3.5 text-xs">
                <div className="flex items-baseline justify-between gap-2">
                  <span className="font-mono text-sm font-semibold text-fg-text">
                    {o.station_icao}
                  </span>
                  <span className="font-mono text-[11px] text-fg-amber">{o.provenance}</span>
                </div>
                <div className="mt-1.5 flex flex-wrap gap-x-4 gap-y-1 font-mono text-[11px] tabular-nums text-fg-muted">
                  <span className="text-fg-text">
                    {o.effective_visibility_m !== null
                      ? `${o.effective_visibility_m.toFixed(0)} m`
                      : "MISSING"}{" "}
                    ({o.visibility_qualifier})
                  </span>
                  <span>Age {o.age_minutes.toFixed(1)} min</span>
                  <span>
                    {o.distance_to_nearest_waypoint_km.toFixed(1)} km to {o.nearest_waypoint_id}
                  </span>
                </div>
                <div className="mt-1 font-mono text-[10px] text-fg-muted/80">
                  Observed: {o.observed_at_utc.replace("T", " ").slice(0, 19)} UTC
                  {o.retrieved_at_utc && (
                    <> · Retrieved: {o.retrieved_at_utc.replace("T", " ").slice(0, 19)} UTC</>
                  )}
                </div>
                {o.flags.length > 0 && (
                  <div className="mt-1 text-[11px] text-fg-amber">{o.flags.join(" · ")}</div>
                )}
              </div>
            ))}
            {(!assessment || assessment.observations.length === 0) && (
              <p className="py-4 text-sm text-fg-muted">
                No airport METAR observations loaded for this mode.
              </p>
            )}
          </div>
        </div>

        {/* Open-Meteo 4-Waypoint Forecasts */}
        <div className="space-y-4">
          <div>
            <h3 className="text-base font-semibold text-fg-text">
              Open-Meteo Corridor Waypoints ({assessment?.covered_forecast_waypoints.length ?? 0}/4)
            </h3>
            <p className="text-xs text-fg-muted">
              Gridded NWP visibility estimates; all 4 waypoints required for lower-risk review
            </p>
          </div>
          <div className="divide-y divide-graphite-800 border-t border-graphite-800">
            {(assessment?.forecasts ?? []).map((f) => (
              <div key={`${f.waypoint_id}-${f.valid_at_utc}`} className="py-3.5 text-xs">
                <div className="flex items-baseline justify-between gap-2">
                  <span className="text-sm font-medium text-fg-text">{f.waypoint_name}</span>
                  <span className="font-mono text-[11px] text-fg-muted">{f.provenance}</span>
                </div>
                <div className="mt-1.5 flex flex-wrap gap-x-4 gap-y-1 font-mono text-[11px] tabular-nums text-fg-muted">
                  <span className="text-fg-text">
                    {f.visibility_m !== null
                      ? `${f.visibility_m.toFixed(0)} ${f.visibility_unit}`
                      : "MISSING"}
                  </span>
                  <span>Freshness: {f.freshness}</span>
                  <span>Units validated: {f.units_validated ? "yes" : "no"}</span>
                </div>
                <div className="mt-1 font-mono text-[10px] text-fg-muted/80">
                  Valid: {f.valid_at_utc.replace("T", " ").slice(0, 19)} UTC
                  {f.retrieved_at_utc && (
                    <> · Retrieved: {f.retrieved_at_utc.replace("T", " ").slice(0, 19)} UTC</>
                  )}
                </div>
              </div>
            ))}
            {(!assessment || assessment.forecasts.length === 0) && (
              <p className="py-4 text-sm text-fg-muted">
                No corridor forecast waypoints loaded for this mode.
              </p>
            )}
          </div>
        </div>
      </section>

      {/* 4. Matched METAR vs. Open-Meteo Benchmark (Concept C editorial metrics) */}
      <section
        aria-label="Matched METAR versus Open-Meteo benchmark"
        className="space-y-6 border-t border-graphite-800 pt-10"
      >
        <div>
          <div className="font-mono text-xs uppercase tracking-widest text-fg-muted">
            Empirical Validation · 48-Hour Matched Sample
          </div>
          <h3 className="mt-1 text-xl font-semibold tracking-tight text-fg-text">
            Why Gridded Forecasts Alone Cannot Clear Winter Fog
          </h3>
          <p className="mt-1 max-w-3xl text-sm text-fg-muted">
            Matched airport METAR observations against Open-Meteo Historical Forecast visibility at
            exact airport coordinates (airport-vs-model comparison, not direct expressway ground
            truth).
          </p>
        </div>

        {benchmark ? (
          <>
            {/* Sculptural open metrics — zero boxes */}
            <div className="grid grid-cols-2 gap-8 border-y border-graphite-800 py-6 sm:grid-cols-4">
              <div>
                <div className="font-mono text-3xl font-bold tabular-nums text-fg-text">
                  {benchmark.matched_exact_samples}
                </div>
                <div className="mt-1 text-xs text-fg-muted">
                  Matched samples (VIDP {benchmark.station_sample_counts.VIDP ?? 0} · VIAG{" "}
                  {benchmark.station_sample_counts.VIAG ?? 0})
                </div>
              </div>
              <div>
                <div className="font-mono text-3xl font-bold tabular-nums text-fg-amber">
                  {benchmark.mean_absolute_error_m !== null
                    ? `${Math.round(benchmark.mean_absolute_error_m).toLocaleString()} m`
                    : "—"}
                </div>
                <div className="mt-1 text-xs text-fg-muted">
                  Mean absolute error (median {benchmark.median_absolute_error_m?.toFixed(0)} m)
                </div>
              </div>
              <div>
                <div className="font-mono text-3xl font-bold tabular-nums text-fg-red">
                  {benchmark.signed_bias_model_minus_obs_m !== null
                    ? `+${Math.round(benchmark.signed_bias_model_minus_obs_m).toLocaleString()} m`
                    : "—"}
                </div>
                <div className="mt-1 text-xs text-fg-muted">
                  Signed bias (model overestimated visibility)
                </div>
              </div>
              <div>
                <div className="font-mono text-3xl font-bold tabular-nums text-fg-red">
                  {below500?.obs_below_model_above ?? 0} / {below1000?.obs_below_model_above ?? 0}
                </div>
                <div className="mt-1 text-xs text-fg-muted">
                  Matched low-vis observations (&lt;500 m / &lt;1000 m) missed by model
                </div>
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-fg-muted">
              <span className="inline-flex min-w-0 flex-wrap items-center gap-2">
                <CheckCircle2 className="h-4 w-4 shrink-0 text-fg-green" aria-hidden="true" />
                <span>
                  Persisted CSV:{" "}
                  <code className="break-all text-fg-text">{benchmark.rows_csv}</code> ·
                  recalculation verified:{" "}
                  <strong className="text-fg-green">
                    {String(benchmark.independent_csv_recalculation_verified)}
                  </strong>
                </span>
              </span>
              <span className="font-mono text-[11px]">{benchmark.timestamp_matching_method}</span>
            </div>

            <ul className="list-disc space-y-1 pl-5 text-xs text-fg-muted">
              {benchmark.limitations.map((lim) => (
                <li key={lim}>{lim}</li>
              ))}
            </ul>
          </>
        ) : (
          <p className="text-sm text-fg-muted">Benchmark evidence artifact not loaded.</p>
        )}
      </section>
    </div>
  );
}
