"""Integration tests verifying FogGateService + DynamoDBLedgerStore against real ExtendDB 1.0.

Skipped automatically unless `FOGGATE_EXTENDDB_ENDPOINT` is set (keeps deterministic CI
independent of local containers while providing real database verification when run).
"""

from __future__ import annotations

import concurrent.futures
import os
import threading
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from backend.ledger import (
    DynamoDBLedgerStore,
    IdempotencyConflictError,
    StaleObservationError,
)
from backend.service import FogGateService, PolicyDeniedError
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

ENDPOINT = os.environ.get("FOGGATE_EXTENDDB_ENDPOINT", "").strip()
pytestmark = pytest.mark.skipif(
    not ENDPOINT,
    reason="Set FOGGATE_EXTENDDB_ENDPOINT=http://127.0.0.1:18080 to run real ExtendDB tests.",
)


def _make_store(tmp_path: Path) -> DynamoDBLedgerStore:
    table = f"foggate_int_{uuid.uuid4().hex[:10]}"
    store = DynamoDBLedgerStore(
        endpoint_url=ENDPOINT,
        table_name=table,
        backend_name="extenddb_1_0",
        cache_dir=tmp_path,
    )
    store.ensure_table()
    return store


def _make_live_feed(now: datetime, vis_m: float) -> LiveFeedResult:
    obs = (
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
            raw_metar=f"METAR VIDP 191730Z 00000KT {int(vis_m):04d} HZ",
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
            raw_metar=f"METAR VIAG 191730Z 00000KT {int(vis_m):04d} HZ",
            source_url="https://aviationweather.gov/api/data/metar",
            provenance=PROVENANCE_LIVE_OBSERVATION,
            retrieved_at_utc=now,
        ),
    )
    fcs = tuple(
        NormalizedForecastPoint(
            waypoint_id=wp["id"],
            waypoint_name=wp["name"],
            lat=wp["lat"],
            lon=wp["lon"],
            valid_at_utc=now,
            visibility_m=vis_m,
            temperature_c=11.0,
            dew_point_c=9.0,
            relative_humidity_pct=85.0,
            wind_speed_kmh=4.0,
            source_url="https://api.open-meteo.com/v1/forecast",
            provenance=PROVENANCE_LIVE_FORECAST,
            retrieved_at_utc=now,
            visibility_unit="m",
            units_validated=True,
        )
        for wp in CORRIDOR_WAYPOINTS
    )
    return LiveFeedResult(
        observations=obs,
        forecasts=fcs,
        metar_ok=True,
        forecast_ok=True,
        source_failures=(),
        retrieved_at_utc=now,
    )


def test_extenddb_create_trip_retry_returns_original_trip_id_and_rejects_mismatch(
    tmp_path: Path,
) -> None:
    svc = FogGateService(_make_store(tmp_path))
    first = svc.create_trip(mode="SIMULATION", idempotency_key="create-retry-1")
    second = svc.create_trip(mode="SIMULATION", idempotency_key="create-retry-1")

    assert first["trip"]["trip_id"] == second["trip"]["trip_id"]
    assert first["receipt"]["replayed"] is False
    assert second["receipt"]["replayed"] is True
    assert svc.get_audit(first["trip"]["trip_id"])["count"] == 1

    with pytest.raises(IdempotencyConflictError):
        svc.create_trip(
            mode="SIMULATION",
            reference_speed_kmh=100.0,
            idempotency_key="create-retry-1",
        )


def test_extenddb_concurrent_identical_decision_recovers_committed_receipt(tmp_path: Path) -> None:
    svc = FogGateService(_make_store(tmp_path))
    tid = svc.create_trip(mode="SIMULATION", idempotency_key="c-ident")["trip"]["trip_id"]
    barrier = threading.Barrier(8)

    def _worker(_idx: int) -> dict[str, object]:
        barrier.wait()
        return svc.apply_decision(
            trip_id=tid,
            action="HOLD",
            expected_version=1,
            idempotency_key="same-hold-key",
            note="concurrent identical retry",
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(_worker, range(8)))

    assert all(r["trip"]["version"] == 2 for r in results)
    assert svc.get_audit(tid)["count"] == 2  # CREATE + 1 HOLD only


