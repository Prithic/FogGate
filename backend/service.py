"""Application orchestration service for FogGate trip lifecycle and decisions.

Dependencies flow strictly inward:
    handler -> service -> (weather, evidence, physics, policy, ledger)

Key safety invariants:
- Frontend-provided risk classifications, policy principals, and timestamps are NEVER trusted.
- Human actions always run as authoritative `Dispatcher::"solo-operator"`.
- Evaluation commits always run as authoritative `System::"weather-evaluator"`.
- Every mutation checks Cedar policy first, then commits atomically via `LedgerStore`.
- Policy DENY is never confused with a successful transaction commit.
- `ACKNOWLEDGE_RISK` records awareness only; it NEVER clears a hazard or enables travel.
- `CANCELLED` is strictly terminal.
- Concurrency contention demo runs real threads against the active `LedgerStore`.
"""

from __future__ import annotations

import concurrent.futures
import threading
import uuid
from collections.abc import Callable
from dataclasses import asdict, replace
from datetime import UTC, datetime
from typing import Any

from backend.evidence import (
    CONNECTIVITY_OFFLINE,
    CONNECTIVITY_ONLINE,
    DEFAULT_FRESHNESS_THRESHOLD_MINUTES,
    FRESHNESS_MISSING,
    FRESHNESS_STALE,
    RISK_INSUFFICIENT,
    RISK_LOWER_ESTIMATED,
    CorridorRiskAssessment,
    assess_corridor_risk,
    assessment_to_dict,
    classify_connectivity,
)
from backend.ledger import (
    AuditEvent,
    IdempotencyConflictError,
    LedgerError,
    LedgerStore,
    TripNotFoundError,
    TripRecord,
    VersionConflictError,
    canonical_payload_hash,
    new_event_id,
)
from backend.physics import DAMP_PROFILE, DRY_PROFILE, PROFILES, evaluate_profile_comparison
from backend.policy import (
    AuthoritativeEvidenceState,
    AuthoritativeTripState,
    PolicyEvaluationResult,
    evaluate_policy,
)
from backend.weather import (
    CORRIDOR_WAYPOINTS,
    MODE_LIVE,
    MODE_REPLAY,
    MODE_SIMULATION,
    PROVENANCE_CACHED_OBSERVATION,
    PROVENANCE_LIVE_FORECAST,
    VALID_MODES,
    LiveFeedResult,
    MetarVisibility,
    NormalizedForecastPoint,
    NormalizedObservation,
    build_simulated_40m_scenario,
    fetch_live_corridor_feeds,
)

DISPATCHER_PRINCIPAL = 'Dispatcher::"solo-operator"'
SYSTEM_EVALUATOR_PRINCIPAL = 'System::"weather-evaluator"'

_ACTION_TO_DECISION: dict[str, str] = {
    "HOLD": "HELD",
    "CANCEL": "CANCELLED",
    "REQUEST_REVIEW": "REVIEW_REQUIRED",
}


class ServiceValidationError(LedgerError):
    error_code = "VALIDATION_ERROR"
    http_status = 400


class PolicyDeniedError(LedgerError):
    error_code = "POLICY_DENIED"
    http_status = 403


def _now_iso(now_utc: datetime | None = None) -> tuple[datetime, str]:
    dt = (
        (now_utc.replace(tzinfo=UTC) if now_utc.tzinfo is None else now_utc.astimezone(UTC))
        if now_utc is not None
        else datetime.now(UTC)
    )
    return dt, dt.isoformat()


def _trip_to_dict(trip: TripRecord, store: LedgerStore) -> dict[str, Any]:
    return {
        **asdict(trip),
        "storage_backend": store.backend_name,
        "storage_is_persistent": store.is_persistent,
    }


def _audit_to_dict(event: AuditEvent) -> dict[str, Any]:
    return {
        **asdict(event),
        "determining_policies": list(event.determining_policies),
    }


