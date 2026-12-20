import { Ban, Check, Eye, Hand, Plus } from "lucide-react";
import type { Assessment, Mode, PhysicsComparison, PolicyOutcome, TripRecord } from "../api";
import fogHeroImg from "../assets/expressway-fog-illustrative.jpg";
import { StoppingDistanceRuler } from "./StoppingDistanceRuler";

interface JourneyViewProps {
  mode: Mode;
  loadingStatus: boolean;
  busy: boolean;
  assessment: Assessment | null;
  trip: TripRecord | null;
  dampPhysics: PhysicsComparison | null;
  dryPhysics: PhysicsComparison | null;
  lastPolicy: PolicyOutcome | null;
  onCreateTrip: () => void;
  onEvaluate: () => void;
  onDecision: (action: "HOLD" | "ACKNOWLEDGE_RISK" | "REQUEST_REVIEW" | "CANCEL") => void;
  onResetTrip: () => void;
}

function verdictCopy(risk: string | undefined): {
  accentWord: string;
  restWords: string;
  accentClass: string;
} {
  if (risk === "HIGH_RISK") {
    return { accentWord: "High", restWords: "Estimated Risk", accentClass: "text-fg-red" };
  }
  if (risk === "LOWER_ESTIMATED_RISK") {
    return { accentWord: "Lower", restWords: "Estimated Risk", accentClass: "text-fg-text" };
  }
  return {
    accentWord: "Insufficient",
    restWords: "Weather Evidence",
    accentClass: "text-fg-amber",
  };
}