def test_extenddb_20_thread_race_and_hazard_beats_stale_ack_and_terminal_cancel(
    tmp_path: Path,
) -> None:
    t0 = datetime(2026, 12, 19, 6, 0, tzinfo=UTC)
    t1 = t0 + timedelta(minutes=15)
    t_old = t0 - timedelta(minutes=30)
    vis_state = [3500.0]
    time_state = [t0]

    svc = FogGateService(
        _make_store(tmp_path),
        live_fetcher=lambda: _make_live_feed(time_state[0], vis_state[0]),
    )
    tid = svc.create_trip(mode="LIVE", idempotency_key="r-c1", now_utc=t0)["trip"]["trip_id"]

    # 1. Evaluate fresh lower risk (v1 -> v2) and REQUEST_REVIEW (v2 -> v3)
    svc.evaluate_trip(
        trip_id=tid, expected_version=1, idempotency_key="r-e1", scenario="live", now_utc=t0
    )
    rev = svc.apply_decision(
        trip_id=tid,
        action="REQUEST_REVIEW",
        expected_version=2,
        idempotency_key="r-rev1",
        now_utc=t0 + timedelta(minutes=2),
    )
    assert rev["trip"]["decision"] == "REVIEW_REQUIRED"

    # 2. Newer 50m hazard arrives (v3 -> v4), invalidating REVIEW_REQUIRED -> HELD
    vis_state[0] = 50.0
    time_state[0] = t1
    haz = svc.evaluate_trip(
        trip_id=tid, expected_version=3, idempotency_key="r-e2", scenario="live", now_utc=t1
    )
    assert haz["trip"]["decision"] == "HELD"
    assert haz["trip"]["risk"] == "HIGH_RISK"

    # 3. Stale dispatcher action (expected_version=3) rejected
    with pytest.raises(PolicyDeniedError):
        svc.apply_decision(
            trip_id=tid,
            action="ACKNOWLEDGE_RISK",
            expected_version=3,
            idempotency_key="r-stale-ack",
            now_utc=t1,
        )

    # 4. Older weather observation epoch (t_old < t1) rejected directly by ExtendDB condition
    from backend.ledger import AuditEvent, new_event_id

    cur_trip = svc.store.get_trip(tid)
    assert cur_trip is not None
    with pytest.raises(StaleObservationError):
        svc.store.commit_transition(
            trip_id=tid,
            expected_version=4,
            new_trip=cur_trip,
            audit=AuditEvent(
                event_id=new_event_id(),
                trip_id=tid,
                version=5,
                action="APPLY_EVALUATION",
                principal='System::"weather-evaluator"',
                decision_before=cur_trip.decision,
                decision_after=cur_trip.decision,
                policy_decision="ALLOW",
                determining_policies=("policy6",),
                policy_explanation="stale epoch test",
                idempotency_key="r-old-obs-direct",
                payload_hash="hash-old-obs",
                created_at_utc=t1.isoformat(),
            ),
            idempotency_key="r-old-obs-direct",
            payload_hash="hash-old-obs",
            observation_epoch=t_old.timestamp(),
        )

    # 5. 20-thread synchronized race on v4 -> v5
    race = svc.run_concurrency_demo(trip_id=tid, threads=20)
    assert race["outcomes"]["committed"] == 1
    assert race["final_version"] == 5
    assert race["storage_is_persistent"] is True

    # 6. CANCELLED is terminal (v5 -> v6, then v6 blocks further actions)
    c = svc.apply_decision(
        trip_id=tid, action="CANCEL", expected_version=5, idempotency_key="r-cancel", now_utc=t1
    )
    assert c["trip"]["decision"] == "CANCELLED"
    with pytest.raises(PolicyDeniedError):
        svc.apply_decision(
            trip_id=tid, action="HOLD", expected_version=6, idempotency_key="r-post-cancel"
        )
