"""Strengthened 8-part vertical-slice runtime proof against real AWS ExtendDB 1.0.

Strictly separates:
1. live_dual_feed_probe (honestly separates full 4-waypoint success vs degraded fail-closed)
2. explicit_offline_resilience (injected offline after cache prime; original age preserved)
3. simulated_dense_fog_40m (explicitly labeled SIMULATED_TEST, 115.29 m damp vs 40 m vis)
4. cedar_authorization_denial (REQUEST_REVIEW denied on HIGH_RISK with policy ID)
5. newer_hazard_vs_stale_human_ack (synthetic hazard invalidates REVIEW_REQUIRED & blocks stale ack)
6. transactional_contention_20_threads (exactly 1 commit, all 20 outcomes accounted, 0 unexpected)
7. durable_idempotency (create replay + decision replay + payload mismatch rejection)
8. db_and_app_restart_recovery (docker compose restart extenddb + fresh service instance)

Saves actual measured results to evidence/vertical_slice_proof.json.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from backend.ledger import DynamoDBLedgerStore, IdempotencyConflictError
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

ENDPOINT = "http://127.0.0.1:18080"


def _synthetic_feed(
    obs_time: datetime,
    *,
    vis_m: float,
    metar_ok: bool = True,
    forecast_ok: bool = True,
) -> LiveFeedResult:
    """Controlled synthetic fixture for deterministic hazard/offline transition proofs."""
    obs = (
        (
            NormalizedObservation(
                station_icao="VIDP",
                station_name="Delhi Intl (SYNTHETIC_CONTROLLED_FIXTURE)",
                lat=28.5562,
                lon=77.1000,
                nearest_waypoint_id="noida",
                nearest_waypoint_name="Noida Zero Point",
                distance_to_corridor_km=haversine_km(28.5562, 77.1000, 28.5355, 77.3910),
                observed_at_utc=obs_time,
                visibility=MetarVisibility(vis_m, False, False, "EXACT", "m", str(int(vis_m))),
                raw_metar=f"METAR VIDP 190600Z 00000KT {int(vis_m):04d} FG",
                source_url="synthetic://controlled-transition-fixture",
                provenance=PROVENANCE_LIVE_OBSERVATION,
                retrieved_at_utc=obs_time,
            ),
            NormalizedObservation(
                station_icao="VIAG",
                station_name="Agra Airport (SYNTHETIC_CONTROLLED_FIXTURE)",
                lat=27.1558,
                lon=77.9609,
                nearest_waypoint_id="agra",
                nearest_waypoint_name="Agra Kuberpur",
                distance_to_corridor_km=haversine_km(27.1558, 77.9609, 27.1767, 78.0081),
                observed_at_utc=obs_time,
                visibility=MetarVisibility(vis_m, False, False, "EXACT", "m", str(int(vis_m))),
                raw_metar=f"METAR VIAG 190600Z 00000KT {int(vis_m):04d} FG",
                source_url="synthetic://controlled-transition-fixture",
                provenance=PROVENANCE_LIVE_OBSERVATION,
                retrieved_at_utc=obs_time,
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
                valid_at_utc=obs_time,
                visibility_m=vis_m,
                temperature_c=10.0,
                dew_point_c=9.0,
                relative_humidity_pct=90.0,
                wind_speed_kmh=4.0,
                source_url="synthetic://controlled-transition-fixture",
                provenance=PROVENANCE_LIVE_FORECAST,
                retrieved_at_utc=obs_time,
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
        retrieved_at_utc=obs_time,
    )


def main() -> None:
    table_name = f"foggate_vs_{uuid.uuid4().hex[:10]}"
    cache_dir = Path(tempfile.mkdtemp(prefix="foggate_vs_"))
    store = DynamoDBLedgerStore(
        endpoint_url=ENDPOINT,
        table_name=table_name,
        backend_name="extenddb_1_0",
        cache_dir=cache_dir,
    )
    store.ensure_table()

    report: dict[str, Any] = {
        "executed_at_utc": datetime.now(UTC).isoformat(),
        "endpoint": ENDPOINT,
        "table_name": table_name,
        "storage_backend": store.backend_name,
        "storage_is_persistent": store.is_persistent,
        "sections": {},
    }

    # 1. Real live dual-feed probe (honest separation of full dual-feed vs degraded fail-closed)
    live_svc = FogGateService(store)
    live_status = live_svc.get_corridor_status(mode="LIVE", reference_speed_kmh=75.0)
    la = live_status["assessment"]
    dual_feed_complete = (
        la["connectivity"] == "ONLINE"
        and len(la["observations"]) >= 2
        and len(la["covered_forecast_waypoints"]) == 4
    )
    degraded_fail_closed = la["connectivity"] in {"DEGRADED", "OFFLINE"} and la["risk"] in {
        "INSUFFICIENT_EVIDENCE",
        "HIGH_RISK",
    }
    report["sections"]["1_live_dual_feed_probe"] = {
        "connectivity": la["connectivity"],
        "freshness": la["freshness"],
        "risk": la["risk"],
        "observation_count": len(la["observations"]),
        "covered_forecast_waypoints": la["covered_forecast_waypoints"],
        "missing_forecast_waypoints": la["missing_forecast_waypoints"],
        "source_failures": live_status["source_failures"],
        "dual_feed_complete": dual_feed_complete,
        "degraded_handled_fail_closed": degraded_fail_closed,
        "passed": dual_feed_complete or degraded_fail_closed,
    }

    # 2. Explicit injected offline resilience (original timestamps preserved; hazard preserved)
    t0 = datetime(2026, 12, 19, 6, 0, tzinfo=UTC)
    t_off = t0 + timedelta(minutes=30)
    offline_flag = [False]
    off_store = DynamoDBLedgerStore(
        endpoint_url=ENDPOINT,
        table_name=f"foggate_off_{uuid.uuid4().hex[:10]}",
        backend_name="extenddb_1_0",
        cache_dir=cache_dir / "off",
    )
    off_store.ensure_table()
    off_svc = FogGateService(
        off_store,
        live_fetcher=lambda: _synthetic_feed(
            t0, vis_m=55.0, metar_ok=not offline_flag[0], forecast_ok=not offline_flag[0]
        ),
    )
    off_svc.get_corridor_status(mode="LIVE", now_utc=t0)  # prime cache with 55m hazard
    offline_flag[0] = True
    off_res = off_svc.get_corridor_status(mode="LIVE", now_utc=t_off)["assessment"]
    obs_age = off_res["observations"][0]["age_minutes"]
    report["sections"]["2_explicit_offline_resilience"] = {
        "connectivity": off_res["connectivity"],
        "freshness": off_res["freshness"],
        "risk": off_res["risk"],
        "cached_observation_age_minutes": round(obs_age, 2),
        "passed": (
            off_res["connectivity"] == "OFFLINE"
            and off_res["freshness"] == "FRESH"
            and off_res["risk"] == "HIGH_RISK"
            and 29.5 <= obs_age <= 30.5
        ),
    }

    # 3 & 4. Simulated 40m dense fog + Cedar authorization denial
    sim_svc = FogGateService(store)
    sim_status = sim_svc.get_corridor_status(mode="SIMULATION", reference_speed_kmh=75.0)
    create_key = f"vs-c-{uuid.uuid4().hex[:8]}"
    created = sim_svc.create_trip(mode="SIMULATION", idempotency_key=create_key)
    sim_tid = created["trip"]["trip_id"]
    ev_sim = sim_svc.evaluate_trip(
        trip_id=sim_tid, expected_version=1, idempotency_key="vs-sim-e1", scenario="simulated_40m"
    )
    cedar_denied = False
    cedar_policies: list[str] = []
    try:
        sim_svc.apply_decision(
            trip_id=sim_tid,
            action="REQUEST_REVIEW",
            expected_version=2,
            idempotency_key="vs-sim-rev",
        )
    except PolicyDeniedError as exc:
        cedar_denied = True
        cedar_policies = list(exc.details.get("determining_policies", []))

    report["sections"]["3_simulated_dense_fog_40m"] = {
        "damp_stopping_distance_m": sim_status["physics"]["damp"]["display"]["stopping_distance_m"],
        "visibility_margin_m": sim_status["physics"]["damp"]["display"]["visibility_margin_m"],
        "evaluated_risk": ev_sim["trip"]["risk"],
        "passed": (
            sim_status["physics"]["damp"]["display"]["stopping_distance_m"] == 115.29
            and sim_status["physics"]["damp"]["display"]["visibility_margin_m"] == -75.29
            and ev_sim["trip"]["risk"] == "HIGH_RISK"
        ),
    }
    report["sections"]["4_cedar_authorization_denial"] = {
        "request_review_denied": cedar_denied,
        "determining_policies": cedar_policies,
        "passed": cedar_denied and len(cedar_policies) > 0,
    }

    # 5. Newer hazard evaluation vs stale human acknowledgment (controlled synthetic transition)
    t_h0 = datetime(2026, 12, 19, 7, 0, tzinfo=UTC)
    t_h1 = t_h0 + timedelta(minutes=15)
    hz_vis = [3500.0]
    hz_time = [t_h0]
    hz_store = DynamoDBLedgerStore(
        endpoint_url=ENDPOINT,
        table_name=f"foggate_hz_{uuid.uuid4().hex[:10]}",
        backend_name="extenddb_1_0",
        cache_dir=cache_dir / "hz",
    )
    hz_store.ensure_table()
    hz_svc = FogGateService(
        hz_store, live_fetcher=lambda: _synthetic_feed(hz_time[0], vis_m=hz_vis[0])
    )
    hz_tid = hz_svc.create_trip(mode="LIVE", idempotency_key="hz-c1", now_utc=t_h0)["trip"][
        "trip_id"
    ]
    hz_svc.evaluate_trip(
        trip_id=hz_tid, expected_version=1, idempotency_key="hz-e1", scenario="live", now_utc=t_h0
    )
    rev_ok = hz_svc.apply_decision(
        trip_id=hz_tid,
        action="REQUEST_REVIEW",
        expected_version=2,
        idempotency_key="hz-r1",
        now_utc=t_h0 + timedelta(minutes=2),
    )
    # Newer 50m hazard arrives -> must invalidate REVIEW_REQUIRED -> HELD (v3 -> v4)
    hz_vis[0] = 50.0
    hz_time[0] = t_h1
    haz_ev = hz_svc.evaluate_trip(
        trip_id=hz_tid, expected_version=3, idempotency_key="hz-e2", scenario="live", now_utc=t_h1
    )
    # Stale human ACKNOWLEDGE_RISK targeting expected_version=3 must be rejected!
    stale_after_hazard_rejected = False
    try:
        hz_svc.apply_decision(
            trip_id=hz_tid,
            action="ACKNOWLEDGE_RISK",
            expected_version=3,
            idempotency_key="hz-stale-ack",
            now_utc=t_h1,
        )
    except PolicyDeniedError:
        stale_after_hazard_rejected = True

    report["sections"]["5_newer_hazard_vs_stale_human_ack"] = {
        "note": "Controlled synthetic transition fixture (not highway ground truth).",
        "review_granted_at_v3": rev_ok["trip"]["decision"] == "REVIEW_REQUIRED",
        "decision_after_newer_hazard_v4": haz_ev["trip"]["decision"],
        "risk_after_newer_hazard_v4": haz_ev["trip"]["risk"],
        "stale_human_ack_v3_rejected": stale_after_hazard_rejected,
        "passed": (
            rev_ok["trip"]["decision"] == "REVIEW_REQUIRED"
            and haz_ev["trip"]["decision"] == "HELD"
            and haz_ev["trip"]["risk"] == "HIGH_RISK"
            and stale_after_hazard_rejected
        ),
    }

    # 6. 20-thread synchronized transactional contention on ExtendDB 1.0
    audits_before_race = sim_svc.get_audit(sim_tid)["count"]
    race = sim_svc.run_concurrency_demo(trip_id=sim_tid, threads=20)
    audits_after_race = sim_svc.get_audit(sim_tid)["count"]
    outcomes = race["outcomes"]
    total_outcomes = sum(outcomes.values())
    unexpected = sum(
        v
        for k, v in outcomes.items()
        if k not in {"committed", "conditional_conflict", "policy_denied_stale"}
    )
    report["sections"]["6_transactional_contention_20_threads"] = {
        "target_version": race["target_version"],
        "final_version": race["final_version"],
        "outcomes": outcomes,
        "total_accounted": total_outcomes,
        "unexpected_errors": unexpected,
        "audit_delta": audits_after_race - audits_before_race,
        "passed": (
            outcomes.get("committed") == 1
            and total_outcomes == 20
            and unexpected == 0
            and race["final_version"] == 3
            and (audits_after_race - audits_before_race) == 1
        ),
    }

    # 7. Durable idempotency (create replay + decision replay + payload mismatch rejection)
    c_replay = sim_svc.create_trip(mode="SIMULATION", idempotency_key=create_key)
    d_key = f"vs-d-{uuid.uuid4().hex[:8]}"
    d1 = sim_svc.apply_decision(
        trip_id=sim_tid, action="ACKNOWLEDGE_RISK", expected_version=3, idempotency_key=d_key
    )
    d2 = sim_svc.apply_decision(
        trip_id=sim_tid, action="ACKNOWLEDGE_RISK", expected_version=3, idempotency_key=d_key
    )
    mismatch_rejected = False
    try:
        sim_svc.apply_decision(
            trip_id=sim_tid, action="CANCEL", expected_version=3, idempotency_key=d_key
        )
    except IdempotencyConflictError:
        mismatch_rejected = True
    audits_after_idem = sim_svc.get_audit(sim_tid)["count"]
    report["sections"]["7_durable_idempotency"] = {
        "create_replay_same_trip_id": c_replay["trip"]["trip_id"] == sim_tid,
        "create_replayed": c_replay["receipt"]["replayed"],
        "decision_v4": d1["trip"]["version"],
        "decision_replayed": d2["receipt"]["replayed"],
        "payload_mismatch_rejected": mismatch_rejected,
        "audit_count_unchanged_at_4": audits_after_idem == 4,
        "passed": (
            c_replay["trip"]["trip_id"] == sim_tid
            and c_replay["receipt"]["replayed"] is True
            and d2["receipt"]["replayed"] is True
            and mismatch_rejected
            and audits_after_idem == 4
        ),
    }

    # 8. Database + Application restart recovery (restart ExtendDB + brand-new store/service)
    subprocess.run(["docker", "compose", "restart", "extenddb"], check=True, timeout=30)
    time.sleep(3)
    fresh_store = DynamoDBLedgerStore(
        endpoint_url=ENDPOINT,
        table_name=table_name,
        backend_name="extenddb_1_0",
        cache_dir=cache_dir,
    )
    fresh_svc = FogGateService(fresh_store)
    recovered_trip = fresh_svc.get_trip(sim_tid)["trip"]
    recovered_audits = fresh_svc.get_audit(sim_tid)["count"]
    post_restart_replay = fresh_svc.apply_decision(
        trip_id=sim_tid, action="ACKNOWLEDGE_RISK", expected_version=3, idempotency_key=d_key
    )
    report["sections"]["8_db_and_app_restart_recovery"] = {
        "recovered_version": recovered_trip["version"],
        "recovered_decision": recovered_trip["decision"],
        "recovered_audit_count": recovered_audits,
        "post_restart_idempotency_replayed": post_restart_replay["receipt"]["replayed"],
        "passed": (
            recovered_trip["version"] == 4
            and recovered_trip["decision"] == "HELD"
            and recovered_audits == 4
            and post_restart_replay["receipt"]["replayed"] is True
        ),
    }

    report["all_passed"] = all(s["passed"] for s in report["sections"].values())
    out_path = Path("evidence/vertical_slice_proof.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    if not report["all_passed"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