class FogGateService:
    """Core use-case orchestrator for FogGate."""

    def __init__(
        self,
        store: LedgerStore,
        *,
        live_fetcher: Callable[[], LiveFeedResult] = fetch_live_corridor_feeds,
        freshness_threshold_minutes: float = DEFAULT_FRESHNESS_THRESHOLD_MINUTES,
    ) -> None:
        self.store = store
        self._live_fetcher = live_fetcher
        self.freshness_threshold_minutes = freshness_threshold_minutes

    def _effective_evidence(
        self,
        trip: TripRecord,
        now: datetime,
        *,
        refresh_connectivity: bool = False,
    ) -> tuple[AuthoritativeEvidenceState, float | None, bool]:
        """Recalculate ALL required evidence age, conflicts, and (when requested) live risk.

        Never trusts stored freshness or stored lower-risk classifications indefinitely.
        When `refresh_connectivity=True` on a LIVE trip (e.g., before REQUEST_REVIEW),
        runs the full authoritative `_assess_corridor` pipeline so a newly fetched hazard
        immediately denies review eligibility without mutating trip or audit state.
        """
        if refresh_connectivity and trip.mode == MODE_LIVE:
            prof = DRY_PROFILE if "dry" in trip.profile_name else DAMP_PROFILE
            live_assessment, _, live_epoch = self._assess_corridor(
                mode=MODE_LIVE,
                reference_speed_kmh=trip.reference_speed_kmh,
                profile=prof,
                now=now,
            )
            live_age = (now.timestamp() - live_epoch) / 60.0 if live_epoch is not None else None
            live_expired = (
                live_assessment.freshness != "FRESH"
                or live_age is None
                or live_age > self.freshness_threshold_minutes
            )
            eff_risk = live_assessment.risk
            if (
                live_assessment.connectivity != CONNECTIVITY_ONLINE
                or live_assessment.sources_conflict
                or live_expired
            ) and eff_risk == RISK_LOWER_ESTIMATED:
                eff_risk = RISK_INSUFFICIENT
            return (
                AuthoritativeEvidenceState(
                    connectivity=live_assessment.connectivity,
                    freshness=live_assessment.freshness,
                    risk=eff_risk,
                ),
                live_age,
                live_expired,
            )

        connectivity = trip.connectivity
        assessment = trip.last_assessment
        if not isinstance(assessment, dict) or trip.latest_observation_epoch is None:
            return (
                AuthoritativeEvidenceState(
                    connectivity=connectivity,
                    freshness=FRESHNESS_MISSING,
                    risk=RISK_INSUFFICIENT,
                ),
                None,
                True,
            )

        # Compute worst (oldest) age across all required evidence items
        obs_list = assessment.get("observations") or []
        fc_list = assessment.get("forecasts") or []
        required_wps = set(
            assessment.get("required_waypoint_ids") or [wp["id"] for wp in CORRIDOR_WAYPOINTS]
        )

        ages: list[float] = []
        any_required_expired = False

        if not obs_list:
            any_required_expired = True
        else:
            for item in obs_list:
                obs_ts = item.get("observed_at_utc")
                if not obs_ts:
                    any_required_expired = True
                    continue
                age_min = (now - datetime.fromisoformat(obs_ts)).total_seconds() / 60.0
                ages.append(age_min)
                if age_min > self.freshness_threshold_minutes:
                    any_required_expired = True

        covered_fresh_wps: set[str] = set()
        for fc in fc_list:
            wp_id = fc.get("waypoint_id")
            valid_ts = fc.get("valid_at_utc")
            ret_ts = fc.get("retrieved_at_utc")
            if not wp_id or not valid_ts or not ret_ts:
                any_required_expired = True
                continue
            valid_age = (now - datetime.fromisoformat(valid_ts)).total_seconds() / 60.0
            ret_age = (now - datetime.fromisoformat(ret_ts)).total_seconds() / 60.0
            ages.append(max(valid_age, ret_age))
            if (
                valid_age <= self.freshness_threshold_minutes
                and ret_age <= self.freshness_threshold_minutes
            ):
                covered_fresh_wps.add(wp_id)
            else:
                any_required_expired = True

        if not required_wps.issubset(covered_fresh_wps):
            any_required_expired = True

        worst_age = (
            max(ages) if ages else (now.timestamp() - float(trip.latest_observation_epoch)) / 60.0
        )
        if worst_age > self.freshness_threshold_minutes:
            any_required_expired = True

        unresolved_conflict = bool(assessment.get("sources_conflict"))

        if any_required_expired:
            return (
                AuthoritativeEvidenceState(
                    connectivity=connectivity,
                    freshness=FRESHNESS_STALE,
                    risk=RISK_INSUFFICIENT,
                ),
                worst_age,
                True,
            )

        effective_risk = trip.risk
        if (
            connectivity != CONNECTIVITY_ONLINE or unresolved_conflict
        ) and effective_risk == RISK_LOWER_ESTIMATED:
            effective_risk = RISK_INSUFFICIENT

        return (
            AuthoritativeEvidenceState(
                connectivity=connectivity,
                freshness=trip.freshness,
                risk=effective_risk,
            ),
            worst_age,
            False,
        )

    def _trip_payload(self, trip: TripRecord, now: datetime) -> dict[str, Any]:
        eff, age_min, expired = self._effective_evidence(trip, now)
        review_valid = (
            trip.decision == "REVIEW_REQUIRED"
            and not expired
            and eff.freshness == "FRESH"
            and eff.connectivity == CONNECTIVITY_ONLINE
            and eff.risk == RISK_LOWER_ESTIMATED
        )
        return {
            **_trip_to_dict(trip, self.store),
            "effective_connectivity": eff.connectivity,
            "effective_freshness": eff.freshness,
            "effective_risk": eff.risk,
            "evidence_age_minutes": round(age_min, 2) if age_min is not None else None,
            "evidence_expired": expired,
            "review_valid": review_valid,
            "freshness_threshold_minutes": self.freshness_threshold_minutes,
        }

    def _assess_corridor(
        self,
        *,
        mode: str,
        reference_speed_kmh: float,
        profile: Any,
        now: datetime,
    ) -> tuple[CorridorRiskAssessment, list[str], float | None]:
        """Single authoritative corridor assessment pipeline for status and trip evaluation."""
        source_failures: list[str] = []
        if mode == MODE_SIMULATION:
            obs, fcs = build_simulated_40m_scenario(now)
            assessment = assess_corridor_risk(
                observations=obs,
                forecasts=fcs,
                connectivity=CONNECTIVITY_ONLINE,
                now_utc=now,
                mode=MODE_SIMULATION,
                reference_speed_kmh=reference_speed_kmh,
                profile=profile,
                freshness_threshold_minutes=self.freshness_threshold_minutes,
            )
            return assessment, source_failures, now.timestamp()

        if mode == MODE_LIVE:
            live_res = self._live_fetcher()
            source_failures.extend(live_res.source_failures)

            # 1. Load prior METAR cache FIRST; older incoming live observations NEVER supersede
            #    newer cached observations for the same station.
            cached_obs_raw = self.store.load_evidence_cache("live_metar_latest")
            cached_obs = (
                self._restore_cached_observations(cached_obs_raw["observations"])
                if cached_obs_raw and cached_obs_raw.get("observations")
                else []
            )
            obs_by_icao: dict[str, NormalizedObservation] = {
                co.station_icao: co for co in cached_obs
            }
            for lo in live_res.observations:
                prev = obs_by_icao.get(lo.station_icao)
                if prev is None or lo.observed_at_utc >= prev.observed_at_utc:
                    obs_by_icao[lo.station_icao] = lo
            obs = list(obs_by_icao.values())
            if live_res.observations:
                self.store.save_evidence_cache(
                    "live_metar_latest",
                    {
                        "cached_at_utc": now.isoformat(),
                        "observations": [asdict(o) for o in obs],
                    },
                )

            # 2. Load prior forecast cache FIRST before saving partial live responses.
            #    Merge by waypoint_id keeping newer valid/retrieval timestamps and clearly
            #    distinguishing cached waypoints from newly retrieved waypoints.
            cached_fc_raw = self.store.load_evidence_cache("live_forecast_latest")
            cached_fcs = (
                self._restore_cached_forecasts(cached_fc_raw["forecasts"])
                if cached_fc_raw and cached_fc_raw.get("forecasts")
                else []
            )
            fc_by_wp: dict[str, NormalizedForecastPoint] = {cf.waypoint_id: cf for cf in cached_fcs}
            freshly_retrieved_wps: set[str] = set()
            for lf in live_res.forecasts:
                prev_fc = fc_by_wp.get(lf.waypoint_id)
                if prev_fc is None or lf.valid_at_utc >= prev_fc.valid_at_utc:
                    fc_by_wp[lf.waypoint_id] = lf
                    freshly_retrieved_wps.add(lf.waypoint_id)
            fcs = list(fc_by_wp.values())
            if live_res.forecasts:
                self.store.save_evidence_cache(
                    "live_forecast_latest",
                    {
                        "cached_at_utc": now.isoformat(),
                        "forecasts": [asdict(f) for f in fcs],
                    },
                )
            cached_fallback_wps = sorted(set(fc_by_wp.keys()) - freshly_retrieved_wps)
            if cached_fallback_wps and live_res.forecasts:
                source_failures.append(
                    f"Forecast waypoint(s) {cached_fallback_wps} served from prior cache "
                    "(original valid/retrieval timestamps preserved)."
                )

            connectivity = classify_connectivity(
                metar_fetch_ok=live_res.metar_ok,
                forecast_fetch_ok=live_res.forecast_ok,
            )
            assessment = assess_corridor_risk(
                observations=obs,
                forecasts=fcs,
                connectivity=connectivity,
                now_utc=now,
                mode=MODE_LIVE,
                reference_speed_kmh=reference_speed_kmh,
                profile=profile,
                freshness_threshold_minutes=self.freshness_threshold_minutes,
            )
            obs_epochs = [o.observed_at_utc.timestamp() for o in obs]
            fc_epochs = [f.valid_at_utc.timestamp() for f in fcs]
            latest_epoch = (
                max(obs_epochs) if obs_epochs else (max(fc_epochs) if fc_epochs else None)
            )
            return assessment, source_failures, latest_epoch

        # MODE_REPLAY: never silently fall back to SIMULATED_TEST
        assessment = assess_corridor_risk(
            observations=[],
            forecasts=[],
            connectivity=CONNECTIVITY_OFFLINE,
            now_utc=now,
            mode=MODE_REPLAY,
            reference_speed_kmh=reference_speed_kmh,
            profile=profile,
            freshness_threshold_minutes=self.freshness_threshold_minutes,
        )
        return assessment, source_failures, None

    def get_corridor_status(
        self,
        *,
        mode: str = MODE_SIMULATION,
        reference_speed_kmh: float = 75.0,
        profile_key: str = "damp",
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        """Return corridor assessment + physics comparison for the requested mode."""
        if mode not in VALID_MODES:
            raise ServiceValidationError(
                f"Invalid mode {mode!r}; expected one of {sorted(VALID_MODES)}."
            )
        if profile_key not in PROFILES:
            raise ServiceValidationError(
                f"Invalid profile {profile_key!r}; expected one of {sorted(PROFILES)}."
            )
        now, _ = _now_iso(now_utc)
        profile = PROFILES[profile_key]
        assessment, source_failures, _ = self._assess_corridor(
            mode=mode,
            reference_speed_kmh=reference_speed_kmh,
            profile=profile,
            now=now,
        )

        serialized = assessment_to_dict(assessment)
        vis_for_physics = assessment.minimum_fresh_visibility_m
        physics_damp = (
            evaluate_profile_comparison(vis_for_physics, reference_speed_kmh, DAMP_PROFILE)
            if vis_for_physics is not None
            else None
        )
        physics_dry = (
            evaluate_profile_comparison(vis_for_physics, reference_speed_kmh, DRY_PROFILE)
            if vis_for_physics is not None
            else None
        )
        return {
            "corridor": {
                "id": "yamuna-expressway",
                "name": "Yamuna Expressway (Noida - Jewar - Mathura - Agra)",
                "length_km": 165.0,
                "waypoints": list(CORRIDOR_WAYPOINTS),
            },
            "assessment": serialized,
            "source_failures": source_failures,
            "physics": {
                "damp": physics_damp,
                "dry": physics_dry,
            },
            "storage_backend": self.store.backend_name,
            "storage_is_persistent": self.store.is_persistent,
        }

    def _restore_cached_forecasts(
        self, raw_list: list[dict[str, Any]]
    ) -> list[NormalizedForecastPoint]:
        restored: list[NormalizedForecastPoint] = []
        for item in raw_list:
            valid_dt = datetime.fromisoformat(item["valid_at_utc"])
            ret_dt = (
                datetime.fromisoformat(item["retrieved_at_utc"])
                if item.get("retrieved_at_utc")
                else None
            )
            restored.append(
                NormalizedForecastPoint(
                    waypoint_id=item["waypoint_id"],
                    waypoint_name=item["waypoint_name"],
                    lat=float(item["lat"]),
                    lon=float(item["lon"]),
                    valid_at_utc=valid_dt,
                    visibility_m=(
                        float(item["visibility_m"])
                        if item.get("visibility_m") is not None
                        else None
                    ),
                    temperature_c=(
                        float(item["temperature_c"])
                        if item.get("temperature_c") is not None
                        else None
                    ),
                    dew_point_c=(
                        float(item["dew_point_c"]) if item.get("dew_point_c") is not None else None
                    ),
                    relative_humidity_pct=(
                        float(item["relative_humidity_pct"])
                        if item.get("relative_humidity_pct") is not None
                        else None
                    ),
                    wind_speed_kmh=(
                        float(item["wind_speed_kmh"])
                        if item.get("wind_speed_kmh") is not None
                        else None
                    ),
                    source_url=item["source_url"],
                    provenance=PROVENANCE_LIVE_FORECAST,
                    retrieved_at_utc=ret_dt,
                    visibility_unit=str(item.get("visibility_unit", "m")),
                    units_validated=bool(item.get("units_validated", False)),
                )
            )
        return restored

    def _restore_cached_observations(
        self, raw_list: list[dict[str, Any]]
    ) -> list[NormalizedObservation]:
        restored: list[NormalizedObservation] = []
        for item in raw_list:
            vis_raw = item["visibility"]
            vis = MetarVisibility(**vis_raw)
            obs_dt = datetime.fromisoformat(item["observed_at_utc"])
            ret_dt = (
                datetime.fromisoformat(item["retrieved_at_utc"])
                if item.get("retrieved_at_utc")
                else None
            )
            restored.append(
                NormalizedObservation(
                    station_icao=item["station_icao"],
                    station_name=item["station_name"],
                    lat=float(item["lat"]),
                    lon=float(item["lon"]),
                    nearest_waypoint_id=item["nearest_waypoint_id"],
                    nearest_waypoint_name=item["nearest_waypoint_name"],
                    distance_to_corridor_km=float(item["distance_to_corridor_km"]),
                    observed_at_utc=obs_dt,
                    visibility=vis,
                    raw_metar=item["raw_metar"],
                    source_url=item["source_url"],
                    provenance=PROVENANCE_CACHED_OBSERVATION,
                    retrieved_at_utc=ret_dt,
                )
            )
        return restored

    def create_trip(
        self,
        *,
        mode: str = MODE_SIMULATION,
        departure_label: str = "05:30 IST Noida → Agra",
        reference_speed_kmh: float = 75.0,
        profile_key: str = "damp",
        idempotency_key: str | None = None,
        trip_id: str | None = None,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        if mode not in VALID_MODES:
            raise ServiceValidationError(f"Invalid mode {mode!r}.")
        if profile_key not in PROFILES:
            raise ServiceValidationError(f"Invalid profile {profile_key!r}.")
        now, now_iso = _now_iso(now_utc)
        tid = trip_id or f"trip-{uuid.uuid4().hex[:8]}"
        idem = idempotency_key or f"create-{tid}"
        payload_hash = canonical_payload_hash(
            {
                "op": "CREATE_TRIP",
                "requested_trip_id": trip_id,
                "mode": mode,
                "departure_label": departure_label,
                "reference_speed_kmh": float(reference_speed_kmh),
                "profile_key": profile_key,
            }
        )
        trip = TripRecord(
            trip_id=tid,
            mode=mode,
            corridor_id="yamuna-expressway",
            departure_label=departure_label,
            reference_speed_kmh=float(reference_speed_kmh),
            profile_name=PROFILES[profile_key].name,
            version=1,
            decision="PLANNED",
            risk=RISK_INSUFFICIENT,
            connectivity=CONNECTIVITY_OFFLINE,
            freshness=FRESHNESS_MISSING,
            last_action="CREATE_TRIP",
            latest_observation_epoch=None,
            last_assessment=None,
            created_at_utc=now_iso,
            updated_at_utc=now_iso,
            risk_acknowledged=False,
        )
        audit = AuditEvent(
            event_id=new_event_id(),
            trip_id=tid,
            version=1,
            action="CREATE_TRIP",
            principal=DISPATCHER_PRINCIPAL,
            decision_before=None,
            decision_after="PLANNED",
            policy_decision="ALLOW",
            determining_policies=(),
            policy_explanation="Initial trip created in PLANNED / INSUFFICIENT_EVIDENCE state.",
            idempotency_key=idem,
            payload_hash=payload_hash,
            created_at_utc=now_iso,
        )
        saved_trip, receipt = self.store.create_trip(
            trip=trip,
            audit=audit,
            idempotency_key=idem,
            payload_hash=payload_hash,
        )
        return {
            "trip": _trip_to_dict(saved_trip, self.store),
            "receipt": asdict(receipt),
        }

    def get_trip(self, trip_id: str, *, now_utc: datetime | None = None) -> dict[str, Any]:
        trip = self.store.get_trip(trip_id)
        if trip is None:
            raise TripNotFoundError(f"Trip {trip_id!r} not found.")
        now, _ = _now_iso(now_utc)
        return {"trip": self._trip_payload(trip, now)}

    def get_audit(self, trip_id: str) -> dict[str, Any]:
        if self.store.get_trip(trip_id) is None:
            raise TripNotFoundError(f"Trip {trip_id!r} not found.")
        events = self.store.list_audit_events(trip_id)
        return {
            "trip_id": trip_id,
            "events": [_audit_to_dict(e) for e in events],
            "count": len(events),
        }

    def evaluate_trip(
        self,
        *,
        trip_id: str,
        expected_version: int,
        idempotency_key: str,
        scenario: str | None = None,
        reference_speed_kmh: float | None = None,
        profile_key: str | None = None,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        """Run authoritative weather/evidence evaluation and commit via Cedar + Ledger."""
        trip = self.store.get_trip(trip_id)
        if trip is None:
            raise TripNotFoundError(f"Trip {trip_id!r} not found.")

        resolved_scenario = (
            scenario
            if scenario is not None
            else ("live" if trip.mode == MODE_LIVE else "simulated_40m")
        )
        if resolved_scenario == "simulated_40m" and trip.mode != MODE_SIMULATION:
            raise ServiceValidationError(
                f"SIMULATED_TEST scenario cannot be applied to {trip.mode} trip {trip_id!r}."
            )
        if resolved_scenario == "live" and trip.mode != MODE_LIVE:
            raise ServiceValidationError(
                f"LIVE evaluation cannot be applied to {trip.mode} trip {trip_id!r}."
            )
        if resolved_scenario not in {"simulated_40m", "live"}:
            raise ServiceValidationError(f"Unsupported evaluation scenario: {resolved_scenario!r}.")

        now, now_iso = _now_iso(now_utc)
        speed = float(
            reference_speed_kmh if reference_speed_kmh is not None else trip.reference_speed_kmh
        )
        prof = PROFILES.get(
            profile_key, DRY_PROFILE if "dry" in trip.profile_name else DAMP_PROFILE
        )

        # Hash ONLY caller request inputs so retries do not depend on mutable trip speed/profile
        payload_hash = canonical_payload_hash(
            {
                "op": "APPLY_EVALUATION",
                "trip_id": trip_id,
                "expected_version": expected_version,
                "scenario": resolved_scenario,
                "requested_reference_speed_kmh": (
                    float(reference_speed_kmh) if reference_speed_kmh is not None else None
                ),
                "requested_profile_key": profile_key,
            }
        )

        # Check idempotency receipt BEFORE version-dependent policy evaluation
        existing = self.store.get_receipt(trip_id, idempotency_key)
        if existing is not None:
            if existing.payload_hash != payload_hash:
                raise IdempotencyConflictError(
                    "Idempotency key already used with a different request payload."
                )
            return {
                "trip": self._trip_payload(trip, now),
                "assessment": trip.last_assessment,
                "source_failures": [],
                "policy": None,
                "receipt": asdict(replace(existing, replayed=True)),
            }

        assessment, source_failures, obs_epoch = self._assess_corridor(
            mode=trip.mode,
            reference_speed_kmh=speed,
            profile=prof,
            now=now,
        )

        policy_res = evaluate_policy(
            principal=SYSTEM_EVALUATOR_PRINCIPAL,
            action="APPLY_EVALUATION",
            expected_version=expected_version,
            trip=AuthoritativeTripState(
                trip_id=trip.trip_id,
                current_version=trip.version,
                current_decision=trip.decision,
            ),
            evidence=AuthoritativeEvidenceState(
                connectivity=assessment.connectivity,
                freshness=assessment.freshness,
                risk=assessment.risk,
            ),
        )
        if not policy_res.allowed:
            raise PolicyDeniedError(
                policy_res.explanation,
                details=self._policy_dict(policy_res),
            )

        # Invalidate outdated REVIEW_REQUIRED when a newer hazard or insufficient evidence arrives
        review_invalidated = (
            trip.decision == "REVIEW_REQUIRED" and assessment.risk != RISK_LOWER_ESTIMATED
        )
        next_decision = "HELD" if review_invalidated else trip.decision

        serialized = assessment_to_dict(assessment)
        new_trip = TripRecord(
            trip_id=trip.trip_id,
            mode=trip.mode,
            corridor_id=trip.corridor_id,
            departure_label=trip.departure_label,
            reference_speed_kmh=speed,
            profile_name=prof.name,
            version=trip.version + 1,
            decision=next_decision,
            risk=assessment.risk,
            connectivity=assessment.connectivity,
            freshness=assessment.freshness,
            last_action="APPLY_EVALUATION",
            latest_observation_epoch=obs_epoch,
            last_assessment=serialized,
            created_at_utc=trip.created_at_utc,
            updated_at_utc=now_iso,
            risk_acknowledged=False,
        )
        audit = AuditEvent(
            event_id=new_event_id(),
            trip_id=trip.trip_id,
            version=new_trip.version,
            action="APPLY_EVALUATION",
            principal=SYSTEM_EVALUATOR_PRINCIPAL,
            decision_before=trip.decision,
            decision_after=new_trip.decision,
            policy_decision=policy_res.decision,
            determining_policies=policy_res.determining_policies,
            policy_explanation=policy_res.explanation,
            idempotency_key=idempotency_key,
            payload_hash=payload_hash,
            created_at_utc=now_iso,
            metadata={
                "scenario": resolved_scenario,
                "risk": assessment.risk,
                "review_invalidated": review_invalidated,
                "source_failures": source_failures,
                "minimum_fresh_visibility_m": assessment.minimum_fresh_visibility_m,
                "modeled_stopping_distance_m": assessment.modeled_stopping_distance_m,
            },
        )
        saved_trip, receipt = self.store.commit_transition(
            trip_id=trip_id,
            expected_version=expected_version,
            new_trip=new_trip,
            audit=audit,
            idempotency_key=idempotency_key,
            payload_hash=payload_hash,
            observation_epoch=obs_epoch,
        )
        return {
            "trip": self._trip_payload(saved_trip, now),
            "assessment": serialized,
            "source_failures": source_failures,
            "policy": self._policy_dict(policy_res),
            "receipt": asdict(receipt),
        }

    def apply_decision(
        self,
        *,
        trip_id: str,
        action: str,
        expected_version: int,
        idempotency_key: str,
        note: str = "",
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        """Evaluate a dispatcher action with Cedar and commit atomically on ALLOW."""
        trip = self.store.get_trip(trip_id)
        if trip is None:
            raise TripNotFoundError(f"Trip {trip_id!r} not found.")

        now, now_iso = _now_iso(now_utc)
        payload_hash = canonical_payload_hash(
            {
                "op": "DISPATCH_DECISION",
                "trip_id": trip_id,
                "action": action,
                "expected_version": expected_version,
                "note": note,
            }
        )

        # Check idempotency replay before evaluating version-dependent policy
        existing = self.store.get_receipt(trip_id, idempotency_key)
        if existing is not None:
            if existing.payload_hash != payload_hash:
                raise IdempotencyConflictError(
                    "Idempotency key already used with a different request payload."
                )
            return {
                "trip": self._trip_payload(trip, now),
                "policy": None,
                "receipt": asdict(replace(existing, replayed=True)),
            }

        # Recalculate ALL required evidence age at action time; for REQUEST_REVIEW on LIVE trips,
        # refresh authoritative connectivity first so offline/degraded feeds deny review eligibility
        effective_evidence, _, _ = self._effective_evidence(
            trip, now, refresh_connectivity=(action == "REQUEST_REVIEW")
        )

        policy_res = evaluate_policy(
            principal=DISPATCHER_PRINCIPAL,
            action=action,
            expected_version=expected_version,
            trip=AuthoritativeTripState(
                trip_id=trip.trip_id,
                current_version=trip.version,
                current_decision=trip.decision,
            ),
            evidence=effective_evidence,
        )
        if not policy_res.allowed:
            raise PolicyDeniedError(
                policy_res.explanation,
                details=self._policy_dict(policy_res),
            )

        next_decision = _ACTION_TO_DECISION.get(action, trip.decision)
        risk_ack = True if action == "ACKNOWLEDGE_RISK" else trip.risk_acknowledged

        new_trip = TripRecord(
            trip_id=trip.trip_id,
            mode=trip.mode,
            corridor_id=trip.corridor_id,
            departure_label=trip.departure_label,
            reference_speed_kmh=trip.reference_speed_kmh,
            profile_name=trip.profile_name,
            version=trip.version + 1,
            decision=next_decision,
            risk=effective_evidence.risk,
            connectivity=effective_evidence.connectivity,
            freshness=effective_evidence.freshness,
            last_action=action,
            latest_observation_epoch=trip.latest_observation_epoch,
            last_assessment=trip.last_assessment,
            created_at_utc=trip.created_at_utc,
            updated_at_utc=now_iso,
            risk_acknowledged=risk_ack,
        )
        audit = AuditEvent(
            event_id=new_event_id(),
            trip_id=trip.trip_id,
            version=new_trip.version,
            action=action,
            principal=DISPATCHER_PRINCIPAL,
            decision_before=trip.decision,
            decision_after=new_trip.decision,
            policy_decision=policy_res.decision,
            determining_policies=policy_res.determining_policies,
            policy_explanation=policy_res.explanation,
            idempotency_key=idempotency_key,
            payload_hash=payload_hash,
            created_at_utc=now_iso,
            metadata={"note": note} if note else {},
        )
        saved_trip, receipt = self.store.commit_transition(
            trip_id=trip_id,
            expected_version=expected_version,
            new_trip=new_trip,
            audit=audit,
            idempotency_key=idempotency_key,
            payload_hash=payload_hash,
        )
        return {
            "trip": self._trip_payload(saved_trip, now),
            "policy": self._policy_dict(policy_res),
            "receipt": asdict(receipt),
        }

    def run_concurrency_demo(
        self,
        *,
        trip_id: str,
        threads: int = 20,
    ) -> dict[str, Any]:
        """Run a real barrier-synchronized same-version race against the active LedgerStore."""
        trip = self.store.get_trip(trip_id)
        if trip is None:
            raise TripNotFoundError(f"Trip {trip_id!r} not found.")
        target_version = trip.version
        if threads < 2 or threads > 50:
            raise ServiceValidationError("threads must be between 2 and 50.")

        barrier = threading.Barrier(threads)

        def _worker(idx: int) -> str:
            barrier.wait()
            try:
                self.apply_decision(
                    trip_id=trip_id,
                    action="HOLD",
                    expected_version=target_version,
                    idempotency_key=f"race-{uuid.uuid4().hex[:6]}-{idx:02d}",
                    note=f"Concurrency worker {idx}",
                )
                return "committed"
            except VersionConflictError:
                return "conditional_conflict"
            except PolicyDeniedError:
                return "policy_denied_stale"
            except LedgerError as exc:
                return exc.error_code.lower()

        with concurrent.futures.ThreadPoolExecutor(max_workers=threads) as pool:
            outcomes = list(pool.map(_worker, range(threads)))

        counts: dict[str, int] = {}
        for o in outcomes:
            counts[o] = counts.get(o, 0) + 1

        after = self.store.get_trip(trip_id)
        return {
            "trip_id": trip_id,
            "target_version": target_version,
            "final_version": after.version if after else None,
            "threads": threads,
            "outcomes": counts,
            "storage_backend": self.store.backend_name,
            "storage_is_persistent": self.store.is_persistent,
            "note": (
                "Verified against persistent database."
                if self.store.is_persistent
                else (
                    "Executed against in-memory prototype double "
                    "(NOT verified ExtendDB persistence)."
                )
            ),
        }

    @staticmethod
    def _policy_dict(res: PolicyEvaluationResult) -> dict[str, Any]:
        return {
            "allowed": res.allowed,
            "decision": res.decision,
            "determining_policies": list(res.determining_policies),
            "errors": list(res.errors),
            "explanation": res.explanation,
            "implementation": res.implementation,
            "policy_version": res.policy_version,
        }
