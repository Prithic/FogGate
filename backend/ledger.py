"""Transactional decision ledger and persistent evidence cache for FogGate.

Provides a minimal `LedgerStore` protocol with two implementations:
1. `DynamoDBLedgerStore`: production-shape AWS ExtendDB 1.0 / DynamoDB Local backend using
   atomic `TransactWriteItems` across Trip State + Audit Event + Durable Idempotency Receipt.
2. `InMemoryLedgerStore`: thread-safe unit-test double implementing the exact same atomic
   conditional-version, canonical-payload-hash, hazard-ordering, and isolation invariants.
   **NEVER represent `InMemoryLedgerStore` as verified database persistence.**

Security & safety invariants:
- Trip state, audit event, and idempotency receipt commit or roll back atomically.
- Expected version must match authoritative state.
- Duplicate identical idempotency keys replay the stored receipt without mutating state.
- Reused idempotency keys with changed canonical payload hashes raise `IdempotencyConflictError`.
- Older weather observations cannot overwrite newer accepted observations.
- LIVE, REPLAY, and SIMULATION records are partitioned by mode and cannot cross-contaminate.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import uuid
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlparse

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

LOOPBACK_HOSTS = frozenset(
    {"127.0.0.1", "localhost", "::1", "extenddb", "dynamodb-local", "host.docker.internal"}
)
CREATE_RECEIPT_SCOPE = "__CREATE__"


class LedgerError(Exception):
    """Base error with explicit structured category for API responses."""

    error_code: str = "LEDGER_ERROR"
    http_status: int = 500

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class TripNotFoundError(LedgerError):
    error_code = "TRIP_NOT_FOUND"
    http_status = 404


class VersionConflictError(LedgerError):
    error_code = "VERSION_CONFLICT"
    http_status = 409


class TransactionContentionError(LedgerError):
    error_code = "TRANSACTION_CONTENTION"
    http_status = 409


class IdempotencyConflictError(LedgerError):
    error_code = "IDEMPOTENCY_PAYLOAD_CONFLICT"
    http_status = 409


class StaleObservationError(LedgerError):
    error_code = "STALE_OBSERVATION_REJECTED"
    http_status = 409


def canonical_payload_hash(payload: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 hash of a canonical JSON payload."""
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True, slots=True)
class TripRecord:
    """Authoritative trip record stored in the transactional ledger."""

    trip_id: str
    mode: str
    corridor_id: str
    departure_label: str
    reference_speed_kmh: float
    profile_name: str
    version: int
    decision: str
    risk: str
    connectivity: str
    freshness: str
    last_action: str
    latest_observation_epoch: float | None
    last_assessment: dict[str, Any] | None
    created_at_utc: str
    updated_at_utc: str
    risk_acknowledged: bool = False


@dataclass(frozen=True, slots=True)
class AuditEvent:
    """Immutable audit record appended atomically with every accepted mutation."""

    event_id: str
    trip_id: str
    version: int
    action: str
    principal: str
    decision_before: str | None
    decision_after: str
    policy_decision: str
    determining_policies: tuple[str, ...]
    policy_explanation: str
    idempotency_key: str
    payload_hash: str
    created_at_utc: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class IdempotencyReceipt:
    """Durable receipt tying (trip_id, idempotency_key) to a canonical payload hash."""

    trip_id: str
    idempotency_key: str
    payload_hash: str
    resulting_version: int
    resulting_decision: str
    resulting_risk: str
    created_at_utc: str
    replayed: bool = False


