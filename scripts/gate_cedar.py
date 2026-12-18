"""Phase 0 feasibility gate for Cedar policy evaluation via cedarpy."""

from __future__ import annotations

import importlib.metadata
import json
import platform
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import cedarpy


def _eval_case(
    policies_text: str,
    name: str,
    principal: str,
    action: str,
    resource_id: str,
    current_version: int,
    context: dict[str, Any],
    expected_allowed: bool,
) -> dict[str, Any]:
    entities = [
        {
            "uid": {"type": "Trip", "id": resource_id},
            "attrs": {"current_version": current_version},
            "parents": [],
        }
    ]
    request = {
        "principal": principal,
        "action": f'Action::"{action}"',
        "resource": f'Trip::"{resource_id}"',
        "context": context,
    }
    res = cedarpy.is_authorized(request, policies_text, entities)
    allowed = res.allowed
    reasons = list(res.diagnostics.reasons) if res.diagnostics else []
    errors = [str(e) for e in (res.diagnostics.errors if res.diagnostics else [])]
    return {
        "case": name,
        "expected_allowed": expected_allowed,
        "actual_allowed": allowed,
        "passed": (allowed == expected_allowed) and (len(errors) == 0),
        "decision": str(res.decision),
        "determining_policies": reasons,
        "errors": errors,
    }


def main() -> None:
    policy_path = Path("policies/departure.cedar")
    policies_text = policy_path.read_text(encoding="utf-8")

    cases = [
        _eval_case(
            policies_text,
            "hold_matching_version",
            'Dispatcher::"solo-operator"',
            "HOLD",
            "trip-1",
            current_version=2,
            context={
                "expected_version": 2,
                "connectivity": "OFFLINE",
                "freshness": "STALE",
                "risk": "HIGH_RISK",
            },
            expected_allowed=True,
        ),
        _eval_case(
            policies_text,
            "hold_stale_version_denied",
            'Dispatcher::"solo-operator"',
            "HOLD",
            "trip-1",
            current_version=3,
            context={
                "expected_version": 2,
                "connectivity": "ONLINE",
                "freshness": "FRESH",
                "risk": "HIGH_RISK",
            },
            expected_allowed=False,
        ),
        _eval_case(
            policies_text,
            "review_denied_when_stale",
            'Dispatcher::"solo-operator"',
            "REQUEST_REVIEW",
            "trip-1",
            current_version=2,
            context={
                "expected_version": 2,
                "connectivity": "ONLINE",
                "freshness": "STALE",
                "risk": "LOWER_ESTIMATED_RISK",
            },
            expected_allowed=False,
        ),
        _eval_case(
            policies_text,
            "review_denied_when_offline",
            'Dispatcher::"solo-operator"',
            "REQUEST_REVIEW",
            "trip-1",
            current_version=2,
            context={
                "expected_version": 2,
                "connectivity": "OFFLINE",
                "freshness": "FRESH",
                "risk": "LOWER_ESTIMATED_RISK",
            },
            expected_allowed=False,
        ),
        _eval_case(
            policies_text,
            "review_denied_when_high_risk",
            'Dispatcher::"solo-operator"',
            "REQUEST_REVIEW",
            "trip-1",
            current_version=2,
            context={
                "expected_version": 2,
                "connectivity": "ONLINE",
                "freshness": "FRESH",
                "risk": "HIGH_RISK",
            },
            expected_allowed=False,
        ),
        _eval_case(
            policies_text,
            "review_permitted_when_fresh_online_lower_risk",
            'Dispatcher::"solo-operator"',
            "REQUEST_REVIEW",
            "trip-1",
            current_version=2,
            context={
                "expected_version": 2,
                "connectivity": "ONLINE",
                "freshness": "FRESH",
                "risk": "LOWER_ESTIMATED_RISK",
            },
            expected_allowed=True,
        ),
        _eval_case(
            policies_text,
            "default_deny_unknown_action",
            'Dispatcher::"solo-operator"',
            "CLEAR_FOR_TRAVEL",
            "trip-1",
            current_version=2,
            context={
                "expected_version": 2,
                "connectivity": "ONLINE",
                "freshness": "FRESH",
                "risk": "LOWER_ESTIMATED_RISK",
            },
            expected_allowed=False,
        ),
        _eval_case(
            policies_text,
            "apply_evaluation_permitted_for_system",
            'System::"weather-evaluator"',
            "APPLY_EVALUATION",
            "trip-1",
            current_version=2,
            context={
                "expected_version": 2,
                "connectivity": "ONLINE",
                "freshness": "FRESH",
                "risk": "HIGH_RISK",
            },
            expected_allowed=True,
        ),
        _eval_case(
            policies_text,
            "apply_evaluation_denied_for_dispatcher",
            'Dispatcher::"solo-operator"',
            "APPLY_EVALUATION",
            "trip-1",
            current_version=2,
            context={
                "expected_version": 2,
                "connectivity": "ONLINE",
                "freshness": "FRESH",
                "risk": "HIGH_RISK",
            },
            expected_allowed=False,
        ),
    ]

    # Test malformed policy fails closed
    bad_res = cedarpy.is_authorized(
        {
            "principal": 'Dispatcher::"solo-operator"',
            "action": 'Action::"HOLD"',
            "resource": 'Trip::"trip-1"',
            "context": {},
        },
        "permit (INVALID SYNTAX",
        [],
    )
    malformed_case = {
        "case": "malformed_policy_fails_closed",
        "expected_allowed": False,
        "actual_allowed": bad_res.allowed,
        "passed": (not bad_res.allowed) and len(bad_res.diagnostics.errors) > 0,
        "decision": str(bad_res.decision),
        "errors": [str(e) for e in bad_res.diagnostics.errors],
    }
    cases.append(malformed_case)

    all_passed = all(c["passed"] for c in cases)
    report = {
        "executed_at_utc": datetime.now(UTC).isoformat(),
        "platform": platform.platform(),
        "python_version": sys.version,
        "cedarpy_version": importlib.metadata.version("cedarpy"),
        "policy_file": str(policy_path),
        "all_passed": all_passed,
        "cases": cases,
    }

    out_path = Path("evidence/feasibility/cedar_gate.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print(f"Cedar gate all_passed={all_passed} (cedarpy {report['cedarpy_version']})")
    for c in cases:
        print(
            f"  {'PASS' if c['passed'] else 'FAIL'} {c['case']}: "
            f"allowed={c['actual_allowed']} policies={c.get('determining_policies', [])}"
        )
    if not all_passed:
        sys.exit(1)


if __name__ == "__main__":
    main()
