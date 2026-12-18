// FogGate Departure Decision Policy Set (Cedar)
// Default behavior: DENY unless explicitly permitted and not forbidden.
// Safety invariant: No policy ever authorizes travel or declares a road safe.

// 1. Outdated trip version: forbid any state-changing action on stale version.
@id("forbid-version-mismatch")
forbid (
    principal,
    action in [
        Action::"HOLD",
        Action::"ACKNOWLEDGE_RISK",
        Action::"REQUEST_REVIEW",
        Action::"CANCEL"
    ],
    resource
)
when {
    context.expected_version != resource.current_version
};

// 2. Fail-closed review guard: forbid REQUEST_REVIEW unless evidence is FRESH, ONLINE, and not HIGH_RISK/INSUFFICIENT_EVIDENCE.
@id("forbid-review-without-fresh-online-evidence")
forbid (
    principal,
    action == Action::"REQUEST_REVIEW",
    resource
)
when {
    context.freshness != "FRESH" ||
    context.connectivity != "ONLINE" ||
    context.risk != "LOWER_ESTIMATED_RISK"
};

// 3. Permit protective HOLD and CANCEL actions when version matches.
@id("permit-hold-or-cancel")
permit (
    principal,
    action in [Action::"HOLD", Action::"CANCEL"],
    resource
)
when {
    context.expected_version == resource.current_version
};

// 4. Permit ACKNOWLEDGE_RISK (records human awareness only; never clears hazard).
@id("permit-acknowledge-risk")
permit (
    principal,
    action == Action::"ACKNOWLEDGE_RISK",
    resource
)
when {
    context.expected_version == resource.current_version
};

// 5. Permit REQUEST_REVIEW only when version matches and evidence is fresh, online, and lower estimated risk.
@id("permit-request-review-when-fresh-online-lower-risk")
permit (
    principal,
    action == Action::"REQUEST_REVIEW",
    resource
)
when {
    context.expected_version == resource.current_version &&
    context.freshness == "FRESH" &&
    context.connectivity == "ONLINE" &&
    context.risk == "LOWER_ESTIMATED_RISK"
};

// 6. Permit system evaluation updates (APPLY_EVALUATION) only by the evaluation service principal.
@id("permit-system-apply-evaluation")
permit (
    principal == System::"weather-evaluator",
    action == Action::"APPLY_EVALUATION",
    resource
);
