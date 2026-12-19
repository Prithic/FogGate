import { AlertTriangle, CheckCircle2, ShieldAlert, ShieldOff } from "lucide-react";
import type { Assessment, Mode, PolicyOutcome, TripRecord } from "../api";

interface DecisionHeroProps {
  mode: Mode;
  loadingStatus: boolean;
  busy: boolean;
  assessment: Assessment | null;
  trip: TripRecord | null;
  lastPolicy: PolicyOutcome | null;
  onPrimaryAction: () => void;
}

function riskHeading(risk: string | undefined): {
  label: string;
  tone: string;
  badgeBg: string;
} {
  if (risk === "HIGH_RISK") {
    return {
      label: "HIGH ESTIMATED RISK",
      tone: "text-fg-red",
      badgeBg: "border-fg-red/40 bg-red-950/50 text-fg-red",
    };
  }
  if (risk === "LOWER_ESTIMATED_RISK") {
    return {
      label: "LOWER ESTIMATED RISK",
      tone: "text-fg-text",
      badgeBg: "border-graphite-600 bg-graphite-800 text-fg-text",
    };
  }
  return {
    label: "INSUFFICIENT EVIDENCE",
    tone: "text-fg-amber",
    badgeBg: "border-fg-amber/40 bg-amber-950/40 text-fg-amber",
  };
}

