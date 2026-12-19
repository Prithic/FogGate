export type Mode = "SIMULATION" | "LIVE" | "REPLAY";

export interface PolicyOutcome {
  allowed: boolean;
  decision: "ALLOW" | "DENY";
  determining_policies: string[];
  errors: string[];
  explanation: string;
  implementation: string;
  policy_version: string;
}

export interface ObservationEval {
  station_icao: string;
  provenance: string;
  observed_at_utc: string;
  retrieved_at_utc: string | null;
  age_minutes: number;
  freshness: string;
  rejected_future: boolean;
  nearest_waypoint_id: string;
  nearest_waypoint_name: string;
  distance_to_nearest_waypoint_km: number;
  distance_metric: string;
  within_corridor_radius: boolean;
  effective_visibility_m: number | null;
  visibility_is_lower_bound: boolean;
  visibility_is_upper_bound: boolean;
  visibility_qualifier: string;
  visibility_source_unit: string;
  visibility_raw_token: string | null;
  directional_visibility_m: number | null;
  directional_token: string | null;
  flags: string[];
}

export interface ForecastEval {
  waypoint_id: string;
  waypoint_name: string;
  provenance: string;
  valid_at_utc: string;
  retrieved_at_utc: string | null;
  valid_age_minutes: number;
  retrieval_age_minutes: number | null;
  freshness: string;
  rejected_future: boolean;
  visibility_m: number | null;
  visibility_unit: string;
  units_validated: boolean;
  flags: string[];
}

export interface Assessment {
  evaluated_at_utc: string;
  mode: Mode;
  connectivity: "ONLINE" | "OFFLINE" | "DEGRADED";
  freshness: "FRESH" | "STALE" | "MISSING";
  risk: "HIGH_RISK" | "INSUFFICIENT_EVIDENCE" | "LOWER_ESTIMATED_RISK";
  reference_speed_kmh: number;
  profile_name: string;
  modeled_stopping_distance_m: number;
  minimum_fresh_visibility_m: number | null;
  visibility_margin_m: number | null;
  display: {
    modeled_stopping_distance_m: number;
    minimum_fresh_visibility_m: number | null;
    visibility_margin_m: number | null;
  };
  sources_conflict: boolean;
  conflict_details: string[];
  spatial_uncertainty_notes: string[];
  required_waypoint_ids: string[];
  covered_forecast_waypoints: string[];
  missing_forecast_waypoints: string[];
  rationale: string[];
  observations: ObservationEval[];
  forecasts: ForecastEval[];
  disclaimer: string;
}

export interface PhysicsComparison {
  profile: string;
  reaction_time_s: number;
  friction_mu: number;
  visibility_m: number;
  reference_speed_kmh: number;
  display: {
    reaction_distance_m: number;
    braking_distance_m: number;
    stopping_distance_m: number;
    visibility_margin_m: number;
    visibility_speed_bound_kmh: number;
  };
}

export interface CorridorStatusResponse {
  corridor: {
    id: string;
    name: string;
    length_km: number;
    waypoints: { id: string; name: string; lat: number; lon: number; km: number }[];
  };
  assessment: Assessment;
  source_failures?: string[];
  physics: {
    damp: PhysicsComparison | null;
    dry: PhysicsComparison | null;
  };
  storage_backend: string;
  storage_is_persistent: boolean;
}

export interface TripRecord {
  trip_id: string;
  mode: Mode;
  departure_label: string;
  reference_speed_kmh: number;
  profile_name: string;
  version: number;
  decision: "PLANNED" | "HELD" | "REVIEW_REQUIRED" | "CANCELLED";
  risk: "HIGH_RISK" | "INSUFFICIENT_EVIDENCE" | "LOWER_ESTIMATED_RISK";
  connectivity: "ONLINE" | "OFFLINE" | "DEGRADED";
  freshness: "FRESH" | "STALE" | "MISSING";
  effective_connectivity?: "ONLINE" | "OFFLINE" | "DEGRADED";
  effective_freshness?: "FRESH" | "STALE" | "MISSING";
  effective_risk?: "HIGH_RISK" | "INSUFFICIENT_EVIDENCE" | "LOWER_ESTIMATED_RISK";
  evidence_age_minutes?: number | null;
  evidence_expired?: boolean;
  review_valid?: boolean;
  last_action: string;
  risk_acknowledged: boolean;
  last_assessment: Assessment | null;
  updated_at_utc: string;
  storage_backend: string;
  storage_is_persistent: boolean;
}

