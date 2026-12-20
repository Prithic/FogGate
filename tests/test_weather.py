"""Deterministic unit tests for backend.weather (METAR parsing, Haversine, Open-Meteo)."""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from pathlib import Path

import pytest
from backend.weather import (
    METRES_PER_STATUTE_MILE,
    PROVENANCE_LIVE_FORECAST,
    PROVENANCE_LIVE_OBSERVATION,
    PROVENANCE_SIMULATED_TEST,
    build_simulated_40m_scenario,
    haversine_km,
    normalize_awc_metar_record,
    normalize_open_meteo_current,
    parse_metar_visibility,
)


class TestMetarVisibilityParsing:
    def test_live_vidp_metric_prevailing_visibility(self) -> None:
        vis = parse_metar_visibility(
            "METAR VIDP 181730Z VRB02KT 3200 HZ NSC 13/06 Q1021 NOSIG",
            json_visib_sm=1.99,
        )
        assert vis.visibility_m == 3200.0
        assert vis.source_unit == "m"
        assert not vis.is_lower_bound
        assert vis.raw_token == "3200"

    def test_live_viag_excludes_rvr_and_becmg_trend(self) -> None:
        # Must capture prevailing 1800 m, NOT R05/P2000 (RVR) and NOT BECMG 1500 (trend)
        vis = parse_metar_visibility(
            "METAR VIAG 181630Z VRB01KT 1800 R05/P2000 BR FEW250 11/09 Q1020 BECMG 1500",
            json_visib_sm=1.12,
        )
        assert vis.visibility_m == 1800.0
        assert vis.raw_token == "1800"
        assert vis.directional_visibility_m is None

    def test_tempo_and_rmk_visibility_excluded(self) -> None:
        vis = parse_metar_visibility(
            "METAR VIDP 180200Z 00000KT 0400 FG NSC 07/07 Q1020 TEMPO 0100 RMK VIS 0050"
        )
        assert vis.visibility_m == 400.0
        assert vis.raw_token == "0400"

    def test_rvr_only_without_prevailing_does_not_misread_rvr_as_prevailing(self) -> None:
        vis = parse_metar_visibility("METAR VIDP 180200Z 00000KT R28/0350 FG 07/07 Q1020")
        assert vis.visibility_m is None
        assert vis.qualifier == "MISSING"

    def test_cavok_and_9999_are_qualified_lower_bounds(self) -> None:
        cavok = parse_metar_visibility("METAR VIDP 180900Z 27008KT CAVOK 20/08 Q1018")
        assert cavok.visibility_m == 10000.0
        assert cavok.is_lower_bound is True
        assert cavok.qualifier == "CAVOK"

        v9999 = parse_metar_visibility("METAR VIDP 180900Z 27008KT 9999 FEW040 20/08 Q1018")
        assert v9999.visibility_m == 10000.0
        assert v9999.is_lower_bound is True
        assert v9999.qualifier == "9999_GREATER_OR_EQUAL_10KM"

    def test_0000_metric_is_upper_bound_below_50m(self) -> None:
        vis = parse_metar_visibility("METAR VIDP 180100Z 00000KT 0000 FG VV001 05/05 Q1020")
        assert vis.visibility_m == 50.0
        assert vis.is_upper_bound is True
        assert vis.qualifier == "LESS_THAN_50M"

    def test_directional_visibility_preserved_separately(self) -> None:
        vis = parse_metar_visibility("METAR VIDP 180230Z 02004KT 1500 0400NE FG 08/08 Q1020")
        assert vis.visibility_m == 1500.0
        assert vis.directional_visibility_m == 400.0
        assert vis.directional_token == "0400NE"

    def test_fractional_and_mixed_statute_miles(self) -> None:
        v_mixed = parse_metar_visibility("METAR KORD 181200Z 28010KT 1 1/2SM BR OVC004")
        assert v_mixed.source_unit == "sm"
        assert math.isclose(
            v_mixed.visibility_m or 0.0, 1.5 * METRES_PER_STATUTE_MILE, rel_tol=1e-9
        )

        v_frac = parse_metar_visibility("METAR KORD 181200Z 28010KT 1/4SM FG VV001")
        assert math.isclose(
            v_frac.visibility_m or 0.0, 0.25 * METRES_PER_STATUTE_MILE, rel_tol=1e-9
        )

        v_less = parse_metar_visibility("METAR KORD 181200Z 28010KT M1/4SM FG VV001")
        assert v_less.is_upper_bound is True
        assert math.isclose(
            v_less.visibility_m or 0.0, 0.25 * METRES_PER_STATUTE_MILE, rel_tol=1e-9
        )

        v_more = parse_metar_visibility("METAR KORD 181200Z 28010KT P6SM SKC")
        assert v_more.is_lower_bound is True
        assert math.isclose(v_more.visibility_m or 0.0, 6.0 * METRES_PER_STATUTE_MILE, rel_tol=1e-9)

    def test_missing_nil_slashes_and_invalid_json_visib(self) -> None:
        assert parse_metar_visibility("METAR VIDP 180200Z NIL").visibility_m is None
        assert parse_metar_visibility("METAR VIDP 180200Z 00000KT //// FG").visibility_m is None
        assert parse_metar_visibility("", json_visib_sm=-5.0).visibility_m is None
        assert parse_metar_visibility("", json_visib_sm="bad").visibility_m is None

    def test_json_visib_statute_mile_fallback_never_treated_as_metres(self) -> None:
        vis = parse_metar_visibility("", json_visib_sm="10+")
        assert vis.is_lower_bound is True
        assert vis.source_unit == "sm"
        assert math.isclose(vis.visibility_m or 0.0, 10.0 * METRES_PER_STATUTE_MILE, rel_tol=1e-9)


