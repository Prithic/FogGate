"""Comprehensive tests for backend.policy and policies/departure.cedar."""

from __future__ import annotations

from pathlib import Path

import pytest
from backend.policy import (
    AuthoritativeEvidenceState,
    AuthoritativeTripState,
    evaluate_policy,
)

DISPATCHER = 'Dispatcher::"solo-operator"'
SYSTEM = 'System::"weather-evaluator"'


def _trip(version: int = 2, decision: str = "HELD") -> AuthoritativeTripState:
    return AuthoritativeTripState(
        trip_id="trip-yamuna-01",
        current_version=version,
        current_decision=decision,
    )


def _ev(
    connectivity: str = "ONLINE",
    freshness: str = "FRESH",
    risk: str = "LOWER_ESTIMATED_RISK",
) -> AuthoritativeEvidenceState:
    return AuthoritativeEvidenceState(
        connectivity=connectivity,
        freshness=freshness,
        risk=risk,
    )


class TestPrincipalRestrictions:
    @pytest.mark.parametrize("action", ["HOLD", "ACKNOWLEDGE_RISK", "REQUEST_REVIEW", "CANCEL"])
    def test_unauthorized_dispatcher_denied_all_human_actions(self, action: str) -> None:
        res = evaluate_policy(
            principal='Dispatcher::"stranger"',
            action=action,
            expected_version=2,
            trip=_trip(),
            evidence=_ev(),
        )
        assert not res.allowed
        assert res.decision == "DENY"
        assert res.determining_policies == ()
        assert res.errors == ()

    def test_system_principal_cannot_execute_human_decision_actions(self) -> None:
        for action in ("HOLD", "ACKNOWLEDGE_RISK", "REQUEST_REVIEW", "CANCEL"):
            res = evaluate_policy(
                principal=SYSTEM,
                action=action,
                expected_version=2,
                trip=_trip(),
                evidence=_ev(),
            )
            assert not res.allowed
            assert res.determining_policies == ()

    def test_dispatcher_cannot_apply_evaluation(self) -> None:
        res = evaluate_policy(
            principal=DISPATCHER,
            action="APPLY_EVALUATION",
            expected_version=2,
            trip=_trip(),
            evidence=_ev(risk="HIGH_RISK"),
        )
        assert not res.allowed
        assert res.determining_policies == ()

    def test_system_principal_can_apply_evaluation_when_version_matches(self) -> None:
        res = evaluate_policy(
            principal=SYSTEM,
            action="APPLY_EVALUATION",
            expected_version=2,
            trip=_trip(version=2, decision="PLANNED"),
            evidence=_ev(risk="HIGH_RISK"),
        )
        assert res.allowed
        assert res.decision == "ALLOW"
        assert len(res.determining_policies) > 0
        assert res.errors == ()


class TestVersionAndTerminalStateGuards:
    @pytest.mark.parametrize(
        ("principal", "action"),
        [
            (DISPATCHER, "HOLD"),
            (DISPATCHER, "ACKNOWLEDGE_RISK"),
            (DISPATCHER, "REQUEST_REVIEW"),
            (DISPATCHER, "CANCEL"),
            (SYSTEM, "APPLY_EVALUATION"),
        ],
    )
    def test_version_mismatch_forbidden_for_all_actions_including_apply_evaluation(
        self, principal: str, action: str
    ) -> None:
        res = evaluate_policy(
            principal=principal,
            action=action,
            expected_version=1,
            trip=_trip(version=2, decision="HELD"),
            evidence=_ev(),
        )
        assert not res.allowed
        assert res.decision == "DENY"
        assert len(res.determining_policies) > 0

    @pytest.mark.parametrize(
        ("principal", "action"),
        [
            (DISPATCHER, "HOLD"),
            (DISPATCHER, "ACKNOWLEDGE_RISK"),
            (DISPATCHER, "REQUEST_REVIEW"),
            (DISPATCHER, "CANCEL"),
            (SYSTEM, "APPLY_EVALUATION"),
        ],
    )
    def test_terminal_cancelled_state_forbids_all_transitions(
        self, principal: str, action: str
    ) -> None:
        res = evaluate_policy(
            principal=principal,
            action=action,
            expected_version=2,
            trip=_trip(version=2, decision="CANCELLED"),
            evidence=_ev(),
        )
        assert not res.allowed
        assert res.decision == "DENY"
        assert len(res.determining_policies) > 0


