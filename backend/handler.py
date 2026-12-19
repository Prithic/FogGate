"""Thin AWS SAM Lambda-compatible HTTP API adapter for FogGate.

Routes:
- GET  /corridor/status
- POST /trips
- GET  /trips/{id}
- POST /trips/{id}/evaluate
- POST /trips/{id}/decision
- GET  /trips/{id}/audit
- POST /dev/trips/{id}/concurrency-demo   (strictly disabled unless FOGGATE_ENABLE_DEV_ROUTES=1)

Frontend-provided risk classifications, principals, and authoritative timestamps are ignored.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from backend.ledger import DynamoDBLedgerStore, InMemoryLedgerStore, LedgerError, LedgerStore
from backend.service import FogGateService, ServiceValidationError
from backend.weather import MODE_SIMULATION

_TRIP_RE = re.compile(r"^/trips/([A-Za-z0-9_-]+)$")
_EVAL_RE = re.compile(r"^/trips/([A-Za-z0-9_-]+)/evaluate$")
_DECISION_RE = re.compile(r"^/trips/([A-Za-z0-9_-]+)/decision$")
_AUDIT_RE = re.compile(r"^/trips/([A-Za-z0-9_-]+)/audit$")
_CONCURRENCY_RE = re.compile(r"^/dev/trips/([A-Za-z0-9_-]+)/concurrency-demo$")

_DEFAULT_SERVICE: FogGateService | None = None


def build_default_store() -> LedgerStore:
    cache_dir = Path(os.environ.get("FOGGATE_CACHE_DIR", ".foggate-cache"))
    endpoint = os.environ.get("FOGGATE_DB_ENDPOINT", "").strip()
    if endpoint:
        table = os.environ.get("FOGGATE_DB_TABLE", "foggate_ledger")
        label = os.environ.get("FOGGATE_DB_LABEL", "extenddb")
        store = DynamoDBLedgerStore(
            endpoint_url=endpoint,
            table_name=table,
            backend_name=label,
            cache_dir=cache_dir,
        )
        store.ensure_table()
        return store
    return InMemoryLedgerStore(cache_dir=cache_dir)


def get_default_service() -> FogGateService:
    global _DEFAULT_SERVICE
    if _DEFAULT_SERVICE is None:
        _DEFAULT_SERVICE = FogGateService(build_default_store())
    return _DEFAULT_SERVICE


def _json_response(status_code: int, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Headers": "Content-Type,Idempotency-Key",
            "Access-Control-Allow-Methods": "GET,POST,OPTIONS",
        },
        "body": json.dumps(payload, default=str),
    }


def _parse_json_body(event: dict[str, Any]) -> dict[str, Any]:
    raw = event.get("body")
    if raw is None or raw == "":
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw)
    except ValueError as exc:
        raise ServiceValidationError(f"Invalid JSON request body: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ServiceValidationError("JSON request body must be an object.")
    return parsed


def _header(event: dict[str, Any], name: str) -> str | None:
    headers = event.get("headers") or {}
    lower = name.lower()
    for k, v in headers.items():
        if k.lower() == lower and isinstance(v, str) and v.strip():
            return v.strip()
    return None


def _route_request(event: dict[str, Any], service: FogGateService) -> dict[str, Any]:
    method = str(
        event.get("httpMethod")
        or (event.get("requestContext", {}).get("http", {}).get("method"))
        or "GET"
    ).upper()
    path = str(event.get("rawPath") or event.get("path") or "/").rstrip("/") or "/"
    query = event.get("queryStringParameters") or {}

    if method == "OPTIONS":
        return _json_response(200, {"ok": True})

    if method == "GET" and path == "/health":
        return _json_response(
            200,
            {
                "status": "ok",
                "storage_backend": service.store.backend_name,
                "storage_is_persistent": service.store.is_persistent,
            },
        )

    if method == "GET" and path == "/benchmark":
        bench_path = (
            Path(__file__).resolve().parent.parent
            / "evidence"
            / "benchmarks"
            / "metar_vs_open_meteo.json"
        )
        if not bench_path.exists():
            return _json_response(
                404,
                {
                    "error_code": "BENCHMARK_NOT_FOUND",
                    "message": "Benchmark evidence artifact has not been generated yet.",
                },
            )
        return _json_response(200, json.loads(bench_path.read_text(encoding="utf-8")))

    if method == "GET" and path == "/corridor/status":
        mode = str(query.get("mode") or MODE_SIMULATION).upper()
        profile = str(query.get("profile") or "damp").lower()
        try:
            speed = float(query.get("speed_kmh") or 75.0)
        except ValueError as exc:
            raise ServiceValidationError("speed_kmh must be a valid number.") from exc
        data = service.get_corridor_status(
            mode=mode,
            reference_speed_kmh=speed,
            profile_key=profile,
        )
        return _json_response(200, data)

    if method == "POST" and path == "/trips":
        body = _parse_json_body(event)
        idem = _header(event, "Idempotency-Key") or body.get("idempotency_key")
        data = service.create_trip(
            mode=str(body.get("mode") or MODE_SIMULATION).upper(),
            departure_label=str(body.get("departure_label") or "05:30 IST Noida → Agra"),
            reference_speed_kmh=float(body.get("reference_speed_kmh") or 75.0),
            profile_key=str(body.get("profile") or "damp").lower(),
            idempotency_key=str(idem) if idem else None,
        )
        return _json_response(201, data)

    if method == "GET" and (m := _TRIP_RE.match(path)):
        return _json_response(200, service.get_trip(m.group(1)))

    if method == "GET" and (m := _AUDIT_RE.match(path)):
        return _json_response(200, service.get_audit(m.group(1)))

    if method == "POST" and (m := _EVAL_RE.match(path)):
        body = _parse_json_body(event)
        idem = _header(event, "Idempotency-Key") or body.get("idempotency_key")
        if not idem:
            raise ServiceValidationError("idempotency_key or Idempotency-Key header required.")
        if "expected_version" not in body or isinstance(body["expected_version"], bool):
            raise ServiceValidationError("expected_version integer is required.")
        data = service.evaluate_trip(
            trip_id=m.group(1),
            expected_version=int(body["expected_version"]),
            idempotency_key=str(idem),
            scenario=str(body["scenario"]) if body.get("scenario") else None,
            reference_speed_kmh=(
                float(body["reference_speed_kmh"])
                if body.get("reference_speed_kmh") is not None
                else None
            ),
            profile_key=str(body["profile"]).lower() if body.get("profile") else None,
        )
        return _json_response(200, data)

    if method == "POST" and (m := _DECISION_RE.match(path)):
        body = _parse_json_body(event)
        idem = _header(event, "Idempotency-Key") or body.get("idempotency_key")
        if not idem:
            raise ServiceValidationError("idempotency_key or Idempotency-Key header required.")
        if "expected_version" not in body or isinstance(body["expected_version"], bool):
            raise ServiceValidationError("expected_version integer is required.")
        action = str(body.get("action") or "").upper()
        if not action:
            raise ServiceValidationError("action is required.")
        data = service.apply_decision(
            trip_id=m.group(1),
            action=action,
            expected_version=int(body["expected_version"]),
            idempotency_key=str(idem),
            note=str(body.get("note") or ""),
        )
        return _json_response(200, data)

    if method == "POST" and (m := _CONCURRENCY_RE.match(path)):
        if os.environ.get("FOGGATE_ENABLE_DEV_ROUTES") != "1":
            return _json_response(
                404,
                {
                    "error_code": "DEV_ROUTE_DISABLED",
                    "message": "Development-only concurrency route is disabled.",
                },
            )
        body = _parse_json_body(event)
        threads = int(body.get("threads") or 20)
        return _json_response(
            200, service.run_concurrency_demo(trip_id=m.group(1), threads=threads)
        )

    return _json_response(
        404,
        {"error_code": "NOT_FOUND", "message": f"No route for {method} {path}."},
    )


def handle_request(event: dict[str, Any], service: FogGateService | None = None) -> dict[str, Any]:
    """Testable entrypoint accepting an explicit `FogGateService`."""
    svc = service if service is not None else get_default_service()
    try:
        return _route_request(event, svc)
    except LedgerError as exc:
        return _json_response(
            exc.http_status,
            {
                "error_code": exc.error_code,
                "message": exc.message,
                "details": exc.details,
            },
        )
    except (ValueError, TypeError) as exc:
        return _json_response(
            400,
            {
                "error_code": "VALIDATION_ERROR",
                "message": str(exc),
                "details": {},
            },
        )
    except Exception as exc:
        return _json_response(
            500,
            {
                "error_code": "INTERNAL_ERROR",
                "message": f"{type(exc).__name__}: {exc}",
                "details": {},
            },
        )


def lambda_handler(event: dict[str, Any], _context: Any = None) -> dict[str, Any]:
    """AWS Lambda entrypoint for AWS SAM."""
    return handle_request(event)
