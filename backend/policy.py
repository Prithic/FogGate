"""Authoritative Cedar policy evaluation engine for FogGate.

Security and safety invariants:
- Default deny; fail closed on any parse, validation, type, or runtime error.
- Even if Cedar returns Allow alongside diagnostics errors, this evaluator fails closed (DENY).
- Policy context is constructed solely from authoritative backend state objects, never raw
  untrusted frontend payloads.
- Actual determining policy IDs returned by Cedar are preserved verbatim; IDs are NEVER
  fabricated when Cedar denies by default.
"""

from __future__ import annotations

import importlib.metadata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cedarpy

DEFAULT_POLICY_PATH = Path(__file__).resolve().parent.parent / "policies" / "departure.cedar"

VALID_ACTIONS = frozenset(
    {"HOLD", "ACKNOWLEDGE_RISK", "REQUEST_REVIEW", "CANCEL", "APPLY_EVALUATION"}
)
VALID_DECISIONS = frozenset({"PLANNED", "HELD", "REVIEW_REQUIRED", "CANCELLED"})
VALID_CONNECTIVITY = frozenset({"ONLINE", "OFFLINE", "DEGRADED"})
VALID_FRESHNESS = frozenset({"FRESH", "STALE", "MISSING"})
VALID_RISK = frozenset({"HIGH_RISK", "INSUFFICIENT_EVIDENCE", "LOWER_ESTIMATED_RISK"})


@dataclass(frozen=True, slots=True)
class AuthoritativeTripState:
    """Backend-authoritative trip state read from the transactional ledger."""

    trip_id: str
    current_version: int
    current_decision: str


@dataclass(frozen=True, slots=True)
class AuthoritativeEvidenceState:
    """Backend-authoritative evidence state computed by the weather/evidence engine."""

    connectivity: str
    freshness: str
    risk: str


@dataclass(frozen=True, slots=True)
class PolicyEvaluationResult:
    """Structured, auditable policy evaluation outcome."""

    allowed: bool
    decision: str
    determining_policies: tuple[str, ...]
    errors: tuple[str, ...]
    explanation: str
    implementation: str
    policy_version: str


def _cedarpy_version() -> str:
    try:
        return importlib.metadata.version("cedarpy")
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def _validate_non_bool_int(value: Any, name: str) -> str | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return f"Invalid {name}: expected non-negative int, got {value!r}"
    return None


def _validate_inputs(
    principal: Any,
    action: Any,
    expected_version: Any,
    trip: AuthoritativeTripState,
    evidence: AuthoritativeEvidenceState,
) -> list[str]:
    errors: list[str] = []
    if not isinstance(principal, str) or "::" not in principal or not principal.strip():
        errors.append(f"Invalid principal entity UID: {principal!r}")
    if not isinstance(action, str) or not action.strip():
        errors.append(f"Invalid action: {action!r}")
    if not isinstance(trip.trip_id, str) or not trip.trip_id.strip():
        errors.append(f"Invalid trip_id: {trip.trip_id!r}")
    err = _validate_non_bool_int(expected_version, "expected_version")
    if err:
        errors.append(err)
    err = _validate_non_bool_int(trip.current_version, "trip.current_version")
    if err:
        errors.append(err)
    if trip.current_decision not in VALID_DECISIONS:
        errors.append(f"Invalid current_decision: {trip.current_decision!r}")
    if evidence.connectivity not in VALID_CONNECTIVITY:
        errors.append(f"Invalid connectivity: {evidence.connectivity!r}")
    if evidence.freshness not in VALID_FRESHNESS:
        errors.append(f"Invalid freshness: {evidence.freshness!r}")
    if evidence.risk not in VALID_RISK:
        errors.append(f"Invalid risk: {evidence.risk!r}")
    return errors


