"""Numerical regression, inverse-consistency, and edge-case tests for backend.physics."""

from __future__ import annotations

import math

import pytest
from backend.physics import (
    DAMP_PROFILE,
    DRY_PROFILE,
    GRAVITY_MPS2,
    SurfaceProfile,
    braking_distance,
    evaluate_profile_comparison,
    kmh_to_mps,
    mps_to_kmh,
    reaction_distance,
    stopping_distance,
    visibility_margin,
    visibility_speed_bound,
)


class TestReferenceCalculations:
    """Verify independently calculated stopping-distance reference values."""

    def test_75_kmh_dry_profile(self) -> None:
        # v = 75 / 3.6 = 20.833333... m/s
        # reaction = 20.833333... * 1.5 = 31.25 m
        # braking = (20.833333...)^2 / (2 * 9.81 * 0.70) = 31.6024303027... m
        # total = 62.8524303027... m
        r = reaction_distance(75.0, DRY_PROFILE.reaction_time_s)
        b = braking_distance(75.0, DRY_PROFILE.friction_mu)
        d = stopping_distance(75.0, DRY_PROFILE.reaction_time_s, DRY_PROFILE.friction_mu)
        assert math.isclose(r, 31.25, rel_tol=1e-12)
        assert math.isclose(b, 31.602430302736113, rel_tol=1e-12)
        assert math.isclose(d, 62.85243030273611, rel_tol=1e-12)
        assert round(d, 2) == 62.85

    def test_75_kmh_damp_profile(self) -> None:
        # reaction = 20.833333... * 2.5 = 52.083333... m
        # braking = (20.833333...)^2 / (2 * 9.81 * 0.35) = 63.2048606055... m
        # total = 115.2881939388... m
        r = reaction_distance(75.0, DAMP_PROFILE.reaction_time_s)
        b = braking_distance(75.0, DAMP_PROFILE.friction_mu)
        d = stopping_distance(75.0, DAMP_PROFILE.reaction_time_s, DAMP_PROFILE.friction_mu)
        assert math.isclose(r, 52.083333333333336, rel_tol=1e-12)
        assert math.isclose(b, 63.204860605472226, rel_tol=1e-12)
        assert math.isclose(d, 115.28819393880556, rel_tol=1e-12)
        assert round(d, 2) == 115.29

    def test_100_kmh_expressway_posted_limit_vs_40m_fog(self) -> None:
        # Yamuna Expressway posted car limit is 100 km/h (75 km/h winter advisory)
        dry_margin = visibility_margin(
            40.0, 100.0, DRY_PROFILE.reaction_time_s, DRY_PROFILE.friction_mu
        )
        damp_margin = visibility_margin(
            40.0, 100.0, DAMP_PROFILE.reaction_time_s, DAMP_PROFILE.friction_mu
        )
        assert dry_margin < -50.0
        assert damp_margin < -140.0

    def test_40m_visibility_speed_bounds(self) -> None:
        dry_bound = visibility_speed_bound(
            40.0, DRY_PROFILE.reaction_time_s, DRY_PROFILE.friction_mu
        )
        damp_bound = visibility_speed_bound(
            40.0, DAMP_PROFILE.reaction_time_s, DAMP_PROFILE.friction_mu
        )
        assert math.isclose(dry_bound, 55.085249, rel_tol=1e-5)
        assert math.isclose(damp_bound, 36.290431, rel_tol=1e-5)


