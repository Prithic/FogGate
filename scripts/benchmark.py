"""Matched METAR-vs-Open-Meteo visibility benchmark for VIDP and VIAG.

Retrieves recent 48-hour airport METAR observations from Aviation Weather Center and
matches them by nearest UTC hour (within +/-30 min) against Open-Meteo Historical Forecast
grid estimates at the exact airport coordinates.

Methodological rigor:
- Deduplicates identical (station, observed_at_utc) METAR reports.
- Explicitly separates censored lower-bound METAR reports (CAVOK / 9999) from uncensored
  exact observations rather than pretending lower bounds are exact measurements.
- Preserves every matched row in `evidence/benchmarks/metar_vs_open_meteo_rows.csv`.
- Independently recalculates summary statistics from the saved CSV rows to guarantee
  zero transcription or aggregation discrepancies.
- Never describes airport-vs-model agreement as verified expressway ground truth.
"""

from __future__ import annotations

import csv
import json
import math
import statistics
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import requests
from backend.weather import normalize_awc_metar_record

AIRPORTS = (
    {"icao": "VIDP", "lat": 28.5562, "lon": 77.1000},
    {"icao": "VIAG", "lat": 27.1558, "lon": 77.9609},
)
LOW_VIS_THRESHOLDS_M = (500.0, 1000.0)


def _fetch_metar_48h() -> tuple[list[dict[str, Any]], str]:
    url = "https://aviationweather.gov/api/data/metar"
    resp = requests.get(
        url,
        params={"ids": "VIDP,VIAG", "hours": 48, "format": "json"},
        headers={"User-Agent": "FogGate-WinterHacks2026/0.1", "Accept": "application/json"},
        timeout=20,
    )
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, list):
        raise ValueError("Unexpected non-list AWC METAR history payload")
    return data, resp.url


def _fetch_open_meteo_hourly(
    lat: float, lon: float, start_date: str, end_date: str
) -> dict[str, float]:
    resp = requests.get(
        "https://historical-forecast-api.open-meteo.com/v1/forecast",
        params={
            "latitude": lat,
            "longitude": lon,
            "start_date": start_date,
            "end_date": end_date,
            "hourly": "visibility",
            "timezone": "UTC",
        },
        headers={"User-Agent": "FogGate-WinterHacks2026/0.1", "Accept": "application/json"},
        timeout=20,
    )
    resp.raise_for_status()
    body = resp.json()
    hourly = body.get("hourly", {})
    times = hourly.get("time", [])
    vis_list = hourly.get("visibility", [])
    mapping: dict[str, float] = {}
    for t_str, v in zip(times, vis_list, strict=False):
        if v is not None and math.isfinite(float(v)):
            dt = datetime.fromisoformat(t_str).replace(tzinfo=UTC)
            mapping[dt.strftime("%Y-%m-%dT%H:00Z")] = float(v)
    return mapping


def _nearest_hour_key(dt: datetime) -> tuple[str, float]:
    rounded = dt.replace(minute=0, second=0, microsecond=0)
    if dt.minute >= 30:
        rounded += timedelta(hours=1)
    diff_min = abs((dt - rounded).total_seconds()) / 60.0
    return rounded.strftime("%Y-%m-%dT%H:00Z"), diff_min


def _recalculate_from_csv(csv_path: Path) -> dict[str, Any]:
    """Independently recalculate summary metrics from persisted CSV rows."""
    rows: list[dict[str, str]] = []
    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    abs_errs = [float(r["abs_error_m"]) for r in rows]
    signed_errs = [float(r["signed_error_m"]) for r in rows]
    return {
        "row_count": len(rows),
        "mae_m": round(statistics.mean(abs_errs), 2) if abs_errs else None,
        "median_ae_m": round(statistics.median(abs_errs), 2) if abs_errs else None,
        "signed_bias_m": round(statistics.mean(signed_errs), 2) if signed_errs else None,
    }


