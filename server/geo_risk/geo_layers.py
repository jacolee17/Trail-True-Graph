"""Open geospatial layer adapters with local disk cache (Copernicus DEM, OSM, OSM GPS Traces v0.6, Nominatim, L1 Web Evidence)."""

from __future__ import annotations

import gzip
import hashlib
import json
import math
import os
import re
import statistics
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional, Tuple

from .config import EngineConfig
from .gpx_parser import haversine_m


USER_AGENT = "TrailTrueGraph/2.0 (open geospatial outdoor route risk analyzer)"
OSM_V06_MAP_URL = "https://api.openstreetmap.org/api/0.6/map.json"
OSM_TRACES_ENDPOINT = "https://api.openstreetmap.org/api/0.6/trackpoints"
OSM_V06_MAX_TILE_AREA_DEG2 = 0.16
OSM_DIRECT_TIMEOUT_S = 60
OSM_TRACES_BATCH_TIMEOUT_S = 75.0


def _get_osm_direct_timeout_s() -> int:
    raw = os.environ.get("TRAIL_OSM_DIRECT_TIMEOUT_S", "").strip()
    if raw:
        try:
            val = int(float(raw))
            if val >= 5:
                return val
        except ValueError:
            pass
    return OSM_DIRECT_TIMEOUT_S


OPEN_METEO_ELEVATION_URL = "https://api.open-meteo.com/v1/elevation"
NOMINATIM_REVERSE_URL = "https://nominatim.openstreetmap.org/reverse"
OVERPASS_MIRRORS = [
    "https://maps.vk.com/osm/tools/overpass/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://overpass-api.de/api/interpreter",
]
OVERPASS_ASIA_MIRROR = "https://ovp.dresel.systems/api-as/interpreter"
BIGDATACLOUD_REVERSE_URL = "https://api.bigdatacloud.net/data/reverse-geocode-client"
AMAP_REGEO_URL = "https://restapi.amap.com/v3/geocode/regeo"
TENCENT_REGEO_PATH = "/ws/geocoder/v1"
TENCENT_REGEO_URL = f"https://apis.map.qq.com{TENCENT_REGEO_PATH}"


def _get_geo_proxy_base() -> str:
    raw = os.environ.get("TRAIL_GEO_PROXY_BASE", "").strip()
    return raw.rstrip("/") if raw else ""


def _get_osm_api_base() -> str:
    raw = os.environ.get("TRAIL_OSM_API_BASE", "").strip()
    return raw.rstrip("/") if raw else ""


def _get_geo_proxy_key() -> str:
    return os.environ.get("TRAIL_GEO_PROXY_KEY", "").strip()


def get_geo_proxy_status() -> Dict[str, Any]:
    proxy_base = _get_geo_proxy_base()
    osm_base = _get_osm_api_base()
    return {
        "configured": bool(proxy_base or osm_base),
        "geo_proxy_base_configured": bool(proxy_base),
        "osm_api_base_configured": bool(osm_base),
        "proxy_key_configured": bool(_get_geo_proxy_key()),
    }


def _resolve_osm_traces_url() -> str:
    osm_base = _get_osm_api_base()
    if osm_base:
        return f"{osm_base}/api/0.6/trackpoints"
    proxy = _get_geo_proxy_base()
    if proxy:
        return f"{proxy}/osm/api/0.6/trackpoints"
    return OSM_TRACES_ENDPOINT


def _resolve_osm_v06_map_url() -> str:
    osm_base = _get_osm_api_base()
    if osm_base:
        return f"{osm_base}/api/0.6/map.json"
    proxy = _get_geo_proxy_base()
    if proxy:
        return f"{proxy}/osm/api/0.6/map.json"
    return OSM_V06_MAP_URL


def _resolve_dem_elevation_url() -> str:
    proxy = _get_geo_proxy_base()
    if proxy:
        return f"{proxy}/dem/v1/elevation"
    return OPEN_METEO_ELEVATION_URL


def _resolve_nominatim_reverse_url() -> str:
    proxy = _get_geo_proxy_base()
    if proxy:
        return f"{proxy}/nominatim/reverse"
    return NOMINATIM_REVERSE_URL


def _build_request_headers(
    url: str, extra: Optional[Dict[str, str]] = None
) -> Dict[str, str]:
    headers: Dict[str, str] = {"User-Agent": USER_AGENT}
    if extra:
        headers.update(extra)
    proxy_key = _get_geo_proxy_key()
    if proxy_key:
        proxy_base = _get_geo_proxy_base()
        osm_base = _get_osm_api_base()
        if (proxy_base and url.startswith(proxy_base)) or (
            osm_base and url.startswith(osm_base)
        ):
            headers["X-Proxy-Key"] = proxy_key
    return headers


def _is_non_retryable_network_error(
    err: Exception, elapsed_s: float, timeout_s: float
) -> bool:
    """Stop retrying immediately on TLS/SNI RST, IPv6-masked timeout, or long stalls.

    Inside Docker without IPv6, urllib/socket.create_connection waits the full timeout on
    a dropped IPv4 address and then immediately falls through to IPv6, raising
    ``OSError: [Errno 101] Network is unreachable`` which masks the IPv4 TimeoutError.
    """
    if isinstance(err, urllib.error.HTTPError):
        return err.code in {400, 401, 403, 404}
    if isinstance(err, (TimeoutError, ConnectionResetError, BrokenPipeError)):
        return True
    if elapsed_s >= min(8.0, max(1.0, float(timeout_s) * 0.5)):
        return True
    msg = str(err).lower()
    return any(
        tok in msg
        for tok in (
            "timed out",
            "connection reset",
            "network is unreachable",
            "eof occurred in violation of protocol",
            "errno 101",
            "errno 104",
        )
    )


def _format_network_error(err: Exception, elapsed_s: float, timeout_s: float) -> str:
    msg = str(err)
    low = msg.lower()
    if (
        ("network is unreachable" in low or "errno 101" in low)
        and elapsed_s >= max(4.0, float(timeout_s) * 0.5)
    ):
        return f"timeout_or_rst_masked_by_ipv6({elapsed_s:.1f}s):{type(err).__name__}:{msg}"
    return f"{type(err).__name__}:{msg}"


# Process-wide adaptive endpoint health memory (thread-safe).
# Tracks recent latency on success and short cooldowns on timeout/unreachable hosts
# so slow/blocked overseas endpoints don't stall every tile or subsequent upload.
_ENDPOINT_HEALTH_LOCK = threading.Lock()
_ENDPOINT_HEALTH: Dict[str, Dict[str, float]] = {}
_ENDPOINT_COOLDOWN_S = 300.0

# Per-host concurrency gate so multi-tile corridor queries never self-trigger HTTP 429/504
# on public Overpass instances (which typically enforce 1-2 concurrent slots per IP).
_HOST_SEM_LOCK = threading.Lock()
_HOST_SEMAPHORES: Dict[str, threading.BoundedSemaphore] = {}


def _get_host_semaphore(url: str, limit: int = 1) -> threading.BoundedSemaphore:
    parsed = urllib.parse.urlparse(url)
    host = (parsed.netloc or url).lower()
    proxy_base = _get_geo_proxy_base()
    if proxy_base and url.startswith(proxy_base):
        first_seg = (parsed.path or "").strip("/").split("/", 1)[0]
        if first_seg:
            host = f"{host}/{first_seg}"
    cap = max(1, int(limit))
    key = f"{host}:{cap}"
    with _HOST_SEM_LOCK:
        sem = _HOST_SEMAPHORES.get(key)
        if sem is None:
            sem = threading.BoundedSemaphore(cap)
            _HOST_SEMAPHORES[key] = sem
        return sem


def _short_endpoint_label(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    proxy_base = _get_geo_proxy_base()
    if proxy_base and url.startswith(proxy_base):
        first_seg = (parsed.path or "").strip("/").split("/", 1)[0]
        if first_seg:
            return f"{parsed.netloc}/{first_seg}"
    return parsed.netloc or url


def _select_overpass_mirrors(
    s_lat: Optional[float] = None,
    w_lon: Optional[float] = None,
    n_lat: Optional[float] = None,
    e_lon: Optional[float] = None,
) -> List[str]:
    env_raw = os.environ.get("TRAIL_OVERPASS_MIRRORS", "").strip()
    if env_raw:
        custom = [item.strip() for item in env_raw.split(",") if item.strip()]
        if custom:
            return custom

    mirrors = list(OVERPASS_MIRRORS)
    if (
        s_lat is not None
        and w_lon is not None
        and n_lat is not None
        and e_lon is not None
    ):
        mid_lat = (s_lat + n_lat) * 0.5
        mid_lon = (w_lon + e_lon) * 0.5
        if -12.0 <= mid_lat <= 75.0 and 25.0 <= mid_lon <= 180.0:
            if OVERPASS_ASIA_MIRROR not in mirrors:
                mirrors.insert(1, OVERPASS_ASIA_MIRROR)
    proxy_base = _get_geo_proxy_base()
    if proxy_base:
        proxied = [
            f"{proxy_base}/overpass/api/interpreter",
            f"{proxy_base}/overpass-coffee/api/interpreter",
        ]
        mirrors = proxied + [m for m in mirrors if m not in proxied]
    return mirrors


def _record_endpoint_success(key: str, elapsed_s: float) -> None:
    now = time.monotonic()
    with _ENDPOINT_HEALTH_LOCK:
        _ENDPOINT_HEALTH[key] = {
            "last_ok": now,
            "latency_s": max(0.01, float(elapsed_s)),
            "cooldown_until": 0.0,
        }


def _record_endpoint_failure(key: str, cooldown_s: float = _ENDPOINT_COOLDOWN_S) -> None:
    now = time.monotonic()
    with _ENDPOINT_HEALTH_LOCK:
        entry = dict(_ENDPOINT_HEALTH.get(key) or {})
        entry["cooldown_until"] = now + max(10.0, float(cooldown_s))
        _ENDPOINT_HEALTH[key] = entry


def _is_endpoint_cooled_down(key: str) -> bool:
    now = time.monotonic()
    with _ENDPOINT_HEALTH_LOCK:
        entry = _ENDPOINT_HEALTH.get(key)
        return bool(entry and now < float(entry.get("cooldown_until", 0.0)))


def _rank_endpoints(endpoints: List[str]) -> List[str]:
    now = time.monotonic()
    with _ENDPOINT_HEALTH_LOCK:
        snapshot = {k: dict(v) for k, v in _ENDPOINT_HEALTH.items()}

    def _sort_key(item: Tuple[int, str]) -> Tuple[int, float, int]:
        idx, ep = item
        info = snapshot.get(ep)
        if not info:
            return (1, 999.0, idx)
        if now < float(info.get("cooldown_until", 0.0)):
            return (2, 999.0, idx)
        if info.get("last_ok", 0.0) > 0:
            return (0, float(info.get("latency_s", 50.0)), idx)
        return (1, 999.0, idx)

    return [ep for _, ep in sorted(enumerate(endpoints), key=_sort_key)]


DRIVABLE_HIGHWAYS = {
    "motorway", "trunk", "primary", "secondary", "tertiary",
    "unclassified", "residential", "living_street", "service",
    "motorway_link", "trunk_link", "primary_link", "secondary_link", "tertiary_link",
}
DIRT_TRACK_HIGHWAYS = {"track", "road"}
FOOT_TRAIL_HIGHWAYS = {"path", "footway", "steps", "bridleway", "cycleway", "pedestrian", "via_ferrata"}


def _cache_read(cache_dir: str, key: str) -> Optional[Any]:
    path = os.path.join(cache_dir, f"{key}.json")
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            return None
    return None


def _cache_write(cache_dir: str, key: str, data: Any) -> None:
    os.makedirs(cache_dir, exist_ok=True)
    path = os.path.join(cache_dir, f"{key}.json")
    tmp_path = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def _hash_key(prefix: str, payload: str) -> str:
    h = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:20]
    return f"{prefix}_{h}"


