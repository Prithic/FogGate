"""Live weather feed probe for FogGate Phase 0/1 feasibility.

Probes:
1. Aviation Weather Center METAR API (both /api/data/metar and /api/site/metar)
2. Open-Meteo Forecast API for Yamuna Expressway waypoints
3. Open-Meteo Historical Forecast API for recent Delhi (VIDP) / Agra (VIAG) comparison

Distinguishes HTTP 200 from valid usable weather data, preserves complete historical
datasets for benchmarking, and exits nonzero if mandatory feed/schema checks fail.
"""

from __future__ import annotations

import json
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import requests

USER_AGENT = "FogGate-WinterHacks2026/0.1 (local feasibility probe)"
TIMEOUT_SECONDS = 15

WAYPOINTS = [
    {"name": "Noida_Zero_Point", "lat": 28.5355, "lon": 77.3910},
    {"name": "Jewar", "lat": 28.1286, "lon": 77.5562},
    {"name": "Mathura", "lat": 27.4924, "lon": 77.6737},
    {"name": "Agra_Kuberpur", "lat": 27.1767, "lon": 78.0081},
]

AIRPORTS = [
    {"icao": "VIDP", "name": "Indira Gandhi Intl, Delhi", "lat": 28.5562, "lon": 77.1000},
    {"icao": "VIAG", "name": "Agra Airport", "lat": 27.1558, "lon": 77.9609},
]

REQUIRED_OPEN_METEO_VARS = (
    "visibility",
    "temperature_2m",
    "dew_point_2m",
    "relative_humidity_2m",
    "wind_speed_10m",
)


