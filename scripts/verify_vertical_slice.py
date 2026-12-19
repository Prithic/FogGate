"""Reproducible 5-scenario vertical-slice runtime proof against live FogGate API + ExtendDB 1.0.

Executes against http://127.0.0.1:8080 (wired to real ExtendDB 1.0) and saves actual
measured outputs to evidence/vertical_slice_proof.json without fabricating any results.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import requests

API_BASE = "http://127.0.0.1:8080"


def _req(
    method: str,
    path: str,
    *,
    json_body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 25.0,
) -> tuple[int, dict[str, Any]]:
    resp = requests.request(
        method,
        f"{API_BASE}{path}",
        json=json_body,
        headers=headers or {},
        timeout=timeout,
    )
    return resp.status_code, resp.json()


def main() -> None:
    report: dict[str, Any] = {
        "executed_at_utc": datetime.now(UTC).isoformat(),
        "api_base": API_BASE,
        "scenarios": {},
    }

    # Health check
    h_code, h_body = _req("GET", "/health")
    report["health"] = {"status_code": h_code, "body": h_body}
    if h_code != 200 or not h_body.get("storage_is_persistent"):
        print(f"FAIL: backend not healthy or not persistent: {h_code} {h_body}")
        sys.exit(1)

    # Scenario 1: Live weather (METAR + Open-Meteo 4 waypoints)
    s1_code, s1_body = _req("GET", "/corridor/status?mode=LIVE&speed_kmh=75")
    s1_assess = s1_body.get("assessment", {})
    report["scenarios"]["scenario_1_live_weather"] = {
        "status_code": s1_code,
        "connectivity": s1_assess.get("connectivity"),
        "freshness": s1_assess.get("freshness"),
        "risk": s1_assess.get("risk"),
        "observation_count": len(s1_assess.get("observations", [])),
        "forecast_count": len(s1_assess.get("forecasts", [])),
        "covered_forecast_waypoints": s1_assess.get("covered_forecast_waypoints", []),
        "missing_forecast_waypoints": s1_assess.get("missing_forecast_waypoints", []),
        "source_failures": s1_body.get("source_failures", []),
        "storage_backend": s1_body.get("storage_backend"),
        "passed": s1_code == 200 and len(s1_assess.get("observations", [])) >= 1,
    }

    # Scenario 2: Simulated 40m dense fog + Cedar DENY on REQUEST_REVIEW
    s2_status_code, s2_status = _req("GET", "/corridor/status?mode=SIMULATION&speed_kmh=75")
    create_key = f"vs-create-{uuid.uuid4().hex[:8]}"
    c_code, c_body = _req(
        "POST",
        "/trips",
        headers={"Idempotency-Key": create_key},
        json_body={"mode": "SIMULATION", "reference_speed_kmh": 75, "profile": "damp"},
    )
    trip_id = c_body["trip"]["trip_id"]
    e_code, e_body = _req(
        "POST",
        f"/trips/{trip_id}/evaluate",
        headers={"Idempotency-Key": f"vs-eval-{uuid.uuid4().hex[:8]}"},
        json_body={"expected_version": 1, "scenario": "simulated_40m"},
    )
    rev_code, rev_body = _req(
        "POST",
        f"/trips/{trip_id}/decision",
        headers={"Idempotency-Key": f"vs-rev-{uuid.uuid4().hex[:8]}"},
        json_body={"expected_version": 2, "action": "REQUEST_REVIEW"},
    )
    report["scenarios"]["scenario_2_simulated_40m_fog"] = {
        "status_code": s2_status_code,
        "damp_stopping_distance_m": s2_status["physics"]["damp"]["display"]["stopping_distance_m"],
        "visibility_margin_m": s2_status["physics"]["damp"]["display"]["visibility_margin_m"],
        "trip_id": trip_id,
        "create_status": c_code,
        "evaluate_status": e_code,
        "evaluated_risk": e_body["trip"]["risk"],
        "review_status": rev_code,
        "review_error_code": rev_body.get("error_code"),
        "review_determining_policies": rev_body.get("details", {}).get("determining_policies"),
        "passed": (
            s2_status["physics"]["damp"]["display"]["stopping_distance_m"] == 115.29
            and e_code == 200
            and e_body["trip"]["risk"] == "HIGH_RISK"
            and rev_code == 403
            and rev_body.get("error_code") == "POLICY_DENIED"
        ),
    }

    # Scenario 3: Transactional concurrency (20 synchronized writers on real ExtendDB 1.0)
    race_code, race_body = _req(
        "POST",
        f"/dev/trips/{trip_id}/concurrency-demo",
        json_body={"threads": 20},
    )
    # Also verify stale dispatcher action (expected_version=2) is rejected after v2 -> v3
    stale_code, stale_body = _req(
        "POST",
        f"/trips/{trip_id}/decision",
        headers={"Idempotency-Key": f"vs-stale-{uuid.uuid4().hex[:8]}"},
        json_body={"expected_version": 2, "action": "ACKNOWLEDGE_RISK"},
    )
    aud_code, aud_body = _req("GET", f"/trips/{trip_id}/audit")
    report["scenarios"]["scenario_3_transactional_concurrency"] = {
        "race_status": race_code,
        "target_version": race_body.get("target_version"),
        "final_version": race_body.get("final_version"),
        "outcomes": race_body.get("outcomes"),
        "storage_backend": race_body.get("storage_backend"),
        "storage_is_persistent": race_body.get("storage_is_persistent"),
        "stale_ack_status": stale_code,
        "stale_ack_error_code": stale_body.get("error_code"),
        "audit_count": aud_body.get("count"),
        "passed": (
            race_code == 200
            and race_body.get("outcomes", {}).get("committed") == 1
            and race_body.get("final_version") == 3
            and stale_code == 403
            and aud_code == 200
            and aud_body.get("count") == 3
        ),
    }

    # Scenario 4: Durable idempotency (replay identical create + identical decision)
    c_replay_code, c_replay_body = _req(
        "POST",
        "/trips",
        headers={"Idempotency-Key": create_key},
        json_body={"mode": "SIMULATION", "reference_speed_kmh": 75, "profile": "damp"},
    )
    ack_key = f"vs-ack-{uuid.uuid4().hex[:8]}"
    a1_code, a1_body = _req(
        "POST",
        f"/trips/{trip_id}/decision",
        headers={"Idempotency-Key": ack_key},
        json_body={"expected_version": 3, "action": "ACKNOWLEDGE_RISK", "note": "seen"},
    )
    a2_code, a2_body = _req(
        "POST",
        f"/trips/{trip_id}/decision",
        headers={"Idempotency-Key": ack_key},
        json_body={"expected_version": 3, "action": "ACKNOWLEDGE_RISK", "note": "seen"},
    )
    aud_after_replay_code, aud_after_replay = _req("GET", f"/trips/{trip_id}/audit")
    report["scenarios"]["scenario_4_durable_idempotency"] = {
        "create_replay_same_trip_id": c_replay_body["trip"]["trip_id"] == trip_id,
        "create_replay_flag": c_replay_body["receipt"]["replayed"],
        "ack_first_version": a1_body["trip"]["version"],
        "ack_replay_flag": a2_body["receipt"]["replayed"],
        "ack_replay_version": a2_body["trip"]["version"],
        "audit_count_unchanged_at_4": aud_after_replay.get("count") == 4,
        "passed": (
            c_replay_code == 201
            and c_replay_body["trip"]["trip_id"] == trip_id
            and c_replay_body["receipt"]["replayed"] is True
            and a1_code == 200
            and a2_code == 200
            and a2_body["receipt"]["replayed"] is True
            and aud_after_replay_code == 200
            and aud_after_replay.get("count") == 4
        ),
    }

    # Scenario 5: Database container restart persistence verification
    subprocess.run(["docker", "compose", "restart", "extenddb"], check=True, timeout=30)
    time.sleep(3)
    post_trip_code, post_trip = _req("GET", f"/trips/{trip_id}")
    post_aud_code, post_aud = _req("GET", f"/trips/{trip_id}/audit")
    report["scenarios"]["scenario_5_restart_persistence"] = {
        "trip_status_after_restart": post_trip_code,
        "trip_version_after_restart": post_trip.get("trip", {}).get("version"),
        "trip_decision_after_restart": post_trip.get("trip", {}).get("decision"),
        "audit_count_after_restart": post_aud.get("count"),
        "passed": (
            post_trip_code == 200
            and post_trip.get("trip", {}).get("version") == 4
            and post_aud_code == 200
            and post_aud.get("count") == 4
        ),
    }

    report["all_passed"] = all(s["passed"] for s in report["scenarios"].values())
    out_path = Path("evidence/vertical_slice_proof.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    if not report["all_passed"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