def _quantile(vals: List[float], q: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = q * (len(s) - 1)
    lo = int(math.floor(idx))
    hi = min(len(s) - 1, lo + 1)
    return s[lo] + (idx - lo) * (s[hi] - s[lo])


# ---------------------------------------------------------------------------
# Layer 2: Copernicus DEM (Open-Meteo Elevation API) + Perpendicular Cross-Slope
# ---------------------------------------------------------------------------

def _fetch_open_meteo_batch(lats: List[float], lons: List[float]) -> List[Optional[float]]:
    lat_str = ",".join(f"{v:.5f}" for v in lats)
    lon_str = ",".join(f"{v:.5f}" for v in lons)
    base_url = _resolve_dem_elevation_url()
    url = f"{base_url}?latitude={lat_str}&longitude={lon_str}"
    last_err = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(
                url,
                headers=_build_request_headers(url, {"Accept-Encoding": "gzip"}),
            )
            with urllib.request.urlopen(req, timeout=12) as r:
                raw_bytes = r.read()
                hdrs = getattr(r, "headers", None)
                enc = (hdrs.get("Content-Encoding") if hdrs else "") or ""
                if enc.lower().strip() == "gzip":
                    raw_bytes = gzip.decompress(raw_bytes)
                obj = json.loads(raw_bytes.decode("utf-8"))
                return obj.get("elevation", [])
        except urllib.error.HTTPError as e:
            last_err = e
            if e.code == 429:
                retry_after = e.headers.get("Retry-After") if e.headers else None
                wait_s = float(retry_after) if (retry_after and retry_after.isdigit()) else min(8.0, 1.5 * (2 ** attempt))
                time.sleep(wait_s)
            elif e.code in {400, 401, 403, 404}:
                break
            else:
                time.sleep(0.6 * (attempt + 1))
        except Exception as e:
            last_err = e
            if attempt < 2:
                time.sleep(0.6 * (attempt + 1))
    raise RuntimeError(f"Open-Meteo elevation batch failed: {last_err}")


def _aggregate_dem_by_segment(
    samples: List[Dict[str, Any]], segments: List[Dict[str, Any]]
) -> Dict[int, Dict[str, Any]]:
    by_segment: Dict[int, Dict[str, Any]] = {}
    for seg in segments:
        s_pts = [p for p in samples if seg["start_km"] <= p["km"] <= seg["end_km"]]
        if not s_pts:
            continue
        cs_vals = [p["cross_slope_pct"] for p in s_pts]
        along_vals = [p.get("dem_along_pct", 0.0) for p in s_pts]
        ts_vals = [p["terrain_slope_pct"] for p in s_pts]
        diff_vals = [abs(p["ele_diff"]) for p in s_pts]
        by_segment[seg["seg_idx"]] = {
            "dem_samples": len(s_pts),
            "dem_along_p90_pct": round(_quantile(along_vals, 0.90), 1),
            "dem_along_max_pct": round(max(along_vals), 1),
            "dem_cross_p90_pct": round(_quantile(cs_vals, 0.90), 1),
            "dem_cross_max_pct": round(max(cs_vals), 1),
            "dem_terrain_p90_pct": round(_quantile(ts_vals, 0.90), 1),
            "dem_terrain_max_pct": round(max(ts_vals), 1),
            "gpx_dem_ele_mae_m": round(statistics.mean(diff_vals), 1),
        }
    return by_segment


def enrich_with_dem(track: Dict[str, Any], cfg: EngineConfig, cache_dir: str) -> Dict[str, Any]:
    """Query Copernicus DEM on centerline AND +/-60m perpendicular offsets for elevation & cross-slope."""
    xs = track["resampled"]["xs"]
    r_lats = track["resampled"]["lats"]
    r_lons = track["resampled"]["lons"]
    r_eles = track["resampled"]["eles"]
    total_m = xs[-1]

    stride_m = max(cfg.dem_sample_step_m, total_m / max(1, cfg.dem_max_center_samples))
    step_idx = max(1, int(round(stride_m / cfg.resample_step_m)))
    idxs = list(range(0, len(xs), step_idx))
    if idxs[-1] != len(xs) - 1:
        idxs.append(len(xs) - 1)

    cache_key = _hash_key(
        "dem_v1",
        f"{track['file_name']}_{len(idxs)}_{cfg.dem_cross_offset_m}_{r_lats[0]:.5f}_{r_lons[-1]:.5f}",
    )
    cached = _cache_read(cache_dir, cache_key)
    if cached is not None and cached.get("valid"):
        cached["by_segment"] = _aggregate_dem_by_segment(cached.get("samples", []), track["segments"])
        return cached

    query_lats: List[float] = []
    query_lons: List[float] = []
    offset_m = cfg.dem_cross_offset_m
    sample_meta = []

    for i in idxs:
        lat0, lon0 = r_lats[i], r_lons[i]
        i_prev = max(0, i - 2)
        i_next = min(len(xs) - 1, i + 2)
        cos_lat = max(0.1, math.cos(math.radians(lat0)))
        dx_m = (r_lons[i_next] - r_lons[i_prev]) * 111320.0 * cos_lat
        dy_m = (r_lats[i_next] - r_lats[i_prev]) * 111320.0
        norm = math.hypot(dx_m, dy_m)
        if norm < 1e-6:
            nx_m, ny_m = 0.0, offset_m
        else:
            nx_m = (-dy_m / norm) * offset_m
            ny_m = (dx_m / norm) * offset_m

        dlat = ny_m / 111320.0
        dlon = nx_m / (111320.0 * cos_lat)
        query_lats.extend([lat0, lat0 + dlat, lat0 - dlat])
        query_lons.extend([lon0, lon0 + dlon, lon0 - dlon])
        sample_meta.append((xs[i] / 1000.0, r_eles[i], lat0, lon0))

    all_elevs: List[Optional[float]] = []
    batch_size = 99
    batches: List[Tuple[int, List[float], List[float]]] = [
        (idx, query_lats[b : b + batch_size], query_lons[b : b + batch_size])
        for idx, b in enumerate(range(0, len(query_lats), batch_size))
    ]
    api_ok = True
    err_msg = None
    try:
        if len(batches) <= 1:
            for _, blats, blons in batches:
                all_elevs.extend(_fetch_open_meteo_batch(blats, blons))
        else:
            ordered_results: Dict[int, List[Optional[float]]] = {}
            max_workers = min(4, len(batches))
            ex = ThreadPoolExecutor(max_workers=max_workers)
            try:
                future_to_idx = {
                    ex.submit(_fetch_open_meteo_batch, blats, blons): idx
                    for idx, blats, blons in batches
                }
                for fut in as_completed(future_to_idx):
                    idx = future_to_idx[fut]
                    ordered_results[idx] = fut.result()
            finally:
                ex.shutdown(wait=False, cancel_futures=True)
            for idx in range(len(batches)):
                all_elevs.extend(ordered_results[idx])
    except Exception as e:
        api_ok = False
        err_msg = str(e)

    if not api_ok or len(all_elevs) != len(query_lats):
        return {
            "valid": False,
            "reason": err_msg or "dem_length_mismatch",
            "samples": [],
            "summary": {},
            "by_segment": {},
        }

    samples = []
    diffs = []
    cross_slopes = []
    terrain_slopes = []
    for k, (km, gpx_e, _lat0, _lon0) in enumerate(sample_meta):
        ec, el, er = all_elevs[3 * k], all_elevs[3 * k + 1], all_elevs[3 * k + 2]
        if ec is None or el is None or er is None:
            continue
        cs = max(abs(el - ec), abs(er - ec), abs(el - er) / 2.0) / offset_m
        diffs.append(gpx_e - ec)
        cross_slopes.append(cs)
        samples.append({
            "km": round(km, 3),
            "gpx_ele": round(gpx_e, 1),
            "dem_ele": round(ec, 1),
            "ele_diff": round(gpx_e - ec, 1),
            "cross_slope_pct": round(cs * 100.0, 1),
        })

    for k in range(len(samples)):
        if len(samples) >= 2:
            k0 = max(0, k - 1)
            k1 = min(len(samples) - 1, k + 1)
            dkm = samples[k1]["km"] - samples[k0]["km"]
            along = abs(samples[k1]["dem_ele"] - samples[k0]["dem_ele"]) / (dkm * 1000.0) if dkm > 0.01 else 0.0
        else:
            along = 0.0
        cs = samples[k]["cross_slope_pct"] / 100.0
        ts = math.hypot(along, cs)
        samples[k]["dem_along_pct"] = round(along * 100.0, 1)
        samples[k]["terrain_slope_pct"] = round(ts * 100.0, 1)
        terrain_slopes.append(ts)

    by_segment = _aggregate_dem_by_segment(samples, track["segments"])

    abs_diffs = [abs(d) for d in diffs]
    result = {
        "valid": True,
        "provider": "Open-Meteo Elevation (Copernicus DEM 90m/30m)",
        "sample_count": len(samples),
        "cross_offset_m": offset_m,
        "summary": {
            "gpx_dem_ele_mae_m": round(statistics.mean(abs_diffs), 1) if abs_diffs else None,
            "gpx_dem_ele_bias_m": round(statistics.mean(diffs), 1) if diffs else None,
            "gpx_dem_ele_max_abs_diff_m": round(max(abs_diffs), 1) if abs_diffs else None,
            "dem_cross_p50_pct": round(_quantile(cross_slopes, 0.50) * 100.0, 1),
            "dem_cross_p90_pct": round(_quantile(cross_slopes, 0.90) * 100.0, 1),
            "dem_cross_max_pct": round(max(cross_slopes) * 100.0, 1) if cross_slopes else 0.0,
            "dem_terrain_p90_pct": round(_quantile(terrain_slopes, 0.90) * 100.0, 1),
            "dem_terrain_max_pct": round(max(terrain_slopes) * 100.0, 1) if terrain_slopes else 0.0,
        },
        "by_segment": by_segment,
        "samples": samples,
    }
    _cache_write(cache_dir, cache_key, result)
    return result


# ---------------------------------------------------------------------------
# Layer 3a: OpenStreetMap Spatial Road/Trail, Waterway & Peak/Place Anchors
# ---------------------------------------------------------------------------

def _point_to_seg_dist_sq(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    dx, dy = x2 - x1, y2 - y1
    if dx == 0.0 and dy == 0.0:
        return (px - x1) ** 2 + (py - y1) ** 2
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)))
    cx, cy = x1 + t * dx, y1 + t * dy
    return (px - cx) ** 2 + (py - cy) ** 2


def _extract_overpass_markup_error(raw_text: str) -> str:
    """Extract readable Overpass XML/HTML error text if present."""
    for pat in (
        r"<remark>\s*([^<]{1,180})\s*</remark>",
        r"<strong>\s*Error\s*</strong>\s*:?\s*([^<]{1,180})",
        r"<title>\s*([^<]{1,120})\s*</title>",
    ):
        m = re.search(pat, raw_text, flags=re.IGNORECASE | re.DOTALL)
        if m:
            cleaned = re.sub(r"\s+", " ", m.group(1)).strip()
            if cleaned:
                return cleaned
    return ""


def _is_transient_overpass_error(err: Exception) -> bool:
    if isinstance(err, urllib.error.HTTPError) and err.code in (429, 502, 503, 504):
        return True
    if isinstance(err, TimeoutError):
        return True
    msg = str(err).lower()
    return any(
        tok in msg
        for tok in (
            "timed out",
            "timeout",
            "429",
            "504",
            "503",
            "502",
            "too busy",
            "rate_limited",
            "rate limit",
            "runtime error",
            "dispatcher",
            "slot",
        )
    )


def _query_single_overpass(mirror: str, data: bytes, timeout_s: int) -> Tuple[Optional[Dict[str, Any]], str]:
    label = _short_endpoint_label(mirror)
    sem = _get_host_semaphore(mirror, limit=1)
    wait_budget = min(12.0, max(2.0, float(timeout_s)))
    if not sem.acquire(timeout=wait_budget):
        return None, f"{label}: slot-busy"

    t0 = time.monotonic()
    socket_timeout = max(5, int(timeout_s) + 4)
    try:
        req = urllib.request.Request(
            mirror,
            data=data,
            headers=_build_request_headers(mirror, {"Accept": "application/json"}),
        )
        with urllib.request.urlopen(req, timeout=socket_timeout) as r:
            raw_text = r.read().decode("utf-8", errors="replace").strip()
            final_url = r.geturl() if hasattr(r, "geturl") else mirror

        if not raw_text.startswith("{"):
            markup_err = _extract_overpass_markup_error(raw_text)
            looks_like_overload = any(
                tok in markup_err.lower()
                for tok in ("runtime error", "too busy", "rate", "timeout", "timed out", "dispatcher")
            )
            # Python urllib strips POST body on HTTP 301/302 redirects (e.g. old mirror domains);
            # retry once via GET ?data=... against the resolved target URL for compact queries.
            if not looks_like_overload and len(data) <= 1800 and (
                final_url != mirror
                or raw_text.startswith("<?xml")
                or raw_text.lstrip().lower().startswith("<!doctype")
            ):
                qs = data.decode("ascii", errors="ignore")
                sep = "&" if "?" in final_url else "?"
                get_url = f"{final_url}{sep}{qs}"
                get_req = urllib.request.Request(
                    get_url,
                    headers=_build_request_headers(get_url, {"Accept": "application/json"}),
                )
                with urllib.request.urlopen(get_req, timeout=socket_timeout) as r2:
                    raw_text = r2.read().decode("utf-8", errors="replace").strip()
                if not raw_text.startswith("{"):
                    markup_err = _extract_overpass_markup_error(raw_text) or markup_err

            if not raw_text.startswith("{"):
                detail = markup_err or f"non-JSON ({raw_text[:48]!r})"
                raise ValueError(detail)

        parsed = json.loads(raw_text)
        if not isinstance(parsed, dict) or "elements" not in parsed:
            raise ValueError("missing elements key in Overpass JSON")
        _record_endpoint_success(mirror, time.monotonic() - t0)
        return parsed, mirror
    except Exception as e:
        cd = 25.0 if _is_transient_overpass_error(e) else 120.0
        _record_endpoint_failure(mirror, cooldown_s=cd)
        return None, f"{label}: {e}"
    finally:
        sem.release()


def _query_overpass(
    query: str,
    timeout_s: int = 18,
    rounds: int = 1,
    mirrors: Optional[List[str]] = None,
    ignore_cooldown: bool = False,
) -> Tuple[Optional[Dict[str, Any]], str]:
    data = urllib.parse.urlencode({"data": query}).encode("utf-8")
    errors: List[str] = []
    ranked = _rank_endpoints(list(mirrors or OVERPASS_MIRRORS))
    for round_idx in range(max(1, rounds)):
        candidates = ranked if ignore_cooldown else [m for m in ranked if not _is_endpoint_cooled_down(m)]
        if not candidates:
            candidates = ranked
        if len(candidates) == 1:
            parsed, info = _query_single_overpass(candidates[0], data, timeout_s)
            if parsed is not None:
                return parsed, info
            errors.append(info)
        else:
            ex = ThreadPoolExecutor(max_workers=len(candidates))
            try:
                futures = [
                    ex.submit(_query_single_overpass, mirror, data, timeout_s)
                    for mirror in candidates
                ]
                for fut in as_completed(futures):
                    parsed, info = fut.result()
                    if parsed is not None:
                        return parsed, info
                    errors.append(info)
            finally:
                ex.shutdown(wait=False, cancel_futures=True)
        if round_idx + 1 < rounds:
            time.sleep(0.5)
    return None, "; ".join(errors)


