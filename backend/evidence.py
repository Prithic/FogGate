"""Fail-closed evidence freshness, connectivity, spatial uncertainty, and risk engine.

Maintains strict separation between:
- Mode: LIVE | REPLAY | SIMULATION
- Connectivity: ONLINE | OFFLINE | DEGRADED
- Freshness: FRESH | STALE | MISSING
- Risk: HIGH_RISK | INSUFFICIENT_EVIDENCE | LOWER_ESTIMATED_RISK

Key safety invariants:
- Missing, stale, offline, degraded, conflicting, or invalid evidence NEVER yields
  LOWER_ESTIMATED_RISK.
- OFFLINE does not automatically mean STALE; cached observations keep original timestamps.
- Forecast retrieval age is tracked separately from forecast valid time.
- Historical replay and simulated data can NEVER contaminate LIVE assessments.
- Future timestamps beyond `future_tolerance_minutes` are rejected and flagged.
- Fresh hazard evidence is preserved even when another source is missing, degraded,
  offline, or conflicting.
- Lower-risk classification requires usable fresh forecast coverage across all configured
  corridor waypoints (default: noida, jewar, mathura, agra).
- Qualified visibility bounds (e.g. CAVOK/9999 lower bound, 0000/M1/4SM upper bound) are
  preserved in evaluations and serialized outputs.
- Internal stopping-distance comparisons use unrounded physics values.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from backend.physics import DAMP_PROFILE, DRY_PROFILE, SurfaceProfile, stopping_distance
from backend.weather import (
    CORRIDOR_WAYPOINTS,
    DISTANCE_METRIC_NEAREST_WAYPOINT,
    MODE_LIVE,
    MODE_REPLAY,
    MODE_SIMULATION,
    PROVENANCE_CACHED_OBSERVATION,
    PROVENANCE_HISTORICAL_REPLAY,
    PROVENANCE_LIVE_FORECAST,
    PROVENANCE_LIVE_OBSERVATION,
    PROVENANCE_SIMULATED_TEST,
    VALID_MODES,
    NormalizedForecastPoint,
    NormalizedObservation,
)

CONNECTIVITY_ONLINE = "ONLINE"
CONNECTIVITY_OFFLINE = "OFFLINE"
CONNECTIVITY_DEGRADED = "DEGRADED"

FRESHNESS_FRESH = "FRESH"
FRESHNESS_STALE = "STALE"
FRESHNESS_MISSING = "MISSING"

RISK_HIGH = "HIGH_RISK"
RISK_INSUFFICIENT = "INSUFFICIENT_EVIDENCE"
RISK_LOWER_ESTIMATED = "LOWER_ESTIMATED_RISK"

DEFAULT_FRESHNESS_THRESHOLD_MINUTES: float = 90.0
DEFAULT_FORECAST_RETRIEVAL_MAX_AGE_MINUTES: float = 90.0
DEFAULT_FUTURE_TOLERANCE_MINUTES: float = 5.0
DEFAULT_MAX_STATION_DISTANCE_KM: float = 50.0
DEFAULT_CONFLICT_RATIO: float = 2.0
DEFAULT_REQUIRED_WAYPOINT_IDS: tuple[str, ...] = tuple(wp["id"] for wp in CORRIDOR_WAYPOINTS)

ALLOWED_OBSERVATION_PROVENANCES: dict[str, frozenset[str]] = {
    MODE_LIVE: frozenset({PROVENANCE_LIVE_OBSERVATION, PROVENANCE_CACHED_OBSERVATION}),
    MODE_REPLAY: frozenset({PROVENANCE_HISTORICAL_REPLAY}),
    MODE_SIMULATION: frozenset({PROVENANCE_SIMULATED_TEST}),
}

ALLOWED_FORECAST_PROVENANCES: dict[str, frozenset[str]] = {
    MODE_LIVE: frozenset({PROVENANCE_LIVE_FORECAST}),
    MODE_REPLAY: frozenset({PROVENANCE_HISTORICAL_REPLAY}),
    MODE_SIMULATION: frozenset({PROVENANCE_SIMULATED_TEST}),
}


@dataclass(frozen=True, slots=True)
class ObservationEvaluation:
    """Evaluated freshness, validity, spatial proximity, and qualifiers of a METAR obs."""

    station_icao: str
    provenance: str
    observed_at_utc: datetime
    age_minutes: float
    freshness: str
    rejected_future: bool
    effective_visibility_m: float | None
    distance_to_corridor_km: float
    within_corridor_radius: bool
    flags: tuple[str, ...]
    nearest_waypoint_id: str = ""
    nearest_waypoint_name: str = ""
    distance_metric: str = DISTANCE_METRIC_NEAREST_WAYPOINT
    retrieved_at_utc: datetime | None = None
    visibility_is_lower_bound: bool = False
    visibility_is_upper_bound: bool = False
    visibility_qualifier: str = "UNKNOWN"
    visibility_source_unit: str = "unknown"
    visibility_raw_token: str | None = None
    directional_visibility_m: float | None = None
    directional_token: str | None = None


@dataclass(frozen=True, slots=True)
class ForecastEvaluation:
    """Evaluated validity, separate retrieval age, and unit check for a forecast waypoint."""

    waypoint_id: str
    waypoint_name: str
    provenance: str
    valid_at_utc: datetime
    retrieved_at_utc: datetime | None
    valid_age_minutes: float
    retrieval_age_minutes: float | None
    freshness: str
    rejected_future: bool
    visibility_m: float | None
    visibility_unit: str
    units_validated: bool
    flags: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CorridorRiskAssessment:
    """Complete, auditable corridor risk assessment."""

    evaluated_at_utc: datetime
    mode: str
    connectivity: str
    freshness: str
    risk: str
    reference_speed_kmh: float
    profile_name: str
    modeled_stopping_distance_m: float
    minimum_fresh_visibility_m: float | None
    visibility_margin_m: float | None
    freshness_threshold_minutes: float
    forecast_retrieval_max_age_minutes: float
    future_tolerance_minutes: float
    sources_conflict: bool
    conflict_details: tuple[str, ...]
    spatial_uncertainty_notes: tuple[str, ...]
    rationale: tuple[str, ...]
    observations: tuple[ObservationEvaluation, ...]
    forecasts: tuple[ForecastEvaluation, ...] = ()
    required_waypoint_ids: tuple[str, ...] = DEFAULT_REQUIRED_WAYPOINT_IDS
    covered_forecast_waypoints: tuple[str, ...] = ()
    missing_forecast_waypoints: tuple[str, ...] = ()
    distance_metric: str = DISTANCE_METRIC_NEAREST_WAYPOINT
    disclaimer: str = (
        "Experimental decision-support assessment only. Never a guarantee of road safety "
        "or authorization to travel."
    )


def _to_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _validate_threshold(
    value: Any, name: str, *, min_value: float = 0.0, allow_equal: bool = False
) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f"{name} must be a real number, got {type(value).__name__}")
    val = float(value)
    if not math.isfinite(val):
        raise ValueError(f"{name} must be finite (not NaN or Inf), got {value!r}")
    if allow_equal:
        if val < min_value:
            raise ValueError(f"{name} must be >= {min_value}, got {val}")
    elif val <= min_value:
        raise ValueError(f"{name} must be > {min_value}, got {val}")
    return val


def classify_connectivity(
    *,
    metar_fetch_ok: bool,
    forecast_fetch_ok: bool,
) -> str:
    """Classify connectivity independently from evidence freshness."""
    if metar_fetch_ok and forecast_fetch_ok:
        return CONNECTIVITY_ONLINE
    if not metar_fetch_ok and not forecast_fetch_ok:
        return CONNECTIVITY_OFFLINE
    return CONNECTIVITY_DEGRADED


def evaluate_observation(
    obs: NormalizedObservation,
    *,
    now_utc: datetime,
    freshness_threshold_minutes: float = DEFAULT_FRESHNESS_THRESHOLD_MINUTES,
    future_tolerance_minutes: float = DEFAULT_FUTURE_TOLERANCE_MINUTES,
    max_station_distance_km: float = DEFAULT_MAX_STATION_DISTANCE_KM,
) -> ObservationEvaluation:
    """Evaluate age, future-timestamp validity, effective visibility, bounds, and proximity."""
    now = _to_utc(now_utc)
    obs_time = _to_utc(obs.observed_at_utc)
    age_min = (now - obs_time).total_seconds() / 60.0
    ret_time = _to_utc(obs.retrieved_at_utc) if obs.retrieved_at_utc is not None else None

    flags: list[str] = []
    rejected_future = False
    if age_min < -future_tolerance_minutes:
        rejected_future = True
        freshness = FRESHNESS_MISSING
        flags.append(
            f"FUTURE_TIMESTAMP_REJECTED (ahead by {abs(age_min):.1f} min > "
            f"{future_tolerance_minutes:.1f} min tolerance)"
        )
    elif age_min > freshness_threshold_minutes:
        freshness = FRESHNESS_STALE
        flags.append(
            f"STALE_OBSERVATION (age {age_min:.1f} min > "
            f"{freshness_threshold_minutes:.1f} min policy assumption)"
        )
    else:
        freshness = FRESHNESS_FRESH

    # Conservative effective visibility: include directional minimum if lower than prevailing
    vis = obs.visibility
    eff_vis = vis.visibility_m
    is_lower_bound = vis.is_lower_bound
    is_upper_bound = vis.is_upper_bound
    qualifier = vis.qualifier
    raw_token = vis.raw_token

    if eff_vis is not None and (not math.isfinite(eff_vis) or eff_vis < 0.0):
        flags.append(f"INVALID_VISIBILITY_VALUE ({eff_vis!r})")
        eff_vis = None

    if (
        eff_vis is not None
        and vis.directional_visibility_m is not None
        and math.isfinite(vis.directional_visibility_m)
        and 0.0 <= vis.directional_visibility_m < eff_vis
    ):
        eff_vis = vis.directional_visibility_m
        is_lower_bound = False
        is_upper_bound = False
        qualifier = "DIRECTIONAL_MINIMUM"
        flags.append(
            f"DIRECTIONAL_MINIMUM_APPLIED ({vis.directional_token} < prevailing {vis.raw_token})"
        )

    if is_lower_bound:
        flags.append(f"LOWER_BOUND_VISIBILITY ({qualifier}: >= {eff_vis:.0f} m)")
    if is_upper_bound:
        flags.append(f"UPPER_BOUND_VISIBILITY ({qualifier}: < {eff_vis:.0f} m)")

    if eff_vis is None:
        flags.append(f"MISSING_OR_INVALID_VISIBILITY ({qualifier})")

    within_radius = obs.distance_to_corridor_km <= max_station_distance_km
    if not within_radius:
        flags.append(
            f"DISTANT_STATION ({obs.distance_to_corridor_km:.1f} km > "
            f"{max_station_distance_km:.1f} km nearest-waypoint radius)"
        )

    return ObservationEvaluation(
        station_icao=obs.station_icao,
        provenance=obs.provenance,
        observed_at_utc=obs_time,
        age_minutes=age_min,
        freshness=freshness,
        rejected_future=rejected_future,
        effective_visibility_m=eff_vis,
        distance_to_corridor_km=obs.distance_to_corridor_km,
        within_corridor_radius=within_radius,
        flags=tuple(flags),
        nearest_waypoint_id=obs.nearest_waypoint_id,
        nearest_waypoint_name=obs.nearest_waypoint_name,
        distance_metric=obs.distance_metric,
        retrieved_at_utc=ret_time,
        visibility_is_lower_bound=is_lower_bound,
        visibility_is_upper_bound=is_upper_bound,
        visibility_qualifier=qualifier,
        visibility_source_unit=vis.source_unit,
        visibility_raw_token=raw_token,
        directional_visibility_m=vis.directional_visibility_m,
        directional_token=vis.directional_token,
    )


def evaluate_forecast_point(
    fc: NormalizedForecastPoint,
    *,
    now_utc: datetime,
    freshness_threshold_minutes: float = DEFAULT_FRESHNESS_THRESHOLD_MINUTES,
    forecast_retrieval_max_age_minutes: float = DEFAULT_FORECAST_RETRIEVAL_MAX_AGE_MINUTES,
    future_tolerance_minutes: float = DEFAULT_FUTURE_TOLERANCE_MINUTES,
) -> ForecastEvaluation:
    """Evaluate forecast valid time, retrieval age, and unit/numeric integrity separately."""
    now = _to_utc(now_utc)
    valid_time = _to_utc(fc.valid_at_utc)
    valid_age_min = (now - valid_time).total_seconds() / 60.0

    ret_time = _to_utc(fc.retrieved_at_utc) if fc.retrieved_at_utc is not None else None
    retrieval_age_min = (now - ret_time).total_seconds() / 60.0 if ret_time is not None else None

    flags: list[str] = []
    rejected_future = False

    if ret_time is None:
        flags.append("MISSING_RETRIEVAL_TIMESTAMP")
        freshness = FRESHNESS_MISSING
    elif valid_age_min < -future_tolerance_minutes:
        rejected_future = True
        freshness = FRESHNESS_MISSING
        flags.append(
            f"FUTURE_FORECAST_VALID_TIME_REJECTED (ahead by {abs(valid_age_min):.1f} min > "
            f"{future_tolerance_minutes:.1f} min tolerance)"
        )
    elif retrieval_age_min is not None and retrieval_age_min < -future_tolerance_minutes:
        rejected_future = True
        freshness = FRESHNESS_MISSING
        flags.append(
            f"FUTURE_FORECAST_RETRIEVAL_REJECTED (ahead by {abs(retrieval_age_min):.1f} min > "
            f"{future_tolerance_minutes:.1f} min tolerance)"
        )
    elif valid_age_min > freshness_threshold_minutes:
        freshness = FRESHNESS_STALE
        flags.append(
            f"STALE_FORECAST_VALID_TIME (age {valid_age_min:.1f} min > "
            f"{freshness_threshold_minutes:.1f} min policy assumption)"
        )
    elif retrieval_age_min is not None and retrieval_age_min > forecast_retrieval_max_age_minutes:
        freshness = FRESHNESS_STALE
        flags.append(
            f"STALE_FORECAST_RETRIEVAL (retrieval age {retrieval_age_min:.1f} min > "
            f"{forecast_retrieval_max_age_minutes:.1f} min policy assumption)"
        )
    else:
        freshness = FRESHNESS_FRESH

    vis_m = fc.visibility_m
    if fc.visibility_unit != "m":
        flags.append(f"INVALID_FORECAST_UNIT ({fc.visibility_unit!r}, expected 'm')")
        vis_m = None
    if not fc.units_validated:
        flags.append("UNVALIDATED_FORECAST_UNITS")
        vis_m = None
    if vis_m is None or isinstance(vis_m, bool) or not math.isfinite(vis_m) or vis_m < 0.0:
        if fc.visibility_unit == "m" and fc.units_validated:
            flags.append(f"MISSING_OR_INVALID_FORECAST_VISIBILITY ({fc.visibility_m!r})")
        vis_m = None

    return ForecastEvaluation(
        waypoint_id=fc.waypoint_id,
        waypoint_name=fc.waypoint_name,
        provenance=fc.provenance,
        valid_at_utc=valid_time,
        retrieved_at_utc=ret_time,
        valid_age_minutes=valid_age_min,
        retrieval_age_minutes=retrieval_age_min,
        freshness=freshness,
        rejected_future=rejected_future,
        visibility_m=vis_m,
        visibility_unit=fc.visibility_unit,
        units_validated=fc.units_validated,
        flags=tuple(flags),
    )


def _validate_mode_provenance(
    mode: str,
    observations: list[NormalizedObservation],
    forecasts: list[NormalizedForecastPoint],
) -> None:
    if mode not in VALID_MODES:
        raise ValueError(f"Invalid assessment mode {mode!r}; expected one of {sorted(VALID_MODES)}")
    allowed_obs = ALLOWED_OBSERVATION_PROVENANCES[mode]
    for obs in observations:
        if obs.provenance not in allowed_obs:
            raise ValueError(
                f"Observation {obs.station_icao} has provenance {obs.provenance!r}, "
                f"which is forbidden in {mode} mode (allowed: {sorted(allowed_obs)})."
            )
    allowed_fc = ALLOWED_FORECAST_PROVENANCES[mode]
    for fc in forecasts:
        if fc.provenance not in allowed_fc:
            raise ValueError(
                f"Forecast waypoint {fc.waypoint_id!r} has provenance {fc.provenance!r}, "
                f"which is forbidden in {mode} mode (allowed: {sorted(allowed_fc)})."
            )


def assess_corridor_risk(
    *,
    observations: list[NormalizedObservation],
    forecasts: list[NormalizedForecastPoint],
    connectivity: str,
    now_utc: datetime,
    mode: str = MODE_LIVE,
    reference_speed_kmh: float = 75.0,
    profile: SurfaceProfile = DAMP_PROFILE,
    freshness_threshold_minutes: float = DEFAULT_FRESHNESS_THRESHOLD_MINUTES,
    forecast_retrieval_max_age_minutes: float = DEFAULT_FORECAST_RETRIEVAL_MAX_AGE_MINUTES,
    future_tolerance_minutes: float = DEFAULT_FUTURE_TOLERANCE_MINUTES,
    max_station_distance_km: float = DEFAULT_MAX_STATION_DISTANCE_KM,
    conflict_ratio_threshold: float = DEFAULT_CONFLICT_RATIO,
    required_waypoint_ids: tuple[str, ...] = DEFAULT_REQUIRED_WAYPOINT_IDS,
) -> CorridorRiskAssessment:
    """Classify corridor fog risk fail-closed across observations and forecasts."""
    now = _to_utc(now_utc)
    freshness_threshold_minutes = _validate_threshold(
        freshness_threshold_minutes, "freshness_threshold_minutes", min_value=0.0
    )
    forecast_retrieval_max_age_minutes = _validate_threshold(
        forecast_retrieval_max_age_minutes,
        "forecast_retrieval_max_age_minutes",
        min_value=0.0,
    )
    future_tolerance_minutes = _validate_threshold(
        future_tolerance_minutes,
        "future_tolerance_minutes",
        min_value=0.0,
        allow_equal=True,
    )
    max_station_distance_km = _validate_threshold(
        max_station_distance_km, "max_station_distance_km", min_value=0.0
    )
    conflict_ratio_threshold = _validate_threshold(
        conflict_ratio_threshold, "conflict_ratio_threshold", min_value=1.0
    )

    _validate_mode_provenance(mode, observations, forecasts)

    # Unrounded internal stopping distance for risk threshold comparison
    stop_d = stopping_distance(reference_speed_kmh, profile.reaction_time_s, profile.friction_mu)
    dry_stop_d = stopping_distance(
        reference_speed_kmh, DRY_PROFILE.reaction_time_s, DRY_PROFILE.friction_mu
    )

    obs_evals = tuple(
        evaluate_observation(
            obs,
            now_utc=now,
            freshness_threshold_minutes=freshness_threshold_minutes,
            future_tolerance_minutes=future_tolerance_minutes,
            max_station_distance_km=max_station_distance_km,
        )
        for obs in observations
    )

    fc_evals = tuple(
        evaluate_forecast_point(
            fc,
            now_utc=now,
            freshness_threshold_minutes=freshness_threshold_minutes,
            forecast_retrieval_max_age_minutes=forecast_retrieval_max_age_minutes,
            future_tolerance_minutes=future_tolerance_minutes,
        )
        for fc in forecasts
    )

    usable_fresh_obs = [
        e
        for e in obs_evals
        if e.freshness == FRESHNESS_FRESH
        and not e.rejected_future
        and e.effective_visibility_m is not None
    ]
    stale_obs = [e for e in obs_evals if e.freshness == FRESHNESS_STALE]

    usable_fresh_forecasts = [
        fe
        for fe in fc_evals
        if fe.freshness == FRESHNESS_FRESH
        and not fe.rejected_future
        and fe.visibility_m is not None
    ]
    stale_forecasts = [fe for fe in fc_evals if fe.freshness == FRESHNESS_STALE]

    # Determine overall evidence freshness (independent of connectivity!)
    if usable_fresh_obs or usable_fresh_forecasts:
        overall_freshness = FRESHNESS_FRESH
    elif stale_obs or stale_forecasts:
        overall_freshness = FRESHNESS_STALE
    else:
        overall_freshness = FRESHNESS_MISSING

    # Collect fresh visibility readings (preserving hazard even if another source is missing)
    fresh_vis_values: list[float] = [
        e.effective_visibility_m for e in usable_fresh_obs if e.effective_visibility_m is not None
    ] + [fe.visibility_m for fe in usable_fresh_forecasts if fe.visibility_m is not None]

    upper_bound_hazard = any(
        e.visibility_is_upper_bound
        and e.effective_visibility_m is not None
        and e.effective_visibility_m <= stop_d
        for e in usable_fresh_obs
    )
    any_upper_bound_obs = any(
        e.visibility_is_upper_bound and e.effective_visibility_m is not None
        for e in usable_fresh_obs
    )

    min_fresh_vis = min(fresh_vis_values) if fresh_vis_values else None
    margin = (min_fresh_vis - stop_d) if min_fresh_vis is not None else None

    # Conflict detection between fresh airport observations and fresh corridor forecasts
    conflict_details: list[str] = []
    if usable_fresh_obs and usable_fresh_forecasts:
        min_obs_vis = min(
            e.effective_visibility_m
            for e in usable_fresh_obs
            if e.effective_visibility_m is not None
        )
        min_fc_vis = min(
            fe.visibility_m for fe in usable_fresh_forecasts if fe.visibility_m is not None
        )
        hi = max(min_obs_vis, min_fc_vis)
        lo = min(min_obs_vis, min_fc_vis)
        if lo == 0.0 and hi > 0.0:
            conflict_details.append(
                f"Severe source divergence: minimum obs={min_obs_vis:.0f} m vs "
                f"minimum forecast={min_fc_vis:.0f} m."
            )
        elif lo > 0.0 and (hi / lo) >= conflict_ratio_threshold:
            conflict_details.append(
                f"Source divergence ({hi / lo:.1f}x): minimum airport METAR={min_obs_vis:.0f} m "
                f"vs minimum Open-Meteo corridor forecast={min_fc_vis:.0f} m."
            )
        obs_deficit = min_obs_vis < stop_d
        fc_deficit = min_fc_vis < stop_d
        if obs_deficit != fc_deficit:
            conflict_details.append(
                "Threshold disagreement: one source indicates a visibility deficit below "
                f"modeled stopping distance ({stop_d:.1f} m) while the other does not."
            )

    sources_conflict = len(conflict_details) > 0

    # Spatial uncertainty & full configured waypoint coverage assessment
    spatial_notes: list[str] = []
    nearby_fresh_stations = {e.station_icao for e in usable_fresh_obs if e.within_corridor_radius}
    distant_fresh_stations = {
        e.station_icao for e in usable_fresh_obs if not e.within_corridor_radius
    }
    covered_forecast_waypoints = tuple(sorted({fe.waypoint_id for fe in usable_fresh_forecasts}))
    missing_forecast_waypoints = tuple(
        wp_id for wp_id in required_waypoint_ids if wp_id not in covered_forecast_waypoints
    )

    if distant_fresh_stations:
        spatial_notes.append(
            f"Station(s) {sorted(distant_fresh_stations)} exceed {max_station_distance_km:.0f} km "
            "nearest-waypoint radius and cannot independently establish lower corridor risk."
        )
    if len(nearby_fresh_stations) < 2:
        spatial_notes.append(
            f"Only {len(nearby_fresh_stations)} fresh nearby airport station(s) within "
            f"{max_station_distance_km:.0f} km of a sampled corridor waypoint."
        )
    if missing_forecast_waypoints:
        spatial_notes.append(
            f"Corridor forecast missing usable fresh coverage for waypoint(s): "
            f"{list(missing_forecast_waypoints)}."
        )

    # Risk classification (strictly fail-closed)
    rationale: list[str] = []

    # Rule 1: Preserve fresh hazard evidence even if another source is missing, degraded,
    # offline, or conflicting!
    if (min_fresh_vis is not None and min_fresh_vis < stop_d) or upper_bound_hazard:
        risk = RISK_HIGH
        if upper_bound_hazard and (min_fresh_vis is None or min_fresh_vis >= stop_d):
            rationale.append(
                "Qualified upper-bound visibility observation does not exceed modeled "
                f"{profile.name} stopping distance ({stop_d:.1f} m at "
                f"{reference_speed_kmh:.0f} km/h)."
            )
        else:
            rationale.append(
                f"Fresh visibility ({min_fresh_vis:.1f} m) is below modeled {profile.name} "
                f"stopping distance ({stop_d:.1f} m at {reference_speed_kmh:.0f} km/h; "
                f"dry reference {dry_stop_d:.1f} m)."
            )
        if connectivity != CONNECTIVITY_ONLINE:
            rationale.append(
                f"Hazard preserved under {connectivity} connectivity from cached/partial evidence."
            )
        if sources_conflict:
            rationale.append(
                "Hazard preserved despite unresolved conflict between airport METAR and forecast."
            )
    # Rule 2: Missing, stale, offline, or degraded evidence -> INSUFFICIENT_EVIDENCE
    elif overall_freshness != FRESHNESS_FRESH:
        risk = RISK_INSUFFICIENT
        rationale.append(
            f"Evidence freshness is {overall_freshness} (threshold "
            f"{freshness_threshold_minutes:.0f} min policy assumption); failing closed."
        )
    elif connectivity != CONNECTIVITY_ONLINE:
        risk = RISK_INSUFFICIENT
        rationale.append(
            f"Connectivity is {connectivity}; non-online evidence without a confirmed hazard "
            "cannot establish LOWER_ESTIMATED_RISK."
        )
    # Rule 3: Significant unresolved source conflicts -> INSUFFICIENT_EVIDENCE
    elif sources_conflict:
        risk = RISK_INSUFFICIENT
        rationale.append(
            "Significant unresolved conflict between airport METAR observation and corridor "
            "forecast; failing closed to INSUFFICIENT_EVIDENCE."
        )
    # Rule 4: Spatial & full configured waypoint coverage gate
    elif len(nearby_fresh_stations) == 0:
        risk = RISK_INSUFFICIENT
        rationale.append(
            "No fresh METAR station within nearest-waypoint proximity radius; distant airport "
            "readings cannot independently establish LOWER_ESTIMATED_RISK for the expressway."
        )
    elif len(nearby_fresh_stations) < 2:
        risk = RISK_INSUFFICIENT
        rationale.append(
            f"Only {len(nearby_fresh_stations)} nearby fresh METAR station(s); at least 2 "
            "corridor-adjacent stations required for LOWER_ESTIMATED_RISK."
        )
    elif missing_forecast_waypoints:
        risk = RISK_INSUFFICIENT
        rationale.append(
            "Incomplete forecast coverage across configured corridor waypoints "
            f"(missing: {list(missing_forecast_waypoints)}); failing closed."
        )
    elif any_upper_bound_obs:
        risk = RISK_INSUFFICIENT
        rationale.append(
            "Upper-bound visibility observation cannot establish that actual visibility "
            "exceeds modeled stopping distance; failing closed."
        )
    else:
        risk = RISK_LOWER_ESTIMATED
        rationale.append(
            f"Fresh online multi-point evidence ({min_fresh_vis:.1f} m min visibility) exceeds "
            f"modeled {profile.name} stopping distance ({stop_d:.1f} m). "
            "This is a lower estimated risk, NOT a guarantee of road safety."
        )

    return CorridorRiskAssessment(
        evaluated_at_utc=now,
        mode=mode,
        connectivity=connectivity,
        freshness=overall_freshness,
        risk=risk,
        reference_speed_kmh=reference_speed_kmh,
        profile_name=profile.name,
        modeled_stopping_distance_m=stop_d,
        minimum_fresh_visibility_m=min_fresh_vis,
        visibility_margin_m=margin,
        freshness_threshold_minutes=freshness_threshold_minutes,
        forecast_retrieval_max_age_minutes=forecast_retrieval_max_age_minutes,
        future_tolerance_minutes=future_tolerance_minutes,
        sources_conflict=sources_conflict,
        conflict_details=tuple(conflict_details),
        spatial_uncertainty_notes=tuple(spatial_notes),
        rationale=tuple(rationale),
        observations=obs_evals,
        forecasts=fc_evals,
        required_waypoint_ids=required_waypoint_ids,
        covered_forecast_waypoints=covered_forecast_waypoints,
        missing_forecast_waypoints=missing_forecast_waypoints,
    )


def assessment_to_dict(assessment: CorridorRiskAssessment) -> dict[str, Any]:
    """Serialize CorridorRiskAssessment with provenance, ages, distances, bounds, and flags."""
    return {
        "evaluated_at_utc": assessment.evaluated_at_utc.isoformat(),
        "mode": assessment.mode,
        "connectivity": assessment.connectivity,
        "freshness": assessment.freshness,
        "risk": assessment.risk,
        "reference_speed_kmh": assessment.reference_speed_kmh,
        "profile_name": assessment.profile_name,
        "modeled_stopping_distance_m": assessment.modeled_stopping_distance_m,
        "minimum_fresh_visibility_m": assessment.minimum_fresh_visibility_m,
        "visibility_margin_m": assessment.visibility_margin_m,
        "display": {
            "modeled_stopping_distance_m": round(assessment.modeled_stopping_distance_m, 2),
            "minimum_fresh_visibility_m": (
                round(assessment.minimum_fresh_visibility_m, 2)
                if assessment.minimum_fresh_visibility_m is not None
                else None
            ),
            "visibility_margin_m": (
                round(assessment.visibility_margin_m, 2)
                if assessment.visibility_margin_m is not None
                else None
            ),
        },
        "freshness_threshold_minutes": assessment.freshness_threshold_minutes,
        "forecast_retrieval_max_age_minutes": assessment.forecast_retrieval_max_age_minutes,
        "future_tolerance_minutes": assessment.future_tolerance_minutes,
        "sources_conflict": assessment.sources_conflict,
        "conflict_details": list(assessment.conflict_details),
        "spatial_uncertainty_notes": list(assessment.spatial_uncertainty_notes),
        "distance_metric": assessment.distance_metric,
        "required_waypoint_ids": list(assessment.required_waypoint_ids),
        "covered_forecast_waypoints": list(assessment.covered_forecast_waypoints),
        "missing_forecast_waypoints": list(assessment.missing_forecast_waypoints),
        "rationale": list(assessment.rationale),
        "observations": [
            {
                "station_icao": o.station_icao,
                "provenance": o.provenance,
                "observed_at_utc": o.observed_at_utc.isoformat(),
                "retrieved_at_utc": (
                    o.retrieved_at_utc.isoformat() if o.retrieved_at_utc is not None else None
                ),
                "age_minutes": o.age_minutes,
                "freshness": o.freshness,
                "rejected_future": o.rejected_future,
                "nearest_waypoint_id": o.nearest_waypoint_id,
                "nearest_waypoint_name": o.nearest_waypoint_name,
                "distance_to_nearest_waypoint_km": o.distance_to_corridor_km,
                "distance_metric": o.distance_metric,
                "within_corridor_radius": o.within_corridor_radius,
                "effective_visibility_m": o.effective_visibility_m,
                "visibility_is_lower_bound": o.visibility_is_lower_bound,
                "visibility_is_upper_bound": o.visibility_is_upper_bound,
                "visibility_qualifier": o.visibility_qualifier,
                "visibility_source_unit": o.visibility_source_unit,
                "visibility_raw_token": o.visibility_raw_token,
                "directional_visibility_m": o.directional_visibility_m,
                "directional_token": o.directional_token,
                "flags": list(o.flags),
            }
            for o in assessment.observations
        ],
        "forecasts": [
            {
                "waypoint_id": f.waypoint_id,
                "waypoint_name": f.waypoint_name,
                "provenance": f.provenance,
                "valid_at_utc": f.valid_at_utc.isoformat(),
                "retrieved_at_utc": (
                    f.retrieved_at_utc.isoformat() if f.retrieved_at_utc is not None else None
                ),
                "valid_age_minutes": f.valid_age_minutes,
                "retrieval_age_minutes": f.retrieval_age_minutes,
                "freshness": f.freshness,
                "rejected_future": f.rejected_future,
                "visibility_m": f.visibility_m,
                "visibility_unit": f.visibility_unit,
                "units_validated": f.units_validated,
                "flags": list(f.flags),
            }
            for f in assessment.forecasts
        ],
        "disclaimer": assessment.disclaimer,
    }
