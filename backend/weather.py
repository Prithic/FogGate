"""Weather ingestion, METAR visibility parsing, and Haversine spatial utilities for FogGate.

Safety & provenance invariants:
- Airport METAR observations (VIDP, VIAG) are NEVER highway ground truth.
- Every record carries an explicit provenance tag:
  LIVE_OBSERVATION | LIVE_FORECAST | HISTORICAL_REPLAY | CACHED_OBSERVATION | SIMULATED_TEST.
- METAR prevailing visibility parsing strictly excludes RVR (Rxx/xxxx), trend forecasts
  (BECMG, TEMPO, FM, PROB, NOSIG), and remarks (RMK).
- JSON `visib` from Aviation Weather Center is in statute miles (1 SM = 1609.344 m), NOT metres.
"""

from __future__ import annotations

import concurrent.futures
import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from fractions import Fraction
from typing import Any

import requests

METRES_PER_STATUTE_MILE: float = 1609.344
EARTH_RADIUS_KM: float = 6371.0088

PROVENANCE_LIVE_OBSERVATION = "LIVE_OBSERVATION"
PROVENANCE_LIVE_FORECAST = "LIVE_FORECAST"
PROVENANCE_HISTORICAL_REPLAY = "HISTORICAL_REPLAY"
PROVENANCE_CACHED_OBSERVATION = "CACHED_OBSERVATION"
PROVENANCE_SIMULATED_TEST = "SIMULATED_TEST"

VALID_PROVENANCES = frozenset(
    {
        PROVENANCE_LIVE_OBSERVATION,
        PROVENANCE_LIVE_FORECAST,
        PROVENANCE_HISTORICAL_REPLAY,
        PROVENANCE_CACHED_OBSERVATION,
        PROVENANCE_SIMULATED_TEST,
    }
)

MODE_LIVE = "LIVE"
MODE_REPLAY = "REPLAY"
MODE_SIMULATION = "SIMULATION"
VALID_MODES = frozenset({MODE_LIVE, MODE_REPLAY, MODE_SIMULATION})

DISTANCE_METRIC_NEAREST_WAYPOINT = "haversine_to_nearest_sampled_waypoint"

EXPECTED_OPEN_METEO_UNITS: dict[str, frozenset[str]] = {
    "visibility": frozenset({"m"}),
    "temperature_2m": frozenset({"°C", "C"}),
    "dew_point_2m": frozenset({"°C", "C"}),
    "relative_humidity_2m": frozenset({"%"}),
    "wind_speed_10m": frozenset({"km/h"}),
}

CORRIDOR_WAYPOINTS: tuple[dict[str, Any], ...] = (
    {"id": "noida", "name": "Noida Zero Point", "lat": 28.5355, "lon": 77.3910, "km": 0.0},
    {"id": "jewar", "name": "Jewar", "lat": 28.1286, "lon": 77.5562, "km": 48.0},
    {"id": "mathura", "name": "Mathura", "lat": 27.4924, "lon": 77.6737, "km": 115.0},
    {"id": "agra", "name": "Agra Kuberpur", "lat": 27.1767, "lon": 78.0081, "km": 165.0},
)

# Stop-tokens that begin trend forecasts or remarks — excluded from current observation parsing.
_TREND_OR_REMARK_RE = re.compile(r"^(?:RMK|BECMG|TEMPO|NOSIG|INTER|PROB\d{2}|FM\d{6})$")
_STATION_RE = re.compile(r"^[A-Z]{4}$")
_OBS_TIME_RE = re.compile(r"^\d{6}Z$")
_WIND_RE = re.compile(r"^(?:VRB|\d{3})\d{2,3}(?:G\d{2,3})?(?:KT|MPS|KMH)$")
_WIND_VAR_RE = re.compile(r"^\d{3}V\d{3}$")
_RVR_RE = re.compile(r"^R\d{2}[LRC]?/[MP]?\d{4}(?:V[MP]?\d{4})?(?:FT)?[UDN]?$")
_METRIC_4_RE = re.compile(r"^(\d{4})$")
_DIRECTIONAL_RE = re.compile(r"^(\d{4})(N|NE|E|SE|S|SW|W|NW|NDV)$")
_SM_SINGLE_RE = re.compile(r"^([MP])?(\d+(?:/\d+)?|\d+\.\d+)SM$")
_WHOLE_INT_RE = re.compile(r"^\d+$")
_FRAC_SM_RE = re.compile(r"^(\d+/\d+)SM$")
_TEMP_DEW_RE = re.compile(r"^M?\d{2}/M?\d{2}$")
_ALTIMETER_RE = re.compile(r"^[QA]\d{4}$")