class TestFailClosedEvidenceAndErrors:
    @pytest.mark.parametrize(
        ("conn", "fresh", "risk"),
        [
            ("OFFLINE", "FRESH", "LOWER_ESTIMATED_RISK"),
            ("DEGRADED", "FRESH", "LOWER_ESTIMATED_RISK"),
            ("ONLINE", "STALE", "LOWER_ESTIMATED_RISK"),
            ("ONLINE", "MISSING", "LOWER_ESTIMATED_RISK"),
            ("ONLINE", "FRESH", "HIGH_RISK"),
            ("ONLINE", "FRESH", "INSUFFICIENT_EVIDENCE"),
        ],
    )
    def test_request_review_forbidden_without_fresh_online_lower_risk(
        self, conn: str, fresh: str, risk: str
    ) -> None:
        res = evaluate_policy(
            principal=DISPATCHER,
            action="REQUEST_REVIEW",
            expected_version=2,
            trip=_trip(),
            evidence=_ev(connectivity=conn, freshness=fresh, risk=risk),
        )
        assert not res.allowed
        assert len(res.determining_policies) > 0

    def test_default_deny_preserves_empty_determining_policies(self) -> None:
        res = evaluate_policy(
            principal=DISPATCHER,
            action="AUTHORIZE_TRAVEL",
            expected_version=2,
            trip=_trip(),
            evidence=_ev(),
        )
        assert not res.allowed
        assert res.determining_policies == ()
        assert res.errors == ()

    def test_allow_alongside_diagnostics_error_fails_closed(self) -> None:
        policy_with_error = """
permit (principal == Dispatcher::"solo-operator", action == Action::"HOLD", resource);
permit (principal == Dispatcher::"solo-operator", action == Action::"HOLD", resource)
when { context.nonexistent_attr == "boom" };
"""
        res = evaluate_policy(
            principal=DISPATCHER,
            action="HOLD",
            expected_version=2,
            trip=_trip(),
            evidence=_ev(),
            policies_text=policy_with_error,
        )
        assert not res.allowed
        assert res.decision == "DENY"
        assert len(res.errors) > 0

    def test_malformed_policy_fails_closed(self) -> None:
        res = evaluate_policy(
            principal=DISPATCHER,
            action="HOLD",
            expected_version=2,
            trip=_trip(),
            evidence=_ev(),
            policies_text="permit (BROKEN SYNTAX",
        )
        assert not res.allowed
        assert res.decision == "DENY"
        assert len(res.errors) > 0

    def test_missing_policy_file_fails_closed(self) -> None:
        res = evaluate_policy(
            principal=DISPATCHER,
            action="HOLD",
            expected_version=2,
            trip=_trip(),
            evidence=_ev(),
            policy_path=Path("policies/does_not_exist.cedar"),
        )
        assert not res.allowed
        assert len(res.errors) > 0

    @pytest.mark.parametrize(
        ("principal", "expected_version", "decision", "risk"),
        [
            ("", 2, "HELD", "HIGH_RISK"),
            ("invalid-no-namespace", 2, "HELD", "HIGH_RISK"),
            (DISPATCHER, True, "HELD", "HIGH_RISK"),
            (DISPATCHER, -1, "HELD", "HIGH_RISK"),
            (DISPATCHER, "2", "HELD", "HIGH_RISK"),
            (DISPATCHER, 2, "UNKNOWN_STATE", "HIGH_RISK"),
            (DISPATCHER, 2, "HELD", "SAFE"),
        ],
    )
    def test_invalid_types_and_missing_attributes_fail_closed(
        self,
        principal: str,
        expected_version: object,
        decision: str,
        risk: str,
    ) -> None:
        res = evaluate_policy(
            principal=principal,
            action="HOLD",
            expected_version=expected_version,  # type: ignore[arg-type]
            trip=AuthoritativeTripState("trip-1", 2, decision),
            evidence=AuthoritativeEvidenceState("ONLINE", "FRESH", risk),
        )
        assert not res.allowed
        assert res.decision == "DENY"
        assert len(res.errors) > 0