export function JourneyView({
  mode,
  loadingStatus,
  busy,
  assessment,
  trip,
  dampPhysics,
  dryPhysics,
  lastPolicy,
  onCreateTrip,
  onEvaluate,
  onDecision,
  onResetTrip,
}: JourneyViewProps) {
  const effectiveRisk = trip?.effective_risk ?? assessment?.risk;
  const verdict = verdictCopy(effectiveRisk);
  const visM = assessment?.minimum_fresh_visibility_m ?? null;
  const stopM =
    dampPhysics?.display.stopping_distance_m ??
    assessment?.display.modeled_stopping_distance_m ??
    null;
  const marginM = assessment?.display.visibility_margin_m ?? null;

  // Qualified, plain-English summary (never claims certified safe speed or absolute impossibility)
  let summaryLine =
    "Awaiting authoritative corridor weather evidence and stopping-distance comparison.";
  if (mode === "REPLAY") {
    summaryLine =
      "Historical replay fixtures are unavailable in this release. FogGate fails closed and never substitutes simulated fog for archived conditions.";
  } else if (visM !== null && stopM !== null && marginM !== null && marginM < 0) {
    summaryLine = `At 75 km/h on a damp road, modeled stopping distance (${stopM.toFixed(1)} m) exceeds available visibility (${visM.toFixed(0)} m) by ${Math.abs(marginM).toFixed(1)} m.`;
  } else if (lastPolicy?.explanation) {
    summaryLine = lastPolicy.explanation;
  } else if (assessment?.rationale[0]) {
    summaryLine = assessment.rationale[0];
  }

  let primaryLabel = "Start Trip Assessment";
  let primaryHandler = onCreateTrip;
  let primaryDisabled = busy || mode === "REPLAY";

  if (mode === "REPLAY") {
    primaryLabel = "Replay Unavailable";
    primaryDisabled = true;
  } else if (trip) {
    if (trip.decision === "CANCELLED") {
      primaryLabel = "Departure Cancelled";
      primaryDisabled = true;
    } else if (!trip.last_assessment) {
      primaryLabel = trip.mode === "LIVE" ? "Evaluate Live Evidence" : "Evaluate 40 m Fog Scenario";
      primaryHandler = onEvaluate;
    } else if (trip.decision === "PLANNED" && effectiveRisk !== "LOWER_ESTIMATED_RISK") {
      primaryLabel = "Hold Departure";
      primaryHandler = () => onDecision("HOLD");
    } else {
      primaryLabel = trip.mode === "LIVE" ? "Refresh Live Evaluation" : "Re-evaluate Scenario";
      primaryHandler = onEvaluate;
    }
  }

  return (
    <div>
      {/* FULL-BLEED ATMOSPHERIC HERO (Concept A) */}
      <section
        aria-label="Journey risk assessment"
        className="relative overflow-hidden border-b border-graphite-800"
      >
        {/* Background treatment: illustrative fog ONLY in SIMULATION; calm neutral dark in LIVE/REPLAY */}
        {mode === "SIMULATION" ? (
          <>
            <img
              src={fogHeroImg}
              alt=""
              aria-hidden="true"
              className="pointer-events-none absolute inset-0 h-full w-full object-cover object-right opacity-85"
            />
            <div
              aria-hidden="true"
              className="pointer-events-none absolute inset-0 bg-gradient-to-r from-[#0B1017] via-[#0B1017]/88 to-transparent"
            />
            <div
              aria-hidden="true"
              className="pointer-events-none absolute inset-x-0 bottom-0 h-24 bg-gradient-to-t from-[#0B1017] to-transparent"
            />
          </>
        ) : (
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-0 bg-gradient-to-br from-[#0B1017] via-[#0F1722] to-[#131E2C]"
          />
        )}

        <div className="relative mx-auto flex min-h-[370px] max-w-6xl flex-col justify-center px-6 py-12 sm:px-10 lg:min-h-[410px] lg:py-14">
          <div className="max-w-xl space-y-5">
            {/* Route & Mode Eyebrow */}
            <div className="flex flex-wrap items-center gap-2 font-mono text-xs uppercase tracking-[0.14em] text-fg-muted">
              <span>Yamuna Expressway · Noida → Agra · 165 km</span>
              <span>·</span>
              <span className={mode === "SIMULATION" ? "text-fg-amber" : "text-fg-text"}>
                {mode === "SIMULATION" ? "Simulated 40 m Fog" : mode}
              </span>
            </div>

            {/* Dominant Borderless Headline */}
            <h1 className="text-4xl font-bold tracking-tight text-fg-text sm:text-5xl lg:text-[54px] lg:leading-[1.06]">
              {loadingStatus && !assessment ? (
                "Assessing Corridor…"
              ) : (
                <>
                  <span className={verdict.accentClass}>{verdict.accentWord}</span>{" "}
                  <span>{verdict.restWords}</span>
                </>
              )}
            </h1>

            {/* Concise Human Explanation */}
            <p className="max-w-lg text-base leading-relaxed text-fg-text/90">{summaryLine}</p>

            {/* Primary CTA + Quiet Inline Recorded State */}
            <div className="flex flex-wrap items-center gap-5 pt-2">
              <button
                type="button"
                onClick={primaryHandler}
                disabled={primaryDisabled}
                className="rounded-lg bg-fg-text px-5 py-3 text-sm font-semibold text-graphite-950 transition hover:bg-white disabled:cursor-not-allowed disabled:opacity-40"
              >
                {primaryLabel}
              </button>

              <div className="text-xs text-fg-muted">
                <div>
                  Recorded state:{" "}
                  <strong className="font-mono text-fg-text">
                    {trip ? `${trip.decision} · v${trip.version}` : "No active trip"}
                  </strong>
                </div>
                <div className="mt-0.5 font-mono text-[11px]">
                  {assessment
                    ? `${assessment.connectivity} · ${trip?.effective_freshness ?? assessment.freshness} evidence`
                    : "Connecting…"}
                  {trip && ` · Review eligible: ${trip.review_valid ? "Yes" : "No"}`}
                </div>
              </div>
            </div>
          </div>

          {/* Explicit Illustrative Scene Disclosure (Bottom Right) */}
          {mode === "SIMULATION" ? (
            <div className="mt-8 text-right text-[11px] text-fg-muted/85 lg:absolute lg:bottom-4 lg:right-10 lg:mt-0">
              Illustrative 40 m fog scene · Not live camera or calibrated visibility
            </div>
          ) : (
            <div className="mt-8 text-right text-[11px] text-fg-muted/80 lg:absolute lg:bottom-4 lg:right-10 lg:mt-0">
              Neutral corridor canvas · Experimental decision support, never travel authorization
            </div>
          )}
        </div>
      </section>

      {/* SIGNATURE PRECISION MEASUREMENT RULER (Concepts A + C, above the fold!) */}
      <StoppingDistanceRuler
        assessment={assessment}
        dampPhysics={dampPhysics}
        dryPhysics={dryPhysics}
      />

      {/* QUIET BORDERLESS DISPATCHER ACTION BAR (Only when a trip is active) */}
      {trip && (
        <section
          aria-label="Trip decision actions"
          className="mx-auto max-w-6xl border-t border-graphite-800 px-6 py-5 sm:px-10"
        >
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div className="flex flex-wrap items-center gap-3 font-mono text-xs text-fg-muted">
              <span className="font-semibold text-fg-text">{trip.trip_id}</span>
              <span>·</span>
              <span>{trip.departure_label}</span>
              {trip.risk_acknowledged && (
                <span className="text-fg-amber">· Risk acknowledged (hazard remains)</span>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={onEvaluate}
                disabled={busy || trip.decision === "CANCELLED"}
                className="inline-flex items-center gap-1.5 rounded-lg border border-graphite-700 px-3 py-1.5 text-xs font-medium text-fg-text transition hover:border-fg-amber/60 hover:text-fg-amber disabled:opacity-40"
              >
                <Eye className="h-3.5 w-3.5" aria-hidden="true" />
                {trip.mode === "LIVE" ? "Evaluate Live" : "Evaluate 40 m Fog"}
              </button>
              <button
                type="button"
                onClick={() => onDecision("HOLD")}
                disabled={busy || trip.decision === "CANCELLED"}
                className="inline-flex items-center gap-1.5 rounded-lg border border-fg-red/40 px-3 py-1.5 text-xs font-medium text-fg-red transition hover:bg-red-950/40 disabled:opacity-40"
              >
                <Hand className="h-3.5 w-3.5" aria-hidden="true" />
                Hold
              </button>
              <button
                type="button"
                onClick={() => onDecision("REQUEST_REVIEW")}
                disabled={busy || trip.decision === "CANCELLED"}
                className="inline-flex items-center gap-1.5 rounded-lg border border-graphite-700 px-3 py-1.5 text-xs font-medium text-fg-text transition hover:border-graphite-600 hover:bg-graphite-900 disabled:opacity-40"
              >
                Request Review
              </button>
              <button
                type="button"
                onClick={() => onDecision("ACKNOWLEDGE_RISK")}
                disabled={busy || trip.decision === "CANCELLED"}
                className="inline-flex items-center gap-1.5 rounded-lg border border-graphite-700 px-3 py-1.5 text-xs font-medium text-fg-text transition hover:border-graphite-600 hover:bg-graphite-900 disabled:opacity-40"
              >
                <Check className="h-3.5 w-3.5" aria-hidden="true" />
                Acknowledge Risk
              </button>
              <button
                type="button"
                onClick={() => onDecision("CANCEL")}
                disabled={busy || trip.decision === "CANCELLED"}
                className="inline-flex items-center gap-1.5 rounded-lg border border-graphite-800 px-3 py-1.5 text-xs font-medium text-fg-muted transition hover:text-fg-red disabled:opacity-40"
              >
                <Ban className="h-3.5 w-3.5" aria-hidden="true" />
                Cancel
              </button>
              <button
                type="button"
                onClick={onResetTrip}
                disabled={busy}
                className="inline-flex items-center gap-1 px-2.5 py-1.5 text-xs text-fg-muted transition hover:text-fg-text"
              >
                <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                New
              </button>
            </div>
          </div>
        </section>
      )}
    </div>
  );
}
