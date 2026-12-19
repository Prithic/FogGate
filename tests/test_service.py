"""Application-level tests for FogGate ledger, service, and Lambda handler.

Uses `InMemoryLedgerStore` (unit-test double only — NOT verified ExtendDB persistence).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from backend.handler import handle_request
from backend.ledger import (
    FileEvidenceCache,
    IdempotencyConflictError,
    InMemoryLedgerStore,
    StaleObservationError,
    canonical_payload_hash,
)
from backend.service import FogGateService, PolicyDeniedError, ServiceValidationError

NOW = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)


def _make_service(tmp_path: Path | None = None) -> FogGateService:
    return FogGateService(InMemoryLedgerStore(cache_dir=tmp_path))


class TestVerticalSliceAndSafetyInvariants:
    def test_full_simulated_40m_vertical_slice_with_cedar_denial(self) -> None:
        svc = _make_service()

        # 1. Create simulated trip (v1, PLANNED, INSUFFICIENT_EVIDENCE)
        created = svc.create_trip(
            mode="SIMULATION",
            departure_label="05:30 IST Noida → Agra",
            reference_speed_kmh=75.0,
            profile_key="damp",
            idempotency_key="idem-create-1",
            now_utc=NOW,
        )
        trip_id = created["trip"]["trip_id"]
        assert created["trip"]["version"] == 1
        assert created["trip"]["decision"] == "PLANNED"
        assert created["trip"]["risk"] == "INSUFFICIENT_EVIDENCE"

        # 2. Evaluate 40m dense-fog scenario -> v2, HIGH_RISK, stopping distance ~115.29 m
        evaluated = svc.evaluate_trip(
            trip_id=trip_id,
            expected_version=1,
            idempotency_key="idem-eval-1",
            scenario="simulated_40m",
            now_utc=NOW,
        )
        assert evaluated["trip"]["version"] == 2
        assert evaluated["trip"]["risk"] == "HIGH_RISK"
        assert evaluated["assessment"]["display"]["modeled_stopping_distance_m"] == 115.29
        assert evaluated["assessment"]["display"]["visibility_margin_m"] == -75.29
        assert evaluated["policy"]["allowed"] is True

        # 3. Apply HOLD -> v3, HELD
        held = svc.apply_decision(
            trip_id=trip_id,
            action="HOLD",
            expected_version=2,
            idempotency_key="idem-hold-1",
            note="Dense fog hazard confirmed in simulation",
            now_utc=NOW,
        )
        assert held["trip"]["version"] == 3
        assert held["trip"]["decision"] == "HELD"
        assert held["trip"]["risk"] == "HIGH_RISK"

        # 4. Attempt inappropriate REQUEST_REVIEW -> Cedar DENY
        with pytest.raises(PolicyDeniedError) as exc_info:
            svc.apply_decision(
                trip_id=trip_id,
                action="REQUEST_REVIEW",
                expected_version=3,
                idempotency_key="idem-review-bad",
                now_utc=NOW,
            )
        assert exc_info.value.details["decision"] == "DENY"
        assert len(exc_info.value.details["determining_policies"]) >= 1

        # Authoritative state remains v3 HELD / HIGH_RISK
        after_deny = svc.get_trip(trip_id)["trip"]
        assert after_deny["version"] == 3
        assert after_deny["decision"] == "HELD"

        # 5. ACKNOWLEDGE_RISK records awareness only; NEVER clears HIGH_RISK
        acked = svc.apply_decision(
            trip_id=trip_id,
            action="ACKNOWLEDGE_RISK",
            expected_version=3,
            idempotency_key="idem-ack-1",
            now_utc=NOW,
        )
        assert acked["trip"]["version"] == 4
        assert acked["trip"]["risk_acknowledged"] is True
        assert acked["trip"]["risk"] == "HIGH_RISK"
        assert acked["trip"]["decision"] == "HELD"

        # 6. Audit timeline has exactly 4 immutable committed entries (v1..v4)
        audit = svc.get_audit(trip_id)
        assert audit["count"] == 4
        assert [e["version"] for e in audit["events"]] == [1, 2, 3, 4]

    def test_idempotency_replay_and_payload_conflict(self) -> None:
        svc = _make_service()
        trip_id = svc.create_trip(idempotency_key="c1", now_utc=NOW)["trip"]["trip_id"]
        first = svc.apply_decision(
            trip_id=trip_id,
            action="HOLD",
            expected_version=1,
            idempotency_key="h1",
            note="hold",
            now_utc=NOW,
        )
        replay = svc.apply_decision(
            trip_id=trip_id,
            action="HOLD",
            expected_version=1,
            idempotency_key="h1",
            note="hold",
            now_utc=NOW,
        )
        assert replay["receipt"]["replayed"] is True
        assert replay["trip"]["version"] == first["trip"]["version"] == 2
        assert svc.get_audit(trip_id)["count"] == 2

        with pytest.raises(IdempotencyConflictError, match="different request payload"):
            svc.apply_decision(
                trip_id=trip_id,
                action="CANCEL",
                expected_version=1,
                idempotency_key="h1",
                note="changed",
                now_utc=NOW,
            )

    def test_terminal_cancelled_blocks_all_further_actions(self) -> None:
        svc = _make_service()
        trip_id = svc.create_trip(idempotency_key="c1", now_utc=NOW)["trip"]["trip_id"]
        cancelled = svc.apply_decision(
            trip_id=trip_id,
            action="CANCEL",
            expected_version=1,
            idempotency_key="x1",
            now_utc=NOW,
        )
        assert cancelled["trip"]["decision"] == "CANCELLED"
        with pytest.raises(PolicyDeniedError):
            svc.apply_decision(
                trip_id=trip_id,
                action="HOLD",
                expected_version=2,
                idempotency_key="x2",
                now_utc=NOW,
            )

    def test_simulation_scenario_rejected_for_live_trip(self) -> None:
        svc = _make_service()
        trip_id = svc.create_trip(mode="LIVE", idempotency_key="live-1", now_utc=NOW)["trip"][
            "trip_id"
        ]
        with pytest.raises(ServiceValidationError, match="SIMULATED_TEST"):
            svc.evaluate_trip(
                trip_id=trip_id,
                expected_version=1,
                idempotency_key="eval-bad",
                scenario="simulated_40m",
                now_utc=NOW,
            )

    def test_older_observation_rejected_by_ledger(self) -> None:
        store = InMemoryLedgerStore()
        svc = FogGateService(store)
        trip_id = svc.create_trip(idempotency_key="c1", now_utc=NOW)["trip"]["trip_id"]
        svc.evaluate_trip(
            trip_id=trip_id,
            expected_version=1,
            idempotency_key="e1",
            scenario="simulated_40m",
            now_utc=datetime(2026, 12, 19, 10, 30, tzinfo=UTC),
        )
        with pytest.raises(StaleObservationError):
            svc.evaluate_trip(
                trip_id=trip_id,
                expected_version=2,
                idempotency_key="e2",
                scenario="simulated_40m",
                now_utc=datetime(2026, 12, 19, 10, 0, tzinfo=UTC),
            )

    def test_canonical_payload_hash_is_key_order_independent(self) -> None:
        assert canonical_payload_hash({"b": 2, "a": 1}) == canonical_payload_hash({"a": 1, "b": 2})

    def test_file_evidence_cache_persists_across_instances(self, tmp_path: Path) -> None:
        c1 = FileEvidenceCache(tmp_path)
        c1.save("metar:VIDP", {"visibility_m": 3200.0, "provenance": "LIVE_OBSERVATION"})
        c2 = FileEvidenceCache(tmp_path)
        loaded = c2.load("metar:VIDP")
        assert loaded == {"visibility_m": 3200.0, "provenance": "LIVE_OBSERVATION"}

    def test_concurrency_demo_allows_exactly_one_commit(self) -> None:
        svc = _make_service()
        trip_id = svc.create_trip(idempotency_key="c1", now_utc=NOW)["trip"]["trip_id"]
        res = svc.run_concurrency_demo(trip_id=trip_id, threads=20)
        assert res["target_version"] == 1
        assert res["final_version"] == 2
        assert res["outcomes"].get("committed") == 1
        assert sum(res["outcomes"].values()) == 20
        assert res["storage_is_persistent"] is False

    def test_direct_ledger_idempotency_conflict(self) -> None:
        svc = _make_service()
        trip_id = svc.create_trip(idempotency_key="c1", now_utc=NOW)["trip"]["trip_id"]
        trip = svc.store.get_trip(trip_id)
        assert trip is not None
        audit = svc.store.list_audit_events(trip_id)[0]
        with pytest.raises(IdempotencyConflictError):
            svc.store.create_trip(
                trip=trip,
                audit=audit,
                idempotency_key="c1",
                payload_hash="different-hash",
            )


class TestLambdaHandlerRoutes:
    def test_handler_vertical_slice_and_structured_errors(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("FOGGATE_ENABLE_DEV_ROUTES", "1")
        svc = _make_service()

        # GET /corridor/status
        st = handle_request(
            {
                "httpMethod": "GET",
                "path": "/corridor/status",
                "queryStringParameters": {"mode": "SIMULATION", "speed_kmh": "75"},
            },
            svc,
        )
        assert st["statusCode"] == 200
        body = json.loads(st["body"])
        assert body["assessment"]["risk"] == "HIGH_RISK"
        assert body["physics"]["damp"]["display"]["stopping_distance_m"] == 115.29

        # POST /trips
        cr = handle_request(
            {
                "httpMethod": "POST",
                "path": "/trips",
                "headers": {"Idempotency-Key": "api-c1"},
                "body": json.dumps({"mode": "SIMULATION", "reference_speed_kmh": 75}),
            },
            svc,
        )
        assert cr["statusCode"] == 201
        trip_id = json.loads(cr["body"])["trip"]["trip_id"]

        # POST /trips/{id}/evaluate
        ev = handle_request(
            {
                "httpMethod": "POST",
                "path": f"/trips/{trip_id}/evaluate",
                "headers": {"Idempotency-Key": "api-e1"},
                "body": json.dumps({"expected_version": 1, "scenario": "simulated_40m"}),
            },
            svc,
        )
        assert ev["statusCode"] == 200
        assert json.loads(ev["body"])["trip"]["risk"] == "HIGH_RISK"

        # POST /trips/{id}/decision -> REQUEST_REVIEW denied by Cedar (403)
        rev = handle_request(
            {
                "httpMethod": "POST",
                "path": f"/trips/{trip_id}/decision",
                "headers": {"Idempotency-Key": "api-r1"},
                "body": json.dumps({"expected_version": 2, "action": "REQUEST_REVIEW"}),
            },
            svc,
        )
        assert rev["statusCode"] == 403
        rev_body = json.loads(rev["body"])
        assert rev_body["error_code"] == "POLICY_DENIED"
        assert rev_body["details"]["decision"] == "DENY"

        # POST /dev/trips/{id}/concurrency-demo
        race = handle_request(
            {
                "httpMethod": "POST",
                "path": f"/dev/trips/{trip_id}/concurrency-demo",
                "body": json.dumps({"threads": 10}),
            },
            svc,
        )
        assert race["statusCode"] == 200
        assert json.loads(race["body"])["outcomes"]["committed"] == 1

        # GET /trips/{id}/audit
        aud = handle_request({"httpMethod": "GET", "path": f"/trips/{trip_id}/audit"}, svc)
        assert aud["statusCode"] == 200
        assert json.loads(aud["body"])["count"] == 3


class TestLivePipelineAndEvidenceExpiry:
    def _make_live_feed(
        self,
        now: datetime,
        *,
        vis_m: float = 3500.0,
        metar_ok: bool = True,
        forecast_ok: bool = True,
    ) -> object:
        from backend.weather import (
            CORRIDOR_WAYPOINTS,
            PROVENANCE_LIVE_FORECAST,
            PROVENANCE_LIVE_OBSERVATION,
            LiveFeedResult,
            MetarVisibility,
            NormalizedForecastPoint,
            NormalizedObservation,
            haversine_km,
        )

        obs = (
            (
                NormalizedObservation(
                    station_icao="VIDP",
                    station_name="Delhi Intl",
                    lat=28.5562,
                    lon=77.1000,
                    nearest_waypoint_id="noida",
                    nearest_waypoint_name="Noida Zero Point",
                    distance_to_corridor_km=haversine_km(28.5562, 77.1000, 28.5355, 77.3910),
                    observed_at_utc=now,
                    visibility=MetarVisibility(vis_m, False, False, "EXACT", "m", str(int(vis_m))),
                    raw_metar=f"METAR VIDP 181730Z 00000KT {int(vis_m):04d} HZ",
                    source_url="https://aviationweather.gov/api/data/metar",
                    provenance=PROVENANCE_LIVE_OBSERVATION,
                    retrieved_at_utc=now,
                ),
                NormalizedObservation(
                    station_icao="VIAG",
                    station_name="Agra Airport",
                    lat=27.1558,
                    lon=77.9609,
                    nearest_waypoint_id="agra",
                    nearest_waypoint_name="Agra Kuberpur",
                    distance_to_corridor_km=haversine_km(27.1558, 77.9609, 27.1767, 78.0081),
                    observed_at_utc=now,
                    visibility=MetarVisibility(vis_m, False, False, "EXACT", "m", str(int(vis_m))),
                    raw_metar=f"METAR VIAG 181730Z 00000KT {int(vis_m):04d} HZ",
                    source_url="https://aviationweather.gov/api/data/metar",
                    provenance=PROVENANCE_LIVE_OBSERVATION,
                    retrieved_at_utc=now,
                ),
            )
            if metar_ok
            else ()
        )
        fcs = (
            tuple(
                NormalizedForecastPoint(
                    waypoint_id=wp["id"],
                    waypoint_name=wp["name"],
                    lat=wp["lat"],
                    lon=wp["lon"],
                    valid_at_utc=now,
                    visibility_m=vis_m,
                    temperature_c=12.0,
                    dew_point_c=9.0,
                    relative_humidity_pct=80.0,
                    wind_speed_kmh=5.0,
                    source_url="https://api.open-meteo.com/v1/forecast",
                    provenance=PROVENANCE_LIVE_FORECAST,
                    retrieved_at_utc=now,
                    visibility_unit="m",
                    units_validated=True,
                )
                for wp in CORRIDOR_WAYPOINTS
            )
            if forecast_ok
            else ()
        )
        return LiveFeedResult(
            observations=obs,
            forecasts=fcs,
            metar_ok=metar_ok,
            forecast_ok=forecast_ok,
            source_failures=(),
            retrieved_at_utc=now,
        )

    def test_live_pipeline_connects_4_waypoints_and_expires_evidence_at_action_time(
        self, tmp_path: Path
    ) -> None:
        from datetime import timedelta

        t0 = datetime(2026, 12, 19, 6, 0, tzinfo=UTC)
        store = InMemoryLedgerStore(cache_dir=tmp_path)
        svc = FogGateService(store, live_fetcher=lambda: self._make_live_feed(t0, vis_m=3500.0))  # type: ignore[arg-type,return-value]

        # 1. Unified LIVE corridor status returns ONLINE + LOWER_ESTIMATED_RISK across 4 waypoints
        status = svc.get_corridor_status(mode="LIVE", now_utc=t0)
        assert status["assessment"]["connectivity"] == "ONLINE"
        assert status["assessment"]["freshness"] == "FRESH"
        assert status["assessment"]["risk"] == "LOWER_ESTIMATED_RISK"
        assert len(status["assessment"]["forecasts"]) == 4

        # 2. LIVE trip evaluation uses the same authoritative pipeline
        created = svc.create_trip(mode="LIVE", idempotency_key="live-c1", now_utc=t0)
        tid = created["trip"]["trip_id"]
        ev = svc.evaluate_trip(
            trip_id=tid,
            expected_version=1,
            idempotency_key="live-e1",
            scenario="live",
            now_utc=t0,
        )
        assert ev["trip"]["risk"] == "LOWER_ESTIMATED_RISK"
        assert ev["trip"]["connectivity"] == "ONLINE"

        # 3. After 120 minutes (> 90 min freshness threshold), evidence is EXPIRED at action time!
        t_expired = t0 + timedelta(minutes=120)
        snapshot = svc.get_trip(tid, now_utc=t_expired)["trip"]
        assert snapshot["evidence_expired"] is True
        assert snapshot["effective_freshness"] == "STALE"
        assert snapshot["effective_risk"] == "INSUFFICIENT_EVIDENCE"

        with pytest.raises(PolicyDeniedError):
            svc.apply_decision(
                trip_id=tid,
                action="REQUEST_REVIEW",
                expected_version=2,
                idempotency_key="live-rev-expired",
                now_utc=t_expired,
            )

    def test_newer_hazard_invalidates_previous_review_required_state(self, tmp_path: Path) -> None:
        from datetime import timedelta

        t0 = datetime(2026, 12, 19, 6, 0, tzinfo=UTC)
        t1 = t0 + timedelta(minutes=20)
        current_vis = [3500.0]
        current_time = [t0]

        store = InMemoryLedgerStore(cache_dir=tmp_path)
        svc = FogGateService(
            store,
            live_fetcher=lambda: self._make_live_feed(current_time[0], vis_m=current_vis[0]),  # type: ignore[arg-type,return-value]
        )
        tid = svc.create_trip(mode="LIVE", idempotency_key="inv-c1", now_utc=t0)["trip"]["trip_id"]
        svc.evaluate_trip(
            trip_id=tid, expected_version=1, idempotency_key="inv-e1", scenario="live", now_utc=t0
        )
        rev = svc.apply_decision(
            trip_id=tid,
            action="REQUEST_REVIEW",
            expected_version=2,
            idempotency_key="inv-r1",
            now_utc=t0 + timedelta(minutes=5),
        )
        assert rev["trip"]["decision"] == "REVIEW_REQUIRED"
        assert rev["trip"]["review_valid"] is True

        # Newer dense fog hazard (60 m) arrives -> must automatically invalidate REVIEW_REQUIRED!
        current_vis[0] = 60.0
        current_time[0] = t1
        haz = svc.evaluate_trip(
            trip_id=tid,
            expected_version=3,
            idempotency_key="inv-e2",
            scenario="live",
            now_utc=t1,
        )
        assert haz["trip"]["risk"] == "HIGH_RISK"
        assert haz["trip"]["decision"] == "HELD"
        assert haz["trip"]["review_valid"] is False

    def test_offline_preserves_cached_hazard_without_resetting_timestamp(
        self, tmp_path: Path
    ) -> None:
        from datetime import timedelta

        t0 = datetime(2026, 12, 19, 6, 0, tzinfo=UTC)
        t1 = t0 + timedelta(minutes=25)
        online = [True]

        store = InMemoryLedgerStore(cache_dir=tmp_path)
        svc = FogGateService(
            store,
            live_fetcher=lambda: self._make_live_feed(  # type: ignore[arg-type,return-value]
                t0, vis_m=60.0, metar_ok=online[0], forecast_ok=online[0]
            ),
        )
        # Prime cache while online
        s1 = svc.get_corridor_status(mode="LIVE", now_utc=t0)
        assert s1["assessment"]["risk"] == "HIGH_RISK"

        # Go completely offline 25 minutes later -> cached hazard preserved with original age=25 min
        online[0] = False
        s2 = svc.get_corridor_status(mode="LIVE", now_utc=t1)
        assert s2["assessment"]["connectivity"] == "OFFLINE"
        assert s2["assessment"]["freshness"] == "FRESH"
        assert s2["assessment"]["risk"] == "HIGH_RISK"
        assert s2["assessment"]["observations"][0]["age_minutes"] == pytest.approx(25.0, abs=0.1)

    def test_partial_live_forecast_preserves_prior_cached_waypoints_with_timestamps(
        self, tmp_path: Path
    ) -> None:
        from datetime import timedelta

        from backend.weather import LiveFeedResult

        t0 = datetime(2026, 12, 19, 6, 0, tzinfo=UTC)
        t1 = t0 + timedelta(minutes=20)
        full_feed = self._make_live_feed(t0, vis_m=3500.0)
        partial_feed = LiveFeedResult(
            observations=full_feed.observations,  # type: ignore[attr-defined]
            forecasts=(full_feed.forecasts[0],),  # type: ignore[attr-defined]  # only noida
            metar_ok=True,
            forecast_ok=False,
            source_failures=("Open-Meteo[jewar,mathura,agra] timeout",),
            retrieved_at_utc=t1,
        )
        feeds = [full_feed, partial_feed]
        store = InMemoryLedgerStore(cache_dir=tmp_path)
        svc = FogGateService(store, live_fetcher=lambda: feeds.pop(0))  # type: ignore[arg-type,return-value]

        svc.get_corridor_status(mode="LIVE", now_utc=t0)
        res = svc.get_corridor_status(mode="LIVE", now_utc=t1)

        # Prior cached waypoints (jewar, mathura, agra) must NOT be wiped by partial save
        assert len(res["assessment"]["forecasts"]) == 4
        assert any("served from prior cache" in msg for msg in res["source_failures"])
        cached_after = store.load_evidence_cache("live_forecast_latest")
        assert cached_after is not None
        assert len(cached_after["forecasts"]) == 4

    def test_older_incoming_metar_cannot_supersede_newer_cached_observation(
        self, tmp_path: Path
    ) -> None:
        from datetime import timedelta

        t_old = datetime(2026, 12, 19, 5, 30, tzinfo=UTC)
        t_new = t_old + timedelta(minutes=30)
        feeds = [
            self._make_live_feed(t_new, vis_m=50.0),  # newer dense fog
            self._make_live_feed(t_old, vis_m=4000.0),  # older clear report arriving late
        ]
        store = InMemoryLedgerStore(cache_dir=tmp_path)
        svc = FogGateService(store, live_fetcher=lambda: feeds.pop(0))  # type: ignore[arg-type,return-value]

        r1 = svc.get_corridor_status(mode="LIVE", now_utc=t_new)
        assert r1["assessment"]["risk"] == "HIGH_RISK"

        # Older incoming METAR must NOT supersede the newer cached 50m fog observation
        r2 = svc.get_corridor_status(mode="LIVE", now_utc=t_new + timedelta(minutes=5))
        assert r2["assessment"]["risk"] == "HIGH_RISK"
        assert r2["assessment"]["minimum_fresh_visibility_m"] == 50.0

    def test_request_review_denies_when_any_required_evidence_expired_or_connectivity_drops(
        self, tmp_path: Path
    ) -> None:
        from datetime import timedelta

        from backend.weather import LiveFeedResult

        t0 = datetime(2026, 12, 19, 6, 0, tzinfo=UTC)
        t_split_old = t0 - timedelta(minutes=100)  # already stale (> 90m)
        base = self._make_live_feed(t0, vis_m=3500.0)
        # VIDP fresh (t0), VIAG stale (t0 - 100m): newest epoch is t0, but VIAG is expired!
        stale_viag = self._make_live_feed(t_split_old, vis_m=3500.0).observations[1]  # type: ignore[attr-defined]
        mixed_feed = LiveFeedResult(
            observations=(base.observations[0], stale_viag),  # type: ignore[attr-defined]
            forecasts=base.forecasts,  # type: ignore[attr-defined]
            metar_ok=True,
            forecast_ok=True,
            source_failures=(),
            retrieved_at_utc=t0,
        )
        store = InMemoryLedgerStore(cache_dir=tmp_path)
        svc = FogGateService(store, live_fetcher=lambda: mixed_feed)
        tid = svc.create_trip(mode="LIVE", idempotency_key="m-c1", now_utc=t0)["trip"]["trip_id"]
        svc.evaluate_trip(
            trip_id=tid, expected_version=1, idempotency_key="m-e1", scenario="live", now_utc=t0
        )
        # Even though latest_observation_epoch == t0 (0 min old), VIAG is 100 min old -> DENIED
        with pytest.raises(PolicyDeniedError):
            svc.apply_decision(
                trip_id=tid,
                action="REQUEST_REVIEW",
                expected_version=2,
                idempotency_key="m-r1",
                now_utc=t0 + timedelta(minutes=1),
            )

        # Sub-case B: fresh lower risk, then connectivity drops at REQUEST_REVIEW time
        online_flag = [True]

        def _toggle_feed() -> LiveFeedResult:
            return self._make_live_feed(  # type: ignore[return-value]
                t0, vis_m=3500.0, metar_ok=online_flag[0], forecast_ok=online_flag[0]
            )

        store2 = InMemoryLedgerStore(cache_dir=tmp_path / "b")
        svc2 = FogGateService(store2, live_fetcher=_toggle_feed)
        tid2 = svc2.create_trip(mode="LIVE", idempotency_key="o-c1", now_utc=t0)["trip"]["trip_id"]
        ev2 = svc2.evaluate_trip(
            trip_id=tid2, expected_version=1, idempotency_key="o-e1", scenario="live", now_utc=t0
        )
        assert ev2["trip"]["risk"] == "LOWER_ESTIMATED_RISK"

        # Drop connectivity right before REQUEST_REVIEW -> live refresh detects OFFLINE -> DENIED
        online_flag[0] = False
        with pytest.raises(PolicyDeniedError):
            svc2.apply_decision(
                trip_id=tid2,
                action="REQUEST_REVIEW",
                expected_version=2,
                idempotency_key="o-r1",
                now_utc=t0 + timedelta(minutes=2),
            )

    def test_evaluate_retry_hash_does_not_depend_on_mutable_trip_speed_or_profile(
        self, tmp_path: Path
    ) -> None:
        t0 = datetime(2026, 12, 19, 6, 0, tzinfo=UTC)
        store = InMemoryLedgerStore(cache_dir=tmp_path)
        svc = FogGateService(store)
        tid = svc.create_trip(
            mode="SIMULATION", reference_speed_kmh=75.0, profile_key="damp", idempotency_key="h-c1"
        )["trip"]["trip_id"]
        # First eval with implicit speed/profile (None)
        e1 = svc.evaluate_trip(
            trip_id=tid,
            expected_version=1,
            idempotency_key="eval-stable-key",
            scenario="simulated_40m",
            now_utc=t0,
        )
        # Second eval mutates trip speed=100, profile=dry
        svc.evaluate_trip(
            trip_id=tid,
            expected_version=2,
            idempotency_key="eval-change-speed",
            scenario="simulated_40m",
            reference_speed_kmh=100.0,
            profile_key="dry",
            now_utc=t0,
        )
        # Retrying original eval-stable-key with same caller args (None/None) must replay cleanly!
        replay = svc.evaluate_trip(
            trip_id=tid,
            expected_version=1,
            idempotency_key="eval-stable-key",
            scenario="simulated_40m",
            now_utc=t0,
        )
        assert replay["receipt"]["replayed"] is True
        assert replay["receipt"]["resulting_version"] == e1["receipt"]["resulting_version"] == 2

    def test_newly_fetched_hazard_denies_request_review_on_previously_lower_risk_trip(
        self, tmp_path: Path
    ) -> None:
        from datetime import timedelta

        t0 = datetime(2026, 12, 19, 6, 0, tzinfo=UTC)
        t1 = t0 + timedelta(minutes=10)
        vis_state = [3500.0]
        time_state = [t0]

        store = InMemoryLedgerStore(cache_dir=tmp_path)
        svc = FogGateService(
            store,
            live_fetcher=lambda: self._make_live_feed(time_state[0], vis_m=vis_state[0]),  # type: ignore[arg-type,return-value]
        )
        tid = svc.create_trip(mode="LIVE", idempotency_key="nh-c1", now_utc=t0)["trip"]["trip_id"]
        ev = svc.evaluate_trip(
            trip_id=tid, expected_version=1, idempotency_key="nh-e1", scenario="live", now_utc=t0
        )
        assert ev["trip"]["risk"] == "LOWER_ESTIMATED_RISK"
        assert svc.get_audit(tid)["count"] == 2

        # Weather deteriorates to 45 m dense fog while connectivity remains ONLINE
        vis_state[0] = 45.0
        time_state[0] = t1

        # Dispatcher requests review -> authoritative live refresh detects HIGH_RISK -> Cedar DENY!
        with pytest.raises(PolicyDeniedError) as exc_info:
            svc.apply_decision(
                trip_id=tid,
                action="REQUEST_REVIEW",
                expected_version=2,
                idempotency_key="nh-rev-denied",
                now_utc=t1,
            )
        assert exc_info.value.details.get("decision") == "DENY"
        # No inappropriate transition and no duplicate/partial audit mutation
        after = svc.get_trip(tid, now_utc=t1)["trip"]
        assert after["version"] == 2
        assert after["decision"] == "PLANNED"
        assert svc.get_audit(tid)["count"] == 2
