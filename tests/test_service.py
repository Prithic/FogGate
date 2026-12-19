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

        with pytest.raises(ServiceValidationError, match="different request payload"):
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