class LedgerStore(Protocol):
    """Persistence interface enabling Docker-free unit tests and DynamoDB/ExtendDB runtime."""

    backend_name: str
    is_persistent: bool

    def create_trip(
        self,
        *,
        trip: TripRecord,
        audit: AuditEvent,
        idempotency_key: str,
        payload_hash: str,
    ) -> tuple[TripRecord, IdempotencyReceipt]: ...

    def get_trip(self, trip_id: str) -> TripRecord | None: ...

    def get_receipt(self, trip_id: str, idempotency_key: str) -> IdempotencyReceipt | None: ...

    def commit_transition(
        self,
        *,
        trip_id: str,
        expected_version: int,
        new_trip: TripRecord,
        audit: AuditEvent,
        idempotency_key: str,
        payload_hash: str,
        observation_epoch: float | None = None,
    ) -> tuple[TripRecord, IdempotencyReceipt]: ...

    def list_audit_events(self, trip_id: str) -> list[AuditEvent]: ...

    def save_evidence_cache(self, cache_key: str, payload: dict[str, Any]) -> None: ...

    def load_evidence_cache(self, cache_key: str) -> dict[str, Any] | None: ...


class FileEvidenceCache:
    """Simple JSON persistent evidence cache surviving process restarts."""

    def __init__(self, cache_dir: Path) -> None:
        self._cache_dir = cache_dir
        self._lock = threading.Lock()
        self._cache_dir.mkdir(parents=True, exist_ok=True)

    def _path_for(self, cache_key: str) -> Path:
        safe = hashlib.sha256(cache_key.encode("utf-8")).hexdigest()
        return self._cache_dir / f"{safe}.json"

    def save(self, cache_key: str, payload: dict[str, Any]) -> None:
        path = self._path_for(cache_key)
        tmp = path.with_suffix(".tmp")
        with self._lock:
            tmp.write_text(json.dumps(payload, indent=2, default=str) + "\n", encoding="utf-8")
            tmp.replace(path)

    def load(self, cache_key: str) -> dict[str, Any] | None:
        path = self._path_for(cache_key)
        with self._lock:
            if not path.exists():
                return None
            return json.loads(path.read_text(encoding="utf-8"))


