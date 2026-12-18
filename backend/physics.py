"""Simplified level-road stopping-distance physics engine for FogGate.

All calculations are deterministic, pure functions of explicitly declared modeling
assumptions. Outputs are illustrative stopping-distance estimates and visibility-bound
comparisons — NEVER certified safe driving speeds or travel authorizations.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

GRAVITY_MPS2: float = 9.81
KMH_PER_MPS: float = 3.6


def _validate_positive_finite(value: float, name: str, *, allow_zero: bool) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f"{name} must be a real number, got {type(value).__name__}")
    val = float(value)
    if not math.isfinite(val):
        raise ValueError(f"{name} must be finite (not NaN or Inf), got {value!r}")
    if allow_zero:
        if val < 0.0:
            raise ValueError(f"{name} must be >= 0, got {val}")
    else:
        if val <= 0.0:
            raise ValueError(f"{name} must be > 0, got {val}")
    return val


@dataclass(frozen=True, slots=True)
class SurfaceProfile:
    """Explicitly stated driver reaction and road friction modeling assumptions."""

    name: str
    reaction_time_s: float
    friction_mu: float
    disclaimer: str = "Illustrative modeling assumption, not a measured road condition."

    def __post_init__(self) -> None:
        _validate_positive_finite(self.reaction_time_s, "reaction_time_s", allow_zero=False)
        _validate_positive_finite(self.friction_mu, "friction_mu", allow_zero=False)
        if self.friction_mu > 1.5:
            raise ValueError(
                f"friction_mu={self.friction_mu} exceeds plausible road-tire range (<= 1.5)"
            )


DRY_PROFILE = SurfaceProfile(
    name="dry_illustrative",
    reaction_time_s=1.5,
    friction_mu=0.70,
)

DAMP_PROFILE = SurfaceProfile(
    name="damp_illustrative",
    reaction_time_s=2.5,
    friction_mu=0.35,
)

PROFILES: dict[str, SurfaceProfile] = {
    "dry": DRY_PROFILE,
    "damp": DAMP_PROFILE,
}


def kmh_to_mps(speed_kmh: float) -> float:
    """Convert speed from km/h to m/s."""
    val = _validate_positive_finite(speed_kmh, "speed_kmh", allow_zero=True)
    return val / KMH_PER_MPS


def mps_to_kmh(speed_mps: float) -> float:
    """Convert speed from m/s to km/h."""
    val = _validate_positive_finite(speed_mps, "speed_mps", allow_zero=True)
    return val * KMH_PER_MPS


def reaction_distance(speed_kmh: float, reaction_time_s: float) -> float:
    """Return distance traveled during perception-reaction time in metres."""
    v = kmh_to_mps(speed_kmh)
    t_r = _validate_positive_finite(reaction_time_s, "reaction_time_s", allow_zero=False)
    return v * t_r


def braking_distance(
    speed_kmh: float,
    friction_mu: float,
    gravity_mps2: float = GRAVITY_MPS2,
) -> float:
    """Return simplified level-road braking distance in metres: v^2 / (2 * g * mu)."""
    v = kmh_to_mps(speed_kmh)
    mu = _validate_positive_finite(friction_mu, "friction_mu", allow_zero=False)
    g = _validate_positive_finite(gravity_mps2, "gravity_mps2", allow_zero=False)
    return (v * v) / (2.0 * g * mu)


def stopping_distance(
    speed_kmh: float,
    reaction_time_s: float,
    friction_mu: float,
    gravity_mps2: float = GRAVITY_MPS2,
) -> float:
    """Return total simplified level-road stopping distance in metres.

    Formula: d = v * reaction_time_s + v^2 / (2 * gravity_mps2 * friction_mu)
    """
    return reaction_distance(speed_kmh, reaction_time_s) + braking_distance(
        speed_kmh, friction_mu, gravity_mps2
    )


def visibility_speed_bound(
    visibility_m: float,
    reaction_time_s: float,
    friction_mu: float,
    gravity_mps2: float = GRAVITY_MPS2,
) -> float:
    """Return the modeled speed bound (km/h) where stopping distance equals visibility_m.

    Uses the rationalized Citardauq form of the quadratic root to avoid catastrophic
    cancellation for small visibility values:
        v_mps = (2 * d) / (t_r + sqrt(t_r^2 + (2 * d) / (g * mu)))

    Note: This is a mathematical model inverse, NOT a recommended safe driving speed.
    """
    d = _validate_positive_finite(visibility_m, "visibility_m", allow_zero=True)
    t_r = _validate_positive_finite(reaction_time_s, "reaction_time_s", allow_zero=False)
    mu = _validate_positive_finite(friction_mu, "friction_mu", allow_zero=False)
    g = _validate_positive_finite(gravity_mps2, "gravity_mps2", allow_zero=False)
    if d == 0.0:
        return 0.0
    discriminant = t_r * t_r + (2.0 * d) / (g * mu)
    v_mps = (2.0 * d) / (t_r + math.sqrt(discriminant))
    return mps_to_kmh(v_mps)


def visibility_margin(
    visibility_m: float,
    speed_kmh: float,
    reaction_time_s: float,
    friction_mu: float,
    gravity_mps2: float = GRAVITY_MPS2,
) -> float:
    """Return visibility_m minus modeled stopping_distance in metres.

    Negative values represent a visibility deficit (stopping distance exceeds visibility).
    """
    vis = _validate_positive_finite(visibility_m, "visibility_m", allow_zero=True)
    stop_d = stopping_distance(speed_kmh, reaction_time_s, friction_mu, gravity_mps2)
    return vis - stop_d


def evaluate_profile_comparison(
    visibility_m: float,
    reference_speed_kmh: float,
    profile: SurfaceProfile,
) -> dict[str, object]:
    """Compute a structured physics comparison for a surface profile.

    Internal numeric fields remain unrounded for downstream decision calculations;
    rounded values are isolated under `display` for presentation only.
    """
    r_dist = reaction_distance(reference_speed_kmh, profile.reaction_time_s)
    b_dist = braking_distance(reference_speed_kmh, profile.friction_mu)
    total_d = r_dist + b_dist
    margin = visibility_margin(
        visibility_m,
        reference_speed_kmh,
        profile.reaction_time_s,
        profile.friction_mu,
    )
    bound_kmh = visibility_speed_bound(
        visibility_m,
        profile.reaction_time_s,
        profile.friction_mu,
    )
    return {
        "profile": profile.name,
        "reaction_time_s": profile.reaction_time_s,
        "friction_mu": profile.friction_mu,
        "gravity_mps2": GRAVITY_MPS2,
        "visibility_m": float(visibility_m),
        "reference_speed_kmh": float(reference_speed_kmh),
        "reaction_distance_m": r_dist,
        "braking_distance_m": b_dist,
        "stopping_distance_m": total_d,
        "visibility_margin_m": margin,
        "has_visibility_deficit": margin < 0.0,
        "visibility_speed_bound_kmh": bound_kmh,
        "display": {
            "reaction_distance_m": round(r_dist, 2),
            "braking_distance_m": round(b_dist, 2),
            "stopping_distance_m": round(total_d, 2),
            "visibility_margin_m": round(margin, 2),
            "visibility_speed_bound_kmh": round(bound_kmh, 2),
        },
        "assumption_note": profile.disclaimer,
    }
