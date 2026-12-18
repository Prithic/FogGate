"""Live weather feed probe for FogGate Phase 0 feasibility.

Probes:
1. Aviation Weather Center METAR API (both /api/data/metar and /api/site/metar)
2. Open-Meteo Forecast API for Yamuna Expressway waypoints
3. Open-Meteo Historical Forecast API for recent Delhi (VIDP) / Agra (VIAG) comparison

Records actual HTTP status, latency, headers, schema keys, units, timestamps, and sample records
to evidence/feasibility/weather_feeds_probe.json without fabricating or altering live data.
"""

from __future__ import annotations

import json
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
            "ok": resp.ok,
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
            "ok": False,
            "elapsed_ms": elapsed_ms,
            "error_type": type(exc).__name__,
            "error": str(exc),
        }


def _summarize_open_meteo(raw: dict[str, Any]) -> dict[str, Any]:
    summary = {k: v for k, v in raw.items() if k != "body"}
    body = raw.get("body")
    if isinstance(body, dict):
        summary["latitude"] = body.get("latitude")
        summary["longitude"] = body.get("longitude")
        summary["timezone"] = body.get("timezone")
        summary["elevation"] = body.get("elevation")
        summary["current_units"] = body.get("current_units")
        summary["current"] = body.get("current")
        summary["hourly_units"] = body.get("hourly_units")
        hourly = body.get("hourly")
        if isinstance(hourly, dict):
            times = hourly.get("time", [])
            summary["hourly_count"] = len(times)
            summary["hourly_time_range"] = [times[0], times[-1]] if times else []
            summary["hourly_sample_first_3"] = {
                k: v[:3] for k, v in hourly.items() if isinstance(v, list)
            }
            summary["hourly_null_counts"] = {
                k: sum(1 for item in v if item is None)
                for k, v in hourly.items()
                if isinstance(v, list)
            }
        if "reason" in body:
            summary["reason"] = body["reason"]
    return summary


def main() -> None:
    now_utc = datetime.now(UTC)
    report: dict[str, Any] = {
        "probed_at_utc": now_utc.isoformat(),
        "aviation_weather_center": {},
        "open_meteo_forecast": {},
        "open_meteo_historical_forecast": {},
    }

    # 1. Aviation Weather Center METAR probes
    awc_endpoints = {
        "api_data_metar": "https://aviationweather.gov/api/data/metar",
        "api_site_metar": "https://aviationweather.gov/api/site/metar",
    }
    for label, endpoint in awc_endpoints.items():
        raw = _probe_url(endpoint, params={"ids": "VIDP,VIAG", "format": "json"})
        report["aviation_weather_center"][label] = raw

    # 2. Open-Meteo Forecast API (probe first and last waypoint to be conservative)
    hourly_vars = "visibility,temperature_2m,dew_point_2m,relative_humidity_2m,wind_speed_10m"
    for wp in [WAYPOINTS[0], WAYPOINTS[3]]:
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
        report["open_meteo_forecast"][wp["name"]] = _summarize_open_meteo(raw)

    # 3. Open-Meteo Historical Forecast API (last 2 full days at VIDP)
    end_date = (now_utc - timedelta(days=1)).date().isoformat()
    start_date = (now_utc - timedelta(days=2)).date().isoformat()
    raw_hist = _probe_url(
        "https://historical-forecast-api.open-meteo.com/v1/forecast",
        params={
            "latitude": AIRPORTS[0]["lat"],
            "longitude": AIRPORTS[0]["lon"],
            "start_date": start_date,
            "end_date": end_date,
            "hourly": hourly_vars,
            "timezone": "UTC",
        },
    )
    report["open_meteo_historical_forecast"]["VIDP"] = _summarize_open_meteo(raw_hist)

    out_path = Path("evidence/feasibility/weather_feeds_probe.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    # Print concise terminal summary
    print(f"Saved probe report to {out_path}")
    for label, res in report["aviation_weather_center"].items():
        print(
            f"[AWC {label}] status={res.get('status_code')} ok={res.get('ok')} "
            f"records={res.get('record_count', 0)} ms={res.get('elapsed_ms')}"
        )
        for rec in res.get("records", []):
            print(
                f"  station={rec.get('icaoId')} obsTime={rec.get('obsTime')} "
                f"reportTime={rec.get('reportTime')} visib={rec.get('visib')!r} "
                f"rawOb={rec.get('rawOb')!r}"
            )
    for wp_name, res in report["open_meteo_forecast"].items():
        print(
            f"[Open-Meteo Forecast {wp_name}] status={res.get('status_code')} "
            f"ok={res.get('ok')} units={res.get('hourly_units')} "
            f"current={res.get('current')} ms={res.get('elapsed_ms')}"
        )
    hist_res = report["open_meteo_historical_forecast"]["VIDP"]
    print(
        f"[Open-Meteo Historical VIDP] status={hist_res.get('status_code')} "
        f"ok={hist_res.get('ok')} count={hist_res.get('hourly_count')} "
        f"units={hist_res.get('hourly_units')} nulls={hist_res.get('hourly_null_counts')}"
    )


if __name__ == "__main__":
    main()