def evaluate_policy(
    *,
    principal: str,
    action: str,
    expected_version: int,
    trip: AuthoritativeTripState,
    evidence: AuthoritativeEvidenceState,
    policies_text: str | None = None,
    policy_path: Path = DEFAULT_POLICY_PATH,
    policy_version: str = "departure.cedar/v1",
) -> PolicyEvaluationResult:
    """Evaluate a trip state transition against external Cedar policies (fail-closed)."""
    impl = f"cedarpy=={_cedarpy_version()}"

    validation_errors = _validate_inputs(principal, action, expected_version, trip, evidence)
    if validation_errors:
        return PolicyEvaluationResult(
            allowed=False,
            decision="DENY",
            determining_policies=(),
            errors=tuple(validation_errors),
            explanation="Denied fail-closed due to invalid authoritative policy inputs.",
            implementation=impl,
            policy_version=policy_version,
        )

    try:
        loaded_policies = (
            policies_text if policies_text is not None else policy_path.read_text(encoding="utf-8")
        )
    except Exception as exc:
        return PolicyEvaluationResult(
            allowed=False,
            decision="DENY",
            determining_policies=(),
            errors=(f"Policy load error: {type(exc).__name__}: {exc}",),
            explanation="Denied fail-closed because policy file could not be loaded.",
            implementation=impl,
            policy_version=policy_version,
        )

    entities = [
        {
            "uid": {"type": "Trip", "id": trip.trip_id},
            "attrs": {
                "current_version": trip.current_version,
                "current_decision": trip.current_decision,
            },
            "parents": [],
        }
    ]
    request = {
        "principal": principal,
        "action": f'Action::"{action}"',
        "resource": f'Trip::"{trip.trip_id}"',
        "context": {
            "expected_version": expected_version,
            "connectivity": evidence.connectivity,
            "freshness": evidence.freshness,
            "risk": evidence.risk,
        },
    }

    try:
        res = cedarpy.is_authorized(request, loaded_policies, entities)
    except Exception as exc:
        return PolicyEvaluationResult(
            allowed=False,
            decision="DENY",
            determining_policies=(),
            errors=(f"Cedar runtime error: {type(exc).__name__}: {exc}",),
            explanation="Denied fail-closed due to Cedar runtime exception.",
            implementation=impl,
            policy_version=policy_version,
        )

    reasons = tuple(res.diagnostics.reasons) if res.diagnostics else ()
    diag_errors = tuple(str(e) for e in (res.diagnostics.errors if res.diagnostics else ()))

    # Strict fail-closed invariant: ANY diagnostics error forces DENY even if Cedar returned Allow.
    if diag_errors:
        return PolicyEvaluationResult(
            allowed=False,
            decision="DENY",
            determining_policies=reasons,
            errors=diag_errors,
            explanation="Denied fail-closed due to Cedar evaluation diagnostics error(s).",
            implementation=impl,
            policy_version=policy_version,
        )

    if res.allowed:
        return PolicyEvaluationResult(
            allowed=True,
            decision="ALLOW",
            determining_policies=reasons,
            errors=(),
            explanation=(
                f"Action {action} permitted for {principal} on Trip::{trip.trip_id} "
                f"(v{trip.current_version}). Policy does not certify road safety."
            ),
            implementation=impl,
            policy_version=policy_version,
        )

    if reasons:
        explanation = (
            f"Action {action} explicitly forbidden for {principal} on Trip::{trip.trip_id} "
            f"(state={trip.current_decision}, v{trip.current_version}, "
            f"expected_v={expected_version}, freshness={evidence.freshness}, "
            f"connectivity={evidence.connectivity}, risk={evidence.risk})."
        )
    else:
        explanation = (
            f"Action {action} denied by default (no matching permit policy) "
            f"for {principal} on Trip::{trip.trip_id}."
        )

    return PolicyEvaluationResult(
        allowed=False,
        decision="DENY",
        determining_policies=reasons,
        errors=(),
        explanation=explanation,
        implementation=impl,
        policy_version=policy_version,
    )