class TestSpatialAndNormalization:
    def test_haversine_known_distance_vidp_to_noida(self) -> None:
        # VIDP (28.5562, 77.1000) to Noida Zero Point (28.5355, 77.3910) is ~28.5 km
        dist = haversine_km(28.5562, 77.1000, 28.5355, 77.3910)
        assert 27.0 < dist < 30.0

    def test_haversine_rejects_invalid_coordinates(self) -> None:
        with pytest.raises(ValueError):
            haversine_km(95.0, 77.0, 28.0, 77.0)
        with pytest.raises(ValueError):
            haversine_km(float("nan"), 77.0, 28.0, 77.0)

    def test_normalize_fixture_metar_records(self) -> None:
        fixture = json.loads(Path("data/fixtures/metar_sample.json").read_text(encoding="utf-8"))
        obs_vidp = normalize_awc_metar_record(
            fixture[0],
            source_url="https://aviationweather.gov/api/data/metar?ids=VIDP,VIAG&format=json",
            provenance=PROVENANCE_LIVE_OBSERVATION,
        )
        assert obs_vidp.station_icao == "VIDP"
        assert obs_vidp.visibility.visibility_m == 3200.0
        assert obs_vidp.observed_at_utc.tzinfo == UTC
        assert obs_vidp.provenance == PROVENANCE_LIVE_OBSERVATION
        assert obs_vidp.nearest_waypoint_id == "noida"
        assert "NOT a direct Yamuna Expressway" in obs_vidp.location_disclaimer

    def test_normalize_open_meteo_current(self) -> None:
        retrieved = datetime(2026, 12, 18, 17, 32, tzinfo=UTC)
        payload = {
            "latitude": 28.5,
            "longitude": 77.375,
            "current_units": {
                "visibility": "m",
                "temperature_2m": "°C",
                "dew_point_2m": "°C",
                "relative_humidity_2m": "%",
                "wind_speed_10m": "km/h",
            },
            "current": {
                "time": "2026-12-18T17:30",
                "visibility": 6860.0,
                "temperature_2m": 11.5,
                "dew_point_2m": 7.3,
                "relative_humidity_2m": 76,
                "wind_speed_10m": 4.8,
            },
        }
        pt = normalize_open_meteo_current(
            payload,
            waypoint_id="noida",
            waypoint_name="Noida Zero Point",
            source_url="https://api.open-meteo.com/v1/forecast",
            provenance=PROVENANCE_LIVE_FORECAST,
            retrieved_at_utc=retrieved,
        )
        assert pt.visibility_m == 6860.0
        assert pt.valid_at_utc == datetime(2026, 12, 18, 17, 30, tzinfo=UTC)
        assert pt.retrieved_at_utc == retrieved
        assert pt.visibility_unit == "m"
        assert pt.units_validated is True
        assert pt.provenance == PROVENANCE_LIVE_FORECAST

    def test_normalize_open_meteo_rejects_missing_or_wrong_units(self) -> None:
        base_payload = {
            "latitude": 28.5,
            "longitude": 77.375,
            "current": {"time": "2026-12-18T17:30", "visibility": 1000.0},
        }
        with pytest.raises(ValueError, match="current_units"):
            normalize_open_meteo_current(
                base_payload,
                waypoint_id="noida",
                waypoint_name="Noida",
                source_url="https://api.open-meteo.com/v1/forecast",
            )
        wrong_unit_payload = {
            **base_payload,
            "current_units": {"visibility": "km"},
        }
        with pytest.raises(ValueError, match="Unexpected Open-Meteo unit"):
            normalize_open_meteo_current(
                wrong_unit_payload,
                waypoint_id="noida",
                waypoint_name="Noida",
                source_url="https://api.open-meteo.com/v1/forecast",
            )

    def test_normalize_open_meteo_rejects_non_finite_coords_and_filters_bad_values(self) -> None:
        payload = {
            "latitude": 28.5,
            "longitude": 77.375,
            "current_units": {
                "visibility": "m",
                "relative_humidity_2m": "%",
                "wind_speed_10m": "km/h",
            },
            "current": {
                "time": "2026-12-18T17:30",
                "visibility": "not-a-number",
                "relative_humidity_2m": 150,
                "wind_speed_10m": -3.0,
            },
        }
        pt = normalize_open_meteo_current(
            payload,
            waypoint_id="noida",
            waypoint_name="Noida",
            source_url="https://api.open-meteo.com/v1/forecast",
        )
        assert pt.visibility_m is None
        assert pt.relative_humidity_pct is None
        assert pt.wind_speed_kmh is None

        bad_coord = {**payload, "latitude": float("nan")}
        with pytest.raises(ValueError, match="latitude"):
            normalize_open_meteo_current(
                bad_coord,
                waypoint_id="noida",
                waypoint_name="Noida",
                source_url="https://api.open-meteo.com/v1/forecast",
            )

    def test_observation_exposes_nearest_waypoint_distance_metric(self) -> None:
        fixture = json.loads(Path("data/fixtures/metar_sample.json").read_text(encoding="utf-8"))
        obs_vidp = normalize_awc_metar_record(
            fixture[0],
            source_url="https://aviationweather.gov/api/data/metar?ids=VIDP,VIAG&format=json",
            provenance=PROVENANCE_LIVE_OBSERVATION,
        )
        assert obs_vidp.distance_to_nearest_waypoint_km == obs_vidp.distance_to_corridor_km
        assert obs_vidp.distance_metric == "haversine_to_nearest_sampled_waypoint"
        assert "nearest sampled waypoint" in obs_vidp.location_disclaimer

    def test_simulated_40m_scenario_explicitly_tagged(self) -> None:
        ref = datetime(2026, 12, 18, 1, 0, tzinfo=UTC)
        obs, fcs = build_simulated_40m_scenario(ref)
        assert len(obs) == 2
        assert len(fcs) == 4
        assert all(o.provenance == PROVENANCE_SIMULATED_TEST for o in obs)
        assert all(f.provenance == PROVENANCE_SIMULATED_TEST for f in fcs)
        assert all(f.retrieved_at_utc == ref and f.units_validated for f in fcs)
        assert obs[0].visibility.visibility_m == 40.0

    def test_malformed_statute_mile_fractions_do_not_crash(self) -> None:
        for raw in (
            "METAR KORD 181200Z 28010KT 1/0SM FG",
            "METAR KORD 181200Z 28010KT 1 1/0SM FG",
            "METAR KORD 181200Z 28010KT M0/0SM FG",
        ):
            vis = parse_metar_visibility(raw)
            assert vis.visibility_m is None
            assert vis.qualifier == "INVALID"

    def test_fetch_awc_metar_detailed_preserves_valid_when_one_record_malformed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from backend.weather import fetch_awc_metar_detailed

        fixture = json.loads(Path("data/fixtures/metar_sample.json").read_text(encoding="utf-8"))
        bad_record = {"icaoId": "BROKEN", "lat": "not-a-float", "lon": 77.0}

        class _FakeResp:
            url = "https://aviationweather.gov/api/data/metar?ids=VIDP,VIAG&format=json"

            def raise_for_status(self) -> None:
                return None

            def json(self) -> list[dict[str, object]]:
                return [fixture[0], bad_record]

        monkeypatch.setattr("backend.weather.requests.get", lambda *a, **kw: _FakeResp())
        obs, failures = fetch_awc_metar_detailed(("VIDP", "VIAG"))
        assert len(obs) == 1
        assert obs[0].station_icao == "VIDP"
        assert len(failures) == 1
        assert "BROKEN" in failures[0]

    def test_fetch_open_meteo_corridor_preserves_valid_waypoints_on_partial_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from backend.weather import fetch_open_meteo_corridor

        def _fake_get(url: str, *, params: dict[str, object], **_kw: object) -> object:
            if float(params["latitude"]) == 28.1286:  # Jewar waypoint fails
                raise RuntimeError("simulated timeout")

            class _Resp:
                def __init__(self, lat: float, lon: float) -> None:
                    self.url = f"{url}?latitude={lat}&longitude={lon}"
                    self._lat = lat
                    self._lon = lon

                def raise_for_status(self) -> None:
                    return None

                def json(self) -> dict[str, object]:
                    return {
                        "latitude": self._lat,
                        "longitude": self._lon,
                        "current_units": {
                            "visibility": "m",
                            "temperature_2m": "°C",
                            "dew_point_2m": "°C",
                            "relative_humidity_2m": "%",
                            "wind_speed_10m": "km/h",
                        },
                        "current": {
                            "time": "2026-12-18T17:30",
                            "visibility": 3500.0,
                            "temperature_2m": 12.0,
                            "dew_point_2m": 9.0,
                            "relative_humidity_2m": 80,
                            "wind_speed_10m": 5.0,
                        },
                    }

            return _Resp(float(params["latitude"]), float(params["longitude"]))

        monkeypatch.setattr("backend.weather.requests.get", _fake_get)
        fcs, failures = fetch_open_meteo_corridor()
        assert len(fcs) == 3
        assert {f.waypoint_id for f in fcs} == {"noida", "mathura", "agra"}
        assert len(failures) == 1
        assert "jewar" in failures[0]