@dataclass(frozen=True, slots=True)
class MetarVisibility:
    """Parsed prevailing visibility from a METAR report."""

    visibility_m: float | None
    is_lower_bound: bool
    is_upper_bound: bool
    qualifier: str
    source_unit: str
    raw_token: str | None
    directional_visibility_m: float | None = None
    directional_token: str | None = None


@dataclass(frozen=True, slots=True)
class NormalizedObservation:
    """Normalized airport METAR observation with explicit spatial and provenance metadata."""

    station_icao: str
    station_name: str
    lat: float
    lon: float
    nearest_waypoint_id: str
    nearest_waypoint_name: str
    distance_to_corridor_km: float
    observed_at_utc: datetime
    visibility: MetarVisibility
    raw_metar: str
    source_url: str
    provenance: str
    retrieved_at_utc: datetime | None = None
    distance_metric: str = DISTANCE_METRIC_NEAREST_WAYPOINT
    location_disclaimer: str = (
        "Airport METAR observation; NOT a direct Yamuna Expressway surface measurement. "
        "Distance is great-circle Haversine distance to the nearest sampled waypoint, "
        "not perpendicular distance to the expressway polyline."
    )

    @property
    def distance_to_nearest_waypoint_km(self) -> float:
        """Explicit alias clarifying distance is to the nearest sampled waypoint."""
        return self.distance_to_corridor_km


