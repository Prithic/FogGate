"""Cedar policy compatibility gate for FogGate (uses authoritative backend.policy)."""

from __future__ import annotations

import importlib.metadata
import json
import platform
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from backend.policy import (
    AuthoritativeEvidenceState,
    AuthoritativeTripState,
    evaluate_policy,
)

DISPATCHER = 'Dispatcher::"solo-operator"'
UNAUTHORIZED_DISPATCHER = 'Dispatcher::"untrusted-user"'
SYSTEM_EVALUATOR = 'System::"weather-evaluator"'


def _run_case(
    name: str,
    *,
    principal: str,
    action: str,
    expected_version: Any,
    trip: AuthoritativeTripState,
    evidence: AuthoritativeEvidenceState,
    expected_allowed: bool,
    expect_errors: bool = False,
    policies_text: str | None = None,
) -> dict[str, Any]:
    res = evaluate_policy(
        principal=principal,
        action=action,
        expected_version=expected_version,
        trip=trip,
        evidence=evidence,
        policies_text=policies_text,
    )
    has_errors = len(res.errors) > 0
    passed = (res.allowed == expected_allowed) and (has_errors == expect_errors)
    return {
        "case": name,
        "expected_allowed": expected_allowed,
        "actual_allowed": res.allowed,
        "decision": res.decision,
        "determining_policies": list(res.determining_policies),
        "errors": list(res.errors),
        "explanation": res.explanation,
        "passed": passed,
    }


