"""Deterministic fail-closed tests for backend.evidence."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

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
    PROVENANCE_CACHED_OBSERVATION,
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
) -> NormalizedObservation:
    return NormalizedObservation(
        station_icao=icao,
        station_name=icao,
        lat=28.55,
        lon=77.10,
        nearest_waypoint_id="noida",
        nearest_waypoint_name="Noida Zero Point",
        distance_to_corridor_km=dist_km,
        observed_at_utc=NOW - timedelta(minutes=age_min),
        visibility=MetarVisibility(
            visibility_m=vis_m,
            is_lower_bound=False,
            is_upper_bound=False,
            qualifier="EXACT" if vis_m is not None else "MISSING",
            source_unit="m",
            raw_token=str(int(vis_m)) if vis_m is not None else None,
            directional_visibility_m=directional_vis_m,
            directional_token=f"{int(directional_vis_m):04d}NE" if directional_vis_m else None,
        ),
        raw_metar=f"METAR {icao}",
        source_url="https://aviationweather.gov/api/data/metar",
        provenance=provenance,
    )


def _fc(wp_id: str, vis_m: float | None, age_min: float = 10.0) -> NormalizedForecastPoint:
    return NormalizedForecastPoint(
        waypoint_id=wp_id,
        waypoint_name=wp_id,
        lat=28.5,
        lon=77.4,
        valid_at_utc=NOW - timedelta(minutes=age_min),
        visibility_m=vis_m,
        temperature_c=10.0,
        dew_point_c=9.0,
        relative_humidity_pct=92.0,
        wind_speed_kmh=4.0,
        source_url="https://api.open-meteo.com/v1/forecast",
        provenance=PROVENANCE_LIVE_FORECAST,
    )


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

    def test_directional_visibility_minimum_triggers_high_risk(self) -> None:
        res = assess_corridor_risk(
            observations=[
                _obs("VIDP", 1500.0, age_min=10.0, directional_vis_m=60.0),
                _obs("VIAG", 2000.0, age_min=10.0),
            ],
            forecasts=[_fc("noida", 2000.0), _fc("agra", 2000.0)],
            connectivity=CONNECTIVITY_ONLINE,
            now_utc=NOW,
        )
        assert res.risk == RISK_HIGH
        assert res.minimum_fresh_visibility_m == 60.0

    def test_single_distant_airport_cannot_establish_lower_estimated_risk(self) -> None:
        res = assess_corridor_risk(
            observations=[_obs("VILK", 9000.0, age_min=10.0, dist_km=140.0)],
            forecasts=[_fc("noida", 9000.0), _fc("agra", 9000.0)],
            connectivity=CONNECTIVITY_ONLINE,
            now_utc=NOW,
        )
        assert res.risk == RISK_INSUFFICIENT
        assert len(res.spatial_uncertainty_notes) > 0

    def test_single_nearby_station_without_corridor_forecasts_is_insufficient(self) -> None:
        res = assess_corridor_risk(
            observations=[_obs("VIDP", 5000.0, age_min=10.0, dist_km=28.0)],
            forecasts=[],
            connectivity=CONNECTIVITY_DEGRADED,
            now_utc=NOW,
        )
        assert res.risk == RISK_INSUFFICIENT

    def test_multi_point_fresh_online_above_stopping_distance_yields_lower_estimated_risk(
        self,
    ) -> None:
        res = assess_corridor_risk(
            observations=[
                _obs("VIDP", 3200.0, age_min=15.0, dist_km=28.5),
                _obs("VIAG", 1800.0, age_min=30.0, dist_km=5.3),
            ],
            forecasts=[_fc("noida", 6860.0), _fc("agra", 6080.0)],
            connectivity=CONNECTIVITY_ONLINE,
            now_utc=NOW,
        )
        assert res.risk == RISK_LOWER_ESTIMATED
        # Live-like 1800 m METAR vs 6080 m Open-Meteo must expose source conflict!
        assert res.sources_conflict is True
        assert len(res.conflict_details) >= 1

    def test_simulated_40m_scenario_yields_high_risk_and_serializes(self) -> None:
        obs, fcs = build_simulated_40m_scenario(NOW)
        res = assess_corridor_risk(
            observations=obs,
            forecasts=fcs,
            connectivity=CONNECTIVITY_ONLINE,
            now_utc=NOW,
            reference_speed_kmh=75.0,
            profile=DAMP_PROFILE,
        )
        assert res.risk == RISK_HIGH
        serialized = assessment_to_dict(res)
        assert serialized["display"]["modeled_stopping_distance_m"] == 115.29
        assert serialized["display"]["visibility_margin_m"] == -75.29