export function DecisionHero({
  mode,
  loadingStatus,
  busy,
  assessment,
  trip,
  lastPolicy,
  onPrimaryAction,
}: DecisionHeroProps) {
  const effectiveRisk = trip?.effective_risk ?? assessment?.risk;
  const riskMeta = riskHeading(effectiveRisk);

  const visM = assessment?.minimum_fresh_visibility_m ?? null;
  const stopM = assessment?.display.modeled_stopping_distance_m ?? null;
  const marginM = assessment?.display.visibility_margin_m ?? null;

  const reasonText =
    lastPolicy?.explanation ??
    assessment?.rationale[0] ??
    (loadingStatus
      ? "Retrieving authoritative corridor weather evidence and physics assessment…"
      : "No authoritative assessment loaded.");

  let primaryLabel = `Start ${mode} Trip Assessment`;
  let primaryDisabled = busy || mode === "REPLAY";
  if (mode === "REPLAY") {
    primaryLabel = "Historical Replay Unavailable";
  } else if (trip) {
    if (trip.decision === "CANCELLED") {
      primaryLabel = "Trip Cancelled (Terminal)";
      primaryDisabled = true;
    } else if (!trip.last_assessment) {
      primaryLabel = trip.mode === "LIVE" ? "Evaluate Live Corridor Evidence" : "Evaluate 40m Fog Scenario";
    } else if (trip.decision === "PLANNED" && effectiveRisk !== "LOWER_ESTIMATED_RISK") {
      primaryLabel = "Hold Departure (Protective)";
    } else if (trip.decision === "HELD") {
      primaryLabel = "Re-evaluate Corridor Evidence";
    } else {
      primaryLabel = "Hold Departure (Protective)";
    }
  }

  return (
    <section
      aria-label="Primary departure decision summary"
      className="rounded-xl border border-graphite-700 bg-graphite-900 p-6"
    >
      <div className="flex flex-col gap-6 lg:flex-row lg:items-center lg:justify-between">
        {/* Left: Dominant Decision & Risk Statement */}
        <div className="max-w-2xl space-y-3">
          <div className="flex flex-wrap items-center gap-2.5">
            <span
              className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 font-mono text-xs font-semibold tracking-wide ${riskMeta.badgeBg}`}
            >
              {effectiveRisk === "HIGH_RISK" ? (
                <ShieldAlert className="h-3.5 w-3.5" aria-hidden="true" />
              ) : effectiveRisk === "LOWER_ESTIMATED_RISK" ? (
                <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              {loadingStatus && !assessment ? "ASSESSING CORRIDOR…" : riskMeta.label}
            </span>

            <span className="inline-flex items-center gap-1.5 rounded-md border border-graphite-700 bg-graphite-800 px-2.5 py-1 font-mono text-xs text-fg-text">
              {trip ? (
                <>
                  RECORDED STATE: <strong>{trip.decision}</strong> · v{trip.version}
                </>
              ) : (
                "RECORDED STATE: NO ACTIVE TRIP"
              )}
            </span>

            {trip && (
              <span className="rounded-md border border-graphite-700 bg-graphite-950 px-2.5 py-1 font-mono text-xs text-fg-muted">
                REVIEW ELIGIBLE:{" "}
                <strong className={trip.review_valid ? "text-fg-text" : "text-fg-amber"}>
                  {trip.review_valid ? "YES" : "NO"}
                </strong>
              </span>
            )}
          </div>

          <p className="text-sm leading-relaxed text-fg-text">{reasonText}</p>

          <div className="flex flex-wrap items-center gap-3 pt-1">
            <button
              type="button"
              onClick={onPrimaryAction}
              disabled={primaryDisabled}
              className={`inline-flex items-center gap-2 rounded-lg px-4 py-2.5 text-sm font-semibold transition disabled:cursor-not-allowed disabled:opacity-45 ${
                effectiveRisk === "HIGH_RISK"
                  ? "bg-red-600 text-white hover:bg-red-500"
                  : "bg-fg-amber text-graphite-950 hover:bg-amber-400"
              }`}
            >
              {mode === "REPLAY" && <ShieldOff className="h-4 w-4" aria-hidden="true" />}
              {primaryLabel}
            </button>
            <span className="text-xs text-fg-muted">
              Yamuna Expressway (Noida → Agra, 75 km/h damp model). Never an authorization to travel.
            </span>
          </div>
        </div>

        {/* Right: Large, Video-Readable Tabular Measurements */}
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3 lg:min-w-[430px]">
          <div className="min-w-0 rounded-lg border border-graphite-700 bg-graphite-950 px-3.5 py-3">
            <div className="text-[11px] font-medium uppercase tracking-wider text-fg-muted">
              Visibility
            </div>
            <div className="mt-1 whitespace-nowrap font-mono text-2xl font-bold tabular-nums text-fg-amber">
              {visM !== null ? (
                <>
                  {visM.toFixed(0)}
                  <span className="ml-1 text-sm font-medium text-fg-amber/80">m</span>
                </>
              ) : (
                "—"
              )}
            </div>
            <div className="mt-0.5 text-[11px] text-fg-muted">
              {visM !== null ? "Min fresh reading" : "Missing"}
            </div>
          </div>

          <div className="min-w-0 rounded-lg border border-graphite-700 bg-graphite-950 px-3.5 py-3">
            <div className="text-[11px] font-medium uppercase tracking-wider text-fg-muted">
              Stopping Dist.
            </div>
            <div className="mt-1 whitespace-nowrap font-mono text-2xl font-bold tabular-nums text-fg-text">
              {stopM !== null ? (
                <>
                  {stopM.toFixed(1)}
                  <span className="ml-1 text-sm font-medium text-fg-muted">m</span>
                </>
              ) : (
                "—"
              )}
            </div>
            <div className="mt-0.5 text-[11px] text-fg-muted">Damp · 75 km/h</div>
          </div>

          <div className="min-w-0 rounded-lg border border-graphite-700 bg-graphite-950 px-3.5 py-3">
            <div className="text-[11px] font-medium uppercase tracking-wider text-fg-muted">
              {marginM !== null && marginM < 0 ? "Deficit" : "Margin"}
            </div>
            <div
              className={`mt-1 whitespace-nowrap font-mono text-2xl font-bold tabular-nums ${
                marginM !== null && marginM < 0 ? "text-fg-red" : "text-fg-amber"
              }`}
            >
              {marginM !== null ? (
                <>
                  {marginM > 0 ? "+" : ""}
                  {marginM.toFixed(1)}
                  <span className="ml-1 text-sm font-medium opacity-80">m</span>
                </>
              ) : (
                "—"
              )}
            </div>
            <div className="mt-0.5 text-[11px] text-fg-muted">
              {marginM !== null && marginM < 0 ? "Cannot stop in sight" : "Vs damp model"}
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