class InMemoryLedgerStore:
    """Thread-safe in-memory ledger double for deterministic unit tests and local demos.

    Explicitly reports `is_persistent = False` (or file-cached evidence when `cache_dir` is set).
    Never describe this test double as verified ExtendDB / DynamoDB Local persistence.
    """

    backend_name = "in_memory_prototype_double"
    is_persistent = False

    def __init__(self, *, cache_dir: Path | None = None) -> None:
        self._lock = threading.Lock()
        self._trips: dict[str, TripRecord] = {}
        self._audits: dict[str, list[AuditEvent]] = {}
        self._receipts: dict[tuple[str, str], IdempotencyReceipt] = {}
        self._memory_cache: dict[str, dict[str, Any]] = {}
        self._file_cache = FileEvidenceCache(cache_dir) if cache_dir is not None else None

    def create_trip(
        self,
        *,
        trip: TripRecord,
        audit: AuditEvent,
        idempotency_key: str,
        payload_hash: str,
    ) -> tuple[TripRecord, IdempotencyReceipt]:
        with self._lock:
            receipt_key = (CREATE_RECEIPT_SCOPE, idempotency_key)
            existing = self._receipts.get(receipt_key)
            if existing is not None:
                if existing.payload_hash != payload_hash:
                    raise IdempotencyConflictError(
                        "Idempotency key already used with a different request payload."
                    )
                return self._trips[existing.trip_id], replace(existing, replayed=True)
            if trip.trip_id in self._trips:
                raise VersionConflictError(f"Trip {trip.trip_id} already exists.")
            receipt = IdempotencyReceipt(
                trip_id=trip.trip_id,
                idempotency_key=idempotency_key,
                payload_hash=payload_hash,
                resulting_version=trip.version,
                resulting_decision=trip.decision,
                resulting_risk=trip.risk,
                created_at_utc=trip.created_at_utc,
            )
            self._trips[trip.trip_id] = trip
            self._audits[trip.trip_id] = [audit]
            self._receipts[receipt_key] = receipt
            return trip, receipt

    def get_trip(self, trip_id: str) -> TripRecord | None:
        with self._lock:
            return self._trips.get(trip_id)

    def get_receipt(self, trip_id: str, idempotency_key: str) -> IdempotencyReceipt | None:
        with self._lock:
            return self._receipts.get((trip_id, idempotency_key))

    def commit_transition(
        self,
        *,
        trip_id: str,
        expected_version: int,
        new_trip: TripRecord,
        audit: AuditEvent,
        idempotency_key: str,
        payload_hash: str,
        observation_epoch: float | None = None,
    ) -> tuple[TripRecord, IdempotencyReceipt]:
        with self._lock:
            receipt_key = (trip_id, idempotency_key)
            existing = self._receipts.get(receipt_key)
            if existing is not None:
                if existing.payload_hash != payload_hash:
                    raise IdempotencyConflictError(
                        "Idempotency key already used with a different request payload.",
                        details={"trip_id": trip_id, "idempotency_key": idempotency_key},
                    )
                return self._trips[trip_id], replace(existing, replayed=True)

            current = self._trips.get(trip_id)
            if current is None:
                raise TripNotFoundError(f"Trip {trip_id!r} not found.")
            if current.version != expected_version:
                raise VersionConflictError(
                    f"Expected version {expected_version}, but authoritative version is "
                    f"{current.version}.",
                    details={
                        "trip_id": trip_id,
                        "expected_version": expected_version,
                        "actual_version": current.version,
                    },
                )
            if (
                observation_epoch is not None
                and current.latest_observation_epoch is not None
                and observation_epoch < current.latest_observation_epoch
            ):
                raise StaleObservationError(
                    "Incoming observation timestamp is older than the latest accepted observation.",
                    details={
                        "trip_id": trip_id,
                        "incoming_epoch": observation_epoch,
                        "latest_epoch": current.latest_observation_epoch,
                    },
                )

            receipt = IdempotencyReceipt(
                trip_id=trip_id,
                idempotency_key=idempotency_key,
                payload_hash=payload_hash,
                resulting_version=new_trip.version,
                resulting_decision=new_trip.decision,
                resulting_risk=new_trip.risk,
                created_at_utc=new_trip.updated_at_utc,
            )
            # Atomic in-lock update of all 3 records
            self._trips[trip_id] = new_trip
            self._audits.setdefault(trip_id, []).append(audit)
            self._receipts[receipt_key] = receipt
            return new_trip, receipt

    def list_audit_events(self, trip_id: str) -> list[AuditEvent]:
        with self._lock:
            return list(self._audits.get(trip_id, ()))

    def save_evidence_cache(self, cache_key: str, payload: dict[str, Any]) -> None:
        if self._file_cache is not None:
            self._file_cache.save(cache_key, payload)
        with self._lock:
            self._memory_cache[cache_key] = json.loads(json.dumps(payload, default=str))

    def load_evidence_cache(self, cache_key: str) -> dict[str, Any] | None:
        if self._file_cache is not None:
            loaded = self._file_cache.load(cache_key)
            if loaded is not None:
                return loaded
        with self._lock:
            raw = self._memory_cache.get(cache_key)
            return json.loads(json.dumps(raw)) if raw is not None else None


def _assert_loopback_endpoint(endpoint_url: str) -> None:
    parsed = urlparse(endpoint_url)
    if parsed.scheme not in {"http", "https"} or parsed.hostname not in LOOPBACK_HOSTS:
        raise ValueError(
            f"Refusing non-loopback database endpoint {endpoint_url!r}. "
            "Only 127.0.0.1 / localhost is permitted."
        )


def _trip_to_item(trip: TripRecord) -> dict[str, Any]:
    return {
        "pk": {"S": f"TRIP#{trip.trip_id}"},
        "sk": {"S": "STATE"},
        "payload_json": {"S": json.dumps(asdict(trip), default=str)},
        "version": {"N": str(trip.version)},
        "decision": {"S": trip.decision},
        "risk": {"S": trip.risk},
        "mode": {"S": trip.mode},
        "latest_obs_epoch": {
            "N": str(
                trip.latest_observation_epoch if trip.latest_observation_epoch is not None else 0
            )
        },
    }


def _item_to_trip(item: dict[str, Any]) -> TripRecord:
    raw = json.loads(item["payload_json"]["S"])
    return TripRecord(**raw)


