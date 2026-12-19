"""Hardened database feasibility gate for AWS ExtendDB 1.0 (or DynamoDB Local fallback).

Clearly separates:
- `db_capability_checks`: raw database transactional and conditional-write semantics.
- `ledger_pattern_checks`: prototype transaction patterns for FogGate's ledger invariants
  (does NOT claim production `backend/ledger.py` is implemented until ledger tests pass).

Security & rigor invariants:
- Strictly enforces loopback-only endpoints (127.0.0.1 / localhost).
- Uses unique table names per run (never deletes a shared fixed-name table).
- Explicit local dummy credentials, disabled proxy routing, retries disabled (max_attempts=1).
- Barrier-synchronized 20-thread contention test using valid dispatch states.
- Strongly consistent reads (`ConsistentRead=True`) for verification.
- Never merges `transaction_contention` with `conditional_conflict` to manufacture a pass.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import subprocess
import sys
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _assert_loopback_endpoint(endpoint_url: str) -> None:
    parsed = urlparse(endpoint_url)
    if parsed.scheme not in {"http", "https"} or parsed.hostname not in LOOPBACK_HOSTS:
        raise ValueError(
            f"Refusing non-loopback database endpoint {endpoint_url!r}. "
            "Only 127.0.0.1 / localhost is permitted."
        )


def _inspect_container_metadata(container_name: str) -> dict[str, Any]:
    try:
        proc = subprocess.run(
            [
                "docker",
                "inspect",
                container_name,
                "--format",
                "{{.Config.Image}}|{{.Image}}",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode == 0 and "|" in proc.stdout.strip():
            image_tag, image_id = proc.stdout.strip().split("|", 1)
            digest_proc = subprocess.run(
                ["docker", "image", "inspect", image_id, "--format", "{{json .RepoDigests}}"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            digests = json.loads(digest_proc.stdout) if digest_proc.returncode == 0 else []
            return {
                "container_name": container_name,
                "image_tag": image_tag,
                "image_id": image_id,
                "repo_digests": digests,
            }
    except Exception as exc:
        return {"container_name": container_name, "inspect_error": str(exc)}
    return {"container_name": container_name, "inspect_error": "container not found"}


def _make_client(endpoint_url: str) -> Any:
    _assert_loopback_endpoint(endpoint_url)
    # ExtendDB 1.0 enforces SigV4 with region=us-east-1 and the AWS documented public example
    # dev keypair (AKIAIOSFODNN7EXAMPLE / wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY).
    return boto3.client(
        "dynamodb",
        endpoint_url=endpoint_url,
        region_name=os.environ.get("FOGGATE_DB_REGION", "us-east-1"),
        aws_access_key_id=os.environ.get("FOGGATE_DB_ACCESS_KEY", "AKIAIOSFODNN7EXAMPLE"),
        aws_secret_access_key=os.environ.get(
            "FOGGATE_DB_SECRET_KEY", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
        ),
        config=Config(
            connect_timeout=5,
            read_timeout=10,
            retries={"max_attempts": 1},
            proxies={},
        ),
    )


def _canonical_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _create_unique_table(client: Any, table_name: str) -> None:
    client.create_table(
        TableName=table_name,
        KeySchema=[
            {"AttributeName": "pk", "KeyType": "HASH"},
            {"AttributeName": "sk", "KeyType": "RANGE"},
        ],
        AttributeDefinitions=[
            {"AttributeName": "pk", "AttributeType": "S"},
            {"AttributeName": "sk", "AttributeType": "S"},
        ],
        BillingMode="PAY_PER_REQUEST",
    )
    client.get_waiter("table_exists").wait(
        TableName=table_name, WaiterConfig={"Delay": 1, "MaxAttempts": 15}
    )


def _classify_client_error(exc: ClientError) -> tuple[str, list[str]]:
    code = exc.response.get("Error", {}).get("Code", "Unknown")
    if code == "TransactionCanceledException":
        reasons = [r.get("Code", "") for r in exc.response.get("CancellationReasons", [])]
        if "TransactionConflict" in reasons:
            return "transaction_contention", reasons
        if "ConditionalCheckFailed" in reasons:
            return "conditional_conflict", reasons
        return f"transaction_canceled:{code}", reasons
    if code in {
        "ProvisionedThroughputExceededException",
        "RequestLimitExceeded",
        "InternalServerError",
        "TransactionInProgressException",
    }:
        return "retryable_error", [code]
    return "unexpected_error", [code]


def _transact_trip_transition(
    client: Any,
    table_name: str,
    trip_id: str,
    expected_version: int,
    new_decision: str,
    action: str,
    idem_key: str,
    payload_hash: str,
    *,
    risk: str | None = None,
) -> tuple[str, list[str]]:
    new_version = expected_version + 1
    now_iso = datetime.now(UTC).isoformat()
    update_expr = "SET version = :new_v, decision = :dec, last_action = :act, updated_at = :ts"
    expr_vals: dict[str, Any] = {
        ":new_v": {"N": str(new_version)},
        ":exp_v": {"N": str(expected_version)},
        ":dec": {"S": new_decision},
        ":act": {"S": action},
        ":ts": {"S": now_iso},
    }
    if risk is not None:
        update_expr += ", risk = :risk"
        expr_vals[":risk"] = {"S": risk}

    try:
        client.transact_write_items(
            TransactItems=[
                {
                    "Update": {
                        "TableName": table_name,
                        "Key": {"pk": {"S": f"TRIP#{trip_id}"}, "sk": {"S": "STATE"}},
                        "UpdateExpression": update_expr,
                        "ConditionExpression": "version = :exp_v",
                        "ExpressionAttributeValues": expr_vals,
                    }
                },
                {
                    "Put": {
                        "TableName": table_name,
                        "Item": {
                            "pk": {"S": f"TRIP#{trip_id}"},
                            "sk": {"S": f"AUDIT#{new_version:06d}#{idem_key}"},
                            "action": {"S": action},
                            "decision": {"S": new_decision},
                            "version": {"N": str(new_version)},
                            "created_at": {"S": now_iso},
                        },
                        "ConditionExpression": "attribute_not_exists(pk)",
                    }
                },
                {
                    "Put": {
                        "TableName": table_name,
                        "Item": {
                            "pk": {"S": f"IDEM#{trip_id}#{idem_key}"},
                            "sk": {"S": "RECEIPT"},
                            "payload_hash": {"S": payload_hash},
                            "resulting_version": {"N": str(new_version)},
                            "resulting_decision": {"S": new_decision},
                            "created_at": {"S": now_iso},
                        },
                        "ConditionExpression": "attribute_not_exists(pk)",
                    }
                },
            ]
        )
        return "committed", []
    except ClientError as exc:
        return _classify_client_error(exc)
    except Exception as exc:
        return "unexpected_error", [f"{type(exc).__name__}: {exc}"]


def _count_trip_audits(client: Any, table_name: str, trip_id: str) -> int:
    resp = client.query(
        TableName=table_name,
        KeyConditionExpression="pk = :pk AND begins_with(sk, :prefix)",
        ExpressionAttributeValues={
            ":pk": {"S": f"TRIP#{trip_id}"},
            ":prefix": {"S": "AUDIT#"},
        },
        ConsistentRead=True,
    )
    return int(resp.get("Count", 0))


def _verify_persistence(endpoint: str, table_name: str, trip_id: str) -> None:
    client = _make_client(endpoint)
    state = client.get_item(
        TableName=table_name,
        Key={"pk": {"S": f"TRIP#{trip_id}"}, "sk": {"S": "STATE"}},
        ConsistentRead=True,
    ).get("Item")
    audit_count = _count_trip_audits(client, table_name, trip_id)
    receipt = client.get_item(
        TableName=table_name,
        Key={"pk": {"S": f"IDEM#{trip_id}#idem-init"}, "sk": {"S": "RECEIPT"}},
        ConsistentRead=True,
    ).get("Item")
    result = {
        "verified_at_utc": datetime.now(UTC).isoformat(),
        "endpoint": endpoint,
        "table_name": table_name,
        "trip_id": trip_id,
        "state_present": state is not None,
        "state_version": int(state["version"]["N"]) if state else None,
        "audit_count": audit_count,
        "receipt_present": receipt is not None,
        "passed": (state is not None) and (audit_count >= 1) and (receipt is not None),
    }
    print(json.dumps(result, indent=2))
    if not result["passed"]:
        sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run hardened ExtendDB / DynamoDB Local feasibility gate."
    )
    parser.add_argument("--endpoint", default="http://127.0.0.1:18080")
    parser.add_argument("--label", default="extenddb")
    parser.add_argument("--container", default="foggate-extenddb")
    parser.add_argument("--verify-persistence", action="store_true")
    parser.add_argument("--table", default="")
    parser.add_argument("--trip-id", default="")
    args = parser.parse_args()

    if args.verify_persistence:
        if not args.table or not args.trip_id:
            print("ERROR: --verify-persistence requires --table and --trip-id")
            sys.exit(2)
        _verify_persistence(args.endpoint, args.table, args.trip_id)
        return

    client = _make_client(args.endpoint)
    table_name = f"foggate_gate_{uuid.uuid4().hex[:10]}"
    trip_id = f"trip-{uuid.uuid4().hex[:8]}"

    report: dict[str, Any] = {
        "executed_at_utc": datetime.now(UTC).isoformat(),
        "endpoint": args.endpoint,
        "engine_label": args.label,
        "table_name": table_name,
        "trip_id": trip_id,
        "container": _inspect_container_metadata(args.container),
        "db_capability_checks": {},
        "ledger_pattern_checks": {},
    }

    try:
        _create_unique_table(client, table_name)
        report["db_capability_checks"]["create_unique_table"] = {"passed": True}
    except Exception as exc:
        report["db_capability_checks"]["create_unique_table"] = {
            "passed": False,
            "error": str(exc),
        }
        _save_report(report)
        print(f"FAIL create_unique_table: {exc}")
        sys.exit(1)

    # Seed initial trip (v1, PLANNED)
    client.put_item(
        TableName=table_name,
        Item={
            "pk": {"S": f"TRIP#{trip_id}"},
            "sk": {"S": "STATE"},
            "version": {"N": "1"},
            "decision": {"S": "PLANNED"},
            "risk": {"S": "INSUFFICIENT_EVIDENCE"},
        },
        ConditionExpression="attribute_not_exists(pk)",
    )

    # 1. Atomic commit (v1 -> v2, HELD)
    init_hash = _canonical_hash({"action": "HOLD", "expected_version": 1})
    outcome, reasons = _transact_trip_transition(
        client, table_name, trip_id, 1, "HELD", "HOLD", "idem-init", init_hash
    )
    state_v2 = client.get_item(
        TableName=table_name,
        Key={"pk": {"S": f"TRIP#{trip_id}"}, "sk": {"S": "STATE"}},
        ConsistentRead=True,
    ).get("Item", {})
    audits_after_v2 = _count_trip_audits(client, table_name, trip_id)
    report["db_capability_checks"]["atomic_commit_v1_to_v2"] = {
        "outcome": outcome,
        "reasons": reasons,
        "state_version": int(state_v2.get("version", {}).get("N", "-1")),
        "audit_count": audits_after_v2,
        "passed": outcome == "committed"
        and int(state_v2.get("version", {}).get("N", "-1")) == 2
        and audits_after_v2 == 1,
    }

    # 2. Failed transaction (stale expected_version=1) leaves all 3 records unchanged
    stale_key = "idem-stale-rollback"
    stale_out, stale_reasons = _transact_trip_transition(
        client,
        table_name,
        trip_id,
        1,
        "REVIEW_REQUIRED",
        "REQUEST_REVIEW",
        stale_key,
        _canonical_hash({"action": "REQUEST_REVIEW", "expected_version": 1}),
    )
    stale_receipt = client.get_item(
        TableName=table_name,
        Key={"pk": {"S": f"IDEM#{trip_id}#{stale_key}"}, "sk": {"S": "RECEIPT"}},
        ConsistentRead=True,
    )
    audits_after_stale = _count_trip_audits(client, table_name, trip_id)
    report["db_capability_checks"]["stale_version_full_rollback"] = {
        "outcome": stale_out,
        "reasons": stale_reasons,
        "no_partial_receipt": "Item" not in stale_receipt,
        "audit_count_unchanged": audits_after_stale == 1,
        "passed": stale_out == "conditional_conflict"
        and "Item" not in stale_receipt
        and audits_after_stale == 1,
    }

    # 3. Barrier-synchronized 20-thread same-version race on v2 -> v3
    barrier = threading.Barrier(20)

    def _race_worker(idx: int) -> tuple[str, list[str]]:
        c = _make_client(args.endpoint)
        key = f"idem-race-{idx:02d}"
        h = _canonical_hash({"action": "HOLD", "expected_version": 2, "worker": idx})
        barrier.wait()
        return _transact_trip_transition(c, table_name, trip_id, 2, "HELD", "HOLD", key, h)

    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as pool:
        race_results = list(pool.map(_race_worker, range(20)))

    race_counts: dict[str, int] = {
        "committed": 0,
        "conditional_conflict": 0,
        "transaction_contention": 0,
        "retryable_error": 0,
        "unexpected_error": 0,
    }
    raw_reasons: list[list[str]] = []
    for out, rsn in race_results:
        race_counts[out] = race_counts.get(out, 0) + 1
        if rsn:
            raw_reasons.append(rsn)

    state_v3 = client.get_item(
        TableName=table_name,
        Key={"pk": {"S": f"TRIP#{trip_id}"}, "sk": {"S": "STATE"}},
        ConsistentRead=True,
    ).get("Item", {})
    audits_after_race = _count_trip_audits(client, table_name, trip_id)
    receipts_written = sum(
        1
        for i in range(20)
        if "Item"
        in client.get_item(
            TableName=table_name,
            Key={"pk": {"S": f"IDEM#{trip_id}#idem-race-{i:02d}"}, "sk": {"S": "RECEIPT"}},
            ConsistentRead=True,
        )
    )
    report["db_capability_checks"]["barrier_20_thread_same_version_race"] = {
        "counts": race_counts,
        "final_version": int(state_v3.get("version", {}).get("N", "-1")),
        "audit_count": audits_after_race,
        "race_receipts_written": receipts_written,
        "passed": (
            race_counts["committed"] == 1
            and race_counts["conditional_conflict"] == 19
            and race_counts["transaction_contention"] == 0
            and race_counts["unexpected_error"] == 0
            and int(state_v3.get("version", {}).get("N", "-1")) == 3
            and audits_after_race == 2
            and receipts_written == 1
        ),
    }

    # 4. Newer hazard update (v3 -> v4) blocks stale human acknowledgment (expected_version=3)
    haz_out, _ = _transact_trip_transition(
        client,
        table_name,
        trip_id,
        3,
        "HELD",
        "APPLY_EVALUATION",
        "idem-hazard-v4",
        _canonical_hash({"action": "APPLY_EVALUATION", "risk": "HIGH_RISK", "expected_version": 3}),
        risk="HIGH_RISK",
    )
    stale_ack_out, _ = _transact_trip_transition(
        client,
        table_name,
        trip_id,
        3,
        "REVIEW_REQUIRED",
        "ACKNOWLEDGE_RISK",
        "idem-stale-ack",
        _canonical_hash({"action": "ACKNOWLEDGE_RISK", "expected_version": 3}),
    )
    report["ledger_pattern_checks"]["hazard_update_blocks_stale_human_ack"] = {
        "hazard_outcome": haz_out,
        "stale_ack_outcome": stale_ack_out,
        "passed": haz_out == "committed" and stale_ack_out == "conditional_conflict",
    }

    # 5 & 6. Duplicate idempotency key (same payload vs changed payload) + forced receipt rollback
    dup_same_out, _ = _transact_trip_transition(
        client, table_name, trip_id, 4, "HELD", "HOLD", "idem-init", init_hash
    )
    existing_receipt = client.get_item(
        TableName=table_name,
        Key={"pk": {"S": f"IDEM#{trip_id}#idem-init"}, "sk": {"S": "RECEIPT"}},
        ConsistentRead=True,
    ).get("Item", {})
    stored_hash = existing_receipt.get("payload_hash", {}).get("S")
    changed_hash = _canonical_hash({"action": "CANCEL", "expected_version": 4})
    dup_diff_out, _ = _transact_trip_transition(
        client, table_name, trip_id, 4, "CANCELLED", "CANCEL", "idem-init", changed_hash
    )
    state_after_dup = client.get_item(
        TableName=table_name,
        Key={"pk": {"S": f"TRIP#{trip_id}"}, "sk": {"S": "STATE"}},
        ConsistentRead=True,
    ).get("Item", {})
    report["ledger_pattern_checks"]["duplicate_receipt_and_forced_rollback"] = {
        "duplicate_same_payload_db_outcome": dup_same_out,
        "stored_hash_matches_original": stored_hash == init_hash,
        "changed_payload_hash_differs": stored_hash != changed_hash,
        "duplicate_changed_payload_db_outcome": dup_diff_out,
        "version_unchanged_at_4": int(state_after_dup.get("version", {}).get("N", "-1")) == 4,
        "passed": (
            dup_same_out == "conditional_conflict"
            and dup_diff_out == "conditional_conflict"
            and stored_hash == init_hash
            and stored_hash != changed_hash
            and int(state_after_dup.get("version", {}).get("N", "-1")) == 4
        ),
    }

    # 7. Older weather observation cannot overwrite newer accepted observation
    client.put_item(
        TableName=table_name,
        Item={
            "pk": {"S": "WEATHER#VIDP"},
            "sk": {"S": "LATEST"},
            "obs_epoch": {"N": "1797615000"},
            "visibility_m": {"N": "3200"},
        },
    )
    older_rejected = False
    try:
        client.put_item(
            TableName=table_name,
            Item={
                "pk": {"S": "WEATHER#VIDP"},
                "sk": {"S": "LATEST"},
                "obs_epoch": {"N": "1797611400"},
                "visibility_m": {"N": "5000"},
            },
            ConditionExpression="attribute_not_exists(obs_epoch) OR obs_epoch < :new_obs",
            ExpressionAttributeValues={":new_obs": {"N": "1797611400"}},
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            older_rejected = True
    report["ledger_pattern_checks"]["older_weather_cannot_overwrite_newer"] = {
        "older_rejected": older_rejected,
        "passed": older_rejected,
    }

    all_passed = all(c["passed"] for c in report["db_capability_checks"].values()) and all(
        c["passed"] for c in report["ledger_pattern_checks"].values()
    )
    report["all_passed"] = all_passed
    _save_report(report)
    print(json.dumps(report, indent=2))
    if not all_passed:
        sys.exit(1)


def _save_report(report: dict[str, Any]) -> None:
    out_path = Path("evidence/feasibility/extenddb_gate.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
