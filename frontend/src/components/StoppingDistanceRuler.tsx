import type { Assessment, PhysicsComparison } from "../api";

interface StoppingDistanceRulerProps {
  assessment: Assessment | null;
  dampPhysics: PhysicsComparison | null;
  dryPhysics: PhysicsComparison | null;
}

function chooseAdaptiveScale(maxMeters: number): { scaleMax: number; step: number } {
  if (maxMeters <= 140) return { scaleMax: 140, step: 20 };
  if (maxMeters <= 240) return { scaleMax: 240, step: 40 };
  if (maxMeters <= 500) return { scaleMax: 500, step: 100 };
  if (maxMeters <= 1000) return { scaleMax: 1000, step: 200 };
  if (maxMeters <= 2000) return { scaleMax: 2000, step: 400 };
  if (maxMeters <= 4000) return { scaleMax: 4000, step: 500 };
  if (maxMeters <= 7000) return { scaleMax: 7000, step: 1000 };
  return { scaleMax: Math.ceil(maxMeters / 2000) * 2000, step: 2000 };
}

export function StoppingDistanceRuler({
  assessment,
  dampPhysics,
  dryPhysics,
}: StoppingDistanceRulerProps) {
  const visM = assessment?.minimum_fresh_visibility_m ?? null;
  const dampTotal =
    dampPhysics?.display.stopping_distance_m ??
    assessment?.display.modeled_stopping_distance_m ??
    null;
  const dampReaction = dampPhysics?.display.reaction_distance_m ?? null;
  const dampBraking = dampPhysics?.display.braking_distance_m ?? null;
  const dryTotal = dryPhysics?.display.stopping_distance_m ?? null;
  const marginM = assessment?.display.visibility_margin_m ?? null;
  const speedBound = dampPhysics?.display.visibility_speed_bound_kmh ?? null;

  const rawMax = Math.max(visM ?? 0, dampTotal ?? 0, dryTotal ?? 0, 120);
  const { scaleMax, step } = chooseAdaptiveScale(rawMax);
  const pct = (m: number | null) =>
    m !== null && scaleMax > 0 ? Math.min(Math.max((m / scaleMax) * 100, 0), 100) : 0;

  const ticks: number[] = [];
  for (let t = 0; t <= scaleMax; t += step) {
    ticks.push(t);
  }

  const visPct = pct(visM);
  const reactPct = pct(dampReaction);
  const brakePct = pct(dampBraking);
  const totalPct = pct(dampTotal);
  const hasDeficit = visM !== null && dampTotal !== null && visM < dampTotal;

  return (
    <section
      aria-label="Stopping distance and visibility scale"
      className="mx-auto max-w-6xl px-6 py-8 sm:px-10"
    >
      {/* Top ruler ticks */}
      <div className="relative mb-3 h-7 select-none">
        <div className="absolute inset-x-0 bottom-0 h-px bg-graphite-700" />
        {ticks.map((val) => {
          const left = (val / scaleMax) * 100;
          return (
            <div
              key={val}
              className="absolute bottom-0 flex -translate-x-1/2 flex-col items-center"
              style={{ left: `${left}%` }}
            >
              <span className="mb-1.5 whitespace-nowrap font-mono text-[11px] tabular-nums text-fg-muted">
                {val >= 1000 ? `${(val / 1000).toFixed(val % 1000 === 0 ? 0 : 1)} km` : `${val} m`}
              </span>
              <span className="h-2 w-px bg-graphite-600" />
            </div>
          );
        })}
      </div>

      {/* Track 1: Available Visibility */}
      <div className="relative mb-5">
        <div className="relative h-3 w-full rounded-full bg-graphite-900">
          {visM !== null && (
            <div
              className="h-full rounded-full bg-fg-amber transition-all duration-200"
              style={{ width: `${visPct}%` }}
            />
          )}
          {visM !== null && (
            <div
              className="pointer-events-none absolute top-0 h-20 border-l border-dashed border-fg-amber/50"
              style={{ left: `${visPct}%` }}
            />
          )}
        </div>
        <div className="mt-1.5 flex flex-wrap items-baseline justify-between gap-2 text-xs">
          <span className="font-mono font-semibold tabular-nums text-fg-amber">
            {visM !== null ? `${visM.toFixed(1)} m` : "MISSING"}{" "}
            <span className="font-sans font-normal text-fg-muted">Available fresh visibility</span>
          </span>
          <span className="font-mono text-[11px] text-fg-muted">
            Adaptive shared scale · 0 –{" "}
            {scaleMax >= 1000 ? `${(scaleMax / 1000).toFixed(1)} km` : `${scaleMax} m`}
          </span>
        </div>
      </div>

      {/* Track 2: Modeled Stopping Distance (Reaction + Braking, flush with zero decorative gaps) */}
      <div className="relative">
        <div className="flex h-3 w-full overflow-hidden rounded-full bg-graphite-900">
          {dampReaction !== null && dampBraking !== null ? (
            <>
              <div
                className="h-full bg-slate-400/85 transition-all duration-200"
                style={{ width: `${reactPct}%` }}
                title={`Reaction distance: ${dampReaction.toFixed(2)} m`}
              />
              <div
                className="h-full bg-red-500 transition-all duration-200"
                style={{ width: `${brakePct}%` }}
                title={`Braking distance: ${dampBraking.toFixed(2)} m`}
              />
            </>
          ) : (
            <div
              className="h-full bg-red-500 transition-all duration-200"
              style={{ width: `${totalPct}%` }}
            />
          )}
        </div>

        {/* Exact Deficit Bracket when stopping distance exceeds visibility */}
        {hasDeficit && marginM !== null && (
          <div className="relative mt-2 h-8">
            <div
              className="absolute top-0 h-3 border-b border-l border-r border-fg-red/70"
              style={{
                left: `${visPct}%`,
                width: `${Math.max(totalPct - visPct, 1)}%`,
              }}
            />
            <div
              className="absolute top-3.5 -translate-x-1/2 whitespace-nowrap font-mono text-xs font-semibold tabular-nums text-fg-red"
              style={{ left: `${visPct + (totalPct - visPct) / 2}%` }}
            >
              {marginM.toFixed(1)} m visibility deficit
            </div>
          </div>
        )}

        {/* Legend & Model Assumptions Footnote (borderless, typographic) */}
        <div className="mt-4 flex flex-wrap items-center justify-between gap-x-6 gap-y-2 border-t border-graphite-800 pt-3.5 text-xs text-fg-muted">
          <div className="flex flex-wrap items-center gap-x-5 gap-y-1.5 font-mono text-[11px] tabular-nums">
            <span className="inline-flex items-center gap-1.5 text-fg-text">
              <span className="h-2 w-2 rounded-full bg-slate-400/85" aria-hidden="true" />
              Reaction {dampReaction !== null ? `${dampReaction.toFixed(1)} m` : "—"}
            </span>
            <span className="inline-flex items-center gap-1.5 text-fg-text">
              <span className="h-2 w-2 rounded-full bg-red-500" aria-hidden="true" />
              Braking {dampBraking !== null ? `${dampBraking.toFixed(1)} m` : "—"}
            </span>
            <span className="text-fg-text">
              Total damp {dampTotal !== null ? `${dampTotal.toFixed(2)} m` : "—"}
            </span>
            <span>Dry ref {dryTotal !== null ? `${dryTotal.toFixed(2)} m` : "—"}</span>
          </div>

          <div className="text-[11px] text-fg-muted">
            Illustrative damp model (75 km/h, t=2.5s, μ=0.35)
            {speedBound !== null && (
              <>
                {" "}
                · Inverse bound{" "}
                <span className="font-mono text-fg-text">{speedBound.toFixed(1)} km/h</span> (not
                certified safe speed)
              </>
            )}
          </div>
        </div>
      </div>
    </section>
  );
}
