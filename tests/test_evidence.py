"""Deterministic fail-closed tests for backend.evidence."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from backend.evidence import (
    CONNECTIVITY_DEGRADED,
    CONNECTIVITY_OFFLINE,
    CONNECTIVITY_ONLINE,
    FRESHNESS_FRESH,
    FRESHNESS_MISSING,
    FRESHNESS_STALE,
    RISK_HIGH,
    RISK_INSUFFICIENT,
    RISK_LOWER_ESTIMATED,
    assess_corridor_risk,
    assessment_to_dict,
    classify_connectivity,
)
from backend.physics import DAMP_PROFILE
from backend.weather import (
    MODE_LIVE,
    MODE_REPLAY,
    MODE_SIMULATION,
    PROVENANCE_CACHED_OBSERVATION,
    PROVENANCE_HISTORICAL_REPLAY,
    PROVENANCE_LIVE_FORECAST,
    PROVENANCE_LIVE_OBSERVATION,
    MetarVisibility,
    NormalizedForecastPoint,
    NormalizedObservation,
    build_simulated_40m_scenario,
)

NOW = datetime(2026, 12, 18, 18, 0, tzinfo=UTC)


def _obs(
    icao: str,
    vis_m: float | None,
    age_min: float,
    *,
    dist_km: float = 20.0,
    provenance: str = PROVENANCE_LIVE_OBSERVATION,
    directional_vis_m: float | None = None,
    is_lower_bound: bool = False,
    is_upper_bound: bool = False,
    qualifier: str | None = None,
) -> NormalizedObservation:
    qual = qualifier if qualifier is not None else ("EXACT" if vis_m is not None else "MISSING")
    return NormalizedObservation(
        station_icao=icao,
        station_name=icao,
        lat=28.55,
        lon=77.10,
        nearest_waypoint_id="noida",
        nearest_waypoint_name="Noida Zero Point",
        distance_to_corridor_km=dist_km,
        observed_at_utc=NOW - timedelta(minutes=age_min),
        retrieved_at_utc=NOW - timedelta(minutes=max(age_min - 2.0, 0.0)),
        visibility=MetarVisibility(
            visibility_m=vis_m,
            is_lower_bound=is_lower_bound,
            is_upper_bound=is_upper_bound,
            qualifier=qual,
            source_unit="m",
            raw_token=str(int(vis_m)) if vis_m is not None else None,
            directional_visibility_m=directional_vis_m,
            directional_token=f"{int(directional_vis_m):04d}NE" if directional_vis_m else None,
        ),
        raw_metar=f"METAR {icao}",
        source_url="https://aviationweather.gov/api/data/metar",
        provenance=provenance,
    )


def _fc(
    wp_id: str,
    vis_m: float | None,
    age_min: float = 10.0,
    *,
    retrieval_age_min: float | None = 5.0,
    provenance: str = PROVENANCE_LIVE_FORECAST,
    visibility_unit: str = "m",
    units_validated: bool = True,
) -> NormalizedForecastPoint:
    return NormalizedForecastPoint(
        waypoint_id=wp_id,
        waypoint_name=wp_id,
        lat=28.5,
        lon=77.4,
        valid_at_utc=NOW - timedelta(minutes=age_min),
        retrieved_at_utc=(
            NOW - timedelta(minutes=retrieval_age_min) if retrieval_age_min is not None else None
        ),
        visibility_m=vis_m,
        temperature_c=10.0,
        dew_point_c=9.0,
        relative_humidity_pct=92.0,
        wind_speed_kmh=4.0,
        source_url="https://api.open-meteo.com/v1/forecast",
        provenance=provenance,
        visibility_unit=visibility_unit,
        units_validated=units_validated,
    )


def _full_corridor_forecasts(
    vis_m: float = 3500.0, *, age_min: float = 10.0, retrieval_age_min: float | None = 5.0
) -> list[NormalizedForecastPoint]:
    return [
        _fc(wp, vis_m, age_min=age_min, retrieval_age_min=retrieval_age_min)
        for wp in ("noida", "jewar", "mathura", "agra")
    ]


class TestConnectivityAndFreshnessSeparation:
    def test_connectivity_classification(self) -> None:
        assert (
            classify_connectivity(metar_fetch_ok=True, forecast_fetch_ok=True)
            == CONNECTIVITY_ONLINE
        )
        assert (
            classify_connectivity(metar_fetch_ok=False, forecast_fetch_ok=False)
            == CONNECTIVITY_OFFLINE
        )
        assert (
            classify_connectivity(metar_fetch_ok=True, forecast_fetch_ok=False)
            == CONNECTIVITY_DEGRADED
        )

    def test_offline_with_fresh_cached_good_vis_is_fresh_but_insufficient_risk(self) -> None:
        # OFFLINE does NOT mean STALE; cached observation from 20 min ago is still FRESH,
        # but OFFLINE must never yield LOWER_ESTIMATED_RISK.
        res = assess_corridor_risk(
            observations=[
                _obs("VIDP", 5000.0, age_min=20.0, provenance=PROVENANCE_CACHED_OBSERVATION),
                _obs("VIAG", 5000.0, age_min=25.0, provenance=PROVENANCE_CACHED_OBSERVATION),
            ],
            forecasts=[],
            connectivity=CONNECTIVITY_OFFLINE,
            now_utc=NOW,
        )
        assert res.connectivity == CONNECTIVITY_OFFLINE
        assert res.freshness == FRESHNESS_FRESH
        assert res.risk == RISK_INSUFFICIENT

    def test_degraded_connectivity_never_yields_lower_estimated_risk(self) -> None:
        # P0 #1 regression: even with full fresh nearby stations and corridor forecasts,
        # DEGRADED connectivity must fail closed to INSUFFICIENT_EVIDENCE.
        res = assess_corridor_risk(
            observations=[
                _obs("VIDP", 3200.0, age_min=15.0, dist_km=28.5),
                _obs("VIAG", 3000.0, age_min=20.0, dist_km=5.3),
            ],
            forecasts=_full_corridor_forecasts(3500.0),
            connectivity=CONNECTIVITY_DEGRADED,
            now_utc=NOW,
        )
        assert res.connectivity == CONNECTIVITY_DEGRADED
        assert res.freshness == FRESHNESS_FRESH
        assert res.risk == RISK_INSUFFICIENT

    def test_stale_evidence_fails_closed_even_when_online_and_high_vis(self) -> None:
        res = assess_corridor_risk(
            observations=[
                _obs("VIDP", 8000.0, age_min=120.0),
                _obs("VIAG", 8000.0, age_min=100.0),
            ],
            forecasts=[],
            connectivity=CONNECTIVITY_ONLINE,
            now_utc=NOW,
            freshness_threshold_minutes=90.0,
        )
        assert res.freshness == FRESHNESS_STALE
        assert res.risk == RISK_INSUFFICIENT

    def test_forecast_retrieval_age_tracked_separately_from_valid_time(self) -> None:
        # P0 #3 regression: valid time is fresh (10 min old) but retrieval is stale (120 min old).
        res = assess_corridor_risk(
            observations=[
                _obs("VIDP", 3200.0, age_min=15.0, dist_km=28.5),
                _obs("VIAG", 3000.0, age_min=20.0, dist_km=5.3),
            ],
            forecasts=_full_corridor_forecasts(3500.0, age_min=10.0, retrieval_age_min=120.0),
            connectivity=CONNECTIVITY_ONLINE,
            now_utc=NOW,
            forecast_retrieval_max_age_minutes=90.0,
        )
        assert res.risk == RISK_INSUFFICIENT
        assert all(fe.freshness == FRESHNESS_STALE for fe in res.forecasts)
        assert all(fe.valid_age_minutes == 10.0 for fe in res.forecasts)
        assert all(fe.retrieval_age_minutes == 120.0 for fe in res.forecasts)
        assert all(any("STALE_FORECAST_RETRIEVAL" in f for f in fe.flags) for fe in res.forecasts)

    def test_future_timestamp_beyond_tolerance_rejected(self) -> None:
        res = assess_corridor_risk(
            observations=[_obs("VIDP", 5000.0, age_min=-20.0)],
            forecasts=[],
            connectivity=CONNECTIVITY_ONLINE,
            now_utc=NOW,
            future_tolerance_minutes=5.0,
        )
        assert res.observations[0].rejected_future is True
        assert res.freshness == FRESHNESS_MISSING
        assert res.risk == RISK_INSUFFICIENT


class TestModeIsolation:
    def test_live_mode_rejects_simulated_and_historical_data(self) -> None:
        # P0 #4 regression: historical/simulated data must never contaminate LIVE assessments.
        sim_obs, sim_fcs = build_simulated_40m_scenario(NOW)
        with pytest.raises(ValueError, match="SIMULATED_TEST"):
            assess_corridor_risk(
                observations=sim_obs,
                forecasts=sim_fcs,
                connectivity=CONNECTIVITY_ONLINE,
                now_utc=NOW,
                mode=MODE_LIVE,
            )

        hist_obs = [_obs("VIDP", 3000.0, age_min=10.0, provenance=PROVENANCE_HISTORICAL_REPLAY)]
        with pytest.raises(ValueError, match="HISTORICAL_REPLAY"):
            assess_corridor_risk(
                observations=hist_obs,
                forecasts=[],
                connectivity=CONNECTIVITY_ONLINE,
                now_utc=NOW,
                mode=MODE_LIVE,
            )

    def test_replay_mode_accepts_only_historical_provenance(self) -> None:
        res = assess_corridor_risk(
            observations=[
                _obs("VIDP", 3200.0, age_min=15.0, provenance=PROVENANCE_HISTORICAL_REPLAY),
                _obs("VIAG", 3000.0, age_min=20.0, provenance=PROVENANCE_HISTORICAL_REPLAY),
            ],
            forecasts=[
                _fc(wp, 3500.0, provenance=PROVENANCE_HISTORICAL_REPLAY)
                for wp in ("noida", "jewar", "mathura", "agra")
            ],
            connectivity=CONNECTIVITY_ONLINE,
            now_utc=NOW,
            mode=MODE_REPLAY,
        )
        assert res.mode == MODE_REPLAY
        assert res.risk == RISK_LOWER_ESTIMATED


class TestHazardPreservationAndSpatialUncertainty:
    def test_fresh_hazard_preserved_when_other_sources_missing_or_offline(self) -> None:
        # 75 km/h damp stopping distance is ~115.29 m; 80 m visibility is a clear deficit.
        res = assess_corridor_risk(
            observations=[
                _obs("VIDP", 80.0, age_min=15.0, provenance=PROVENANCE_CACHED_OBSERVATION),
                _obs("VIAG", None, age_min=15.0, provenance=PROVENANCE_CACHED_OBSERVATION),
            ],
            forecasts=[],
            connectivity=CONNECTIVITY_OFFLINE,
            now_utc=NOW,
            reference_speed_kmh=75.0,
            profile=DAMP_PROFILE,
        )
        assert res.freshness == FRESHNESS_FRESH
        assert res.risk == RISK_HIGH
        assert res.minimum_fresh_visibility_m == 80.0
        assert (res.visibility_margin_m or 0.0) < 0.0

    def test_fresh_hazard_preserved_when_sources_conflict_and_degraded(self) -> None:
        # P0 #5 regression: conflicting 6000 m forecast cannot erase fresh 80 m METAR hazard.
        res = assess_corridor_risk(
            observations=[
                _obs("VIDP", 80.0, age_min=10.0),
                _obs("VIAG", 4000.0, age_min=10.0),
            ],
            forecasts=_full_corridor_forecasts(6000.0),
            connectivity=CONNECTIVITY_DEGRADED,
            now_utc=NOW,
        )
        assert res.risk == RISK_HIGH
        assert res.sources_conflict is True
        assert res.minimum_fresh_visibility_m == 80.0

    def test_directional_visibility_minimum_triggers_high_risk(self) -> None:
        res = assess_corridor_risk(
            observations=[
                _obs("VIDP", 1500.0, age_min=10.0, directional_vis_m=60.0),
                _obs("VIAG", 2000.0, age_min=10.0),
            ],
            forecasts=_full_corridor_forecasts(2000.0),
            connectivity=CONNECTIVITY_ONLINE,
            now_utc=NOW,
        )
        assert res.risk == RISK_HIGH
        assert res.minimum_fresh_visibility_m == 60.0

    def test_single_distant_airport_cannot_establish_lower_estimated_risk(self) -> None:
        res = assess_corridor_risk(
            observations=[_obs("VILK", 9000.0, age_min=10.0, dist_km=140.0)],
            forecasts=_full_corridor_forecasts(9000.0),
            connectivity=CONNECTIVITY_ONLINE,
            now_utc=NOW,
        )
        assert res.risk == RISK_INSUFFICIENT
        assert len(res.spatial_uncertainty_notes) > 0

    def test_incomplete_corridor_waypoint_coverage_fails_closed(self) -> None:
        # P1 #6 regression: only noida and agra (missing jewar & mathura) must fail closed.
        res = assess_corridor_risk(
            observations=[
                _obs("VIDP", 3200.0, age_min=15.0, dist_km=28.5),
                _obs("VIAG", 3000.0, age_min=20.0, dist_km=5.3),
            ],
            forecasts=[_fc("noida", 3500.0), _fc("agra", 3500.0)],
            connectivity=CONNECTIVITY_ONLINE,
            now_utc=NOW,
        )
        assert res.risk == RISK_INSUFFICIENT
        assert res.missing_forecast_waypoints == ("jewar", "mathura")

    def test_unresolved_source_conflict_fails_closed_to_insufficient_evidence(self) -> None:
        # P0 #2 regression: 1800 m METAR vs 6080 m Open-Meteo (3.4x) must NOT be
        # LOWER_ESTIMATED_RISK.
        res = assess_corridor_risk(
            observations=[
                _obs("VIDP", 3200.0, age_min=15.0, dist_km=28.5),
                _obs("VIAG", 1800.0, age_min=30.0, dist_km=5.3),
            ],
            forecasts=_full_corridor_forecasts(6080.0),
            connectivity=CONNECTIVITY_ONLINE,
            now_utc=NOW,
        )
        assert res.sources_conflict is True
        assert res.risk == RISK_INSUFFICIENT
        assert len(res.conflict_details) >= 1

    def test_consistent_full_corridor_fresh_online_yields_lower_estimated_risk(self) -> None:
        res = assess_corridor_risk(
            observations=[
                _obs("VIDP", 3200.0, age_min=15.0, dist_km=28.5),
                _obs("VIAG", 2800.0, age_min=20.0, dist_km=5.3),
            ],
            forecasts=_full_corridor_forecasts(3500.0),
            connectivity=CONNECTIVITY_ONLINE,
            now_utc=NOW,
        )
        assert res.sources_conflict is False
        assert res.missing_forecast_waypoints == ()
        assert res.risk == RISK_LOWER_ESTIMATED

    def test_invalid_forecast_unit_excluded_from_coverage(self) -> None:
        # P1 #7 regression: forecast with non-metre unit must be rejected from usable coverage.
        bad_fcs = _full_corridor_forecasts(3500.0)
        bad_fcs[0] = _fc("noida", 3.5, visibility_unit="km", units_validated=False)
        res = assess_corridor_risk(
            observations=[
                _obs("VIDP", 3200.0, age_min=15.0, dist_km=28.5),
                _obs("VIAG", 2800.0, age_min=20.0, dist_km=5.3),
            ],
            forecasts=bad_fcs,
            connectivity=CONNECTIVITY_ONLINE,
            now_utc=NOW,
        )
        assert res.risk == RISK_INSUFFICIENT
        assert "noida" in res.missing_forecast_waypoints
        assert any("INVALID_FORECAST_UNIT" in f for f in res.forecasts[0].flags)

    def test_qualified_visibility_bounds_preserved_and_serialized(self) -> None:
        # P1 #8 & #10 regression: provenance, ages, distances, qualifiers, and flags serialized.
        res = assess_corridor_risk(
            observations=[
                _obs(
                    "VIDP",
                    10000.0,
                    age_min=12.0,
                    dist_km=28.5,
                    is_lower_bound=True,
                    qualifier="9999_GREATER_OR_EQUAL_10KM",
                ),
                _obs(
                    "VIAG",
                    50.0,
                    age_min=18.0,
                    dist_km=5.3,
                    is_upper_bound=True,
                    qualifier="LESS_THAN_50M",
                ),
            ],
            forecasts=_full_corridor_forecasts(10000.0),
            connectivity=CONNECTIVITY_ONLINE,
            now_utc=NOW,
        )
        assert res.risk == RISK_HIGH
        serialized = assessment_to_dict(res)
        assert serialized["mode"] == MODE_LIVE
        assert serialized["distance_metric"] == "haversine_to_nearest_sampled_waypoint"
        assert len(serialized["observations"]) == 2
        assert serialized["observations"][0]["visibility_is_lower_bound"] is True
        assert serialized["observations"][0]["visibility_qualifier"] == "9999_GREATER_OR_EQUAL_10KM"
        assert serialized["observations"][0]["distance_to_nearest_waypoint_km"] == 28.5
        assert serialized["observations"][1]["visibility_is_upper_bound"] is True
        assert any("UPPER_BOUND_VISIBILITY" in f for f in serialized["observations"][1]["flags"])
        assert len(serialized["forecasts"]) == 4
        assert serialized["forecasts"][0]["retrieval_age_minutes"] == 5.0

    def test_simulated_40m_scenario_yields_high_risk_and_serializes(self) -> None:
        obs, fcs = build_simulated_40m_scenario(NOW)
        res = assess_corridor_risk(
            observations=obs,
            forecasts=fcs,
            connectivity=CONNECTIVITY_ONLINE,
            now_utc=NOW,
            mode=MODE_SIMULATION,
            reference_speed_kmh=75.0,
            profile=DAMP_PROFILE,
        )
        assert res.mode == MODE_SIMULATION
        assert res.risk == RISK_HIGH
        serialized = assessment_to_dict(res)
        assert serialized["display"]["modeled_stopping_distance_m"] == 115.29
        assert serialized["display"]["visibility_margin_m"] == -75.29


class TestFinalFocusedAuditRegressions:
    def test_forecast_missing_retrieved_at_utc_is_not_usable_fresh_evidence(self) -> None:
        res = assess_corridor_risk(
            observations=[
                _obs("VIDP", 3200.0, age_min=15.0, dist_km=28.5),
                _obs("VIAG", 2800.0, age_min=20.0, dist_km=5.3),
            ],
            forecasts=_full_corridor_forecasts(3500.0, retrieval_age_min=None),
            connectivity=CONNECTIVITY_ONLINE,
            now_utc=NOW,
        )
        assert res.risk == RISK_INSUFFICIENT
        assert all(fe.freshness == FRESHNESS_MISSING for fe in res.forecasts)
        assert all(
            any("MISSING_RETRIEVAL_TIMESTAMP" in f for f in fe.flags) for fe in res.forecasts
        )
        assert set(res.missing_forecast_waypoints) == {"noida", "jewar", "mathura", "agra"}

    def test_unvalidated_forecast_units_excluded_even_when_unit_is_m(self) -> None:
        bad_fcs = _full_corridor_forecasts(3500.0)
        bad_fcs[1] = _fc("jewar", 3500.0, visibility_unit="m", units_validated=False)
        res = assess_corridor_risk(
            observations=[
                _obs("VIDP", 3200.0, age_min=15.0, dist_km=28.5),
                _obs("VIAG", 2800.0, age_min=20.0, dist_km=5.3),
            ],
            forecasts=bad_fcs,
            connectivity=CONNECTIVITY_ONLINE,
            now_utc=NOW,
        )
        assert res.risk == RISK_INSUFFICIENT
        assert "jewar" in res.missing_forecast_waypoints
        assert any("UNVALIDATED_FORECAST_UNITS" in f for f in res.forecasts[1].flags)

    def test_upper_bound_observation_above_stop_distance_cannot_yield_lower_risk(self) -> None:
        # e.g., M1/4SM (~402 m) is an upper bound (< 402 m); even though 402 m > 115.29 m,
        # actual visibility could be arbitrarily small, so it must fail closed.
        res = assess_corridor_risk(
            observations=[
                _obs(
                    "VIDP",
                    402.336,
                    age_min=10.0,
                    dist_km=28.5,
                    is_upper_bound=True,
                    qualifier="LESS_THAN",
                ),
                _obs("VIAG", 500.0, age_min=10.0, dist_km=5.3),
            ],
            forecasts=_full_corridor_forecasts(500.0),
            connectivity=CONNECTIVITY_ONLINE,
            now_utc=NOW,
        )
        assert res.risk == RISK_INSUFFICIENT
        assert any("Upper-bound visibility" in r for r in res.rationale)

    def test_threshold_validation_rejects_non_finite_bool_and_invalid_ranges(self) -> None:
        obs = [_obs("VIDP", 3200.0, age_min=10.0)]
        with pytest.raises(TypeError, match="freshness_threshold_minutes"):
            assess_corridor_risk(
                observations=obs,
                forecasts=[],
                connectivity=CONNECTIVITY_ONLINE,
                now_utc=NOW,
                freshness_threshold_minutes=True,  # type: ignore[arg-type]
            )
        with pytest.raises(ValueError, match="forecast_retrieval_max_age_minutes"):
            assess_corridor_risk(
                observations=obs,
                forecasts=[],
                connectivity=CONNECTIVITY_ONLINE,
                now_utc=NOW,
                forecast_retrieval_max_age_minutes=float("nan"),
            )
        with pytest.raises(ValueError, match="future_tolerance_minutes"):
            assess_corridor_risk(
                observations=obs,
                forecasts=[],
                connectivity=CONNECTIVITY_ONLINE,
                now_utc=NOW,
                future_tolerance_minutes=-1.0,
            )
        with pytest.raises(ValueError, match="max_station_distance_km"):
            assess_corridor_risk(
                observations=obs,
                forecasts=[],
                connectivity=CONNECTIVITY_ONLINE,
                now_utc=NOW,
                max_station_distance_km=float("inf"),
            )
        with pytest.raises(ValueError, match="conflict_ratio_threshold"):
            assess_corridor_risk(
                observations=obs,
                forecasts=[],
                connectivity=CONNECTIVITY_ONLINE,
                now_utc=NOW,
                conflict_ratio_threshold=1.0,
            )
