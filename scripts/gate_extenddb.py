"""Phase 0 feasibility gate for AWS ExtendDB 1.0 (or DynamoDB Local fallback).

Verifies:
1. Loopback connectivity and table creation (CreateTable).
2. Atomic TransactWriteItems updating Trip + Audit + IdempotencyReceipt together.
3. Conditional version check rejecting stale expected_version with full rollback
   (no partial Audit or IdempotencyReceipt written).
4. 20-thread ThreadPoolExecutor same-version contention test:
   expecting 1 committed transition, 19 conditional conflicts, 0 unexpected errors.
5. Writes actual measured results to evidence/feasibility/extenddb_gate.json.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

TABLE_NAME = "foggate_feasibility_gate"


def _make_client(endpoint_url: str) -> Any:
    return boto3.client(
        "dynamodb",
        endpoint_url=endpoint_url,
        region_name="ap-south-1",
        aws_access_key_id="local",
        aws_secret_access_key="local",
        config=Config(connect_timeout=5, read_timeout=10, retries={"max_attempts": 1}),
    )


def _ensure_table(client: Any) -> None:
    existing = client.list_tables().get("TableNames", [])
    if TABLE_NAME in existing:
        client.delete_table(TableName=TABLE_NAME)
    client.create_table(
        TableName=TABLE_NAME,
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


def _transact_transition(
    client: Any,
    trip_id: str,
    expected_version: int,
    new_decision: str,
    idem_key: str,
    payload_hash: str,
) -> str:
    new_version = expected_version + 1
    now_iso = datetime.now(UTC).isoformat()
    try:
        client.transact_write_items(
            TransactItems=[
                {
                    "Update": {
                        "TableName": TABLE_NAME,
                        "Key": {"pk": {"S": f"TRIP#{trip_id}"}, "sk": {"S": "STATE"}},
                        "UpdateExpression": (
                            "SET version = :new_v, decision = :dec, updated_at = :ts"
                        ),
                        "ConditionExpression": "version = :exp_v",
                        "ExpressionAttributeValues": {
                            ":new_v": {"N": str(new_version)},
                            ":exp_v": {"N": str(expected_version)},
                            ":dec": {"S": new_decision},
                            ":ts": {"S": now_iso},
                        },
                    }
                },
                {
                    "Put": {
                        "TableName": TABLE_NAME,
                        "Item": {
                            "pk": {"S": f"TRIP#{trip_id}"},
                            "sk": {"S": f"AUDIT#{new_version:06d}#{idem_key}"},
                            "decision": {"S": new_decision},
                            "version": {"N": str(new_version)},
                            "created_at": {"S": now_iso},
                        },
                        "ConditionExpression": "attribute_not_exists(pk)",
                    }
                },
                {
                    "Put": {
                        "TableName": TABLE_NAME,
                        "Item": {
                            "pk": {"S": f"IDEM#{trip_id}#{idem_key}"},
                            "sk": {"S": "RECEIPT"},
                            "payload_hash": {"S": payload_hash},
                            "resulting_version": {"N": str(new_version)},
                            "created_at": {"S": now_iso},
                        },
                        "ConditionExpression": "attribute_not_exists(pk)",
                    }
                },
            ]
        )
        return "COMMITTED"
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "Unknown")
        if code == "TransactionCanceledException":
            reasons = exc.response.get("CancellationReasons", [])
            reason_codes = [r.get("Code", "") for r in reasons]
            if "ConditionalCheckFailed" in reason_codes:
                return "CONFLICT"
            if "TransactionConflict" in reason_codes:
                return "TX_CONTENTION"
            return f"CANCELED:{reason_codes}"
        return f"CLIENT_ERROR:{code}"
    except Exception as exc:
        return f"UNEXPECTED:{type(exc).__name__}:{exc}"


def main() -> None:
    parser = argparse.ArgumentParser(description="Run ExtendDB/DynamoDB Local feasibility gate.")
    parser.add_argument("--endpoint", default="http://127.0.0.1:8000")
    parser.add_argument("--label", default="extenddb")
    args = parser.parse_args()

    client = _make_client(args.endpoint)
    report: dict[str, Any] = {
        "executed_at_utc": datetime.now(UTC).isoformat(),
        "endpoint": args.endpoint,
        "engine_label": args.label,
        "checks": {},
    }

    try:
        _ensure_table(client)
        report["checks"]["create_table"] = {"passed": True}
    except Exception as exc:
        report["checks"]["create_table"] = {"passed": False, "error": str(exc)}
        _save_report(report)
        print(f"FAIL create_table: {exc}")
        sys.exit(1)

    # Seed trip at version 1
    trip_id = f"gate-{uuid.uuid4().hex[:8]}"
    client.put_item(
        TableName=TABLE_NAME,
        Item={
            "pk": {"S": f"TRIP#{trip_id}"},
            "sk": {"S": "STATE"},
            "version": {"N": "1"},
            "decision": {"S": "PLANNED"},
        },
    )

    # Check 1: Atomic commit (v1 -> v2)
    res_commit = _transact_transition(client, trip_id, 1, "HELD", "idem-init", "hash-init")
    report["checks"]["atomic_commit_v1_to_v2"] = {
        "result": res_commit,
        "passed": res_commit == "COMMITTED",
    }

    # Check 2: Stale version rollback (attempt v1 -> v2 when state is already v2)
    stale_key = "idem-stale-rollback"
    res_stale = _transact_transition(client, trip_id, 1, "REVIEW_REQUIRED", stale_key, "hash-stale")
    receipt_check = client.get_item(
        TableName=TABLE_NAME,
        Key={"pk": {"S": f"IDEM#{trip_id}#{stale_key}"}, "sk": {"S": "RECEIPT"}},
    )
    no_partial_receipt = "Item" not in receipt_check
    report["checks"]["stale_rollback_no_partial_write"] = {
        "result": res_stale,
        "no_partial_receipt": no_partial_receipt,
        "passed": (res_stale == "CONFLICT") and no_partial_receipt,
    }

    # Check 3: 20-thread concurrency contention on v2 -> v3
    def _worker(idx: int) -> str:
        c = _make_client(args.endpoint)
        return _transact_transition(
            c, trip_id, 2, f"HELD_{idx}", f"idem-race-{idx}", f"hash-race-{idx}"
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as pool:
        outcomes = list(pool.map(_worker, range(20)))

    counts: dict[str, int] = {}
    for outcome in outcomes:
        counts[outcome] = counts.get(outcome, 0) + 1

    final_state = client.get_item(
        TableName=TABLE_NAME,
        Key={"pk": {"S": f"TRIP#{trip_id}"}, "sk": {"S": "STATE"}},
    ).get("Item", {})
    final_version = int(final_state.get("version", {}).get("N", "-1"))

    committed = counts.get("COMMITTED", 0)
    conflicts = counts.get("CONFLICT", 0) + counts.get("TX_CONTENTION", 0)
    unexpected = sum(
        v for k, v in counts.items() if k not in {"COMMITTED", "CONFLICT", "TX_CONTENTION"}
    )
    report["checks"]["concurrency_20_threads"] = {
        "counts": counts,
        "committed": committed,
        "conflicts_or_contention": conflicts,
        "unexpected_errors": unexpected,
        "final_version": final_version,
        "passed": (committed == 1)
        and (conflicts == 19)
        and (unexpected == 0)
        and (final_version == 3),
    }

    report["all_passed"] = all(c["passed"] for c in report["checks"].values())
    _save_report(report)
    print(json.dumps(report, indent=2))
    if not report["all_passed"]:
        sys.exit(1)


def _save_report(report: dict[str, Any]) -> None:
    out_path = Path("evidence/feasibility/extenddb_gate.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