class TestInverseAndMonotonicity:
    """Verify numerical stability, round-trip consistency, and monotonic properties."""

    @pytest.mark.parametrize("visibility_m", [0.0, 1e-6, 0.5, 10.0, 40.0, 100.0, 500.0, 5000.0])
    @pytest.mark.parametrize("profile", [DRY_PROFILE, DAMP_PROFILE])
    def test_forward_inverse_round_trip(self, visibility_m: float, profile: SurfaceProfile) -> None:
        bound_kmh = visibility_speed_bound(
            visibility_m, profile.reaction_time_s, profile.friction_mu
        )
        recovered_d = stopping_distance(
            bound_kmh, profile.reaction_time_s, profile.friction_mu, GRAVITY_MPS2
        )
        assert math.isclose(recovered_d, visibility_m, rel_tol=1e-11, abs_tol=1e-12)

    def test_stopping_distance_strictly_increasing_with_speed(self) -> None:
        speeds = [0.0, 10.0, 30.0, 60.0, 75.0, 100.0, 120.0]
        distances = [
            stopping_distance(s, DRY_PROFILE.reaction_time_s, DRY_PROFILE.friction_mu)
            for s in speeds
        ]
        assert all(distances[i] < distances[i + 1] for i in range(len(distances) - 1))

    def test_speed_bound_strictly_increasing_with_visibility(self) -> None:
        visibilities = [0.0, 10.0, 40.0, 100.0, 300.0, 1000.0]
        bounds = [
            visibility_speed_bound(v, DAMP_PROFILE.reaction_time_s, DAMP_PROFILE.friction_mu)
            for v in visibilities
        ]
        assert all(bounds[i] < bounds[i + 1] for i in range(len(bounds) - 1))

    def test_damp_always_requires_more_distance_than_dry_for_positive_speed(self) -> None:
        for speed in [5.0, 40.0, 75.0, 100.0]:
            dry_d = stopping_distance(speed, DRY_PROFILE.reaction_time_s, DRY_PROFILE.friction_mu)
            damp_d = stopping_distance(
                speed, DAMP_PROFILE.reaction_time_s, DAMP_PROFILE.friction_mu
            )
            assert damp_d > dry_d

    def test_unit_conversions_round_trip(self) -> None:
        for kmh in [0.0, 36.0, 75.0, 100.0]:
            assert math.isclose(mps_to_kmh(kmh_to_mps(kmh)), kmh, rel_tol=1e-12)


class TestBoundaryAndInvalidInputs:
    """Verify zero, negative, NaN, infinity, and boolean input rejections."""

    def test_zero_speed_and_zero_visibility(self) -> None:
        assert stopping_distance(0.0, 1.5, 0.70) == 0.0
        assert reaction_distance(0.0, 1.5) == 0.0
        assert braking_distance(0.0, 0.70) == 0.0
        assert visibility_speed_bound(0.0, 1.5, 0.70) == 0.0
        assert visibility_margin(0.0, 0.0, 1.5, 0.70) == 0.0

    @pytest.mark.parametrize("bad", [-1.0, float("nan"), float("inf"), float("-inf")])
    def test_invalid_speed_rejected(self, bad: float) -> None:
        with pytest.raises(ValueError):
            stopping_distance(bad, 1.5, 0.70)

    @pytest.mark.parametrize("bad", [-0.1, float("nan"), float("inf"), float("-inf")])
    def test_invalid_visibility_rejected(self, bad: float) -> None:
        with pytest.raises(ValueError):
            visibility_speed_bound(bad, 1.5, 0.70)

    @pytest.mark.parametrize("bad", [0.0, -0.5, float("nan"), float("inf")])
    def test_invalid_friction_rejected(self, bad: float) -> None:
        with pytest.raises(ValueError):
            braking_distance(75.0, bad)

    @pytest.mark.parametrize("bad", [0.0, -1.0, float("nan"), float("inf")])
    def test_invalid_reaction_time_rejected(self, bad: float) -> None:
        with pytest.raises(ValueError):
            reaction_distance(75.0, bad)

    def test_boolean_inputs_rejected(self) -> None:
        with pytest.raises(TypeError):
            stopping_distance(True, 1.5, 0.70)  # type: ignore[arg-type]

    def test_unrealistic_friction_in_surface_profile_rejected(self) -> None:
        with pytest.raises(ValueError):
            SurfaceProfile(name="impossible", reaction_time_s=1.0, friction_mu=2.5)

    def test_evaluate_profile_comparison_structure(self) -> None:
        res = evaluate_profile_comparison(40.0, 75.0, DAMP_PROFILE)
        assert res["profile"] == "damp_illustrative"
        assert math.isclose(float(res["stopping_distance_m"]), 115.28819393880556, rel_tol=1e-12)
        assert math.isclose(float(res["visibility_margin_m"]), -75.28819393880556, rel_tol=1e-12)
        assert res["has_visibility_deficit"] is True
        assert math.isclose(float(res["visibility_speed_bound_kmh"]), 36.290431, rel_tol=1e-5)
        display = res["display"]
        assert isinstance(display, dict)
        assert display["stopping_distance_m"] == 115.29
        assert display["visibility_margin_m"] == -75.29
        assert display["visibility_speed_bound_kmh"] == 36.29
