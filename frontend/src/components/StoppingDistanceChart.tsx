import type { Assessment, PhysicsComparison } from "../api";

interface StoppingDistanceChartProps {
  assessment: Assessment | null;
  dampPhysics: PhysicsComparison | null;
  dryPhysics: PhysicsComparison | null;
}

export function StoppingDistanceChart({
  assessment,
  dampPhysics,
  dryPhysics,
}: StoppingDistanceChartProps) {
  const visM = assessment?.minimum_fresh_visibility_m ?? null;
  const dampTotal =
    dampPhysics?.display.stopping_distance_m ??
    assessment?.display.modeled_stopping_distance_m ??
    null;
  const dampReaction = dampPhysics?.display.reaction_distance_m ?? null;
  const dampBraking = dampPhysics?.display.braking_distance_m ?? null;
  const dryTotal = dryPhysics?.display.stopping_distance_m ?? null;
  const marginM = assessment?.display.visibility_margin_m ?? null;
  const speedBoundDamp = dampPhysics?.display.visibility_speed_bound_kmh ?? null;

  // Shared quantitative scale across all bars
  const scaleMax = Math.max(visM ?? 0, dampTotal ?? 0, dryTotal ?? 0, 140);
  const pct = (val: number | null) =>
    val !== null && scaleMax > 0 ? Math.min((Math.max(val, 0) / scaleMax) * 100, 100) : 0;

  return (
    <div className="rounded-xl border border-graphite-700 bg-graphite-900 p-5">
      <div className="mb-4 flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-sm font-semibold tracking-wide text-fg-text">
          Stopping Distance vs. Visibility
        </h2>
        <span className="font-mono text-xs text-fg-muted">
          Shared scale · 0 – {Math.round(scaleMax)} m (75 km/h)
        </span>
      </div>

      <div className="space-y-4">
        {/* 1. Available Visibility */}
        <div>
          <div className="mb-1.5 flex items-baseline justify-between text-xs">
            <span className="font-medium text-fg-text">Available Fresh Visibility</span>
            <span className="font-mono font-semibold tabular-nums text-fg-amber">
              {visM !== null ? `${visM.toFixed(1)} m` : "MISSING"}
            </span>
          </div>
          <div className="h-3.5 w-full overflow-hidden rounded bg-graphite-800">
            <div
              className="h-full rounded bg-fg-amber transition-all duration-200"
              style={{ width: `${pct(visM)}%` }}
            />
          </div>
        </div>

        {/* 2. Damp Road Stopping Distance (Stacked Reaction + Braking) */}
        <div>
          <div className="mb-1.5 flex items-baseline justify-between text-xs">
            <span className="font-medium text-fg-text">
              Damp Road Stopping{" "}
              <span className="font-normal text-fg-muted">(t=2.5s, μ=0.35)</span>
            </span>
            <span className="font-mono font-semibold tabular-nums text-fg-red">
              {dampTotal !== null ? `${dampTotal.toFixed(2)} m` : "N/A"}
            </span>
          </div>
          <div className="flex h-3.5 w-full overflow-hidden rounded bg-graphite-800">
            {dampReaction !== null && dampBraking !== null ? (
              <>
                <div
                  className="h-full bg-amber-600/90 transition-all duration-200"
                  style={{ width: `${pct(dampReaction)}%` }}
                  title={`Reaction distance: ${dampReaction.toFixed(2)} m`}
                />
                <div
                  className="h-full bg-red-500 transition-all duration-200"
                  style={{ width: `${pct(dampBraking)}%` }}
                  title={`Braking distance: ${dampBraking.toFixed(2)} m`}
                />
              </>
            ) : (
              <div
                className="h-full bg-red-500 transition-all duration-200"
                style={{ width: `${pct(dampTotal)}%` }}
              />
            )}
          </div>
          {dampReaction !== null && dampBraking !== null && (
            <div className="mt-1.5 flex flex-wrap gap-4 font-mono text-[11px] text-fg-muted">
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2 w-2 rounded-sm bg-amber-600/90" aria-hidden="true" />
                Reaction: {dampReaction.toFixed(2)} m
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2 w-2 rounded-sm bg-red-500" aria-hidden="true" />
                Braking: {dampBraking.toFixed(2)} m
              </span>
            </div>
          )}
        </div>

        {/* 3. Dry Road Reference */}
        <div>
          <div className="mb-1.5 flex items-baseline justify-between text-xs">
            <span className="text-fg-muted">Dry Reference (t=1.5s, μ=0.70)</span>
            <span className="font-mono tabular-nums text-fg-muted">
              {dryTotal !== null ? `${dryTotal.toFixed(2)} m` : "N/A"}
            </span>
          </div>
          <div className="h-2.5 w-full overflow-hidden rounded bg-graphite-800">
            <div
              className="h-full rounded bg-slate-500 transition-all duration-200"
              style={{ width: `${pct(dryTotal)}%` }}
            />
          </div>
        </div>

        {/* Deficit & Model Inverse Footnote */}
        <div className="grid grid-cols-2 gap-3 rounded-lg border border-graphite-700 bg-graphite-950 p-3 text-xs">
          <div>
            <div className="text-[11px] text-fg-muted">Visibility Margin (Damp)</div>
            <div
              className={`mt-0.5 font-mono text-sm font-bold tabular-nums ${
                marginM !== null && marginM < 0 ? "text-fg-red" : "text-fg-amber"
              }`}
            >
              {marginM !== null ? `${marginM > 0 ? "+" : ""}${marginM.toFixed(2)} m` : "N/A"}
            </div>
          </div>
          <div>
            <div className="text-[11px] text-fg-muted">Model Inverse Bound (Not Safe Speed)</div>
            <div className="mt-0.5 font-mono text-sm font-semibold tabular-nums text-fg-text">
              {speedBoundDamp !== null ? `${speedBoundDamp.toFixed(1)} km/h` : "N/A"}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