export interface AuditEvent {
  event_id: string;
  trip_id: string;
  version: number;
  action: string;
  principal: string;
  decision_before: string | null;
  decision_after: string;
  policy_decision: string;
  determining_policies: string[];
  policy_explanation: string;
  idempotency_key: string;
  payload_hash: string;
  created_at_utc: string;
}

export interface ConcurrencyDemoResult {
  trip_id: string;
  target_version: number;
  final_version: number | null;
  threads: number;
  outcomes: Record<string, number>;
  storage_backend: string;
  storage_is_persistent: boolean;
  note: string;
}

export interface BenchmarkReport {
  executed_at_utc: string;
  stations: string[];
  station_sample_counts: Record<string, number>;
  observation_time_range_utc: string[];
  model_source: string;
  timestamp_matching_method: string;
  rows_csv: string;
  retrieved_observations: number;
  matched_exact_samples: number;
  excluded_samples: number;
  missing_data_rate: number;
  mean_absolute_error_m: number | null;
  median_absolute_error_m: number | null;
  signed_bias_model_minus_obs_m: number | null;
  low_visibility_threshold_disagreements: Record<
    string,
    { total: number; obs_below_model_above: number; model_below_obs_above: number }
  >;
  independent_csv_recalculation_verified: boolean;
  limitations: string[];
}

export interface ApiErrorPayload {
  error_code: string;
  message: string;
  details?: Partial<PolicyOutcome> & Record<string, unknown>;
}

const API_BASE = "/api";

async function req<T>(
  path: string,
  options?: RequestInit,
): Promise<{ ok: true; data: T } | { ok: false; status: number; error: ApiErrorPayload }> {
  const resp = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...(options?.headers || {}),
    },
  });
  const body = await resp.json();
  if (!resp.ok) {
    return { ok: false, status: resp.status, error: body as ApiErrorPayload };
  }
  return { ok: true, data: body as T };
}

export function uidKey(prefix: string): string {
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
}

export interface IdempotencyReceipt {
  trip_id: string;
  idempotency_key: string;
  payload_hash: string;
  resulting_version: number;
  resulting_decision: string;
  resulting_risk: string;
  created_at_utc: string;
  replayed: boolean;
}

export const api = {
  getCorridorStatus: (mode: Mode, speedKmh = 75, signal?: AbortSignal) =>
    req<CorridorStatusResponse>(`/corridor/status?mode=${mode}&speed_kmh=${speedKmh}`, { signal }),
  getBenchmark: () => req<BenchmarkReport>("/benchmark"),
  getTrip: (tripId: string) => req<{ trip: TripRecord }>(`/trips/${tripId}`),
  createTrip: (mode: Mode, referenceSpeedKmh = 75, idempotencyKey?: string) => {
    const key = idempotencyKey ?? uidKey("create");
    return req<{ trip: TripRecord; receipt: IdempotencyReceipt }>("/trips", {
      method: "POST",
      headers: { "Idempotency-Key": key },
      body: JSON.stringify({
        mode,
        departure_label: "05:30 IST Noida → Agra",
        reference_speed_kmh: referenceSpeedKmh,
        profile: "damp",
      }),
    });
  },
  evaluateTrip: (
    tripId: string,
    expectedVersion: number,
    scenario: "simulated_40m" | "live",
    idempotencyKey?: string,
  ) =>
    req<{
      trip: TripRecord;
      assessment: Assessment;
      policy: PolicyOutcome | null;
      receipt: IdempotencyReceipt;
    }>(`/trips/${tripId}/evaluate`, {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey ?? uidKey("eval") },
      body: JSON.stringify({
        expected_version: expectedVersion,
        scenario,
      }),
    }),
  decideTrip: (
    tripId: string,
    expectedVersion: number,
    action: "HOLD" | "ACKNOWLEDGE_RISK" | "REQUEST_REVIEW" | "CANCEL",
    note = "",
    idempotencyKey?: string,
  ) =>
    req<{ trip: TripRecord; policy: PolicyOutcome | null; receipt: IdempotencyReceipt }>(
      `/trips/${tripId}/decision`,
      {
        method: "POST",
        headers: { "Idempotency-Key": idempotencyKey ?? uidKey(action.toLowerCase()) },
        body: JSON.stringify({
          expected_version: expectedVersion,
          action,
          note,
        }),
      },
    ),
  getAudit: (tripId: string) =>
    req<{ trip_id: string; events: AuditEvent[]; count: number }>(`/trips/${tripId}/audit`),
  runConcurrencyDemo: (tripId: string, threads = 20) =>
    req<ConcurrencyDemoResult>(`/dev/trips/${tripId}/concurrency-demo`, {
      method: "POST",
      body: JSON.stringify({ threads }),
    }),
};
