// FogGate Departure Decision Policy Set (Cedar)
// Default behavior: DENY unless explicitly permitted and not forbidden.
// Safety invariant: No policy ever authorizes travel or declares a road safe.

// 1. Terminal state guard: CANCELLED trips cannot undergo any further action or evaluation.
@id("forbid-terminal-cancelled-state")
forbid (
    principal,
    action in [
        Action::"HOLD",
        Action::"ACKNOWLEDGE_RISK",
        Action::"REQUEST_REVIEW",
        Action::"CANCEL",
        Action::"APPLY_EVALUATION"
    ],
    resource
)
when {
    resource.current_decision == "CANCELLED"
};

// 2. Version-mismatch guard: forbid all state-changing actions (including APPLY_EVALUATION)
//    when expected_version does not match the authoritative current_version.
@id("forbid-version-mismatch")
forbid (
    principal,
    action in [
        Action::"HOLD",
        Action::"ACKNOWLEDGE_RISK",
        Action::"REQUEST_REVIEW",
        Action::"CANCEL",
        Action::"APPLY_EVALUATION"
    ],
    resource
)
when {
    context.expected_version != resource.current_version
};

// 3. Fail-closed review guard: forbid REQUEST_REVIEW unless evidence is FRESH, ONLINE,
//    and classified as LOWER_ESTIMATED_RISK.
@id("forbid-review-without-fresh-online-lower-risk")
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

// 4. Permit protective HOLD and CANCEL actions only for the authorized dispatcher principal
//    on non-terminal states with matching version.
@id("permit-dispatcher-hold-or-cancel")
permit (
    principal == Dispatcher::"solo-operator",
    action in [Action::"HOLD", Action::"CANCEL"],
    resource
)
when {
    resource.current_decision != "CANCELLED" &&
    context.expected_version == resource.current_version
};

// 5. Permit ACKNOWLEDGE_RISK only for the authorized dispatcher principal on non-terminal states.
//    Records human awareness only; never clears a hazard or grants permission to travel.
@id("permit-dispatcher-acknowledge-risk")
permit (
    principal == Dispatcher::"solo-operator",
    action == Action::"ACKNOWLEDGE_RISK",
    resource
)
when {
    resource.current_decision != "CANCELLED" &&
    context.expected_version == resource.current_version
};

// 6. Permit REQUEST_REVIEW only for the authorized dispatcher principal when version matches,
//    trip is non-terminal, and authoritative evidence is FRESH, ONLINE, and LOWER_ESTIMATED_RISK.
@id("permit-dispatcher-request-review")
permit (
    principal == Dispatcher::"solo-operator",
    action == Action::"REQUEST_REVIEW",
    resource
)
when {
    resource.current_decision != "CANCELLED" &&
    context.expected_version == resource.current_version &&
    context.freshness == "FRESH" &&
    context.connectivity == "ONLINE" &&
    context.risk == "LOWER_ESTIMATED_RISK"
};

// 7. Permit system evaluation updates (APPLY_EVALUATION) strictly for the weather-evaluator
//    system principal on non-terminal trips with matching version.
@id("permit-system-apply-evaluation")
permit (
    principal == System::"weather-evaluator",
    action == Action::"APPLY_EVALUATION",
    resource
)
when {
    resource.current_decision != "CANCELLED" &&
    context.expected_version == resource.current_version
};
