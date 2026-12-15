"""Deterministic Gatekeeper and L2 geometric fingerprint cache for on-demand L1 LLM extraction."""

from __future__ import annotations

import hashlib
import json
import math
import time
from pathlib import Path
from typing import Any, Dict, List, Optional


DEFAULT_L2_TTL_DAYS = 30
L1_CACHE_VERSION = "v2"


def select_disputed_zones(eval_res: Dict[str, Any], max_zones: int = 8) -> List[Dict[str, Any]]:
    """Select risk zones with genuine open-geo blind spots that need L1 web corroboration.

    Follows docs/report-detail-script-vs-llm-architecture.md Section 3.1:
    - Skip zones with qualified recent-3y L3 GPS discount (unless coupled_danger).
    - Skip zones with clear OSM network (>=75%), low hazard (<5.0), and no coupled_danger.
    - Trigger A (osm_sparse_no_l3): OSM match < 60% and recent_3y == 0.
    - Trigger B (high_hazard_unverified): (hazard >= 5.0 or coupled) and no recent-3y discount.
    - Sort by (coupled, hazard, -min_osm_pct) descending and cap at max_zones.
    """
    disputed: List[Dict[str, Any]] = []
    for z in eval_res.get("risk_zone_cards") or []:
        min_osm_pct = round((z.get("min_osm_match") or 0.0) * 100.0, 1)
        recent_3y = int(z.get("max_recent_3y_distinct", 0) or 0)
        has_recent_discount = (z.get("max_trace_discount") or 0.0) > 0
        hazard = float(z.get("max_hazard", 0.0) or 0.0)
        coupled = bool(z.get("coupled_danger"))

        # Rule 1: qualified recent-3y human GPS traces (>=2 tracks, >=35% cov) -> skip unless coupled
        if has_recent_discount and not coupled:
            continue

        # Rule 2: clear OSM network (>=75%) + low hazard (<5.0) + not coupled -> skip
        if min_osm_pct >= 75.0 and hazard < 5.0 and not coupled:
            continue

        reason: Optional[str] = None
        if min_osm_pct < 60.0 and recent_3y == 0:
            reason = "osm_sparse_no_l3"
        elif (hazard >= 5.0 or coupled) and not has_recent_discount:
            reason = "high_hazard_unverified"

        if reason:
            disputed.append({
                "zone_id": f"zone-{z['zone_id']}",
                "raw_zone_id": z["zone_id"],
                "start_km": z["start_km"],
                "end_km": z["end_km"],
                "hazard": hazard,
                "min_osm_pct": min_osm_pct,
                "recent_3y": recent_3y,
                "coupled": coupled,
                "gap_reason": reason,
                "anchor_title": z.get("anchor_title", ""),
                "max_fwd_grade": float(z.get("max_fwd_grade", 0.0) or 0.0),
                "cliff_events": (z.get("cliff_events") or [])[:2],
            })

    disputed.sort(key=lambda x: (x["coupled"], x["hazard"], -x["min_osm_pct"]), reverse=True)
    return disputed[:max_zones]


def _grid_1km(lat: float, lon: float) -> str:
    """Quantize a coordinate to an approximate 1 km grid cell."""
    lat_cell = round(lat, 2)
    cos_lat = max(0.2, math.cos(math.radians(lat)))
    lon_step = 0.01 / cos_lat
    lon_cell = round(round(lon / lon_step) * lon_step, 3)
    return f"{lat_cell:.2f},{lon_cell:.3f}"


def compute_route_fingerprint(track: Dict[str, Any]) -> str:
    """Compute a filename-independent geometric route fingerprint for L2 caching.

    Format: sha256(start_1km | 25%_1km | 50%_1km | 75%_1km | end_1km | rounded_km)
    """
    resampled = track.get("resampled") or {}
    lats = resampled.get("lats") or []
    lons = resampled.get("lons") or []
    total_km = int(round(float((track.get("summary") or {}).get("total_km", 0.0) or 0.0)))

    if lats and lons and len(lats) == len(lons):
        n = len(lats)
        indices = [0, n // 4, n // 2, (3 * n) // 4, n - 1]
        cells = [_grid_1km(float(lats[i]), float(lons[i])) for i in indices]
    else:
        bbox = (track.get("summary") or {}).get("bbox") or {}
        cells = [
            f"{bbox.get('min_lat', 0)}:{bbox.get('min_lon', 0)}",
            f"{bbox.get('max_lat', 0)}:{bbox.get('max_lon', 0)}",
        ]

    raw = "|".join(cells + [str(total_km)])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


from .storage_codec import read_json_auto, resolve_json_path, write_json_gz


def _cache_dir_path(cache_dir: str) -> Path:
    return Path(cache_dir) / "l2-llm-cache"


def _cache_path(cache_dir: str, fingerprint: str) -> Path:
    return _cache_dir_path(cache_dir) / f"{L1_CACHE_VERSION}_{fingerprint}.json.gz"


def load_l2_cache(
    cache_dir: str,
    fingerprint: str,
    ttl_days: int = DEFAULT_L2_TTL_DAYS,
) -> Optional[Dict[str, Any]]:
    """Load cached L1 LLM extraction payload if present and within TTL."""
    if not cache_dir or not fingerprint:
        return None
    path = resolve_json_path(_cache_dir_path(cache_dir), f"{L1_CACHE_VERSION}_{fingerprint}")
    if path is None:
        return None
    try:
        data = read_json_auto(path)
        cached_at = float(data.get("_cached_at", 0.0) or 0.0)
        if ttl_days > 0 and (time.time() - cached_at) > ttl_days * 86400:
            return None
        payload = data.get("payload")
        if isinstance(payload, dict) and payload.get("valid"):
            return payload
    except Exception:
        return None
    return None


def save_l2_cache(cache_dir: str, fingerprint: str, payload: Dict[str, Any]) -> Optional[Path]:
    """Persist validated L1 LLM extraction payload to compressed L2 geometric fingerprint cache."""
    if not cache_dir or not fingerprint or not isinstance(payload, dict):
        return None
    path = _cache_path(cache_dir, fingerprint)
    envelope = {
        "_cached_at": time.time(),
        "schema_version": L1_CACHE_VERSION,
        "fingerprint": fingerprint,
        "payload": payload,
    }
    return write_json_gz(path, envelope)