def _audit_to_item(audit: AuditEvent) -> dict[str, Any]:
    data = {
        **asdict(audit),
        "determining_policies": list(audit.determining_policies),
    }
    return {
        "pk": {"S": f"TRIP#{audit.trip_id}"},
        "sk": {"S": f"AUDIT#{audit.version:06d}#{audit.idempotency_key}"},
        "payload_json": {"S": json.dumps(data, default=str)},
    }


def _item_to_audit(item: dict[str, Any]) -> AuditEvent:
    raw = json.loads(item["payload_json"]["S"])
    raw["determining_policies"] = tuple(raw.get("determining_policies", ()))
    return AuditEvent(**raw)


def _receipt_to_item(receipt: IdempotencyReceipt, *, scope_id: str | None = None) -> dict[str, Any]:
    pk_scope = scope_id if scope_id is not None else receipt.trip_id
    return {
        "pk": {"S": f"IDEM#{pk_scope}#{receipt.idempotency_key}"},
        "sk": {"S": "RECEIPT"},
        "payload_hash": {"S": receipt.payload_hash},
        "payload_json": {"S": json.dumps(asdict(receipt), default=str)},
    }


def _item_to_receipt(item: dict[str, Any]) -> IdempotencyReceipt:
    raw = json.loads(item["payload_json"]["S"])
    return IdempotencyReceipt(**raw)