@dataclass(frozen=True, slots=True)
class NormalizedForecastPoint:
    """Normalized Open-Meteo corridor forecast estimate."""

    waypoint_id: str
    waypoint_name: str
    lat: float
    lon: float
    valid_at_utc: datetime
    visibility_m: float | None
    temperature_c: float | None
    dew_point_c: float | None
    relative_humidity_pct: float | None
    wind_speed_kmh: float | None
    source_url: str
    provenance: str
    retrieved_at_utc: datetime | None = None
    visibility_unit: str = "m"
    units_validated: bool = False
    model_disclaimer: str = (
        "Gridded NWP model estimate from Open-Meteo; NOT a measured highway visibility reading."
    )


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Return great-circle distance in kilometres between two WGS-84 coordinates."""
    coords = (lat1, lon1, lat2, lon2)
    if any(
        not isinstance(c, int | float) or isinstance(c, bool) or not math.isfinite(c)
        for c in coords
    ):
        raise ValueError(f"Coordinates must be finite numbers, got {coords!r}")
    if not (-90.0 <= lat1 <= 90.0 and -90.0 <= lat2 <= 90.0):
        raise ValueError("Latitude must be within [-90, 90]")
    if not (-180.0 <= lon1 <= 180.0 and -180.0 <= lon2 <= 180.0):
        raise ValueError("Longitude must be within [-180, 180]")

    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2.0) ** 2
    return 2.0 * EARTH_RADIUS_KM * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def nearest_corridor_waypoint(lat: float, lon: float) -> tuple[dict[str, Any], float]:
    """Return (waypoint_dict, distance_km) for the nearest Yamuna Expressway waypoint."""
    best_wp = CORRIDOR_WAYPOINTS[0]
    best_dist = haversine_km(lat, lon, best_wp["lat"], best_wp["lon"])
    for wp in CORRIDOR_WAYPOINTS[1:]:
        d = haversine_km(lat, lon, wp["lat"], wp["lon"])
        if d < best_dist:
            best_wp = wp
            best_dist = d
    return best_wp, best_dist


def _parse_json_visib_sm(json_visib_sm: float | str | None) -> MetarVisibility:
    if json_visib_sm is None:
        return MetarVisibility(None, False, False, "MISSING", "unknown", None)
    if isinstance(json_visib_sm, bool):
        return MetarVisibility(None, False, False, "INVALID", "unknown", str(json_visib_sm))
    if isinstance(json_visib_sm, str):
        raw = json_visib_sm.strip()
        if not raw:
            return MetarVisibility(None, False, False, "MISSING", "unknown", None)
        is_lb = raw.endswith("+")
        num_str = raw[:-1] if is_lb else raw
        try:
            sm = float(num_str)
        except ValueError:
            return MetarVisibility(None, False, False, "INVALID", "sm", raw)
        if not math.isfinite(sm) or sm < 0.0:
            return MetarVisibility(None, False, False, "INVALID", "sm", raw)
        return MetarVisibility(
            visibility_m=sm * METRES_PER_STATUTE_MILE,
            is_lower_bound=is_lb,
            is_upper_bound=False,
            qualifier="GREATER_OR_EQUAL" if is_lb else "JSON_SM_FALLBACK",
            source_unit="sm",
            raw_token=raw,
        )
    if isinstance(json_visib_sm, int | float):
        sm = float(json_visib_sm)
        if not math.isfinite(sm) or sm < 0.0:
            return MetarVisibility(None, False, False, "INVALID", "sm", str(json_visib_sm))
        return MetarVisibility(
            visibility_m=sm * METRES_PER_STATUTE_MILE,
            is_lower_bound=False,
            is_upper_bound=False,
            qualifier="JSON_SM_FALLBACK",
            source_unit="sm",
            raw_token=str(json_visib_sm),
        )
    return MetarVisibility(None, False, False, "INVALID", "unknown", str(json_visib_sm))


def parse_metar_visibility(
    raw_ob: str | None, json_visib_sm: float | str | None = None
) -> MetarVisibility:
    """Parse prevailing visibility from raw METAR text.

    Strictly excludes:
    - Runway visual range (Rxx/xxxx)
    - Trend forecast sections (BECMG, TEMPO, FM, PROB, NOSIG, INTER)
    - Remarks section (RMK)
    """
    if not raw_ob or not isinstance(raw_ob, str) or not raw_ob.strip():
        return _parse_json_visib_sm(json_visib_sm)

    tokens = raw_ob.strip().split()
    current_tokens: list[str] = []
    for tok in tokens:
        if _TREND_OR_REMARK_RE.match(tok):
            break
        current_tokens.append(tok)

    # Skip leading header tokens until past wind (or station+time if wind missing)
    idx = 0
    if idx < len(current_tokens) and current_tokens[idx] in {"METAR", "SPECI"}:
        idx += 1
    if idx < len(current_tokens) and _STATION_RE.match(current_tokens[idx]):
        idx += 1
    if idx < len(current_tokens) and _OBS_TIME_RE.match(current_tokens[idx]):
        idx += 1
    while idx < len(current_tokens) and current_tokens[idx] in {"AUTO", "COR"}:
        idx += 1
    if idx < len(current_tokens) and current_tokens[idx] == "NIL":
        return MetarVisibility(None, False, False, "MISSING_NIL", "unknown", "NIL")
    if idx < len(current_tokens) and _WIND_RE.match(current_tokens[idx]):
        idx += 1
    if idx < len(current_tokens) and _WIND_VAR_RE.match(current_tokens[idx]):
        idx += 1

    prevailing: MetarVisibility | None = None
    dir_vis_m: float | None = None
    dir_tok: str | None = None

    while idx < len(current_tokens):
        tok = current_tokens[idx]
        # Stop once we reach temperature/dewpoint or altimeter groups
        if _TEMP_DEW_RE.match(tok) or _ALTIMETER_RE.match(tok):
            break
        # Strictly exclude Runway Visual Range
        if _RVR_RE.match(tok):
            idx += 1
            continue

        if tok == "CAVOK":
            prevailing = MetarVisibility(
                visibility_m=10000.0,
                is_lower_bound=True,
                is_upper_bound=False,
                qualifier="CAVOK",
                source_unit="m",
                raw_token="CAVOK",
            )
            idx += 1
            continue

        if tok == "////":
            if prevailing is None:
                prevailing = MetarVisibility(None, False, False, "MISSING", "m", "////")
            idx += 1
            continue

        # Whole + fractional statute miles, e.g. "1 1/2SM"
        if (
            prevailing is None
            and _WHOLE_INT_RE.match(tok)
            and idx + 1 < len(current_tokens)
            and _FRAC_SM_RE.match(current_tokens[idx + 1])
        ):
            frac_str = _FRAC_SM_RE.match(current_tokens[idx + 1]).group(1)  # type: ignore[union-attr]
            raw_sm_tok = f"{tok} {current_tokens[idx + 1]}"
            try:
                sm_val = float(int(tok) + Fraction(frac_str))
            except (ValueError, ZeroDivisionError):
                prevailing = MetarVisibility(None, False, False, "INVALID", "sm", raw_sm_tok)
                idx += 2
                continue
            prevailing = MetarVisibility(
                visibility_m=sm_val * METRES_PER_STATUTE_MILE,
                is_lower_bound=False,
                is_upper_bound=False,
                qualifier="EXACT",
                source_unit="sm",
                raw_token=raw_sm_tok,
            )
            idx += 2
            continue

        # Single-token statute miles, e.g. "1/2SM", "M1/4SM", "P6SM", "10SM"
        sm_match = _SM_SINGLE_RE.match(tok)
        if sm_match and prevailing is None:
            prefix, num_part = sm_match.group(1), sm_match.group(2)
            try:
                sm_val = float(Fraction(num_part)) if "/" in num_part else float(num_part)
            except (ValueError, ZeroDivisionError):
                prevailing = MetarVisibility(None, False, False, "INVALID", "sm", tok)
                idx += 1
                continue
            if not math.isfinite(sm_val) or sm_val < 0.0:
                prevailing = MetarVisibility(None, False, False, "INVALID", "sm", tok)
                idx += 1
                continue
            is_lb = prefix == "P"
            is_ub = prefix == "M"
            qual = "GREATER_THAN" if is_lb else ("LESS_THAN" if is_ub else "EXACT")
            prevailing = MetarVisibility(
                visibility_m=sm_val * METRES_PER_STATUTE_MILE,
                is_lower_bound=is_lb,
                is_upper_bound=is_ub,
                qualifier=qual,
                source_unit="sm",
                raw_token=tok,
            )
            idx += 1
            continue

        # Directional metric visibility, e.g. "1200NE", "0800S", "2000NDV"
        dir_match = _DIRECTIONAL_RE.match(tok)
        if dir_match:
            val_m = float(int(dir_match.group(1)))
            direction = dir_match.group(2)
            if direction == "NDV" and prevailing is None:
                prevailing = MetarVisibility(
                    visibility_m=10000.0 if dir_match.group(1) == "9999" else val_m,
                    is_lower_bound=dir_match.group(1) == "9999",
                    is_upper_bound=False,
                    qualifier="NDV_LOWER_BOUND" if dir_match.group(1) == "9999" else "NDV",
                    source_unit="m",
                    raw_token=tok,
                )
            else:
                if dir_vis_m is None or val_m < dir_vis_m:
                    dir_vis_m = val_m
                    dir_tok = tok
            idx += 1
            continue

        # 4-digit ICAO metric prevailing visibility, e.g. "3200", "1800", "9999", "0050"
        m4 = _METRIC_4_RE.match(tok)
        if m4 and prevailing is None:
            digits = m4.group(1)
            if digits == "9999":
                prevailing = MetarVisibility(
                    visibility_m=10000.0,
                    is_lower_bound=True,
                    is_upper_bound=False,
                    qualifier="9999_GREATER_OR_EQUAL_10KM",
                    source_unit="m",
                    raw_token=digits,
                )
            elif digits == "0000":
                prevailing = MetarVisibility(
                    visibility_m=50.0,
                    is_lower_bound=False,
                    is_upper_bound=True,
                    qualifier="LESS_THAN_50M",
                    source_unit="m",
                    raw_token=digits,
                )
            else:
                prevailing = MetarVisibility(
                    visibility_m=float(int(digits)),
                    is_lower_bound=False,
                    is_upper_bound=False,
                    qualifier="EXACT",
                    source_unit="m",
                    raw_token=digits,
                )
            idx += 1
            continue

        idx += 1

    if prevailing is not None:
        return MetarVisibility(
            visibility_m=prevailing.visibility_m,
            is_lower_bound=prevailing.is_lower_bound,
            is_upper_bound=prevailing.is_upper_bound,
            qualifier=prevailing.qualifier,
            source_unit=prevailing.source_unit,
            raw_token=prevailing.raw_token,
            directional_visibility_m=dir_vis_m,
            directional_token=dir_tok,
        )

    return _parse_json_visib_sm(json_visib_sm)


def _parse_utc_timestamp(value: Any) -> datetime:
    if isinstance(value, int | float) and not isinstance(value, bool):
        return datetime.fromtimestamp(float(value), tz=UTC)
    if isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
        return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    raise ValueError(f"Unsupported UTC timestamp value: {value!r}")


def normalize_awc_metar_record(
    record: dict[str, Any],
    *,
    source_url: str,
    provenance: str = PROVENANCE_LIVE_OBSERVATION,
    retrieved_at_utc: datetime | None = None,
) -> NormalizedObservation:
    """Normalize a single Aviation Weather Center JSON METAR record."""
    if provenance not in VALID_PROVENANCES:
        raise ValueError(f"Invalid provenance: {provenance!r}")
    icao = str(record["icaoId"]).strip().upper()
    name = str(record.get("name") or icao)
    lat = float(record["lat"])
    lon = float(record["lon"])
    obs_ts = record.get("obsTime") if record.get("obsTime") is not None else record["reportTime"]
    observed_at_utc = _parse_utc_timestamp(obs_ts)
    ret_at = (
        (
            retrieved_at_utc.replace(tzinfo=UTC)
            if retrieved_at_utc.tzinfo is None
            else retrieved_at_utc.astimezone(UTC)
        )
        if retrieved_at_utc is not None
        else None
    )
    raw_ob = str(record.get("rawOb") or "")
    vis = parse_metar_visibility(raw_ob, record.get("visib"))
    wp, dist_km = nearest_corridor_waypoint(lat, lon)
    return NormalizedObservation(
        station_icao=icao,
        station_name=name,
        lat=lat,
        lon=lon,
        nearest_waypoint_id=wp["id"],
        nearest_waypoint_name=wp["name"],
        distance_to_corridor_km=dist_km,
        observed_at_utc=observed_at_utc,
        visibility=vis,
        raw_metar=raw_ob,
        source_url=source_url,
        provenance=provenance,
        retrieved_at_utc=ret_at,
    )


def normalize_open_meteo_current(
    payload: dict[str, Any],
    *,
    waypoint_id: str,
    waypoint_name: str,
    source_url: str,
    provenance: str = PROVENANCE_LIVE_FORECAST,
    retrieved_at_utc: datetime | None = None,
) -> NormalizedForecastPoint:
    """Normalize the `current` block of an Open-Meteo response with strict unit checks."""
    if provenance not in VALID_PROVENANCES:
        raise ValueError(f"Invalid provenance: {provenance!r}")
    current = payload.get("current")
    if not isinstance(current, dict) or "time" not in current:
        raise ValueError("Open-Meteo payload missing valid 'current' block")

    units = payload.get("current_units")
    if not isinstance(units, dict):
        raise ValueError("Open-Meteo payload missing required 'current_units' block")

    for field_name, allowed_units in EXPECTED_OPEN_METEO_UNITS.items():
        if field_name in current:
            actual_unit = units.get(field_name)
            if actual_unit not in allowed_units:
                raise ValueError(
                    f"Unexpected Open-Meteo unit for {field_name!r}: "
                    f"got {actual_unit!r}, expected one of {sorted(allowed_units)}"
                )

    lat = float(payload["latitude"])
    lon = float(payload["longitude"])
    if not (math.isfinite(lat) and -90.0 <= lat <= 90.0):
        raise ValueError(f"Invalid Open-Meteo latitude: {lat!r}")
    if not (math.isfinite(lon) and -180.0 <= lon <= 180.0):
        raise ValueError(f"Invalid Open-Meteo longitude: {lon!r}")

    def _opt_float(val: Any) -> float | None:
        if val is None or isinstance(val, bool):
            return None
        try:
            f = float(val)
        except (TypeError, ValueError):
            return None
        return f if math.isfinite(f) else None

    vis = _opt_float(current.get("visibility"))
    if vis is not None and vis < 0.0:
        vis = None

    rh = _opt_float(current.get("relative_humidity_2m"))
    if rh is not None and not (0.0 <= rh <= 100.0):
        rh = None

    wind = _opt_float(current.get("wind_speed_10m"))
    if wind is not None and wind < 0.0:
        wind = None

    ret_at = (
        (
            retrieved_at_utc.replace(tzinfo=UTC)
            if retrieved_at_utc.tzinfo is None
            else retrieved_at_utc.astimezone(UTC)
        )
        if retrieved_at_utc is not None
        else None
    )

    return NormalizedForecastPoint(
        waypoint_id=waypoint_id,
        waypoint_name=waypoint_name,
        lat=lat,
        lon=lon,
        valid_at_utc=_parse_utc_timestamp(current["time"]),
        visibility_m=vis,
        temperature_c=_opt_float(current.get("temperature_2m")),
        dew_point_c=_opt_float(current.get("dew_point_2m")),
        relative_humidity_pct=rh,
        wind_speed_kmh=wind,
        source_url=source_url,
        provenance=provenance,
        retrieved_at_utc=ret_at,
        visibility_unit=str(units.get("visibility", "unknown")),
        units_validated=True,
    )


def build_simulated_40m_scenario(
    reference_time_utc: datetime,
) -> tuple[list[NormalizedObservation], list[NormalizedForecastPoint]]:
    """Build a clearly labeled SIMULATED_TEST 40-metre dense-fog scenario.

    Explicitly separated from LIVE_OBSERVATION and HISTORICAL_REPLAY data.
    """
    ref = (
        reference_time_utc.replace(tzinfo=UTC)
        if reference_time_utc.tzinfo is None
        else reference_time_utc.astimezone(UTC)
    )
    obs = [
        NormalizedObservation(
            station_icao="VIDP",
            station_name="Delhi/Indira Gandhi Intl (SIMULATED_TEST)",
            lat=28.5562,
            lon=77.1000,
            nearest_waypoint_id="noida",
            nearest_waypoint_name="Noida Zero Point",
            distance_to_corridor_km=haversine_km(28.5562, 77.1000, 28.5355, 77.3910),
            observed_at_utc=ref,
            visibility=MetarVisibility(
                visibility_m=40.0,
                is_lower_bound=False,
                is_upper_bound=False,
                qualifier="SIMULATED_40M",
                source_unit="m",
                raw_token="0040",
            ),
            raw_metar="SIMULATED_TEST VIDP 0040 FG",
            source_url="simulated://foggate/40m-dense-fog",
            provenance=PROVENANCE_SIMULATED_TEST,
            retrieved_at_utc=ref,
        ),
        NormalizedObservation(
            station_icao="VIAG",
            station_name="Agra Airport (SIMULATED_TEST)",
            lat=27.1558,
            lon=77.9609,
            nearest_waypoint_id="agra",
            nearest_waypoint_name="Agra Kuberpur",
            distance_to_corridor_km=haversine_km(27.1558, 77.9609, 27.1767, 78.0081),
            observed_at_utc=ref,
            visibility=MetarVisibility(
                visibility_m=50.0,
                is_lower_bound=False,
                is_upper_bound=False,
                qualifier="SIMULATED_50M",
                source_unit="m",
                raw_token="0050",
            ),
            raw_metar="SIMULATED_TEST VIAG 0050 FG",
            source_url="simulated://foggate/40m-dense-fog",
            provenance=PROVENANCE_SIMULATED_TEST,
            retrieved_at_utc=ref,
        ),
    ]
    forecasts = [
        NormalizedForecastPoint(
            waypoint_id=wp["id"],
            waypoint_name=wp["name"],
            lat=wp["lat"],
            lon=wp["lon"],
            valid_at_utc=ref,
            visibility_m=40.0,
            temperature_c=6.0,
            dew_point_c=5.8,
            relative_humidity_pct=98.0,
            wind_speed_kmh=2.0,
            source_url="simulated://foggate/40m-dense-fog",
            provenance=PROVENANCE_SIMULATED_TEST,
            retrieved_at_utc=ref,
            visibility_unit="m",
            units_validated=True,
        )
        for wp in CORRIDOR_WAYPOINTS
    ]
    return obs, forecasts


OPEN_METEO_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
OPEN_METEO_CURRENT_VARS = (
    "visibility,temperature_2m,dew_point_2m,relative_humidity_2m,wind_speed_10m"
)


@dataclass(frozen=True, slots=True)
class LiveFeedResult:
    """Combined result of fetching live AWC METAR and Open-Meteo corridor feeds."""

    observations: tuple[NormalizedObservation, ...]
    forecasts: tuple[NormalizedForecastPoint, ...]
    metar_ok: bool
    forecast_ok: bool
    source_failures: tuple[str, ...]
    retrieved_at_utc: datetime


def fetch_awc_metar_detailed(
    station_ids: tuple[str, ...] = ("VIDP", "VIAG"),
    *,
    timeout_s: float = 10.0,
) -> tuple[list[NormalizedObservation], list[str]]:
    """Fetch live METAR observations; a single malformed record never discards valid ones."""
    url = "https://aviationweather.gov/api/data/metar"
    failures: list[str] = []
    try:
        resp = requests.get(
            url,
            params={"ids": ",".join(station_ids), "format": "json"},
            headers={"User-Agent": "FogGate-WinterHacks2026/0.1", "Accept": "application/json"},
            timeout=timeout_s,
        )
        resp.raise_for_status()
        payload = resp.json()
        if not isinstance(payload, list):
            return [], ["AWC METAR returned unexpected non-list JSON payload"]
        retrieved_at_utc = datetime.now(UTC)
        observations: list[NormalizedObservation] = []
        for idx, rec in enumerate(payload):
            if not isinstance(rec, dict):
                failures.append(f"AWC METAR record[{idx}] is not a JSON object")
                continue
            try:
                observations.append(
                    normalize_awc_metar_record(
                        rec,
                        source_url=resp.url,
                        provenance=PROVENANCE_LIVE_OBSERVATION,
                        retrieved_at_utc=retrieved_at_utc,
                    )
                )
            except Exception as rec_exc:
                icao = rec.get("icaoId", f"idx={idx}")
                failures.append(
                    f"AWC METAR record[{icao}] malformed: {type(rec_exc).__name__}: {rec_exc}"
                )
        return observations, failures
    except Exception as exc:
        return [], [f"AWC METAR fetch failed: {type(exc).__name__}: {exc}"]


def fetch_awc_metar(
    station_ids: tuple[str, ...] = ("VIDP", "VIAG"),
    *,
    timeout_s: float = 10.0,
) -> tuple[list[NormalizedObservation], str | None]:
    """Backwards-compatible wrapper around `fetch_awc_metar_detailed`."""
    observations, failures = fetch_awc_metar_detailed(station_ids, timeout_s=timeout_s)
    if observations:
        return observations, None
    return [], "; ".join(failures) if failures else "No METAR observations returned"


def _fetch_single_open_meteo_waypoint(
    wp: dict[str, Any], timeout_s: float
) -> tuple[NormalizedForecastPoint | None, str | None]:
    try:
        resp = requests.get(
            OPEN_METEO_FORECAST_URL,
            params={
                "latitude": wp["lat"],
                "longitude": wp["lon"],
                "current": OPEN_METEO_CURRENT_VARS,
                "timezone": "UTC",
            },
            headers={"User-Agent": "FogGate-WinterHacks2026/0.1", "Accept": "application/json"},
            timeout=timeout_s,
        )
        resp.raise_for_status()
        payload = resp.json()
        if not isinstance(payload, dict):
            return None, f"Open-Meteo[{wp['id']}] returned non-object JSON"
        retrieved_at_utc = datetime.now(UTC)
        point = normalize_open_meteo_current(
            payload,
            waypoint_id=wp["id"],
            waypoint_name=wp["name"],
            source_url=resp.url,
            provenance=PROVENANCE_LIVE_FORECAST,
            retrieved_at_utc=retrieved_at_utc,
        )
        return point, None
    except Exception as exc:
        return None, f"Open-Meteo[{wp['id']}] failed: {type(exc).__name__}: {exc}"


def fetch_open_meteo_corridor(
    waypoints: tuple[dict[str, Any], ...] = CORRIDOR_WAYPOINTS,
    *,
    timeout_s: float = 10.0,
) -> tuple[list[NormalizedForecastPoint], list[str]]:
    """Fetch Open-Meteo current estimates for all corridor waypoints in parallel."""
    forecasts: list[NormalizedForecastPoint] = []
    failures: list[str] = []
    if not waypoints:
        return forecasts, failures
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(waypoints)) as pool:
        futures = [
            pool.submit(_fetch_single_open_meteo_waypoint, wp, timeout_s) for wp in waypoints
        ]
        for fut in futures:
            point, err = fut.result()
            if point is not None:
                forecasts.append(point)
            if err is not None:
                failures.append(err)
    return forecasts, failures


def fetch_live_corridor_feeds(
    station_ids: tuple[str, ...] = ("VIDP", "VIAG"),
    waypoints: tuple[dict[str, Any], ...] = CORRIDOR_WAYPOINTS,
    *,
    timeout_s: float = 10.0,
) -> LiveFeedResult:
    """Fetch live AWC METAR observations and 4-waypoint Open-Meteo forecasts in parallel."""
    retrieved = datetime.now(UTC)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        metar_fut = pool.submit(fetch_awc_metar_detailed, station_ids, timeout_s=timeout_s)
        fc_fut = pool.submit(fetch_open_meteo_corridor, waypoints, timeout_s=timeout_s)
        obs, metar_failures = metar_fut.result()
        fcs, fc_failures = fc_fut.result()

    metar_ok = len(obs) > 0
    forecast_ok = len(fcs) == len(waypoints) and len(fcs) > 0
    return LiveFeedResult(
        observations=tuple(obs),
        forecasts=tuple(fcs),
        metar_ok=metar_ok,
        forecast_ok=forecast_ok,
        source_failures=tuple(metar_failures + fc_failures),
        retrieved_at_utc=retrieved,
    )