def main() -> None:
    trip_v2_held = AuthoritativeTripState("trip-1", current_version=2, current_decision="HELD")
    trip_v2_cancelled = AuthoritativeTripState(
        "trip-1", current_version=2, current_decision="CANCELLED"
    )
    ev_fresh_lower = AuthoritativeEvidenceState("ONLINE", "FRESH", "LOWER_ESTIMATED_RISK")
    ev_fresh_high = AuthoritativeEvidenceState("ONLINE", "FRESH", "HIGH_RISK")
    ev_stale_lower = AuthoritativeEvidenceState("ONLINE", "STALE", "LOWER_ESTIMATED_RISK")
    ev_offline_lower = AuthoritativeEvidenceState("OFFLINE", "FRESH", "LOWER_ESTIMATED_RISK")

    # Policy that returns Allow on one rule alongside a runtime diagnostics error on another rule
    allow_with_diag_error_policy = """
permit (principal == Dispatcher::"solo-operator", action == Action::"HOLD", resource);
permit (principal == Dispatcher::"solo-operator", action == Action::"HOLD", resource)
when { context.missing_attr == "x" };
"""

    cases = [
        _run_case(
            "dispatcher_hold_matching_version",
            principal=DISPATCHER,
            action="HOLD",
            expected_version=2,
            trip=trip_v2_held,
            evidence=ev_fresh_high,
            expected_allowed=True,
        ),
        _run_case(
            "unauthorized_principal_hold_denied",
            principal=UNAUTHORIZED_DISPATCHER,
            action="HOLD",
            expected_version=2,
            trip=trip_v2_held,
            evidence=ev_fresh_lower,
            expected_allowed=False,
        ),
        _run_case(
            "dispatcher_stale_version_denied",
            principal=DISPATCHER,
            action="HOLD",
            expected_version=1,
            trip=trip_v2_held,
            evidence=ev_fresh_high,
            expected_allowed=False,
        ),
        _run_case(
            "terminal_cancelled_blocks_hold",
            principal=DISPATCHER,
            action="HOLD",
            expected_version=2,
            trip=trip_v2_cancelled,
            evidence=ev_fresh_lower,
            expected_allowed=False,
        ),
        _run_case(
            "terminal_cancelled_blocks_apply_evaluation",
            principal=SYSTEM_EVALUATOR,
            action="APPLY_EVALUATION",
            expected_version=2,
            trip=trip_v2_cancelled,
            evidence=ev_fresh_high,
            expected_allowed=False,
        ),
        _run_case(
            "review_denied_when_stale",
            principal=DISPATCHER,
            action="REQUEST_REVIEW",
            expected_version=2,
            trip=trip_v2_held,
            evidence=ev_stale_lower,
            expected_allowed=False,
        ),
        _run_case(
            "review_denied_when_offline",
            principal=DISPATCHER,
            action="REQUEST_REVIEW",
            expected_version=2,
            trip=trip_v2_held,
            evidence=ev_offline_lower,
            expected_allowed=False,
        ),
        _run_case(
            "review_denied_when_high_risk",
            principal=DISPATCHER,
            action="REQUEST_REVIEW",
            expected_version=2,
            trip=trip_v2_held,
            evidence=ev_fresh_high,
            expected_allowed=False,
        ),
        _run_case(
            "review_permitted_when_fresh_online_lower_risk",
            principal=DISPATCHER,
            action="REQUEST_REVIEW",
            expected_version=2,
            trip=trip_v2_held,
            evidence=ev_fresh_lower,
            expected_allowed=True,
        ),
        _run_case(
            "system_apply_evaluation_matching_version",
            principal=SYSTEM_EVALUATOR,
            action="APPLY_EVALUATION",
            expected_version=2,
            trip=trip_v2_held,
            evidence=ev_fresh_high,
            expected_allowed=True,
        ),
        _run_case(
            "system_apply_evaluation_stale_version_denied",
            principal=SYSTEM_EVALUATOR,
            action="APPLY_EVALUATION",
            expected_version=1,
            trip=trip_v2_held,
            evidence=ev_fresh_high,
            expected_allowed=False,
        ),
        _run_case(
            "dispatcher_cannot_apply_evaluation",
            principal=DISPATCHER,
            action="APPLY_EVALUATION",
            expected_version=2,
            trip=trip_v2_held,
            evidence=ev_fresh_high,
            expected_allowed=False,
        ),
        _run_case(
            "default_deny_unknown_action",
            principal=DISPATCHER,
            action="CLEAR_FOR_TRAVEL",
            expected_version=2,
            trip=trip_v2_held,
            evidence=ev_fresh_lower,
            expected_allowed=False,
        ),
        _run_case(
            "allow_with_diagnostics_error_fails_closed",
            principal=DISPATCHER,
            action="HOLD",
            expected_version=2,
            trip=trip_v2_held,
            evidence=ev_fresh_lower,
            expected_allowed=False,
            expect_errors=True,
            policies_text=allow_with_diag_error_policy,
        ),
        _run_case(
            "malformed_policy_fails_closed",
            principal=DISPATCHER,
            action="HOLD",
            expected_version=2,
            trip=trip_v2_held,
            evidence=ev_fresh_lower,
            expected_allowed=False,
            expect_errors=True,
            policies_text="permit (INVALID SYNTAX",
        ),
    ]

    all_passed = all(c["passed"] for c in cases)
    report = {
        "executed_at_utc": datetime.now(UTC).isoformat(),
        "platform": platform.platform(),
        "python_version": sys.version,
        "cedarpy_version": importlib.metadata.version("cedarpy"),
        "policy_file": "policies/departure.cedar",
        "all_passed": all_passed,
        "case_count": len(cases),
        "cases": cases,
    }

    out_path = Path("evidence/feasibility/cedar_gate.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print(
        f"Cedar gate all_passed={all_passed} ({len(cases)} cases, "
        f"cedarpy {report['cedarpy_version']})"
    )
    for c in cases:
        print(
            f"  {'PASS' if c['passed'] else 'FAIL'} {c['case']}: "
            f"decision={c['decision']} policies={c['determining_policies']} "
            f"errors={len(c['errors'])}"
        )
    if not all_passed:
        sys.exit(1)


if __name__ == "__main__":
    main()