def _probe_url(url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        resp = requests.get(
            url,
            params=params,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            timeout=TIMEOUT_SECONDS,
        )
        elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
        result: dict[str, Any] = {
            "url": resp.url,
            "status_code": resp.status_code,
            "elapsed_ms": elapsed_ms,
            "content_type": resp.headers.get("Content-Type"),
            "http_ok": resp.ok,
        }
        try:
            body = resp.json()
            result["json_type"] = type(body).__name__
            if isinstance(body, list):
                result["record_count"] = len(body)
                if body:
                    result["sample_keys"] = sorted(body[0].keys())
                    result["records"] = body
            elif isinstance(body, dict):
                result["top_level_keys"] = sorted(body.keys())
                result["body"] = body
            else:
                result["body"] = body
        except ValueError:
            result["text_preview"] = resp.text[:500]
        return result
    except Exception as exc:
        elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
        return {
            "url": url,
            "params": params,
            "http_ok": False,
            "elapsed_ms": elapsed_ms,
            "error_type": type(exc).__name__,
            "error": str(exc),
        }


def _validate_awc_metar(raw: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if not raw.get("http_ok"):
        return False, [f"HTTP failure: status={raw.get('status_code')} error={raw.get('error')}"]
    records = raw.get("records")
    if not isinstance(records, list) or len(records) == 0:
        return False, ["No METAR records returned despite HTTP 200"]
    for idx, rec in enumerate(records):
        for field in ("icaoId", "obsTime", "rawOb", "lat", "lon"):
            if field not in rec or rec[field] is None:
                errors.append(f"record[{idx}] missing required field {field!r}")
    return len(errors) == 0, errors


def _process_open_meteo(
    raw: dict[str, Any], *, keep_full_hourly: bool
) -> tuple[dict[str, Any], bool, list[str]]:
    summary = {k: v for k, v in raw.items() if k != "body"}
    errors: list[str] = []
    if not raw.get("http_ok"):
        errors.append(f"HTTP failure: status={raw.get('status_code')} error={raw.get('error')}")
        return summary, False, errors

    body = raw.get("body")
    if not isinstance(body, dict):
        errors.append("Expected JSON object body from Open-Meteo")
        return summary, False, errors

    summary["latitude"] = body.get("latitude")
    summary["longitude"] = body.get("longitude")
    summary["timezone"] = body.get("timezone")
    summary["elevation"] = body.get("elevation")
    summary["current_units"] = body.get("current_units")
    summary["current"] = body.get("current")
    summary["hourly_units"] = body.get("hourly_units")

    hourly_units = body.get("hourly_units")
    hourly = body.get("hourly")
    if not isinstance(hourly_units, dict) or not isinstance(hourly, dict):
        errors.append("Missing hourly or hourly_units block")
    else:
        times = hourly.get("time", [])
        summary["hourly_count"] = len(times)
        summary["hourly_time_range"] = [times[0], times[-1]] if times else []
        summary["hourly_null_counts"] = {
            k: sum(1 for item in v if item is None)
            for k, v in hourly.items()
            if isinstance(v, list)
        }
        if not times:
            errors.append("Empty hourly.time series")
        for var in REQUIRED_OPEN_METEO_VARS:
            if var not in hourly or var not in hourly_units:
                errors.append(f"Missing required variable {var!r}")
        if keep_full_hourly:
            summary["hourly"] = hourly
        else:
            summary["hourly_sample_first_3"] = {
                k: v[:3] for k, v in hourly.items() if isinstance(v, list)
            }

    if "reason" in body:
        summary["reason"] = body["reason"]
        errors.append(f"API error reason: {body['reason']}")

    summary["usable"] = len(errors) == 0
    summary["validation_errors"] = errors
    return summary, len(errors) == 0, errors


def main() -> None:
    now_utc = datetime.now(UTC)
    report: dict[str, Any] = {
        "probed_at_utc": now_utc.isoformat(),
        "aviation_weather_center": {},
        "open_meteo_forecast": {},
        "open_meteo_historical_forecast": {},
        "mandatory_checks_passed": False,
    }
    failures: list[str] = []

    # 1. Aviation Weather Center METAR probes
    awc_endpoints = {
        "api_data_metar": "https://aviationweather.gov/api/data/metar",
        "api_site_metar": "https://aviationweather.gov/api/site/metar",
    }
    awc_usable_any = False
    for label, endpoint in awc_endpoints.items():
        raw = _probe_url(endpoint, params={"ids": "VIDP,VIAG", "format": "json"})
        usable, errs = _validate_awc_metar(raw)
        raw["usable"] = usable
        raw["validation_errors"] = errs
        report["aviation_weather_center"][label] = raw
        if usable:
            awc_usable_any = True
    if not awc_usable_any:
        failures.append("No usable AWC METAR endpoint returned valid VIDP/VIAG records")

    # 2. Open-Meteo Forecast API (probe Noida & Agra waypoints)
    hourly_vars = ",".join(REQUIRED_OPEN_METEO_VARS)
    for wp in (WAYPOINTS[0], WAYPOINTS[3]):
        raw = _probe_url(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": wp["lat"],
                "longitude": wp["lon"],
                "current": hourly_vars,
                "hourly": hourly_vars,
                "forecast_days": 2,
                "timezone": "UTC",
            },
        )
        summary, usable, errs = _process_open_meteo(raw, keep_full_hourly=False)
        report["open_meteo_forecast"][wp["name"]] = summary
        if not usable:
            failures.append(f"Open-Meteo forecast {wp['name']}: {errs}")

    # 3. Open-Meteo Historical Forecast API (preserve full 48h dataset for benchmarking)
    end_date = (now_utc - timedelta(days=1)).date().isoformat()
    start_date = (now_utc - timedelta(days=2)).date().isoformat()
    for airport in AIRPORTS:
        raw_hist = _probe_url(
            "https://historical-forecast-api.open-meteo.com/v1/forecast",
            params={
                "latitude": airport["lat"],
                "longitude": airport["lon"],
                "start_date": start_date,
                "end_date": end_date,
                "hourly": hourly_vars,
                "timezone": "UTC",
            },
        )
        summary_hist, usable_hist, errs_hist = _process_open_meteo(raw_hist, keep_full_hourly=True)
        report["open_meteo_historical_forecast"][airport["icao"]] = summary_hist
        if not usable_hist:
            failures.append(f"Open-Meteo historical {airport['icao']}: {errs_hist}")

    report["mandatory_checks_passed"] = len(failures) == 0
    report["failures"] = failures

    out_path = Path("evidence/feasibility/weather_feeds_probe.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print(f"Saved probe report to {out_path} (mandatory_checks_passed={len(failures) == 0})")
    if failures:
        for f in failures:
            print(f"  FAILURE: {f}")
        sys.exit(1)


if __name__ == "__main__":
    main()