def main() -> None:
    now_utc = datetime.now(UTC)
    start_date = (now_utc - timedelta(days=3)).date().isoformat()
    end_date = now_utc.date().isoformat()

    raw_metars, metar_url = _fetch_metar_48h()
    model_by_icao: dict[str, dict[str, float]] = {}
    for ap in AIRPORTS:
        model_by_icao[ap["icao"]] = _fetch_open_meteo_hourly(
            ap["lat"], ap["lon"], start_date, end_date
        )

    seen_keys: set[tuple[str, str]] = set()
    matched_exact: list[dict[str, Any]] = []
    excluded_reasons: dict[str, int] = {}
    station_counts: dict[str, int] = {}

    for rec in raw_metars:
        try:
            obs = normalize_awc_metar_record(rec, source_url=metar_url)
        except Exception:
            excluded_reasons["malformed_metar_record"] = (
                excluded_reasons.get("malformed_metar_record", 0) + 1
            )
            continue
        dedup_key = (obs.station_icao, obs.observed_at_utc.isoformat())
        if dedup_key in seen_keys:
            excluded_reasons["duplicate_observation"] = (
                excluded_reasons.get("duplicate_observation", 0) + 1
            )
            continue
        seen_keys.add(dedup_key)

        if obs.station_icao not in model_by_icao:
            excluded_reasons["non_target_station"] = (
                excluded_reasons.get("non_target_station", 0) + 1
            )
            continue
        if obs.visibility.visibility_m is None or not math.isfinite(obs.visibility.visibility_m):
            excluded_reasons["missing_metar_visibility"] = (
                excluded_reasons.get("missing_metar_visibility", 0) + 1
            )
            continue
        if obs.visibility.is_lower_bound or obs.visibility.is_upper_bound:
            excluded_reasons["censored_bound_cavok_or_9999"] = (
                excluded_reasons.get("censored_bound_cavok_or_9999", 0) + 1
            )
            continue

        hour_key, diff_min = _nearest_hour_key(obs.observed_at_utc)
        if diff_min > 30.0:
            excluded_reasons["timestamp_gap_gt_30m"] = (
                excluded_reasons.get("timestamp_gap_gt_30m", 0) + 1
            )
            continue
        model_vis = model_by_icao[obs.station_icao].get(hour_key)
        if model_vis is None:
            excluded_reasons["missing_open_meteo_hour"] = (
                excluded_reasons.get("missing_open_meteo_hour", 0) + 1
            )
            continue

        obs_vis = obs.visibility.visibility_m
        err = model_vis - obs_vis
        matched_exact.append(
            {
                "station": obs.station_icao,
                "observed_at_utc": obs.observed_at_utc.isoformat(),
                "matched_hour_utc": hour_key,
                "obs_vis_m": obs_vis,
                "model_vis_m": model_vis,
                "signed_error_m": err,
                "abs_error_m": abs(err),
            }
        )
        station_counts[obs.station_icao] = station_counts.get(obs.station_icao, 0) + 1

    matched_exact.sort(key=lambda r: (r["station"], r["observed_at_utc"]))

    out_dir = Path("evidence/benchmarks")
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / "metar_vs_open_meteo_rows.csv"
    fieldnames = [
        "station",
        "observed_at_utc",
        "matched_hour_utc",
        "obs_vis_m",
        "model_vis_m",
        "signed_error_m",
        "abs_error_m",
    ]
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(matched_exact)

    abs_errors = [m["abs_error_m"] for m in matched_exact]
    signed_errors = [m["signed_error_m"] for m in matched_exact]
    disagreements = {
        f"below_{int(th)}m": {
            "total": sum(
                1 for m in matched_exact if (m["obs_vis_m"] < th) != (m["model_vis_m"] < th)
            ),
            "obs_below_model_above": sum(
                1 for m in matched_exact if m["obs_vis_m"] < th and m["model_vis_m"] >= th
            ),
            "model_below_obs_above": sum(
                1 for m in matched_exact if m["model_vis_m"] < th and m["obs_vis_m"] >= th
            ),
        }
        for th in LOW_VIS_THRESHOLDS_M
    }

    mae = round(statistics.mean(abs_errors), 2) if abs_errors else None
    med_ae = round(statistics.median(abs_errors), 2) if abs_errors else None
    bias = round(statistics.mean(signed_errors), 2) if signed_errors else None
    recalc = _recalculate_from_csv(csv_path)
    recalc_verified = (
        recalc["row_count"] == len(matched_exact)
        and recalc["mae_m"] == mae
        and recalc["median_ae_m"] == med_ae
        and recalc["signed_bias_m"] == bias
    )

    obs_times = [m["observed_at_utc"] for m in matched_exact]
    report: dict[str, Any] = {
        "executed_at_utc": now_utc.isoformat(),
        "stations": [ap["icao"] for ap in AIRPORTS],
        "station_sample_counts": station_counts,
        "observation_time_range_utc": [min(obs_times), max(obs_times)] if obs_times else [],
        "metar_source_url": metar_url,
        "model_source": "Open-Meteo Historical Forecast API (hourly visibility, m)",
        "timestamp_matching_method": "Nearest UTC hour within +/-30 minutes",
        "rows_csv": str(csv_path).replace("\\", "/"),
        "retrieved_observations": len(raw_metars),
        "matched_exact_samples": len(matched_exact),
        "excluded_samples": sum(excluded_reasons.values()),
        "excluded_reasons": excluded_reasons,
        "missing_data_denominator": len(raw_metars),
        "missing_data_rate": round(
            (
                excluded_reasons.get("missing_metar_visibility", 0)
                + excluded_reasons.get("missing_open_meteo_hour", 0)
            )
            / max(len(raw_metars), 1),
            4,
        ),
        "mean_absolute_error_m": mae,
        "median_absolute_error_m": med_ae,
        "signed_bias_model_minus_obs_m": bias,
        "low_visibility_threshold_disagreements": disagreements,
        "independent_csv_recalculation_verified": recalc_verified,
        "limitations": [
            (
                "Compares airport METAR visibility against Open-Meteo grid estimates "
                "at airport coordinates."
            ),
            "Does NOT measure direct Yamuna Expressway surface visibility.",
            "Does NOT evaluate a fixed forecast lead time.",
            (
                "Censored lower-bound METAR reports (CAVOK, 9999) are excluded "
                "from exact error metrics."
            ),
            (
                "Positive signed bias means the NWP forecast model overestimated "
                "visibility relative to METAR."
            ),
        ],
    }

    out_path = out_dir / "metar_vs_open_meteo.json"
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    if len(matched_exact) == 0 or not recalc_verified:
        sys.exit(1)


if __name__ == "__main__":
    main()
