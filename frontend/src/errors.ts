import type { ApiErrorPayload } from "./api";

export interface FriendlyError {
  title: string;
  guidance: string;
  technical: string;
}

export function formatFriendlyError(err: ApiErrorPayload, status?: number): FriendlyError {
  const code = err.error_code || "UNKNOWN_ERROR";
  const technical = `${status ? `HTTP ${status} · ` : ""}${code}: ${err.message}`;

  switch (code) {
    case "POLICY_DENIED":
      return {
        title: "Action blocked by Cedar safety policy",
        guidance:
          "Current evidence or trip state does not permit this transition. Review eligibility requires fresh, online, conflict-free evidence above stopping distance.",
        technical,
      };
    case "VERSION_CONFLICT":
      return {
        title: "Trip state updated by another event",
        guidance:
          "Your view was out of date. FogGate has refreshed the authoritative trip version and audit history.",
        technical,
      };
    case "IDEMPOTENCY_PAYLOAD_CONFLICT":
      return {
        title: "Duplicate request key with changed parameters",
        guidance:
          "That idempotency key was already committed with a different payload. Issue a new request to record a separate action.",
        technical,
      };
    case "TRIP_NOT_FOUND":
      return {
        title: "Trip ID not found in ledger",
        guidance:
          "Check the trip ID and confirm the persistent ExtendDB ledger is running with the expected table.",
        technical,
      };
    case "STALE_OBSERVATION_REJECTED":
      return {
        title: "Older weather report rejected",
        guidance:
          "An older observation cannot overwrite a newer accepted weather assessment.",
        technical,
      };
    default:
      return {
        title: "Backend request could not be completed",
        guidance:
          "Inspect connectivity or expand technical details below. FogGate fails closed when authoritative state is unavailable.",
        technical,
      };
  }
}

export function summarizeSourceWarnings(failures: string[]): {
  summary: string;
  details: string[];
} | null {
  if (!failures || failures.length === 0) return null;
  const openMeteoFails = failures.filter((f) => f.includes("Open-Meteo"));
  const metarFails = failures.filter((f) => f.includes("METAR"));
  const cacheNotes = failures.filter((f) => f.includes("prior cache"));

  const parts: string[] = [];
  if (metarFails.length > 0) {
    parts.push("Airport METAR feed could not be refreshed; cached observations retained if present.");
  }
  if (openMeteoFails.length > 0) {
    parts.push(
      `Forecast coverage incomplete (${openMeteoFails.length} corridor waypoint${
        openMeteoFails.length > 1 ? "s" : ""
      } timed out or failed). Review eligibility is unavailable.`,
    );
  }
  if (cacheNotes.length > 0 && openMeteoFails.length === 0) {
    parts.push("Some corridor waypoints are served from prior cache with original timestamps.");
  }
  return {
    summary:
      parts.length > 0
        ? parts.join(" ")
        : "External weather evidence is partially degraded. FogGate fails closed.",
    details: failures,
  };
}