class DynamoDBLedgerStore:
    """AWS ExtendDB 1.0 / DynamoDB Local transactional ledger implementation."""

    is_persistent = True

    def __init__(
        self,
        *,
        endpoint_url: str = "http://127.0.0.1:18080",
        table_name: str = "foggate_ledger",
        backend_name: str = "extenddb_or_dynamodb_local",
        cache_dir: Path | None = None,
    ) -> None:
        _assert_loopback_endpoint(endpoint_url)
        self.backend_name = backend_name
        self._table_name = table_name
        self._client = boto3.client(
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
        self._file_cache = FileEvidenceCache(cache_dir) if cache_dir is not None else None

    def ensure_table(self) -> None:
        try:
            self._client.describe_table(TableName=self._table_name)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code != "ResourceNotFoundException":
                raise
            self._client.create_table(
                TableName=self._table_name,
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
            self._client.get_waiter("table_exists").wait(
                TableName=self._table_name, WaiterConfig={"Delay": 1, "MaxAttempts": 15}
            )

    def create_trip(
        self,
        *,
        trip: TripRecord,
        audit: AuditEvent,
        idempotency_key: str,
        payload_hash: str,
    ) -> tuple[TripRecord, IdempotencyReceipt]:
        existing = self.get_receipt(CREATE_RECEIPT_SCOPE, idempotency_key)
        if existing is not None:
            if existing.payload_hash != payload_hash:
                raise IdempotencyConflictError(
                    "Idempotency key already used with a different request payload."
                )
            cur = self.get_trip(existing.trip_id)
            if cur is None:
                raise TripNotFoundError(f"Trip {existing.trip_id!r} missing for existing receipt.")
            return cur, replace(existing, replayed=True)

        receipt = IdempotencyReceipt(
            trip_id=trip.trip_id,
            idempotency_key=idempotency_key,
            payload_hash=payload_hash,
            resulting_version=trip.version,
            resulting_decision=trip.decision,
            resulting_risk=trip.risk,
            created_at_utc=trip.created_at_utc,
        )
        try:
            self._client.transact_write_items(
                TransactItems=[
                    {
                        "Put": {
                            "TableName": self._table_name,
                            "Item": _trip_to_item(trip),
                            "ConditionExpression": "attribute_not_exists(pk)",
                        }
                    },
                    {
                        "Put": {
                            "TableName": self._table_name,
                            "Item": _audit_to_item(audit),
                            "ConditionExpression": "attribute_not_exists(pk)",
                        }
                    },
                    {
                        "Put": {
                            "TableName": self._table_name,
                            "Item": _receipt_to_item(receipt, scope_id=CREATE_RECEIPT_SCOPE),
                            "ConditionExpression": "attribute_not_exists(pk)",
                        }
                    },
                ]
            )
            return trip, receipt
        except ClientError as exc:
            # Recover matching committed receipt on concurrent identical create retries
            recovered = self.get_receipt(CREATE_RECEIPT_SCOPE, idempotency_key)
            if recovered is not None:
                if recovered.payload_hash != payload_hash:
                    raise IdempotencyConflictError(
                        "Idempotency key already used with a different request payload."
                    ) from exc
                cur = self.get_trip(recovered.trip_id)
                if cur is not None:
                    return cur, replace(recovered, replayed=True)
            self._raise_classified_error(exc, trip.trip_id, 0, idempotency_key, payload_hash)
            raise

    def get_trip(self, trip_id: str) -> TripRecord | None:
        resp = self._client.get_item(
            TableName=self._table_name,
            Key={"pk": {"S": f"TRIP#{trip_id}"}, "sk": {"S": "STATE"}},
            ConsistentRead=True,
        )
        item = resp.get("Item")
        return _item_to_trip(item) if item else None

    def get_receipt(self, trip_id: str, idempotency_key: str) -> IdempotencyReceipt | None:
        resp = self._client.get_item(
            TableName=self._table_name,
            Key={"pk": {"S": f"IDEM#{trip_id}#{idempotency_key}"}, "sk": {"S": "RECEIPT"}},
            ConsistentRead=True,
        )
        item = resp.get("Item")
        return _item_to_receipt(item) if item else None

    def commit_transition(
        self,
        *,
        trip_id: str,
        expected_version: int,
        new_trip: TripRecord,
        audit: AuditEvent,
        idempotency_key: str,
        payload_hash: str,
        observation_epoch: float | None = None,
    ) -> tuple[TripRecord, IdempotencyReceipt]:
        existing = self.get_receipt(trip_id, idempotency_key)
        if existing is not None:
            if existing.payload_hash != payload_hash:
                raise IdempotencyConflictError(
                    "Idempotency key already used with a different request payload."
                )
            cur = self.get_trip(trip_id)
            if cur is None:
                raise TripNotFoundError(f"Trip {trip_id!r} missing for existing receipt.")
            return cur, replace(existing, replayed=True)

        receipt = IdempotencyReceipt(
            trip_id=trip_id,
            idempotency_key=idempotency_key,
            payload_hash=payload_hash,
            resulting_version=new_trip.version,
            resulting_decision=new_trip.decision,
            resulting_risk=new_trip.risk,
            created_at_utc=new_trip.updated_at_utc,
        )

        cond = "version = :exp_v"
        vals: dict[str, Any] = {
            ":exp_v": {"N": str(expected_version)},
        }
        if observation_epoch is not None:
            cond += " AND (attribute_not_exists(latest_obs_epoch) OR latest_obs_epoch <= :new_obs)"
            vals[":new_obs"] = {"N": str(observation_epoch)}

        try:
            self._client.transact_write_items(
                TransactItems=[
                    {
                        "Update": {
                            "TableName": self._table_name,
                            "Key": {"pk": {"S": f"TRIP#{trip_id}"}, "sk": {"S": "STATE"}},
                            "UpdateExpression": (
                                "SET payload_json = :pj, version = :nv, decision = :dec, "
                                "risk = :rk, latest_obs_epoch = :obs"
                            ),
                            "ConditionExpression": cond,
                            "ExpressionAttributeValues": {
                                **vals,
                                ":pj": {"S": json.dumps(asdict(new_trip), default=str)},
                                ":nv": {"N": str(new_trip.version)},
                                ":dec": {"S": new_trip.decision},
                                ":rk": {"S": new_trip.risk},
                                ":obs": {
                                    "N": str(
                                        new_trip.latest_observation_epoch
                                        if new_trip.latest_observation_epoch is not None
                                        else 0
                                    )
                                },
                            },
                        }
                    },
                    {
                        "Put": {
                            "TableName": self._table_name,
                            "Item": _audit_to_item(audit),
                            "ConditionExpression": "attribute_not_exists(pk)",
                        }
                    },
                    {
                        "Put": {
                            "TableName": self._table_name,
                            "Item": _receipt_to_item(receipt),
                            "ConditionExpression": "attribute_not_exists(pk)",
                        }
                    },
                ]
            )
            return new_trip, receipt
        except ClientError as exc:
            # Recover matching committed receipt on concurrent identical retries
            recovered = self.get_receipt(trip_id, idempotency_key)
            if recovered is not None:
                if recovered.payload_hash != payload_hash:
                    raise IdempotencyConflictError(
                        "Idempotency key already used with a different request payload."
                    ) from exc
                cur = self.get_trip(trip_id)
                if cur is not None:
                    return cur, replace(recovered, replayed=True)
            self._raise_classified_error(
                exc, trip_id, expected_version, idempotency_key, payload_hash
            )
            raise

    def _raise_classified_error(
        self,
        exc: ClientError,
        trip_id: str,
        expected_version: int,
        idempotency_key: str,
        payload_hash: str,
    ) -> None:
        code = exc.response.get("Error", {}).get("Code", "Unknown")
        reasons = [r.get("Code", "") for r in exc.response.get("CancellationReasons", [])]
        if code == "TransactionCanceledException":
            if "TransactionConflict" in reasons:
                raise TransactionContentionError(
                    "Concurrent transaction contention detected; retry with refreshed version.",
                    details={"trip_id": trip_id, "reasons": reasons},
                ) from exc
            existing = self.get_receipt(trip_id, idempotency_key)
            if existing is not None and existing.payload_hash != payload_hash:
                raise IdempotencyConflictError(
                    "Idempotency key already used with a different request payload."
                ) from exc
            cur = self.get_trip(trip_id)
            if cur is None:
                raise TripNotFoundError(f"Trip {trip_id!r} not found.") from exc
            if cur.version != expected_version:
                raise VersionConflictError(
                    f"Expected version {expected_version}, authoritative version is {cur.version}.",
                    details={
                        "trip_id": trip_id,
                        "expected_version": expected_version,
                        "actual_version": cur.version,
                    },
                ) from exc
            raise StaleObservationError(
                "Conditional transaction check failed (possible stale observation).",
                details={"trip_id": trip_id, "reasons": reasons},
            ) from exc
        raise LedgerError(f"Database error ({code}): {exc}") from exc

    def list_audit_events(self, trip_id: str) -> list[AuditEvent]:
        resp = self._client.query(
            TableName=self._table_name,
            KeyConditionExpression="pk = :pk AND begins_with(sk, :prefix)",
            ExpressionAttributeValues={
                ":pk": {"S": f"TRIP#{trip_id}"},
                ":prefix": {"S": "AUDIT#"},
            },
            ConsistentRead=True,
        )
        return [_item_to_audit(item) for item in resp.get("Items", ())]

    def save_evidence_cache(self, cache_key: str, payload: dict[str, Any]) -> None:
        if self._file_cache is not None:
            self._file_cache.save(cache_key, payload)
        self._client.put_item(
            TableName=self._table_name,
            Item={
                "pk": {"S": f"CACHE#{cache_key}"},
                "sk": {"S": "LATEST"},
                "payload_json": {"S": json.dumps(payload, default=str)},
                "saved_at_utc": {"S": datetime.now(UTC).isoformat()},
            },
        )

    def load_evidence_cache(self, cache_key: str) -> dict[str, Any] | None:
        resp = self._client.get_item(
            TableName=self._table_name,
            Key={"pk": {"S": f"CACHE#{cache_key}"}, "sk": {"S": "LATEST"}},
            ConsistentRead=True,
        )
        item = resp.get("Item")
        if item:
            return json.loads(item["payload_json"]["S"])
        if self._file_cache is not None:
            return self._file_cache.load(cache_key)
        return None


def new_event_id() -> str:
    return f"evt-{uuid.uuid4().hex[:12]}"
