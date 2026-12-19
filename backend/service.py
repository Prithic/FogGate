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
from dataclasses import asdict, replace
from datetime import UTC, datetime
from typing import Any

from backend.evidence import (
    CONNECTIVITY_OFFLINE,
    CONNECTIVITY_ONLINE,
    FRESHNESS_MISSING,
    RISK_INSUFFICIENT,
    assess_corridor_risk,
    assessment_to_dict,
)
from backend.ledger import (
    AuditEvent,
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
    VALID_MODES,
    MetarVisibility,
    NormalizedObservation,
    build_simulated_40m_scenario,
    fetch_awc_metar,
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

    def __init__(self, store: LedgerStore) -> None:
        self.store = store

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
            )
        elif mode == MODE_LIVE:
            obs, err = fetch_awc_metar()
            if obs and err is None:
                self.store.save_evidence_cache(
                    "live_metar_latest",
                    {
                        "cached_at_utc": now.isoformat(),
                        "observations": [asdict(o) for o in obs],
                    },
                )
                connectivity = "DEGRADED"  # Live Open-Meteo fetch wired separately
            else:
                cached = self.store.load_evidence_cache("live_metar_latest")
                if cached and cached.get("observations"):
                    obs = self._restore_cached_observations(cached["observations"])
                else:
                    obs = []
                connectivity = CONNECTIVITY_OFFLINE
            assessment = assess_corridor_risk(
                observations=obs,
                forecasts=[],
                connectivity=connectivity,
                now_utc=now,
                mode=MODE_LIVE,
                reference_speed_kmh=reference_speed_kmh,
                profile=profile,
            )
        else:
            assessment = assess_corridor_risk(
                observations=[],
                forecasts=[],
                connectivity=CONNECTIVITY_OFFLINE,
                now_utc=now,
                mode=MODE_REPLAY,
                reference_speed_kmh=reference_speed_kmh,
                profile=profile,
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
            "physics": {
                "damp": physics_damp,
                "dry": physics_dry,
            },
            "storage_backend": self.store.backend_name,
            "storage_is_persistent": self.store.is_persistent,
        }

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
                "trip_id": tid,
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

    def get_trip(self, trip_id: str) -> dict[str, Any]:
        trip = self.store.get_trip(trip_id)
        if trip is None:
            raise TripNotFoundError(f"Trip {trip_id!r} not found.")
        return {"trip": _trip_to_dict(trip, self.store)}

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
        scenario: str = "simulated_40m",
        reference_speed_kmh: float | None = None,
        profile_key: str | None = None,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        """Run authoritative weather/evidence evaluation and commit via Cedar + Ledger."""
        trip = self.store.get_trip(trip_id)
        if trip is None:
            raise TripNotFoundError(f"Trip {trip_id!r} not found.")
        if scenario == "simulated_40m" and trip.mode != MODE_SIMULATION:
            raise ServiceValidationError(
                f"SIMULATED_TEST scenario cannot be applied to {trip.mode} trip {trip_id!r}."
            )

        now, now_iso = _now_iso(now_utc)
        speed = float(
            reference_speed_kmh if reference_speed_kmh is not None else trip.reference_speed_kmh
        )
        prof = PROFILES.get(
            profile_key, DRY_PROFILE if "dry" in trip.profile_name else DAMP_PROFILE
        )

        payload_hash = canonical_payload_hash(
            {
                "op": "APPLY_EVALUATION",
                "trip_id": trip_id,
                "expected_version": expected_version,
                "scenario": scenario,
                "reference_speed_kmh": speed,
                "profile": prof.name,
            }
        )

        if scenario == "simulated_40m":
            obs, fcs = build_simulated_40m_scenario(now)
            assessment = assess_corridor_risk(
                observations=obs,
                forecasts=fcs,
                connectivity=CONNECTIVITY_ONLINE,
                now_utc=now,
                mode=MODE_SIMULATION,
                reference_speed_kmh=speed,
                profile=prof,
            )
            obs_epoch: float | None = now.timestamp()
        else:
            raise ServiceValidationError(f"Unsupported evaluation scenario: {scenario!r}.")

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

        serialized = assessment_to_dict(assessment)
        new_trip = TripRecord(
            trip_id=trip.trip_id,
            mode=trip.mode,
            corridor_id=trip.corridor_id,
            departure_label=trip.departure_label,
            reference_speed_kmh=speed,
            profile_name=prof.name,
            version=trip.version + 1,
            decision=trip.decision,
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
                "scenario": scenario,
                "risk": assessment.risk,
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
            "trip": _trip_to_dict(saved_trip, self.store),
            "assessment": serialized,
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

        _, now_iso = _now_iso(now_utc)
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
                raise ServiceValidationError(
                    "Idempotency key already used with a different request payload."
                )
            return {
                "trip": _trip_to_dict(trip, self.store),
                "policy": None,
                "receipt": asdict(replace(existing, replayed=True)),
            }

        policy_res = evaluate_policy(
            principal=DISPATCHER_PRINCIPAL,
            action=action,
            expected_version=expected_version,
            trip=AuthoritativeTripState(
                trip_id=trip.trip_id,
                current_version=trip.version,
                current_decision=trip.decision,
            ),
            evidence=AuthoritativeEvidenceState(
                connectivity=trip.connectivity,
                freshness=trip.freshness,
                risk=trip.risk,
            ),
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
            risk=trip.risk,
            connectivity=trip.connectivity,
            freshness=trip.freshness,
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
            "trip": _trip_to_dict(saved_trip, self.store),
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
