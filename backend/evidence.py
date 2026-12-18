"""Fail-closed evidence freshness, connectivity, spatial uncertainty, and risk engine.

Maintains strict separation between:
- Connectivity: ONLINE | OFFLINE | DEGRADED
- Freshness: FRESH | STALE | MISSING
- Risk: HIGH_RISK | INSUFFICIENT_EVIDENCE | LOWER_ESTIMATED_RISK

Key safety invariants:
- Missing, stale, offline, or invalid evidence NEVER yields LOWER_ESTIMATED_RISK.
- OFFLINE does not automatically mean STALE; cached observations keep original timestamps.
- Future timestamps beyond `future_tolerance_minutes` are rejected and flagged.
- Fresh hazard evidence is preserved even when another source is missing or offline.
- A single distant airport reporting good visibility cannot establish LOWER_ESTIMATED_RISK
  for the full 165 km Yamuna Expressway corridor.
- Internal stopping-distance comparisons use unrounded physics values.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from backend.physics import DAMP_PROFILE, DRY_PROFILE, SurfaceProfile, stopping_distance
from backend.weather import NormalizedForecastPoint, NormalizedObservation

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
DEFAULT_FUTURE_TOLERANCE_MINUTES: float = 5.0
DEFAULT_MAX_STATION_DISTANCE_KM: float = 50.0
DEFAULT_CONFLICT_RATIO: float = 2.0


@dataclass(frozen=True, slots=True)
class ObservationEvaluation:
    """Evaluated freshness and validity of a single airport METAR observation."""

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


@dataclass(frozen=True, slots=True)
class CorridorRiskAssessment:
    """Complete, auditable corridor risk assessment."""

    evaluated_at_utc: datetime
    connectivity: str
    freshness: str
    risk: str
    reference_speed_kmh: float
    profile_name: str
    modeled_stopping_distance_m: float
    minimum_fresh_visibility_m: float | None
    visibility_margin_m: float | None
    freshness_threshold_minutes: float
    future_tolerance_minutes: float
    sources_conflict: bool
    conflict_details: tuple[str, ...]
    spatial_uncertainty_notes: tuple[str, ...]
    rationale: tuple[str, ...]
    observations: tuple[ObservationEvaluation, ...]
    disclaimer: str = (
        "Experimental decision-support assessment only. Never a guarantee of road safety "
        "or authorization to travel."
    )


def _to_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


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
    """Evaluate age, future-timestamp validity, effective visibility, and spatial proximity."""
    now = _to_utc(now_utc)
    obs_time = _to_utc(obs.observed_at_utc)
    age_min = (now - obs_time).total_seconds() / 60.0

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
    if (
        eff_vis is not None
        and vis.directional_visibility_m is not None
        and vis.directional_visibility_m < eff_vis
    ):
        eff_vis = vis.directional_visibility_m
        flags.append(
            f"DIRECTIONAL_MINIMUM_APPLIED ({vis.directional_token} < prevailing {vis.raw_token})"
        )

    if eff_vis is None:
        flags.append(f"MISSING_OR_INVALID_VISIBILITY ({vis.qualifier})")

    within_radius = obs.distance_to_corridor_km <= max_station_distance_km
    if not within_radius:
        flags.append(
            f"DISTANT_STATION ({obs.distance_to_corridor_km:.1f} km > "
            f"{max_station_distance_km:.1f} km corridor radius)"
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
    )


def assess_corridor_risk(
    *,
    observations: list[NormalizedObservation],
    forecasts: list[NormalizedForecastPoint],
    connectivity: str,
    now_utc: datetime,
    reference_speed_kmh: float = 75.0,
    profile: SurfaceProfile = DAMP_PROFILE,
    freshness_threshold_minutes: float = DEFAULT_FRESHNESS_THRESHOLD_MINUTES,
    future_tolerance_minutes: float = DEFAULT_FUTURE_TOLERANCE_MINUTES,
    max_station_distance_km: float = DEFAULT_MAX_STATION_DISTANCE_KM,
    conflict_ratio_threshold: float = DEFAULT_CONFLICT_RATIO,
) -> CorridorRiskAssessment:
    """Classify corridor fog risk fail-closed across observations and forecasts."""
    now = _to_utc(now_utc)
    if freshness_threshold_minutes <= 0:
        raise ValueError("freshness_threshold_minutes must be > 0")
    if future_tolerance_minutes < 0:
        raise ValueError("future_tolerance_minutes must be >= 0")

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

    usable_fresh_obs = [
        e
        for e in obs_evals
        if e.freshness == FRESHNESS_FRESH
        and not e.rejected_future
        and e.effective_visibility_m is not None
    ]
    stale_obs = [e for e in obs_evals if e.freshness == FRESHNESS_STALE]

    usable_fresh_forecasts: list[NormalizedForecastPoint] = []
    for fc in forecasts:
        fc_age_min = (now - _to_utc(fc.valid_at_utc)).total_seconds() / 60.0
        if (
            -future_tolerance_minutes <= fc_age_min <= freshness_threshold_minutes
            and fc.visibility_m is not None
        ):
            usable_fresh_forecasts.append(fc)

    # Determine overall evidence freshness (independent of connectivity!)
    if usable_fresh_obs or usable_fresh_forecasts:
        overall_freshness = FRESHNESS_FRESH
    elif stale_obs:
        overall_freshness = FRESHNESS_STALE
    else:
        overall_freshness = FRESHNESS_MISSING

    # Collect fresh visibility readings (preserving hazard even if another source is missing)
    fresh_vis_values: list[float] = [
        e.effective_visibility_m for e in usable_fresh_obs if e.effective_visibility_m is not None
    ] + [fc.visibility_m for fc in usable_fresh_forecasts if fc.visibility_m is not None]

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
            fc.visibility_m for fc in usable_fresh_forecasts if fc.visibility_m is not None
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

    # Spatial uncertainty assessment
    spatial_notes: list[str] = []
    nearby_fresh_stations = {e.station_icao for e in usable_fresh_obs if e.within_corridor_radius}
    distant_fresh_stations = {
        e.station_icao for e in usable_fresh_obs if not e.within_corridor_radius
    }
    covered_forecast_waypoints = {fc.waypoint_id for fc in usable_fresh_forecasts}

    if distant_fresh_stations:
        spatial_notes.append(
            f"Station(s) {sorted(distant_fresh_stations)} exceed {max_station_distance_km:.0f} km "
            "corridor radius and cannot independently establish lower corridor risk."
        )
    if len(nearby_fresh_stations) < 2:
        spatial_notes.append(
            f"Only {len(nearby_fresh_stations)} fresh nearby airport station(s) within "
            f"{max_station_distance_km:.0f} km of the 165 km corridor."
        )
    if len(covered_forecast_waypoints) < 2:
        spatial_notes.append(
            f"Corridor forecast coverage spans {len(covered_forecast_waypoints)} waypoint(s) "
            "(minimum 2 required for corridor-wide lower-risk classification)."
        )

    # Risk classification (strictly fail-closed)
    rationale: list[str] = []

    # Rule 1: Preserve fresh hazard evidence even if another source is missing or offline!
    if min_fresh_vis is not None and min_fresh_vis < stop_d:
        risk = RISK_HIGH
        rationale.append(
            f"Fresh visibility ({min_fresh_vis:.1f} m) is below modeled {profile.name} "
            f"stopping distance ({stop_d:.1f} m at {reference_speed_kmh:.0f} km/h; "
            f"dry reference {dry_stop_d:.1f} m)."
        )
        if connectivity != CONNECTIVITY_ONLINE:
            rationale.append(
                f"Hazard preserved under {connectivity} connectivity from cached/partial evidence."
            )
    # Rule 2: Missing, stale, or offline evidence without a confirmed fresh hazard -> INSUFFICIENT
    elif overall_freshness != FRESHNESS_FRESH:
        risk = RISK_INSUFFICIENT
        rationale.append(
            f"Evidence freshness is {overall_freshness} (threshold "
            f"{freshness_threshold_minutes:.0f} min prototype policy assumption); failing closed."
        )
    elif connectivity == CONNECTIVITY_OFFLINE:
        risk = RISK_INSUFFICIENT
        rationale.append(
            "Connectivity is OFFLINE; cached evidence without a confirmed hazard cannot "
            "establish LOWER_ESTIMATED_RISK."
        )
    # Rule 3: Spatial coverage gate — distant or sparse single-airport evidence cannot clear it
    elif len(nearby_fresh_stations) == 0:
        risk = RISK_INSUFFICIENT
        rationale.append(
            "No fresh METAR station within corridor proximity radius; distant airport readings "
            "cannot independently establish LOWER_ESTIMATED_RISK for the expressway."
        )
    elif len(nearby_fresh_stations) < 2 and len(covered_forecast_waypoints) < 2:
        risk = RISK_INSUFFICIENT
        rationale.append(
            "Insufficient corridor spatial coverage (single nearby station without multi-waypoint "
            "corridor forecast support); failing closed."
        )
    else:
        risk = RISK_LOWER_ESTIMATED
        rationale.append(
            f"Fresh online multi-point evidence ({min_fresh_vis:.1f} m min visibility) exceeds "
            f"modeled {profile.name} stopping distance ({stop_d:.1f} m). "
            "This is a lower estimated risk, NOT a guarantee of road safety."
        )
        if sources_conflict:
            rationale.append(
                "Source divergence detected between airport METAR and corridor forecast; "
                "review provenance and station distance carefully."
            )

    return CorridorRiskAssessment(
        evaluated_at_utc=now,
        connectivity=connectivity,
        freshness=overall_freshness,
        risk=risk,
        reference_speed_kmh=reference_speed_kmh,
        profile_name=profile.name,
        modeled_stopping_distance_m=stop_d,
        minimum_fresh_visibility_m=min_fresh_vis,
        visibility_margin_m=margin,
        freshness_threshold_minutes=freshness_threshold_minutes,
        future_tolerance_minutes=future_tolerance_minutes,
        sources_conflict=sources_conflict,
        conflict_details=tuple(conflict_details),
        spatial_uncertainty_notes=tuple(spatial_notes),
        rationale=tuple(rationale),
        observations=obs_evals,
    )


def assessment_to_dict(assessment: CorridorRiskAssessment) -> dict[str, Any]:
    """Serialize CorridorRiskAssessment with unrounded internals and rounded display block."""
    return {
        "evaluated_at_utc": assessment.evaluated_at_utc.isoformat(),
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
        "future_tolerance_minutes": assessment.future_tolerance_minutes,
        "sources_conflict": assessment.sources_conflict,
        "conflict_details": list(assessment.conflict_details),
        "spatial_uncertainty_notes": list(assessment.spatial_uncertainty_notes),
        "rationale": list(assessment.rationale),
        "disclaimer": assessment.disclaimer,
    }