def _convert_osm_v06_elements(raw_elements: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Convert OSM v0.6 map.json node/way elements into Overpass `out geom;` compatible elements."""
    node_coords: Dict[Any, Dict[str, float]] = {}
    out: List[Dict[str, Any]] = []
    for el in raw_elements or []:
        if el.get("type") != "node":
            continue
        lat = el.get("lat")
        lon = el.get("lon")
        if lat is None or lon is None:
            continue
        node_coords[el["id"]] = {"lat": float(lat), "lon": float(lon)}
        tags = el.get("tags") or {}
        if (tags.get("name:zh") or tags.get("name")) and (
            tags.get("natural") in ("peak", "saddle", "cliff", "pass")
            or tags.get("place") in ("village", "hamlet", "town", "suburb", "locality")
            or tags.get("tourism") in ("viewpoint", "alpine_hut", "camp_site", "attraction")
        ):
            out.append(el)

    for el in raw_elements or []:
        if el.get("type") != "way":
            continue
        tags = el.get("tags") or {}
        if "highway" in tags or tags.get("waterway") in ("river", "stream", "canal"):
            geom = [node_coords[nid] for nid in (el.get("nodes") or []) if nid in node_coords]
            if len(geom) >= 2:
                out.append({
                    "type": "way",
                    "id": el["id"],
                    "tags": tags,
                    "geometry": geom,
                })
    return out


def _fetch_osm_v06_map_elements(
    s_lat: float,
    w_lon: float,
    n_lat: float,
    e_lon: float,
    *,
    track_pts: Optional[List[Tuple[float, float]]] = None,
    pad: float = 0.012,
    depth: int = 0,
    timeout_s: Optional[int] = None,
    attempts: int = 2,
) -> Tuple[Optional[List[Dict[str, Any]]], str]:
    """Fetch OSM highways, waterways & named POIs from official OSM v0.6 /api/0.6/map.json.

    Automatically subdivides tiles exceeding the safe area budget or hitting HTTP 400
    (>50,000 nodes in dense urban areas), pruning empty quadrants away from the track.
    """
    eff_timeout_s = _get_osm_direct_timeout_s() if timeout_s is None else int(timeout_s)

    def _subdivide() -> Tuple[Optional[List[Dict[str, Any]]], str]:
        mlat = (s_lat + n_lat) / 2.0
        mlon = (w_lon + e_lon) / 2.0
        quads = [
            (s_lat, w_lon, mlat, mlon),
            (s_lat, mlon, mlat, e_lon),
            (mlat, w_lon, n_lat, mlon),
            (mlat, mlon, n_lat, e_lon),
        ]
        if track_pts:
            active_quads = [
                q for q in quads
                if any(
                    (q[0] - pad) <= lat <= (q[2] + pad) and (q[1] - pad) <= lon <= (q[3] + pad)
                    for lat, lon in track_pts
                )
            ]
            if active_quads:
                quads = active_quads

        merged: Dict[Tuple[str, Any], Dict[str, Any]] = {}
        ok_quads = 0
        last_sub_err = "subdivide failed"

        def _run_quad(q: Tuple[float, float, float, float]) -> Tuple[Optional[List[Dict[str, Any]]], str]:
            qs, qw, qn, qe = q
            return _fetch_osm_v06_map_elements(
                qs,
                qw,
                qn,
                qe,
                track_pts=track_pts,
                pad=pad,
                depth=depth + 1,
                timeout_s=eff_timeout_s,
                attempts=attempts,
            )

        if len(quads) <= 1:
            results = [_run_quad(q) for q in quads]
        else:
            ex = ThreadPoolExecutor(max_workers=min(2, len(quads)))
            try:
                futs = [ex.submit(_run_quad, q) for q in quads]
                results = [fut.result() for fut in futs]
            finally:
                ex.shutdown(wait=False, cancel_futures=True)

        for sub_els, sub_info in results:
            if sub_els is None:
                last_sub_err = sub_info
                continue
            ok_quads += 1
            for el in sub_els:
                merged[(str(el.get("type") or ""), el.get("id"))] = el

        if ok_quads == 0 or ok_quads < max(1, (len(quads) + 1) // 2):
            return None, last_sub_err
        return list(merged.values()), "api.openstreetmap.org/api/0.6/map"

    area = max(0.0, n_lat - s_lat) * max(0.0, e_lon - w_lon)
    if area > OSM_V06_MAX_TILE_AREA_DEG2 and depth < 3:
        return _subdivide()

    v06_base_url = _resolve_osm_v06_map_url()
    v06_label = (
        f"{_short_endpoint_label(v06_base_url)}/api/0.6/map"
        if v06_base_url != OSM_V06_MAP_URL
        else "api.openstreetmap.org/api/0.6/map"
    )
    url = f"{v06_base_url}?bbox={w_lon:.5f},{s_lat:.5f},{e_lon:.5f},{n_lat:.5f}"
    last_err = ""
    last_exc: Optional[Exception] = None
    sem = _get_host_semaphore(v06_base_url, limit=2)
    for attempt in range(max(1, attempts)):
        if not sem.acquire(timeout=max(10.0, float(eff_timeout_s))):
            return None, "osm_v06: slot-busy"
        stop_retrying = False
        attempt_t0 = time.monotonic()
        try:
            req = urllib.request.Request(
                url,
                headers=_build_request_headers(
                    url,
                    {
                        "Accept": "application/json",
                        "Accept-Encoding": "gzip",
                    },
                ),
            )
            with urllib.request.urlopen(req, timeout=eff_timeout_s) as r:
                raw_bytes = r.read()
                hdrs = getattr(r, "headers", None)
                enc = (hdrs.get("Content-Encoding") if hdrs else "") or ""
                if enc.lower().strip() == "gzip":
                    raw_bytes = gzip.decompress(raw_bytes)
                raw_text = raw_bytes.decode("utf-8", errors="replace").strip()
            if not raw_text.startswith("{"):
                raise ValueError(f"non-JSON response ({raw_text[:48]!r})")
            parsed = json.loads(raw_text)
            if not isinstance(parsed, dict) or "elements" not in parsed:
                raise ValueError("missing elements key in OSM v0.6 JSON")
            _record_endpoint_success(v06_base_url, time.monotonic() - attempt_t0)
            return _convert_osm_v06_elements(parsed["elements"]), v06_label
        except urllib.error.HTTPError as err:
            if err.code == 400 and depth < 3:
                sem.release()
                sem = None  # already released before recursion
                return _subdivide()
            last_exc = err
            last_err = f"HTTP {err.code}"
            if err.code in {401, 403, 404}:
                stop_retrying = True
        except Exception as err:
            attempt_elapsed = time.monotonic() - attempt_t0
            last_exc = err
            last_err = _format_network_error(err, attempt_elapsed, eff_timeout_s)
            if _is_non_retryable_network_error(err, attempt_elapsed, eff_timeout_s):
                stop_retrying = True
        finally:
            if sem is not None:
                sem.release()
                if attempt + 1 < attempts and not stop_retrying:
                    sem = _get_host_semaphore(v06_base_url, limit=2)
        if stop_retrying:
            break
        if attempt + 1 < attempts:
            time.sleep(0.4)
    cd = 30.0 if (last_exc is not None and _is_transient_overpass_error(last_exc)) else 120.0
    _record_endpoint_failure(v06_base_url, cooldown_s=cd)
    return None, f"osm_v06: {last_err}"


def _build_osm_corridor_bboxes(
    track: Dict[str, Any],
    pad: float,
    max_span_deg: float = 0.18,
) -> List[Tuple[float, float, float, float]]:
    """Split large 50–200km track bboxes into compact corridor sub-bboxes to avoid timeouts."""
    bb = track["summary"]["bbox"]
    s_lat = bb["min_lat"] - pad
    n_lat = bb["max_lat"] + pad
    w_lon = bb["min_lon"] - pad
    e_lon = bb["max_lon"] + pad
    if (n_lat - s_lat) <= max_span_deg and (e_lon - w_lon) <= max_span_deg:
        return [(s_lat, w_lon, n_lat, e_lon)]

    r_lats = (track.get("resampled") or {}).get("lats") or []
    r_lons = (track.get("resampled") or {}).get("lons") or []
    if not r_lats or len(r_lats) != len(r_lons):
        return [(s_lat, w_lon, n_lat, e_lon)]

    boxes: List[Tuple[float, float, float, float]] = []
    cur_min_lat = cur_max_lat = r_lats[0]
    cur_min_lon = cur_max_lon = r_lons[0]
    for lat, lon in zip(r_lats[1:], r_lons[1:]):
        nmin_lat = min(cur_min_lat, lat)
        nmax_lat = max(cur_max_lat, lat)
        nmin_lon = min(cur_min_lon, lon)
        nmax_lon = max(cur_max_lon, lon)
        if (nmax_lat - nmin_lat) > max_span_deg or (nmax_lon - nmin_lon) > max_span_deg:
            boxes.append((cur_min_lat - pad, cur_min_lon - pad, cur_max_lat + pad, cur_max_lon + pad))
            cur_min_lat = cur_max_lat = lat
            cur_min_lon = cur_max_lon = lon
        else:
            cur_min_lat, cur_max_lat, cur_min_lon, cur_max_lon = nmin_lat, nmax_lat, nmin_lon, nmax_lon
    boxes.append((cur_min_lat - pad, cur_min_lon - pad, cur_max_lat + pad, cur_max_lon + pad))
    return boxes


def _fetch_osm_bbox_elements(
    s_lat: float,
    w_lon: float,
    n_lat: float,
    e_lon: float,
    *,
    track_pts: Optional[List[Tuple[float, float]]] = None,
    pad: float = 0.012,
) -> Tuple[Optional[List[Dict[str, Any]]], str]:
    bbox_str = f"{s_lat:.5f},{w_lon:.5f},{n_lat:.5f},{e_lon:.5f}"
    full_query = (
        f"[out:json][timeout:18];("
        f'way["highway"]({bbox_str});'
        f'way["waterway"~"river|stream|canal"]({bbox_str});'
        f'node["natural"~"peak|saddle|cliff|pass"]({bbox_str});'
        f'node["place"~"village|hamlet|town|suburb|locality"]({bbox_str});'
        f'node["tourism"~"viewpoint|alpine_hut|camp_site|attraction"]({bbox_str});'
        f");out geom;"
    )
    full_data = urllib.parse.urlencode({"data": full_query}).encode("utf-8")

    # Wave 1: Race OSM v0.6 (unless cooled down) + ranked region-aware Overpass mirrors concurrently.
    selected_mirrors = _select_overpass_mirrors(s_lat, w_lon, n_lat, e_lon)
    ranked_mirrors = _rank_endpoints(selected_mirrors)
    active_mirrors = [m for m in ranked_mirrors if not _is_endpoint_cooled_down(m)] or ranked_mirrors[:3]
    wave1_tasks: List[Tuple[str, Any]] = []
    v06_endpoint = _resolve_osm_v06_map_url()
    if not _is_endpoint_cooled_down(v06_endpoint):
        osm_direct_timeout = _get_osm_direct_timeout_s()
        wave1_tasks.append((
            "v06",
            lambda: _fetch_osm_v06_map_elements(
                s_lat,
                w_lon,
                n_lat,
                e_lon,
                track_pts=track_pts,
                pad=pad,
                timeout_s=osm_direct_timeout,
                attempts=2,
            ),
        ))
    for mirror in active_mirrors:
        wave1_tasks.append((
            mirror,
            lambda m=mirror: _query_single_overpass(m, full_data, 18),
        ))

    wave1_t0 = time.monotonic()
    wave1_errors: List[str] = []
    ex = ThreadPoolExecutor(max_workers=len(wave1_tasks))
    try:
        futures = [ex.submit(fn) for _, fn in wave1_tasks]
        for fut in as_completed(futures):
            res_obj, info = fut.result()
            if isinstance(res_obj, list):
                return res_obj, info
            if isinstance(res_obj, dict) and "elements" in res_obj:
                return res_obj.get("elements", []), info
            wave1_errors.append(str(info))
    finally:
        ex.shutdown(wait=False, cancel_futures=True)

    # Brief breather after slow Wave-1 failure so remote Overpass rate-limit slots clear
    if time.monotonic() - wave1_t0 >= 0.5:
        time.sleep(0.6)

    # Wave 2: Race lightweight Overpass query (highways + peaks + villages) across all selected mirrors
    lite_query = (
        f"[out:json][timeout:20];("
        f'way["highway"]({bbox_str});'
        f'node["natural"~"peak|saddle|cliff|pass"]({bbox_str});'
        f'node["place"~"village|hamlet|town"]({bbox_str});'
        f");out geom;"
    )
    parsed_lite, mirror_lite = _query_overpass(
        lite_query,
        timeout_s=20,
        rounds=1,
        mirrors=selected_mirrors,
        ignore_cooldown=True,
    )
    if parsed_lite is not None:
        return parsed_lite.get("elements", []), f"{mirror_lite} (lite)"

    # Wave 3: Ultra-light highway-only safety net (smallest & fastest query for road matching)
    hw_only_query = f'[out:json][timeout:20];way["highway"]({bbox_str});out geom;'
    parsed_hw, mirror_hw = _query_overpass(
        hw_only_query,
        timeout_s=20,
        rounds=1,
        mirrors=selected_mirrors,
        ignore_cooldown=True,
    )
    if parsed_hw is not None:
        return parsed_hw.get("elements", []), f"{mirror_hw} (hw-only)"

    return None, f"w1[{'; '.join(wave1_errors)}] w2[{mirror_lite}] w3[{mirror_hw}]"


def enrich_with_osm(track: Dict[str, Any], cfg: EngineConfig, cache_dir: str) -> Dict[str, Any]:
    """Query OSM highways, waterways, peaks & places; compute spatial match per segment."""
    bb = track["summary"]["bbox"]
    pad = cfg.osm_bbox_pad_deg
    s_lat = bb["min_lat"] - pad
    n_lat = bb["max_lat"] + pad
    w_lon = bb["min_lon"] - pad
    e_lon = bb["max_lon"] + pad

    cache_key = _hash_key("osm_geom_v2", f"{s_lat:.4f}_{w_lon:.4f}_{n_lat:.4f}_{e_lon:.4f}")
    raw_osm = _cache_read(cache_dir, cache_key)
    mirror_used = "cache"
    covered_boxes: Optional[List[Tuple[float, float, float, float]]] = None
    partial_tile_note: Optional[str] = None

    if raw_osm is None:
        corridor_boxes = _build_osm_corridor_bboxes(track, pad)
        r_lats = (track.get("resampled") or {}).get("lats") or []
        r_lons = (track.get("resampled") or {}).get("lons") or []
        stride = max(1, len(r_lats) // 200) if r_lats else 1
        sampled_pts = [
            (float(r_lats[i]), float(r_lons[i]))
            for i in range(0, len(r_lats), stride)
        ]
        if r_lats and sampled_pts and sampled_pts[-1] != (float(r_lats[-1]), float(r_lons[-1])):
            sampled_pts.append((float(r_lats[-1]), float(r_lons[-1])))

        merged_elements: Dict[Tuple[str, Any], Dict[str, Any]] = {}
        mirrors: List[str] = []
        succeeded_boxes: List[Tuple[float, float, float, float]] = []
        failed_reasons: List[str] = []

        if len(corridor_boxes) <= 1:
            for box in corridor_boxes:
                bs, bw, bn, be = box
                tile_els, tile_mirror = _fetch_osm_bbox_elements(
                    bs, bw, bn, be, track_pts=sampled_pts, pad=pad
                )
                if tile_els is None:
                    failed_reasons.append(tile_mirror)
                    continue
                succeeded_boxes.append(box)
                mirrors.append(tile_mirror)
                for el in tile_els:
                    ekey = (str(el.get("type") or ""), el.get("id"))
                    merged_elements[ekey] = el
        else:
            # Cap multi-tile workers to 2 (paired with per-host semaphore=1) so tiles spread
            # across mirrors instead of bursting the same public Overpass endpoint into HTTP 429.
            ex = ThreadPoolExecutor(max_workers=min(2, len(corridor_boxes)))
            try:
                fut_to_box = {
                    ex.submit(
                        _fetch_osm_bbox_elements,
                        box[0],
                        box[1],
                        box[2],
                        box[3],
                        track_pts=sampled_pts,
                        pad=pad,
                    ): box
                    for box in corridor_boxes
                }
                for fut in as_completed(fut_to_box):
                    box = fut_to_box[fut]
                    tile_els, tile_mirror = fut.result()
                    if tile_els is None:
                        failed_reasons.append(tile_mirror)
                        continue
                    succeeded_boxes.append(box)
                    mirrors.append(tile_mirror)
                    for el in tile_els:
                        ekey = (str(el.get("type") or ""), el.get("id"))
                        merged_elements[ekey] = el
            finally:
                ex.shutdown(wait=False, cancel_futures=True)

        if not succeeded_boxes:
            return {
                "valid": False,
                "reason": "; ".join(failed_reasons) or "all OSM tiles failed",
                "by_segment": {},
                "summary": {},
            }

        raw_osm = {"elements": list(merged_elements.values())}
        if failed_reasons:
            covered_boxes = succeeded_boxes
            partial_tile_note = f"{len(succeeded_boxes)}/{len(corridor_boxes)}"
            mirror_used = f"partial {partial_tile_note} ({mirrors[0]})"
        else:
            mirror_used = (
                mirrors[0]
                if len(set(mirrors)) == 1
                else f"{len(corridor_boxes)} tiles ({mirrors[0]})"
            )
            _cache_write(cache_dir, cache_key, raw_osm)

    lat0 = (bb["min_lat"] + bb["max_lat"]) / 2.0
    lon0 = (bb["min_lon"] + bb["max_lon"]) / 2.0
    cos0 = math.cos(math.radians(lat0))

    def to_xy(lat: float, lon: float) -> Tuple[float, float]:
        return (lon - lon0) * 111320.0 * cos0, (lat - lat0) * 111320.0

    pois: List[Dict[str, Any]] = []
    ways_hw: List[Dict[str, Any]] = []
    ways_water: List[Dict[str, Any]] = []

    for el in raw_osm.get("elements", []):
        et = el.get("type")
        if et == "node":
            xy = to_xy(el["lat"], el["lon"])
            tags = el.get("tags")
            if tags:
                name = tags.get("name:zh") or tags.get("name")
                if name:
                    kind = tags.get("natural") or tags.get("place") or tags.get("tourism") or "poi"
                    pois.append({
                        "name": name,
                        "kind": kind,
                        "ele": tags.get("ele"),
                        "lat": el["lat"],
                        "lon": el["lon"],
                        "xy": xy,
                    })
        elif et == "way":
            tags = el.get("tags") or {}
            geom = el.get("geometry") or []
            if len(geom) < 2:
                continue
            pts_xy = [to_xy(g["lat"], g["lon"]) for g in geom]
            if "highway" in tags:
                hw = tags["highway"]
                if hw in DRIVABLE_HIGHWAYS:
                    cat = "drivable"
                elif hw in DIRT_TRACK_HIGHWAYS:
                    cat = "dirt_track"
                elif hw in FOOT_TRAIL_HIGHWAYS:
                    cat = "foot_trail"
                else:
                    cat = "other_way"
                ways_hw.append({
                    "id": el["id"],
                    "highway": hw,
                    "cat": cat,
                    "name": tags.get("name:zh") or tags.get("name") or "",
                    "sac_scale": tags.get("sac_scale"),
                    "pts_xy": pts_xy,
                })
            elif "waterway" in tags:
                ways_water.append({
                    "id": el["id"],
                    "waterway": tags["waterway"],
                    "name": tags.get("name:zh") or tags.get("name") or "",
                    "pts_xy": pts_xy,
                })

    CELL = 200.0
    hw_grid: Dict[Tuple[int, int], List[Tuple[float, float, float, float, str, str]]] = {}
    drivable_segs: List[Tuple[float, float, float, float]] = []
    water_grid: Dict[Tuple[int, int], List[Tuple[float, float, float, float, int, str]]] = {}

    def add_seg_to_grid(grid, x1, y1, x2, y2, payload):
        min_cx = int(math.floor(min(x1, x2) / CELL))
        max_cx = int(math.floor(max(x1, x2) / CELL))
        min_cy = int(math.floor(min(y1, y2) / CELL))
        max_cy = int(math.floor(max(y1, y2) / CELL))
        for cx in range(min_cx, max_cx + 1):
            for cy in range(min_cy, max_cy + 1):
                grid.setdefault((cx, cy), []).append((x1, y1, x2, y2, *payload))

    for w in ways_hw:
        pts_xy = w["pts_xy"]
        for (x1, y1), (x2, y2) in zip(pts_xy, pts_xy[1:]):
            add_seg_to_grid(hw_grid, x1, y1, x2, y2, (w["cat"], w["name"]))
            if w["cat"] == "drivable":
                drivable_segs.append((x1, y1, x2, y2))

    for w in ways_water:
        pts_xy = w["pts_xy"]
        for (x1, y1), (x2, y2) in zip(pts_xy, pts_xy[1:]):
            add_seg_to_grid(water_grid, x1, y1, x2, y2, (w["id"], w["name"]))

    width_km = max(1.0, (e_lon - w_lon) * 111.32 * cos0)
    height_km = max(1.0, (n_lat - s_lat) * 111.32)
    bbox_area_km2 = width_km * height_km
    ways_per_km2 = len(ways_hw) / bbox_area_km2
    osm_is_sparse = ways_per_km2 < cfg.osm_sparse_ways_per_km2

    xs = track["resampled"]["xs"]
    r_lats = track["resampled"]["lats"]
    r_lons = track["resampled"]["lons"]
    match_r2 = cfg.osm_match_radius_m ** 2
    water_r2 = cfg.osm_waterway_radius_m ** 2

    point_evals = []
    for i in range(0, len(xs), 2):
        pt_lat = r_lats[i]
        pt_lon = r_lons[i]
        is_covered = (
            True
            if covered_boxes is None
            else any(
                bs <= pt_lat <= bn and bw <= pt_lon <= be
                for bs, bw, bn, be in covered_boxes
            )
        )
        px, py = to_xy(pt_lat, pt_lon)
        cx, cy = int(math.floor(px / CELL)), int(math.floor(py / CELL))
        best_d2 = float("inf")
        best_cat = "off_osm"
        best_name = ""
        for dx_c in (-1, 0, 1):
            for dy_c in (-1, 0, 1):
                for x1, y1, x2, y2, cat, wname in hw_grid.get((cx + dx_c, cy + dy_c), ()):
                    d2 = _point_to_seg_dist_sq(px, py, x1, y1, x2, y2)
                    if d2 < best_d2:
                        best_d2 = d2
                        best_cat = cat
                        best_name = wname
        matched_cat = best_cat if best_d2 <= match_r2 else "off_osm"

        near_water_ids = set()
        for dx_c in (-1, 0, 1):
            for dy_c in (-1, 0, 1):
                for x1, y1, x2, y2, wid, _ in water_grid.get((cx + dx_c, cy + dy_c), ()):
                    if _point_to_seg_dist_sq(px, py, x1, y1, x2, y2) <= water_r2:
                        near_water_ids.add(wid)

        point_evals.append({
            "km": xs[i] / 1000.0,
            "px": px,
            "py": py,
            "covered": is_covered,
            "cat": matched_cat,
            "way_name": best_name if matched_cat != "off_osm" else "",
            "water_ids": near_water_ids,
        })

    def min_drivable_km(px: float, py: float) -> Optional[float]:
        if not drivable_segs:
            return None
        best = float("inf")
        for x1, y1, x2, y2 in drivable_segs:
            d2 = _point_to_seg_dist_sq(px, py, x1, y1, x2, y2)
            if d2 < best:
                best = d2
        return math.sqrt(best) / 1000.0

    anchored_pois = []
    for poi in pois:
        px, py = poi["xy"]
        best_d = float("inf")
        best_km = 0.0
        for ev in point_evals:
            d = math.hypot(px - ev["px"], py - ev["py"])
            if d < best_d:
                best_d = d
                best_km = ev["km"]
        if best_d <= cfg.osm_poi_radius_m:
            anchored_pois.append({
                "name": poi["name"],
                "kind": poi["kind"],
                "ele": poi["ele"],
                "km": round(best_km, 2),
                "dist_m": round(best_d),
            })
    anchored_pois.sort(key=lambda item: (item["km"], item["dist_m"]))

    by_segment: Dict[int, Dict[str, Any]] = {}
    all_bailouts = []
    for seg in track["segments"]:
        evs = [e for e in point_evals if seg["start_km"] <= e["km"] <= seg["end_km"]]
        if not evs:
            continue
        if covered_boxes is not None:
            covered_evs = [e for e in evs if e["covered"]]
            # Do not falsely classify an unqueried tile's segment as off_osm
            if len(covered_evs) < max(1, int(math.ceil(len(evs) * 0.5))):
                continue
            evs = covered_evs
        n = len(evs)
        counts = {"drivable": 0, "dirt_track": 0, "foot_trail": 0, "other_way": 0, "off_osm": 0}
        waters = set()
        way_names = []
        for e in evs:
            counts[e["cat"]] = counts.get(e["cat"], 0) + 1
            waters.update(e["water_ids"])
            if e["way_name"] and e["way_name"] not in way_names:
                way_names.append(e["way_name"])

        matched_ratio = 1.0 - (counts["off_osm"] / n)
        rep_evs = [evs[0], evs[n // 2], evs[-1]]
        b_dists = [min_drivable_km(e["px"], e["py"]) for e in rep_evs]
        valid_b = [d for d in b_dists if d is not None]
        bailout_min = round(min(valid_b), 2) if valid_b else None
        bailout_max = round(max(valid_b), 2) if valid_b else None
        if valid_b:
            all_bailouts.extend(valid_b)

        seg_pois = [
            f"{p['name']}({p['kind']},{p['dist_m']}m)"
            for p in anchored_pois
            if seg["start_km"] <= p["km"] <= seg["end_km"]
        ][:6]
        seg_cliffs = [
            {"name": p["name"], "km": p["km"], "dist_m": p["dist_m"]}
            for p in anchored_pois
            if p["kind"] == "cliff"
            and seg["start_km"] <= p["km"] <= seg["end_km"]
            and p["dist_m"] <= cfg.osm_cliff_radius_m
        ]

        by_segment[seg["seg_idx"]] = {
            "sample_points": n,
            "osm_match_ratio": round(matched_ratio, 3),
            "drivable_ratio": round(counts["drivable"] / n, 3),
            "dirt_track_ratio": round(counts["dirt_track"] / n, 3),
            "foot_trail_ratio": round(counts["foot_trail"] / n, 3),
            "off_osm_ratio": round(counts["off_osm"] / n, 3),
            "bailout_drivable_min_km": bailout_min,
            "bailout_drivable_max_km": bailout_max,
            "waterway_near_count": len(waters),
            "matched_way_names": way_names[:4],
            "nearby_pois": seg_pois,
            "nearby_cliffs": seg_cliffs,
        }

    covered_point_evals = [e for e in point_evals if e["covered"]] or point_evals
    overall_match = sum(1 for e in covered_point_evals if e["cat"] != "off_osm") / max(1, len(covered_point_evals))
    summary: Dict[str, Any] = {
        "bbox_area_km2": round(bbox_area_km2, 1),
        "osm_highway_ways": len(ways_hw),
        "osm_waterway_ways": len(ways_water),
        "osm_ways_per_km2": round(ways_per_km2, 2),
        "osm_is_sparse": osm_is_sparse,
        "overall_osm_match_ratio": round(overall_match, 3),
        "max_bailout_drivable_km": round(max(all_bailouts), 2) if all_bailouts else None,
        "min_bailout_drivable_km": round(min(all_bailouts), 2) if all_bailouts else None,
        "anchored_poi_count": len(anchored_pois),
        "top_anchored_pois": anchored_pois[:20],
    }
    if partial_tile_note:
        summary["partial_tiles"] = partial_tile_note
    return {
        "valid": True,
        "mirror_used": mirror_used,
        "summary": summary,
        "by_segment": by_segment,
    }


# ---------------------------------------------------------------------------
# Layer 3b: OpenStreetMap Public GPS Traces (Level-3 Real Human Historical GPS)
# ---------------------------------------------------------------------------

def _parse_osm_trace_gpx_page(raw: bytes, page: int) -> Tuple[List[Dict[str, Any]], int]:
    """Parse one GPX XML page returned by OSM v0.6 /trackpoints into trace segments."""
    root = ET.fromstring(raw)
    page_traces: List[Dict[str, Any]] = []
    page_pts = 0
    for trk_idx, trk in enumerate(el for el in root if el.tag.endswith("trk")):
        trk_name = ""
        for ch in trk:
            if ch.tag.endswith("name") and ch.text:
                trk_name = ch.text.strip()
        for seg_idx, seg in enumerate(ch for ch in trk if ch.tag.endswith("trkseg")):
            pts = []
            for pt in seg:
                if not pt.tag.endswith("trkpt"):
                    continue
                lat = float(pt.attrib["lat"])
                lon = float(pt.attrib["lon"])
                yr = None
                for pc in pt:
                    if pc.tag.endswith("time") and pc.text and len(pc.text.strip()) >= 4:
                        try:
                            yr = int(pc.text.strip()[:4])
                        except ValueError:
                            pass
                pts.append((lat, lon, yr))
                page_pts += 1
            if len(pts) < 3:
                continue
            sub_start = 0
            sub_id = 0
            for k in range(1, len(pts)):
                d = haversine_m(pts[k - 1][0], pts[k - 1][1], pts[k][0], pts[k][1])
                if d > 350.0:
                    chunk = pts[sub_start:k]
                    if len(chunk) >= 3:
                        c_yrs = sorted({p[2] for p in chunk if p[2] is not None})
                        page_traces.append({
                            "id": f"p{page}_t{trk_idx}_s{seg_idx}_c{sub_id}",
                            "name": trk_name,
                            "years": c_yrs,
                            "pts": [[round(p[0], 6), round(p[1], 6), p[2]] for p in chunk],
                        })
                        sub_id += 1
                    sub_start = k
            tail = pts[sub_start:]
            if len(tail) >= 3:
                c_yrs = sorted({p[2] for p in tail if p[2] is not None})
                page_traces.append({
                    "id": f"p{page}_t{trk_idx}_s{seg_idx}_c{sub_id}",
                    "name": trk_name,
                    "years": c_yrs,
                    "pts": [[round(p[0], 6), round(p[1], 6), p[2]] for p in tail],
                })
    return page_traces, page_pts


def _fetch_osm_trace_tile(
    s_lat: float, w_lon: float, n_lat: float, e_lon: float, max_pages: int
) -> Tuple[List[Dict[str, Any]], bool, Optional[str]]:
    """Fetch public human-recorded GPS trace segments from OSM v0.6 trackpoints API.

    Fetches page 0 first to validate endpoint health and skip extra calls on low-density
    tiles (<4,950 points). When page 0 is full, remaining pages 1..max_pages-1 are fetched
    concurrently (bounded to 3 concurrent slots per endpoint host) with early-stop skipping
    if an earlier page finishes short.

    Returns (traces, ok, error_reason). ``ok`` is True only if page 0 actually
    returned a valid HTTP 200 GPX XML payload (even when 0 tracks exist in the bbox),
    preventing network timeouts from being mistaken for "zero real human traces"
    or poisoning the local disk cache.
    """
    traces_endpoint = _resolve_osm_traces_url()
    if _is_endpoint_cooled_down(traces_endpoint):
        return [], False, "osm_traces_cooldown"

    max_pages = max(1, int(max_pages))
    bbox = f"{w_lon:.5f},{s_lat:.5f},{e_lon:.5f},{n_lat:.5f}"
    timeout_s = _get_osm_direct_timeout_s()
    sem = _get_host_semaphore(traces_endpoint, limit=3)

    def _fetch_one_page(page: int) -> Tuple[List[Dict[str, Any]], int, bool, Optional[str]]:
        url = f"{traces_endpoint}?bbox={bbox}&page={page}"
        raw: Optional[bytes] = None
        page_err: Optional[str] = None
        for attempt in range(2):
            if not sem.acquire(timeout=max(10.0, float(timeout_s))):
                page_err = "osm_traces_slot_busy"
                break
            t0 = time.monotonic()
            stop_retrying = False
            try:
                req = urllib.request.Request(
                    url,
                    headers=_build_request_headers(url, {"Accept-Encoding": "gzip"}),
                )
                with urllib.request.urlopen(req, timeout=timeout_s) as r:
                    body = r.read()
                    hdrs = getattr(r, "headers", None)
                    enc = (hdrs.get("Content-Encoding") if hdrs else "") or ""
                    if enc.lower().strip() == "gzip":
                        body = gzip.decompress(body)
                    raw = body
                _record_endpoint_success(traces_endpoint, time.monotonic() - t0)
                break
            except Exception as err:
                elapsed = time.monotonic() - t0
                page_err = _format_network_error(err, elapsed, timeout_s)
                if _is_non_retryable_network_error(err, elapsed, timeout_s):
                    stop_retrying = True
            finally:
                sem.release()
            if stop_retrying:
                break
            if attempt == 0:
                time.sleep(0.4)

        if raw is None:
            return [], 0, False, (page_err or "empty_response")
        try:
            page_traces, page_pts = _parse_osm_trace_gpx_page(raw, page)
        except Exception as err:
            return [], 0, False, f"xml_parse_error:{err}"
        return page_traces, page_pts, True, None

    # Probe page 0 first: trips cooldown in 1 call on outage and exits immediately on sparse tiles.
    p0_traces, p0_pts, p0_ok, p0_err = _fetch_one_page(0)
    if not p0_ok:
        _record_endpoint_failure(traces_endpoint, cooldown_s=180.0)
        return [], False, (p0_err or "osm_traces_unreachable")

    by_page: Dict[int, List[Dict[str, Any]]] = {0: p0_traces}
    if p0_pts >= 4950 and max_pages > 1:
        remaining_pages = list(range(1, max_pages))
        short_lock = threading.Lock()
        min_short_page: List[Optional[int]] = [None]

        def _worker(pg: int) -> Tuple[int, List[Dict[str, Any]], int, bool]:
            with short_lock:
                cutoff = min_short_page[0]
            if cutoff is not None and pg > cutoff:
                return pg, [], 0, False
            p_traces, p_pts, p_ok, _ = _fetch_one_page(pg)
            if p_ok and p_pts < 4950:
                with short_lock:
                    if min_short_page[0] is None or pg < min_short_page[0]:
                        min_short_page[0] = pg
            return pg, p_traces, p_pts, p_ok

        workers = min(3, len(remaining_pages))
        if workers <= 1:
            for pg in remaining_pages:
                _, p_traces, _, p_ok = _worker(pg)
                if p_ok:
                    by_page[pg] = p_traces
        else:
            ex = ThreadPoolExecutor(max_workers=workers)
            try:
                futs = [ex.submit(_worker, pg) for pg in remaining_pages]
                for fut in as_completed(futs):
                    pg, p_traces, _, p_ok = fut.result()
                    if p_ok:
                        by_page[pg] = p_traces
            finally:
                ex.shutdown(wait=False, cancel_futures=True)

    traces: List[Dict[str, Any]] = []
    for pg in sorted(by_page.keys()):
        traces.extend(by_page[pg])
    return traces, True, None


def enrich_with_osm_traces(track: Dict[str, Any], cfg: EngineConfig, cache_dir: str) -> Dict[str, Any]:
    """Spatially match track against real historical human GPS traces from OSM Public Traces API."""
    bb = track["summary"]["bbox"]
    pad = 0.006
    s_lat = bb["min_lat"] - pad
    n_lat = bb["max_lat"] + pad
    w_lon = bb["min_lon"] - pad
    e_lon = bb["max_lon"] + pad
    tile_deg = min(0.24, cfg.osm_trace_tile_deg)

    lat_edges = []
    cur = s_lat
    while cur < n_lat - 1e-6:
        nxt = min(n_lat, cur + tile_deg)
        lat_edges.append((cur, nxt))
        cur = nxt
    lon_edges = []
    cur = w_lon
    while cur < e_lon - 1e-6:
        nxt = min(e_lon, cur + tile_deg)
        lon_edges.append((cur, nxt))
        cur = nxt

    all_tiles = [(la0, lo0, la1, lo1) for la0, la1 in lat_edges for lo0, lo1 in lon_edges]
    r_lats = (track.get("resampled") or {}).get("lats") or []
    r_lons = (track.get("resampled") or {}).get("lons") or []
    if len(all_tiles) > 1 and r_lats and len(r_lats) == len(r_lons):
        stride = max(1, len(r_lats) // 250)
        sampled_pts = [
            (float(r_lats[i]), float(r_lons[i]))
            for i in range(0, len(r_lats), stride)
        ]
        sampled_pts.append((float(r_lats[-1]), float(r_lons[-1])))
        active_tiles = [
            t for t in all_tiles
            if any(
                (t[0] - pad) <= lat <= (t[2] + pad) and (t[1] - pad) <= lon <= (t[3] + pad)
                for lat, lon in sampled_pts
            )
        ]
        if active_tiles:
            all_tiles = active_tiles

    # v2 cache key invalidates legacy v1 entries that may have cached empty [] on timeouts
    cache_key = _hash_key(
        "osm_traces_v2",
        f"{s_lat:.4f}_{w_lon:.4f}_{n_lat:.4f}_{e_lon:.4f}_p{cfg.osm_trace_max_pages_per_tile}",
    )
    cached_raw = _cache_read(cache_dir, cache_key)
    if cached_raw is None:
        all_traces: List[Dict[str, Any]] = []
        timed_out = False
        succeeded_tiles = 0
        last_error: Optional[str] = None
        if len(all_tiles) <= 1:
            for tile_idx, (la0, lo0, la1, lo1) in enumerate(all_tiles):
                t_list, tile_ok, tile_err = _fetch_osm_trace_tile(
                    la0, lo0, la1, lo1, cfg.osm_trace_max_pages_per_tile
                )
                if tile_ok:
                    succeeded_tiles += 1
                    for tr in t_list:
                        tr["id"] = f"tile{tile_idx}_{tr['id']}"
                        all_traces.append(tr)
                elif tile_err:
                    last_error = tile_err
        else:
            ex = ThreadPoolExecutor(max_workers=min(3, len(all_tiles)))
            try:
                fut_to_idx = {
                    ex.submit(
                        _fetch_osm_trace_tile, la0, lo0, la1, lo1, cfg.osm_trace_max_pages_per_tile
                    ): tile_idx
                    for tile_idx, (la0, lo0, la1, lo1) in enumerate(all_tiles)
                }
                try:
                    batch_timeout_s = max(
                        OSM_TRACES_BATCH_TIMEOUT_S,
                        float(_get_osm_direct_timeout_s()) + 15.0,
                    )
                    for fut in as_completed(fut_to_idx, timeout=batch_timeout_s):
                        tile_idx = fut_to_idx[fut]
                        t_list, tile_ok, tile_err = fut.result()
                        if tile_ok:
                            succeeded_tiles += 1
                            for tr in t_list:
                                tr["id"] = f"tile{tile_idx}_{tr['id']}"
                                all_traces.append(tr)
                        elif tile_err:
                            last_error = tile_err
                except TimeoutError:
                    timed_out = True
                    last_error = last_error or "osm_traces_batch_timeout"
            finally:
                ex.shutdown(wait=False, cancel_futures=True)

        if succeeded_tiles == 0:
            return {
                "valid": False,
                "provider": "OpenStreetMap Public GPS Traces API v0.6",
                "reason": last_error or "osm_traces_unreachable",
                "summary": {
                    "tiles_queried": len(all_tiles),
                    "tiles_succeeded": 0,
                    "raw_trace_segments_fetched": 0,
                    "raw_trace_points_fetched": 0,
                    "service_unavailable": True,
                },
                "by_segment": {},
            }

        cached_raw = {
            "tile_count": len(all_tiles),
            "tiles_succeeded": succeeded_tiles,
            "traces": all_traces,
        }
        if not timed_out or all_traces:
            _cache_write(cache_dir, cache_key, cached_raw)

    traces = cached_raw.get("traces", [])
    return _match_traces_against_track(
        track,
        cfg,
        traces,
        provider="OpenStreetMap Public GPS Traces API v0.6",
        extra_summary={
            "tiles_queried": cached_raw.get("tile_count", 1),
            "tiles_succeeded": cached_raw.get("tiles_succeeded", cached_raw.get("tile_count", 1)),
            "service_unavailable": False,
        },
    )


def _match_traces_against_track(
    track: Dict[str, Any],
    cfg: EngineConfig,
    traces: List[Dict[str, Any]],
    *,
    provider: str,
    extra_summary: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Spatially match historical GPS trace chunks against track's resampled geometry."""
    bb = track["summary"]["bbox"]
    lat0 = (bb["min_lat"] + bb["max_lat"]) / 2.0
    lon0 = (bb["min_lon"] + bb["max_lon"]) / 2.0
    cos0 = math.cos(math.radians(lat0))

    def to_xy(lat: float, lon: float) -> Tuple[float, float]:
        return (lon - lon0) * 111320.0 * cos0, (lat - lat0) * 111320.0

    CELL = 100.0
    grid: Dict[Tuple[int, int], List[Tuple[float, float, float, float, str, Optional[int], bool, bool]]] = {}
    total_raw_pts = 0
    trace_years_map: Dict[str, Optional[int]] = {}
    trace_dates_map: Dict[str, str] = {}
    for tr in traces:
        raw_id = tr["id"]
        parts = raw_id.split("_")
        pts = tr["pts"]
        total_raw_pts += len(pts)
        valid_yrs = [y for y in (tr.get("years") or []) if 2005 <= y <= 2030]
        max_yr = max(valid_yrs) if valid_yrs else None
        raw_name = (tr.get("name") or "").strip()
        has_specific_name = any(ch.isalnum() for ch in raw_name.replace(".gpx", ""))
        if tr.get("parent_id"):
            parent_trk_id = str(tr["parent_id"])
        elif has_specific_name and max_yr is not None:
            parent_trk_id = f"file_{raw_name}_{max_yr}"
        else:
            parent_trk_id = "_".join(parts[:3]) if len(parts) >= 3 else raw_id
        is_identifiable = bool(tr.get("parent_id") or raw_name or valid_yrs)
        is_recent_3y = max_yr is not None and max_yr >= cfg.osm_trace_recent_min_year
        if is_identifiable:
            prev_yr = trace_years_map.get(parent_trk_id)
            if max_yr is not None and (prev_yr is None or max_yr > prev_yr):
                trace_years_map[parent_trk_id] = max_yr
            elif parent_trk_id not in trace_years_map:
                trace_years_map[parent_trk_id] = None
            rec_date = tr.get("recorded_date")
            if isinstance(rec_date, str) and rec_date.strip():
                prev_d = trace_dates_map.get(parent_trk_id)
                if not prev_d or rec_date.strip() > prev_d:
                    trace_dates_map[parent_trk_id] = rec_date.strip()
        xy_pts = [
            (to_xy(p[0], p[1]), (p[2] if (len(p) >= 3 and p[2] is not None and 2005 <= p[2] <= 2030) else None))
            for p in pts
        ]
        for ((x1, y1), y1_yr), ((x2, y2), y2_yr) in zip(xy_pts, xy_pts[1:]):
            seg_yr = y2_yr or y1_yr or max_yr
            seg_recent = (seg_yr is not None and seg_yr >= cfg.osm_trace_recent_min_year) or is_recent_3y
            min_cx = int(math.floor(min(x1, x2) / CELL))
            max_cx = int(math.floor(max(x1, x2) / CELL))
            min_cy = int(math.floor(min(y1, y2) / CELL))
            max_cy = int(math.floor(max(y1, y2) / CELL))
            for cx in range(min_cx, max_cx + 1):
                for cy in range(min_cy, max_cy + 1):
                    grid.setdefault((cx, cy), []).append(
                        (x1, y1, x2, y2, parent_trk_id, seg_yr, is_identifiable, seg_recent)
                    )

    xs = track["resampled"]["xs"]
    r_lats = track["resampled"]["lats"]
    r_lons = track["resampled"]["lons"]
    r2 = cfg.osm_trace_radius_m ** 2

    sample_hits = []
    compact_sample_hits: List[Tuple[float, bool, bool]] = []
    for i in range(0, len(xs), 2):
        px, py = to_xy(r_lats[i], r_lons[i])
        cx, cy = int(math.floor(px / CELL)), int(math.floor(py / CELL))
        matched_id_trks = set()
        matched_recent_trks = set()
        matched_anon = False
        matched_yrs = []
        for dx_c in (-1, 0, 1):
            for dy_c in (-1, 0, 1):
                for x1, y1, x2, y2, ptid, syr, is_id, is_rec in grid.get((cx + dx_c, cy + dy_c), ()):
                    if _point_to_seg_dist_sq(px, py, x1, y1, x2, y2) <= r2:
                        if is_id:
                            matched_id_trks.add(ptid)
                            if is_rec:
                                matched_recent_trks.add(ptid)
                        else:
                            matched_anon = True
                        if syr is not None:
                            matched_yrs.append(syr)
        km_val = xs[i] / 1000.0
        any_hit = bool(matched_id_trks) or matched_anon
        recent_hit = bool(matched_recent_trks)
        sample_hits.append({
            "km": km_val,
            "id_trks": matched_id_trks,
            "recent_trks": matched_recent_trks,
            "any_hit": any_hit,
            "recent_hit": recent_hit,
            "anon_hit": matched_anon,
            "max_yr": max(matched_yrs) if matched_yrs else None,
        })
        compact_sample_hits.append((km_val, any_hit, recent_hit))

    by_segment: Dict[int, Dict[str, Any]] = {}
    all_matched_tids = set()
    all_matched_recent_tids = set()
    all_matched_yrs = []
    all_matched_dates = set()

    for seg in track["segments"]:
        s_hits = [h for h in sample_hits if seg["start_km"] <= h["km"] <= seg["end_km"]]
        if not s_hits:
            continue
        n = len(s_hits)
        covered_n = sum(1 for h in s_hits if h["any_hit"])
        recent_covered_n = sum(1 for h in s_hits if h["recent_hit"])
        anon_only_n = sum(1 for h in s_hits if h["anon_hit"] and not h["id_trks"])
        tid_counts: Dict[str, int] = {}
        recent_tid_counts: Dict[str, int] = {}
        seg_yrs = []
        for h in s_hits:
            if h["max_yr"] is not None:
                seg_yrs.append(h["max_yr"])
            for tid in h["id_trks"]:
                tid_counts[tid] = tid_counts.get(tid, 0) + 1
            for tid in h["recent_trks"]:
                recent_tid_counts[tid] = recent_tid_counts.get(tid, 0) + 1

        meaningful_tids = {tid for tid, cnt in tid_counts.items() if cnt >= 3}
        continuous_tids = {tid for tid, cnt in tid_counts.items() if cnt >= max(4, int(0.60 * n))}
        recent_3y_tids = {tid for tid, cnt in recent_tid_counts.items() if cnt >= 3}
        recent_3y_cont_tids = {tid for tid, cnt in recent_tid_counts.items() if cnt >= max(4, int(0.60 * n))}
        seg_dates = sorted(trace_dates_map[tid] for tid in meaningful_tids if tid in trace_dates_map)

        all_matched_tids.update(meaningful_tids)
        all_matched_recent_tids.update(recent_3y_tids)
        all_matched_yrs.extend(seg_yrs)
        all_matched_dates.update(seg_dates)

        seg_entry: Dict[str, Any] = {
            "sample_points": n,
            "trace_coverage_ratio": round(covered_n / n, 3),
            "trace_coverage_pct": round(100.0 * covered_n / n, 1),
            "distinct_trace_count": len(meaningful_tids),
            "continuous_pass_count": len(continuous_tids),
            "recent_3y_coverage_ratio": round(recent_covered_n / n, 3),
            "recent_3y_coverage_pct": round(100.0 * recent_covered_n / n, 1),
            "recent_3y_trace_count": len(recent_3y_tids),
            "recent_3y_continuous_count": len(recent_3y_cont_tids),
            "latest_year": max(seg_yrs) if seg_yrs else None,
            "has_anonymous_point_cloud": anon_only_n >= 3,
        }
        if seg_dates:
            seg_entry["latest_date"] = seg_dates[-1]
            seg_entry["matched_dates"] = seg_dates
        by_segment[seg["seg_idx"]] = seg_entry

    overall_cov = sum(1 for h in sample_hits if h["any_hit"]) / max(1, len(sample_hits))
    overall_rec_cov = sum(1 for h in sample_hits if h["recent_hit"]) / max(1, len(sample_hits))
    sorted_dates = sorted(all_matched_dates)

    summary: Dict[str, Any] = {
        **(extra_summary or {}),
        "raw_trace_segments_fetched": len(traces),
        "raw_trace_points_fetched": total_raw_pts,
        "overall_trace_coverage_ratio": round(overall_cov, 3),
        "overall_trace_coverage_pct": round(overall_cov * 100.0, 1),
        "overall_recent_3y_coverage_pct": round(overall_rec_cov * 100.0, 1),
        "matched_distinct_traces": len(all_matched_tids),
        "matched_recent_3y_traces": len(all_matched_recent_tids),
        "latest_verified_year": max(all_matched_yrs) if all_matched_yrs else None,
        "has_anonymous_point_cloud": any(v.get("has_anonymous_point_cloud") for v in by_segment.values()),
    }
    if sorted_dates:
        summary["matched_dates"] = sorted_dates
        summary["latest_date"] = sorted_dates[-1]

    return {
        "valid": True,
        "provider": provider,
        "summary": summary,
        "by_segment": by_segment,
        "_sample_hits": compact_sample_hits,
    }


def match_user_traces(
    track: Dict[str, Any],
    cfg: EngineConfig,
    user_traces_raw: List[Dict[str, Any]],
    *,
    user_pool_total: int = 0,
) -> Dict[str, Any]:
    """Spatially match anonymized user-uploaded tracks against track's resampled geometry."""
    return _match_traces_against_track(
        track,
        cfg,
        user_traces_raw,
        provider="Crowdsourced User Uploaded Tracks Pool",
        extra_summary={
            "user_pool_total_tracks": user_pool_total,
            "user_candidate_chunks": len(user_traces_raw),
        },
    )


def strip_internal_trace_fields(traces_res: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Return a serialization-safe shallow copy of trace results without _sample_hits."""
    if not isinstance(traces_res, dict):
        return {"valid": False}
    return {k: v for k, v in traces_res.items() if not str(k).startswith("_")}


def merge_l3_traces(
    track: Dict[str, Any],
    osm_traces: Optional[Dict[str, Any]],
    user_traces: Optional[Dict[str, Any]],
    *,
    user_traces_enabled: bool = True,
) -> Dict[str, Any]:
    """Combine OSM public GPS traces with crowdsourced user tracks losslessly.

    When user_traces_enabled is False, preserves pure OSM trace scoring while still
    exposing pool observability fields (with user_matched_* = 0 in active scoring).
    When user_traces_enabled is True, unions exact per-sample coverage masks when
    available and sums disjoint OSM + user trace counts per segment.
    """
    osm_raw = osm_traces if isinstance(osm_traces, dict) else {"valid": False}
    usr_raw = user_traces if isinstance(user_traces, dict) else {"valid": False}
    osm_valid = bool(osm_raw.get("valid"))
    usr_valid = bool(usr_raw.get("valid"))
    osm_sm = dict(osm_raw.get("summary") or {})
    usr_sm = dict(usr_raw.get("summary") or {})
    pool_total = int(usr_sm.get("user_pool_total_tracks") or 0)

    osm_by_seg = osm_raw.get("by_segment") or {}
    usr_by_seg = usr_raw.get("by_segment") or {}

    if not user_traces_enabled or not usr_valid or int(usr_sm.get("matched_distinct_traces") or 0) == 0:
        clean_osm = strip_internal_trace_fields(osm_raw)
        if not osm_valid:
            clean_osm["valid"] = False
            clean_osm["summary"] = {
                **osm_sm,
                "osm_service_unavailable": True,
                "osm_matched_distinct_traces": 0,
                "osm_matched_recent_3y_traces": 0,
                "user_traces_enabled": bool(user_traces_enabled),
                "user_pool_total_tracks": pool_total,
                "user_matched_distinct_traces": 0,
                "user_matched_recent_3y_traces": 0,
                "user_matched_dates": [],
                "user_latest_date": None,
            }
            return clean_osm

        merged_by_seg: Dict[Any, Dict[str, Any]] = {}
        for k, v in osm_by_seg.items():
            merged_by_seg[k] = {
                **v,
                "osm_distinct_trace_count": int(v.get("distinct_trace_count") or 0),
                "osm_recent_3y_trace_count": int(v.get("recent_3y_trace_count") or 0),
                "user_distinct_trace_count": 0,
                "user_recent_3y_trace_count": 0,
                "user_latest_date": None,
            }
        clean_osm["by_segment"] = merged_by_seg
        clean_osm["summary"] = {
            **osm_sm,
            "osm_service_unavailable": False,
            "osm_matched_distinct_traces": int(osm_sm.get("matched_distinct_traces") or 0),
            "osm_matched_recent_3y_traces": int(osm_sm.get("matched_recent_3y_traces") or 0),
            "user_traces_enabled": bool(user_traces_enabled),
            "user_pool_total_tracks": pool_total,
            "user_matched_distinct_traces": 0,
            "user_matched_recent_3y_traces": 0,
            "user_matched_dates": [],
            "user_latest_date": None,
        }
        return clean_osm

    osm_hits = osm_raw.get("_sample_hits")
    usr_hits = usr_raw.get("_sample_hits")
    can_union_samples = (
        isinstance(osm_hits, list)
        and isinstance(usr_hits, list)
        and len(osm_hits) == len(usr_hits)
        and len(osm_hits) > 0
    )

    def _lookup_seg(mapping: Dict[Any, Dict[str, Any]], sidx: int) -> Optional[Dict[str, Any]]:
        if sidx in mapping:
            return mapping[sidx]
        return mapping.get(str(sidx))

    merged_by_seg: Dict[int, Dict[str, Any]] = {}
    for seg in track.get("segments") or []:
        sidx = seg["seg_idx"]
        o_seg = _lookup_seg(osm_by_seg, sidx) if osm_valid else None
        u_seg = _lookup_seg(usr_by_seg, sidx)
        if not o_seg and not u_seg:
            continue

        o_dist = int((o_seg or {}).get("distinct_trace_count") or 0)
        o_cont = int((o_seg or {}).get("continuous_pass_count") or 0)
        o_rec = int((o_seg or {}).get("recent_3y_trace_count") or 0)
        o_rec_cont = int((o_seg or {}).get("recent_3y_continuous_count") or 0)
        o_yr = (o_seg or {}).get("latest_year")
        o_anon = bool((o_seg or {}).get("has_anonymous_point_cloud", False))

        u_dist = int((u_seg or {}).get("distinct_trace_count") or 0)
        u_cont = int((u_seg or {}).get("continuous_pass_count") or 0)
        u_rec = int((u_seg or {}).get("recent_3y_trace_count") or 0)
        u_rec_cont = int((u_seg or {}).get("recent_3y_continuous_count") or 0)
        u_yr = (u_seg or {}).get("latest_year")
        u_latest_date = (u_seg or {}).get("latest_date")

        if can_union_samples:
            seg_pairs = [
                (oh, uh)
                for oh, uh in zip(osm_hits, usr_hits)
                if seg["start_km"] <= oh[0] <= seg["end_km"]
            ]
            n = max(1, len(seg_pairs))
            cov_ratio = sum(1 for oh, uh in seg_pairs if (oh[1] or uh[1])) / n
            rec_cov_ratio = sum(1 for oh, uh in seg_pairs if (oh[2] or uh[2])) / n
            sample_n = len(seg_pairs)
        else:
            sample_n = int((o_seg or u_seg or {}).get("sample_points") or 0)
            cov_ratio = max(
                float((o_seg or {}).get("trace_coverage_ratio") or 0.0),
                float((u_seg or {}).get("trace_coverage_ratio") or 0.0),
            )
            rec_cov_ratio = max(
                float((o_seg or {}).get("recent_3y_coverage_ratio") or 0.0),
                float((u_seg or {}).get("recent_3y_coverage_ratio") or 0.0),
            )

        years = [y for y in (o_yr, u_yr) if isinstance(y, int)]
        merged_by_seg[sidx] = {
            "sample_points": sample_n,
            "trace_coverage_ratio": round(cov_ratio, 3),
            "trace_coverage_pct": round(100.0 * cov_ratio, 1),
            "distinct_trace_count": o_dist + u_dist,
            "continuous_pass_count": o_cont + u_cont,
            "recent_3y_coverage_ratio": round(rec_cov_ratio, 3),
            "recent_3y_coverage_pct": round(100.0 * rec_cov_ratio, 1),
            "recent_3y_trace_count": o_rec + u_rec,
            "recent_3y_continuous_count": o_rec_cont + u_rec_cont,
            "latest_year": max(years) if years else None,
            "has_anonymous_point_cloud": o_anon and (o_dist + u_dist == 0),
            "osm_distinct_trace_count": o_dist,
            "osm_recent_3y_trace_count": o_rec,
            "user_distinct_trace_count": u_dist,
            "user_recent_3y_trace_count": u_rec,
            "user_latest_date": u_latest_date,
        }

    if can_union_samples:
        total_n = max(1, len(osm_hits))
        overall_cov = sum(1 for oh, uh in zip(osm_hits, usr_hits) if (oh[1] or uh[1])) / total_n
        overall_rec_cov = sum(1 for oh, uh in zip(osm_hits, usr_hits) if (oh[2] or uh[2])) / total_n
    else:
        overall_cov = max(
            float(osm_sm.get("overall_trace_coverage_ratio") or 0.0) if osm_valid else 0.0,
            float(usr_sm.get("overall_trace_coverage_ratio") or 0.0),
        )
        overall_rec_cov = max(
            (float(osm_sm.get("overall_recent_3y_coverage_pct") or 0.0) / 100.0) if osm_valid else 0.0,
            float(usr_sm.get("overall_recent_3y_coverage_pct") or 0.0) / 100.0,
        )

    osm_matched_dist = int(osm_sm.get("matched_distinct_traces") or 0) if osm_valid else 0
    osm_matched_rec = int(osm_sm.get("matched_recent_3y_traces") or 0) if osm_valid else 0
    usr_matched_dist = int(usr_sm.get("matched_distinct_traces") or 0)
    usr_matched_rec = int(usr_sm.get("matched_recent_3y_traces") or 0)
    all_yrs = [
        y
        for y in (
            osm_sm.get("latest_verified_year") if osm_valid else None,
            usr_sm.get("latest_verified_year"),
        )
        if isinstance(y, int)
    ]

    return {
        "valid": True,
        "provider": (
            "OpenStreetMap Public GPS Traces API v0.6 + Crowdsourced User Tracks"
            if osm_valid
            else "Crowdsourced User Uploaded Tracks Pool"
        ),
        "summary": {
            "tiles_queried": int(osm_sm.get("tiles_queried") or 0) if osm_valid else 0,
            "raw_trace_segments_fetched": (
                (int(osm_sm.get("raw_trace_segments_fetched") or 0) if osm_valid else 0)
                + int(usr_sm.get("raw_trace_segments_fetched") or 0)
            ),
            "raw_trace_points_fetched": (
                (int(osm_sm.get("raw_trace_points_fetched") or 0) if osm_valid else 0)
                + int(usr_sm.get("raw_trace_points_fetched") or 0)
            ),
            "overall_trace_coverage_ratio": round(overall_cov, 3),
            "overall_trace_coverage_pct": round(overall_cov * 100.0, 1),
            "overall_recent_3y_coverage_pct": round(overall_rec_cov * 100.0, 1),
            "matched_distinct_traces": osm_matched_dist + usr_matched_dist,
            "matched_recent_3y_traces": osm_matched_rec + usr_matched_rec,
            "latest_verified_year": max(all_yrs) if all_yrs else None,
            "has_anonymous_point_cloud": any(v.get("has_anonymous_point_cloud") for v in merged_by_seg.values()),
            "osm_service_unavailable": not osm_valid,
            "osm_matched_distinct_traces": osm_matched_dist,
            "osm_matched_recent_3y_traces": osm_matched_rec,
            "user_traces_enabled": True,
            "user_pool_total_tracks": pool_total,
            "user_matched_distinct_traces": usr_matched_dist,
            "user_matched_recent_3y_traces": usr_matched_rec,
            "user_matched_dates": list(usr_sm.get("matched_dates") or []),
            "user_latest_date": usr_sm.get("latest_date"),
        },
        "by_segment": merged_by_seg,
    }


# ---------------------------------------------------------------------------
# Layer 4a: Coordinate Reverse Geocoding (Amap / Tencent / Nominatim / BigDataCloud)
# ---------------------------------------------------------------------------

NOMINATIM_REVERSE_HOST = "nominatim.openstreetmap.org"
_GCJ_A = 6378245.0
_GCJ_EE = 0.00669342162296594323


# Compact border polygon covering Mainland China + Hainan + HK/Macau + Taiwan with ~0.2 deg
# border safety margin while accurately excluding neighboring overseas regions (Kazakhstan/Almaty,
# Kyrgyzstan, Nepal/EBC/ACT, India/Ladakh, Pakistan, Mongolia, Siberia, Japan, South Korea, SE Asia).
_CHINA_COVERAGE_POLYGON: Tuple[Tuple[float, float], ...] = (
    # Northwest (Xinjiang vs Kazakhstan / Kyrgyzstan / Tajikistan / Pakistan / Ladakh)
    (49.25, 87.20),
    (48.35, 85.40),
    (47.20, 82.80),
    (45.25, 82.10),
    (44.85, 80.15),
    (42.45, 79.85),
    (41.25, 78.00),
    (40.15, 74.00),
    (39.40, 73.50),
    (37.10, 74.55),
    (35.80, 76.25),
    (35.30, 77.95),
    (33.50, 78.75),
    # Southwest (Tibet / Yunnan / Guangxi vs India / Nepal / Bhutan / Myanmar / Vietnam)
    (32.25, 78.90),
    (30.25, 80.95),
    (29.30, 83.80),
    (28.35, 85.80),
    (28.04, 86.95),
    (27.95, 88.85),
    (28.25, 91.80),
    (28.60, 97.45),
    (27.50, 98.55),
    (24.00, 97.50),
    (21.05, 100.55),
    (22.60, 102.20),
    (22.80, 106.75),
    (21.40, 108.05),
    # South & East Coast (Hainan, HK/Macau, Taiwan, East China Sea)
    (18.00, 108.45),
    (18.00, 111.55),
    (21.75, 114.60),
    (21.70, 121.05),
    (25.45, 122.25),
    (31.50, 122.60),
    (37.65, 122.90),
    # Northeast (Liaoning / Jilin / Heilongjiang vs Korea & Russia)
    (39.80, 124.45),
    (41.80, 128.25),
    (42.85, 130.75),
    (45.35, 133.25),
    (48.55, 135.25),
    (49.55, 127.50),
    (53.75, 123.50),
    (53.05, 120.50),
    # North (Inner Mongolia / Xinjiang vs Mongolia & Russia)
    (49.85, 117.50),
    (47.70, 119.85),
    (46.50, 116.50),
    (44.80, 112.00),
    (42.50, 105.50),
    (42.85, 96.30),
    (45.20, 91.00),
)


def _is_in_china_coverage(lat: float, lon: float) -> bool:
    """Fast bbox reject + ray-casting polygon check for China reverse-geocoding & GCJ-02 coverage."""
    if lon < 73.4 or lon > 135.3 or lat < 17.9 or lat > 53.8:
        return False
    inside = False
    poly = _CHINA_COVERAGE_POLYGON
    n = len(poly)
    j = n - 1
    for i in range(n):
        yi, xi = poly[i]
        yj, xj = poly[j]
        if ((yi > lat) != (yj > lat)) and (lon < (xj - xi) * (lat - yi) / (yj - yi) + xi):
            inside = not inside
        j = i
    return inside


def _is_out_of_china(lat: float, lon: float) -> bool:
    return not _is_in_china_coverage(lat, lon)


def _gcj_transform_lat(x: float, y: float) -> float:
    ret = (
        -100.0
        + 2.0 * x
        + 3.0 * y
        + 0.2 * y * y
        + 0.1 * x * y
        + 0.2 * math.sqrt(abs(x))
    )
    ret += ((20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0) / 3.0
    ret += ((20.0 * math.sin(y * math.pi) + 40.0 * math.sin((y / 3.0) * math.pi)) * 2.0) / 3.0
    ret += ((160.0 * math.sin((y / 12.0) * math.pi) + 320.0 * math.sin((y * math.pi) / 30.0)) * 2.0) / 3.0
    return ret


def _gcj_transform_lon(x: float, y: float) -> float:
    ret = (
        300.0
        + x
        + 2.0 * y
        + 0.1 * x * x
        + 0.1 * x * y
        + 0.1 * math.sqrt(abs(x))
    )
    ret += ((20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0) / 3.0
    ret += ((20.0 * math.sin(x * math.pi) + 40.0 * math.sin((x / 3.0) * math.pi)) * 2.0) / 3.0
    ret += ((150.0 * math.sin((x / 12.0) * math.pi) + 300.0 * math.sin((x / 30.0) * math.pi)) * 2.0) / 3.0
    return ret


def _wgs84_to_gcj02(lat: float, lon: float) -> Tuple[float, float]:
    """Convert WGS-84 (GPX / OSM) -> GCJ-02 (Amap / Tencent Map). Overseas coords stay unchanged."""
    if _is_out_of_china(lat, lon):
        return lat, lon
    d_lat = _gcj_transform_lat(lon - 105.0, lat - 35.0)
    d_lon = _gcj_transform_lon(lon - 105.0, lat - 35.0)
    rad_lat = math.radians(lat)
    magic = math.sin(rad_lat)
    magic = 1.0 - _GCJ_EE * magic * magic
    sqrt_magic = math.sqrt(magic)
    d_lat = (d_lat * 180.0) / (((_GCJ_A * (1.0 - _GCJ_EE)) / (magic * sqrt_magic)) * math.pi)
    d_lon = (d_lon * 180.0) / ((_GCJ_A / sqrt_magic) * math.cos(rad_lat) * math.pi)
    return lat + d_lat, lon + d_lon


def _dedup_join(parts: List[str], sep: str = "") -> str:
    out: List[str] = []
    for p in parts:
        tok = p.strip()
        if tok and tok not in out:
            out.append(tok)
    return sep.join(out)


def _amap_str(val: Any) -> str:
    """Amap returns [] for empty fields (e.g., city in municipalities); coerce safely to str."""
    if isinstance(val, str):
        return val.strip()
    return ""


def get_reverse_geocode_status() -> Dict[str, Any]:
    """Return non-secret observability status for configured reverse-geocoding providers."""
    amap_ok = bool(os.environ.get("AMAP_WEB_KEY", "").strip())
    tencent_ok = bool(os.environ.get("TENCENT_MAP_KEY", "").strip())
    pref = (os.environ.get("TRAIL_GEOCODE_PROVIDER", "auto") or "auto").strip().lower()
    if pref not in {"auto", "amap", "tencent", "nominatim"}:
        pref = "auto"

    domestic_order: List[str] = []
    if pref == "tencent":
        if tencent_ok:
            domestic_order.append("tencent")
        if amap_ok:
            domestic_order.append("amap")
    elif pref in {"auto", "amap"}:
        if amap_ok:
            domestic_order.append("amap")
        if tencent_ok:
            domestic_order.append("tencent")

    return {
        "preferred": pref,
        "amap_configured": amap_ok,
        "amap_signed": bool(amap_ok and os.environ.get("AMAP_WEB_SECRET", "").strip()),
        "tencent_configured": tencent_ok,
        "tencent_signed": bool(tencent_ok and os.environ.get("TENCENT_MAP_SK", "").strip()),
        "domestic_order": domestic_order,
        "active_china_primary": domestic_order[0] if domestic_order else "nominatim+bigdatacloud",
    }


def _reverse_geocode_amap(
    targets: List[Tuple[str, float, float, float]],
    api_key: str,
    secret: str = "",
    timeout_s: int = 5,
) -> List[Dict[str, Any]]:
    """Reverse-geocode up to 20 points per HTTP request via Amap WebService batch regeo API."""
    if not targets or not api_key or _is_endpoint_cooled_down(AMAP_REGEO_URL):
        return []

    anchors: List[Dict[str, Any]] = []
    for chunk_start in range(0, len(targets), 20):
        chunk = targets[chunk_start: chunk_start + 20]
        gcj_locs = []
        for _, _, lat, lon in chunk:
            g_lat, g_lon = _wgs84_to_gcj02(lat, lon)
            gcj_locs.append(f"{g_lon:.6f},{g_lat:.6f}")

        params: Dict[str, str] = {
            "batch": "true",
            "extensions": "base",
            "key": api_key,
            "location": "|".join(gcj_locs),
            "output": "JSON",
        }
        if secret:
            raw_qs = "&".join(f"{k}={v}" for k, v in sorted(params.items()))
            params["sig"] = hashlib.md5((raw_qs + secret).encode("utf-8")).hexdigest()

        url = f"{AMAP_REGEO_URL}?{urllib.parse.urlencode(params)}"
        t0 = time.monotonic()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=timeout_s) as r:
                obj = json.loads(r.read().decode("utf-8"))
        except Exception as e:
            _record_endpoint_failure(AMAP_REGEO_URL, cooldown_s=300.0)
            return [{"label": chunk[0][0], "km": chunk[0][1], "error": str(e)}]

        if str(obj.get("status") or "") != "1":
            info = _amap_str(obj.get("info")) or "amap_error"
            infocode = _amap_str(obj.get("infocode"))
            # 20000 = INVALID_PARAMS (e.g. border/overseas coordinate outside Amap coverage):
            # never poison Amap cooldown for subsequent domestic China routes.
            if infocode != "20000":
                is_quota_or_auth = infocode in {
                    "10001", "10003", "10004", "10009", "10010", "10021", "10044",
                }
                _record_endpoint_failure(
                    AMAP_REGEO_URL,
                    cooldown_s=1800.0 if is_quota_or_auth else 300.0,
                )
            return [{
                "label": chunk[0][0],
                "km": chunk[0][1],
                "error": f"amap_{infocode or 'err'}:{info}",
            }]

        _record_endpoint_success(AMAP_REGEO_URL, time.monotonic() - t0)
        raw_items = obj.get("regeocodes")
        if not isinstance(raw_items, list):
            single = obj.get("regeocode")
            raw_items = [single] if isinstance(single, dict) else []

        for (label, km, lat, lon), item in zip(chunk, raw_items):
            if not isinstance(item, dict):
                anchors.append({"label": label, "km": km, "error": "empty_regeocode"})
                continue
            formatted = _amap_str(item.get("formatted_address"))
            comp = item.get("addressComponent") if isinstance(item.get("addressComponent"), dict) else {}
            province = _amap_str(comp.get("province"))
            city = _amap_str(comp.get("city"))
            district = _amap_str(comp.get("district"))
            township = _amap_str(comp.get("township"))
            nb = comp.get("neighborhood") if isinstance(comp.get("neighborhood"), dict) else {}
            neighborhood = _amap_str(nb.get("name"))
            st = comp.get("streetNumber") if isinstance(comp.get("streetNumber"), dict) else {}
            street = _amap_str(st.get("street"))

            city_val = city or province
            village_or_road = neighborhood or street or township
            name = neighborhood or township or street or district or city_val or province
            display_name = formatted or _dedup_join(
                [province, city_val, district, township, neighborhood or street]
            )
            anchors.append({
                "label": label,
                "km": km,
                "lat": round(lat, 5),
                "lon": round(lon, 5),
                "name": name,
                "display_name": display_name,
                "province": province,
                "city": city_val,
                "county": district,
                "village_or_road": village_or_road,
            })
    return anchors


def _reverse_geocode_tencent(
    targets: List[Tuple[str, float, float, float]],
    api_key: str,
    sk: str = "",
    timeout_s: int = 5,
) -> List[Dict[str, Any]]:
    """Reverse-geocode via Tencent Location Service WebService API (QPS-safe, optional SK sig)."""
    if not targets or not api_key or _is_endpoint_cooled_down(TENCENT_REGEO_URL):
        return []

    def _ref_title(ref: Dict[str, Any], key: str) -> str:
        node = ref.get(key)
        if isinstance(node, dict):
            return str(node.get("title") or "").strip()
        return ""

    def _fetch_one(idx: int, item: Tuple[str, float, float, float]) -> Dict[str, Any]:
        label, km, lat, lon = item
        g_lat, g_lon = _wgs84_to_gcj02(lat, lon)
        params: Dict[str, str] = {
            "get_poi": "0",
            "key": api_key,
            "location": f"{g_lat:.6f},{g_lon:.6f}",
        }
        if sk:
            raw_qs = "&".join(f"{k}={v}" for k, v in sorted(params.items()))
            params["sig"] = hashlib.md5(
                f"{TENCENT_REGEO_PATH}?{raw_qs}{sk}".encode("utf-8")
            ).hexdigest()

        url = f"{TENCENT_REGEO_URL}?{urllib.parse.urlencode(params)}"
        obj: Dict[str, Any] = {}
        t0 = time.monotonic()
        for attempt in range(2):
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=timeout_s) as r:
                obj = json.loads(r.read().decode("utf-8"))
            status = obj.get("status")
            if status == 120 and attempt == 0:
                # Personal free tier is 5 QPS; brief staggered retry avoids dropping points
                time.sleep(0.30 + 0.12 * (idx % 3))
                continue
            if status != 0:
                raise RuntimeError(f"tencent_status_{status}:{obj.get('message') or ''}")
            break

        _record_endpoint_success(TENCENT_REGEO_URL, time.monotonic() - t0)
        res = obj.get("result") if isinstance(obj.get("result"), dict) else {}
        comp = res.get("address_component") if isinstance(res.get("address_component"), dict) else {}
        ref = res.get("address_reference") if isinstance(res.get("address_reference"), dict) else {}
        fmt = res.get("formatted_addresses") if isinstance(res.get("formatted_addresses"), dict) else {}

        province = str(comp.get("province") or "").strip()
        city = str(comp.get("city") or "").strip()
        district = str(comp.get("district") or "").strip()
        street = str(comp.get("street") or "").strip()
        town = _ref_title(ref, "town")
        landmark = (
            _ref_title(ref, "landmark_l2")
            or _ref_title(ref, "famous_area")
            or _ref_title(ref, "landmark_l1")
        )
        recommend = str(fmt.get("recommend") or "").strip()
        rough = str(fmt.get("rough") or "").strip()
        address = str(res.get("address") or "").strip()

        city_val = city or province
        village_or_road = landmark or town or street
        name = landmark or town or street or district or city_val or province
        display_name = recommend or address or rough or _dedup_join(
            [province, city_val, district, town, landmark or street]
        )
        return {
            "label": label,
            "km": km,
            "lat": round(lat, 5),
            "lon": round(lon, 5),
            "name": name,
            "display_name": display_name,
            "province": province,
            "city": city_val,
            "county": district,
            "village_or_road": village_or_road,
        }

    # Probe target 0 first so invalid key / IP whitelist / sig failure trips cooldown in 1 call
    anchors_by_idx: Dict[int, Dict[str, Any]] = {}
    try:
        anchors_by_idx[0] = _fetch_one(0, targets[0])
    except Exception as e:
        err_str = str(e)
        is_quota_or_auth = any(
            f"tencent_status_{code}" in err_str for code in (121, 110, 111, 199)
        )
        _record_endpoint_failure(
            TENCENT_REGEO_URL, cooldown_s=3600.0 if is_quota_or_auth else 300.0
        )
        return [{"label": targets[0][0], "km": targets[0][1], "error": err_str}]

    if len(targets) > 1:
        ex = ThreadPoolExecutor(max_workers=min(3, len(targets) - 1))
        try:
            fut_to_idx = {
                ex.submit(_fetch_one, i, targets[i]): i
                for i in range(1, len(targets))
            }
            for fut in as_completed(fut_to_idx):
                i = fut_to_idx[fut]
                try:
                    anchors_by_idx[i] = fut.result()
                except Exception as e:
                    anchors_by_idx[i] = {
                        "label": targets[i][0],
                        "km": targets[i][1],
                        "error": str(e),
                    }
        finally:
            ex.shutdown(wait=False, cancel_futures=True)

    return [anchors_by_idx[i] for i in range(len(targets)) if i in anchors_by_idx]


def _reverse_geocode_bigdatacloud(
    targets: List[Tuple[str, float, float, float]], timeout_s: int = 5
) -> List[Dict[str, Any]]:
    """Fast concurrent Chinese reverse-geocode fallback (free, no API key)."""
    if _is_endpoint_cooled_down(BIGDATACLOUD_REVERSE_URL):
        return []

    def _fetch_one(item: Tuple[str, float, float, float]) -> Dict[str, Any]:
        label, km, lat, lon = item
        url = (
            f"{BIGDATACLOUD_REVERSE_URL}"
            f"?latitude={lat:.6f}&longitude={lon:.6f}&localityLanguage=zh"
        )
        t0 = time.monotonic()
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout_s) as r:
            obj = json.loads(r.read().decode("utf-8"))
        _record_endpoint_success(BIGDATACLOUD_REVERSE_URL, time.monotonic() - t0)
        province = str(obj.get("principalSubdivision") or "").strip()
        city = str(obj.get("city") or "").strip()
        locality = str(obj.get("locality") or "").strip()
        admin = ((obj.get("localityInfo") or {}).get("administrative") or [])
        county = locality
        village = ""
        for a in admin:
            if not isinstance(a, dict):
                continue
            lvl = int(a.get("adminLevel") or 0)
            name = str(a.get("name") or "").strip()
            if not name:
                continue
            if lvl == 6 and not county:
                county = name
            elif lvl >= 8 and not village:
                village = name
        display_name = _dedup_join([province, city, county, village], sep=" ")
        return {
            "label": label,
            "km": km,
            "lat": round(lat, 5),
            "lon": round(lon, 5),
            "name": county or city or province,
            "display_name": display_name,
            "province": province,
            "city": city or county,
            "county": county,
            "village_or_road": village or locality,
        }

    # Probe start point first so an unreachable host trips cooldown in <= 5s
    if not targets:
        return []
    anchors_by_idx: Dict[int, Dict[str, Any]] = {}
    try:
        anchors_by_idx[0] = _fetch_one(targets[0])
    except Exception as e:
        _record_endpoint_failure(BIGDATACLOUD_REVERSE_URL, cooldown_s=300.0)
        return [{"label": targets[0][0], "km": targets[0][1], "error": str(e)}]

    if len(targets) > 1:
        ex = ThreadPoolExecutor(max_workers=min(4, len(targets) - 1))
        try:
            fut_to_idx = {
                ex.submit(_fetch_one, targets[i]): i
                for i in range(1, len(targets))
            }
            for fut in as_completed(fut_to_idx):
                i = fut_to_idx[fut]
                try:
                    anchors_by_idx[i] = fut.result()
                except Exception as e:
                    anchors_by_idx[i] = {
                        "label": targets[i][0],
                        "km": targets[i][1],
                        "error": str(e),
                    }
        finally:
            ex.shutdown(wait=False, cancel_futures=True)

    return [anchors_by_idx[i] for i in range(len(targets)) if i in anchors_by_idx]


def _select_nominatim_targets(
    targets: List[Tuple[str, float, float, float]],
) -> Tuple[List[Tuple[str, float, float, float]], Optional[Tuple[str, float, float, float]]]:
    """Thin serial Nominatim queries (1 req/sec) from 7 points down to 2-3 key anchors.

    Returns (selected_targets, loop_end_alias). If start and end are within 1.5 km (loop),
    end is omitted from network calls and cloned from the resolved start anchor instead.
    """
    if len(targets) <= 3:
        return list(targets), None
    by_label = {t[0]: t for t in targets}
    start_pt = by_label.get("起点", targets[0])
    mid_pt = by_label.get("50%", targets[len(targets) // 2])
    end_pt = by_label.get("终点", targets[-1])

    selected: List[Tuple[str, float, float, float]] = [start_pt]
    loop_end_alias: Optional[Tuple[str, float, float, float]] = None

    start_to_end_m = haversine_m(start_pt[2], start_pt[3], end_pt[2], end_pt[3])
    if start_to_end_m >= 1500.0:
        if (
            mid_pt is not start_pt
            and mid_pt is not end_pt
            and haversine_m(start_pt[2], start_pt[3], mid_pt[2], mid_pt[3]) >= 1500.0
            and haversine_m(end_pt[2], end_pt[3], mid_pt[2], mid_pt[3]) >= 1500.0
        ):
            selected.append(mid_pt)
        selected.append(end_pt)
    else:
        if mid_pt is not start_pt:
            selected.append(mid_pt)
        if end_pt is not start_pt:
            loop_end_alias = end_pt
    return selected, loop_end_alias


def enrich_with_nominatim(track: Dict[str, Any], cache_dir: str) -> Dict[str, Any]:
    """Reverse-geocode start, quarter points, peaks, and end to real place anchors.

    Inside China coverage, prioritizes configured domestic native APIs (Amap WebService
    batch regeo and/or Tencent Location Service WebService regeo, controlled via
    AMAP_WEB_KEY, TENCENT_MAP_KEY, and TRAIL_GEOCODE_PROVIDER=auto|amap|tencent|nominatim)
    with WGS-84 -> GCJ-02 conversion, then falls back to BigDataCloud / Nominatim.
    Overseas routes skip domestic providers and use thinned Nominatim (2-3 key anchors)
    -> BigDataCloud directly.
    """
    xs = track["resampled"]["xs"]
    r_lats = track["resampled"]["lats"]
    r_lons = track["resampled"]["lons"]
    if not xs or not r_lats or not r_lons:
        return {"valid": False, "provider": "none", "anchors": []}

    targets: List[Tuple[str, float, float, float]] = []
    for frac, label in [(0.0, "起点"), (0.25, "25%"), (0.5, "50%"), (0.75, "75%"), (1.0, "终点")]:
        idx = min(len(xs) - 1, int(round(frac * (len(xs) - 1))))
        targets.append((label, round(xs[idx] / 1000.0, 2), r_lats[idx], r_lons[idx]))
    top_peaks = sorted(track["peaks"], key=lambda p: -p["ele_m"])[:2]
    for k, pk in enumerate(top_peaks, 1):
        targets.append((f"高峰{k}", pk["km"], pk["lat"], pk["lon"]))

    status = get_reverse_geocode_status()
    domestic_order: List[str] = status["domestic_order"]
    pref: str = status["preferred"]
    china_pts = sum(1 for _, _, la, lo in targets if not _is_out_of_china(float(la), float(lo)))
    is_china_route = china_pts >= max(1, (len(targets) + 1) // 2)

    def _domestic_ready(prov: str) -> bool:
        if prov == "amap":
            return not _is_endpoint_cooled_down(AMAP_REGEO_URL)
        if prov == "tencent":
            return not _is_endpoint_cooled_down(TENCENT_REGEO_URL)
        return False

    cache_key = _hash_key("nom_v1", f"{track['file_name']}_{r_lats[0]:.4f}_{r_lons[-1]:.4f}")
    cached = _cache_read(cache_dir, cache_key)
    if cached is not None and cached.get("valid"):
        cached_provider = str(cached.get("provider") or "")
        should_upgrade = False
        if is_china_route and domestic_order:
            if (
                pref in {"amap", "tencent"}
                and pref in domestic_order
                and cached_provider != pref
                and _domestic_ready(pref)
            ):
                should_upgrade = True
            elif (
                pref == "auto"
                and cached_provider == "bigdatacloud"
                and any(_domestic_ready(p) for p in domestic_order)
            ):
                should_upgrade = True
        if not should_upgrade:
            return cached

    anchors: List[Dict[str, Any]] = []
    provider_used = "nominatim"
    valid = False
    fallback_reasons: List[str] = []

    if is_china_route and domestic_order:
        amap_key = os.environ.get("AMAP_WEB_KEY", "").strip()
        amap_secret = os.environ.get("AMAP_WEB_SECRET", "").strip()
        tencent_key = os.environ.get("TENCENT_MAP_KEY", "").strip()
        tencent_sk = os.environ.get("TENCENT_MAP_SK", "").strip()

        for prov in domestic_order:
            if prov == "amap" and amap_key:
                cand = _reverse_geocode_amap(targets, amap_key, secret=amap_secret, timeout_s=5)
                if any(bool(a.get("display_name")) for a in cand):
                    anchors = cand
                    provider_used = "amap"
                    valid = True
                    break
                err0 = next((str(a.get("error")) for a in cand if a.get("error")), "empty")
                fallback_reasons.append(f"amap:{err0}")
            elif prov == "tencent" and tencent_key:
                cand = _reverse_geocode_tencent(targets, tencent_key, sk=tencent_sk, timeout_s=5)
                if any(bool(a.get("display_name")) for a in cand):
                    anchors = cand
                    provider_used = "tencent"
                    valid = True
                    break
                err0 = next((str(a.get("error")) for a in cand if a.get("error")), "cooldown_or_empty")
                fallback_reasons.append(f"tencent:{err0}")

    # When a domestic China provider was configured & failed (e.g. Tencent daily quota 121)
    # and no geo proxy is configured, try fast BigDataCloud BEFORE overseas Nominatim so
    # Mainland China servers don't burn 10s hitting blocked nominatim.openstreetmap.org.
    prefer_bdc_first = (
        not valid
        and is_china_route
        and bool(fallback_reasons)
        and not _get_geo_proxy_base()
        and pref != "nominatim"
    )
    if prefer_bdc_first:
        bdc_anchors = _reverse_geocode_bigdatacloud(targets, timeout_s=5)
        if any(bool(a.get("display_name")) for a in bdc_anchors):
            anchors = bdc_anchors
            valid = True
            provider_used = "bigdatacloud"

    nom_base_url = _resolve_nominatim_reverse_url()
    nom_health_key = (
        NOMINATIM_REVERSE_HOST if nom_base_url == NOMINATIM_REVERSE_URL else nom_base_url
    )
    if not valid and not _is_endpoint_cooled_down(nom_health_key):
        provider_used = "nominatim"
        consecutive_failures = 0
        nom_targets, loop_end_alias = _select_nominatim_targets(targets)
        for idx, (label, km, lat, lon) in enumerate(nom_targets):
            url = (
                f"{nom_base_url}?format=jsonv2"
                f"&lat={lat:.6f}&lon={lon:.6f}&zoom=14&accept-language=zh-CN"
            )
            t0 = time.monotonic()
            try:
                req = urllib.request.Request(url, headers=_build_request_headers(url))
                with urllib.request.urlopen(req, timeout=5) as r:
                    obj = json.loads(r.read().decode("utf-8"))
                    addr = obj.get("address") or {}
                    anchors.append({
                        "label": label,
                        "km": km,
                        "lat": round(lat, 5),
                        "lon": round(lon, 5),
                        "name": obj.get("name") or "",
                        "display_name": obj.get("display_name") or "",
                        "province": addr.get("state") or addr.get("province") or "",
                        "city": addr.get("city") or addr.get("state_district") or addr.get("county") or "",
                        "county": addr.get("county") or addr.get("town") or addr.get("suburb") or "",
                        "village_or_road": (
                            addr.get("village")
                            or addr.get("hamlet")
                            or addr.get("road")
                            or addr.get("natural")
                            or ""
                        ),
                    })
                _record_endpoint_success(nom_health_key, time.monotonic() - t0)
                consecutive_failures = 0
                if idx + 1 < len(nom_targets):
                    time.sleep(1.05)  # Respect Nominatim 1 req/sec policy
            except Exception as e:
                anchors.append({"label": label, "km": km, "error": str(e)})
                consecutive_failures += 1
                if consecutive_failures >= 2:
                    _record_endpoint_failure(nom_health_key, cooldown_s=600.0)
                    break
        if loop_end_alias is not None and anchors and anchors[0].get("display_name"):
            end_label, end_km, end_lat, end_lon = loop_end_alias
            cloned = dict(anchors[0])
            cloned.update({
                "label": end_label,
                "km": end_km,
                "lat": round(end_lat, 5),
                "lon": round(end_lon, 5),
            })
            anchors.append(cloned)
        valid = any(bool(a.get("display_name")) for a in anchors)

    if not valid and not prefer_bdc_first:
        bdc_anchors = _reverse_geocode_bigdatacloud(targets, timeout_s=5)
        if any(bool(a.get("display_name")) for a in bdc_anchors):
            anchors = bdc_anchors
            valid = True
            provider_used = "bigdatacloud"

    result: Dict[str, Any] = {"valid": valid, "provider": provider_used, "anchors": anchors}
    if fallback_reasons:
        result["fallback_reason"] = "; ".join(fallback_reasons)
    if valid:
        _cache_write(cache_dir, cache_key, result)
    return result


# ---------------------------------------------------------------------------
# Layer 4b: Level-1 Segmented Web Corroboration Store
# ---------------------------------------------------------------------------

def load_web_evidence(evidence_dir: str, file_name: str) -> Dict[str, Any]:
    """Load pre-retrieved Level-1 web corroboration JSON keyed by track stem."""
    if not evidence_dir or not os.path.isdir(evidence_dir):
        return {"valid": False, "reason": "no_web_evidence_dir", "items": [], "segment_notes": {}}
    stem = os.path.splitext(os.path.basename(file_name))[0]
    path = os.path.join(evidence_dir, f"{stem}.json")
    if not os.path.exists(path):
        return {"valid": False, "reason": "no_web_evidence_file", "items": [], "segment_notes": {}}
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    data["valid"] = True
    return data
