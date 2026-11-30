"""External open geospatial adapters with local disk cache (DEM, OSM, Nominatim, Web Evidence)."""

import hashlib
import json
import math
import os
import statistics
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Tuple

from config import EngineConfig
from gpx_parser import haversine_m


USER_AGENT = "TrackRiskMVP/0.1 (outdoor route risk research prototype)"
OVERPASS_MIRRORS = [
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]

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
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return None


def _cache_write(cache_dir: str, key: str, data: Any) -> None:
    os.makedirs(cache_dir, exist_ok=True)
    path = os.path.join(cache_dir, f"{key}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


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
    url = f"https://api.open-meteo.com/v1/elevation?latitude={lat_str}&longitude={lon_str}"
    last_err = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=20) as r:
                obj = json.loads(r.read().decode("utf-8"))
                return obj.get("elevation", [])
        except Exception as e:
            last_err = e
            time.sleep(0.8 * (attempt + 1))
    raise RuntimeError(f"Open-Meteo elevation batch failed: {last_err}")


def _aggregate_dem_by_segment(samples: List[Dict[str, Any]], segments: List[Dict[str, Any]]) -> Dict[int, Dict[str, Any]]:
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

    # Pick centerline sample indices
    stride_m = max(cfg.dem_sample_step_m, total_m / max(1, cfg.dem_max_center_samples))
    step_idx = max(1, int(round(stride_m / cfg.resample_step_m)))
    idxs = list(range(0, len(xs), step_idx))
    if idxs[-1] != len(xs) - 1:
        idxs.append(len(xs) - 1)

    cache_key = _hash_key("dem_v1", f"{track['file_name']}_{len(idxs)}_{cfg.dem_cross_offset_m}_{r_lats[0]:.5f}_{r_lons[-1]:.5f}")
    cached = _cache_read(cache_dir, cache_key)
    if cached is not None and cached.get("valid"):
        # Re-aggregate dynamically against current segment boundaries (e.g., 2km vs 5km)
        cached["by_segment"] = _aggregate_dem_by_segment(cached.get("samples", []), track["segments"])
        return cached

    # Build triplets (center, left +60m, right -60m)
    query_lats: List[float] = []
    query_lons: List[float] = []
    offset_m = cfg.dem_cross_offset_m
    sample_meta = []

    for pos, i in enumerate(idxs):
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
            # Perpendicular unit vector * offset_m
            nx_m = (-dy_m / norm) * offset_m
            ny_m = (dx_m / norm) * offset_m

        dlat = ny_m / 111320.0
        dlon = nx_m / (111320.0 * cos_lat)
        query_lats.extend([lat0, lat0 + dlat, lat0 - dlat])
        query_lons.extend([lon0, lon0 + dlon, lon0 - dlon])
        sample_meta.append((xs[i] / 1000.0, r_eles[i], lat0, lon0))

    # Batch query (90 points = 30 triplets per call)
    all_elevs: List[Optional[float]] = []
    batch_size = 90
    api_ok = True
    err_msg = None
    try:
        for b in range(0, len(query_lats), batch_size):
            vals = _fetch_open_meteo_batch(query_lats[b : b + batch_size], query_lons[b : b + batch_size])
            all_elevs.extend(vals)
            time.sleep(0.15)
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
    for k, (km, gpx_e, lat0, lon0) in enumerate(sample_meta):
        ec, el, er = all_elevs[3 * k], all_elevs[3 * k + 1], all_elevs[3 * k + 2]
        if ec is None or el is None or er is None:
            continue
        # Cross-slope = max local perpendicular gradient around trail centerline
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

    # Compute DEM along-track slope between consecutive samples & combine into 2D terrain slope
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
# Layer 3: OpenStreetMap Spatial Road/Trail, Waterway & Peak/Place Anchors
# ---------------------------------------------------------------------------

def _point_to_seg_dist_sq(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    dx, dy = x2 - x1, y2 - y1
    if dx == 0.0 and dy == 0.0:
        return (px - x1) ** 2 + (py - y1) ** 2
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)))
    cx, cy = x1 + t * dx, y1 + t * dy
    return (px - cx) ** 2 + (py - cy) ** 2


def _query_overpass(query: str) -> Tuple[Optional[Dict[str, Any]], str]:
    data = urllib.parse.urlencode({"data": query}).encode("utf-8")
    errors = []
    for mirror in OVERPASS_MIRRORS:
        try:
            req = urllib.request.Request(mirror, data=data, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=35) as r:
                return json.loads(r.read().decode("utf-8")), mirror
        except Exception as e:
            errors.append(f"{mirror}: {e}")
    return None, "; ".join(errors)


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

    if raw_osm is None:
        bbox_str = f"{s_lat:.5f},{w_lon:.5f},{n_lat:.5f},{e_lon:.5f}"
        query = (
            f"[out:json][timeout:25];("
            f'way["highway"]({bbox_str});'
            f'way["waterway"~"river|stream|canal"]({bbox_str});'
            f'node["natural"~"peak|saddle|cliff|pass"]({bbox_str});'
            f'node["place"~"village|hamlet|town|suburb|locality"]({bbox_str});'
            f'node["tourism"~"viewpoint|alpine_hut|camp_site|attraction"]({bbox_str});'
            f");out geom;"
        )
        raw_osm, mirror_used = _query_overpass(query)
        if raw_osm is None:
            return {"valid": False, "reason": mirror_used, "by_segment": {}, "summary": {}}
        _cache_write(cache_dir, cache_key, raw_osm)

    # Local flat-earth projection centered at track midpoint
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

    # Build spatial grid index (cell size 200m) for fast segment distance lookup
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

    # Estimate bbox area in km^2 and OSM density
    width_km = max(1.0, (e_lon - w_lon) * 111.32 * cos0)
    height_km = max(1.0, (n_lat - s_lat) * 111.32)
    bbox_area_km2 = width_km * height_km
    ways_per_km2 = len(ways_hw) / bbox_area_km2
    osm_is_sparse = ways_per_km2 < cfg.osm_sparse_ways_per_km2

    # Evaluate resampled track every 50m (every 2nd 25m point) against OSM ways & waterways
    xs = track["resampled"]["xs"]
    r_lats = track["resampled"]["lats"]
    r_lons = track["resampled"]["lons"]
    match_r2 = cfg.osm_match_radius_m ** 2
    water_r2 = cfg.osm_waterway_radius_m ** 2

    point_evals = []
    for i in range(0, len(xs), 2):
        px, py = to_xy(r_lats[i], r_lons[i])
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
            "cat": matched_cat,
            "way_name": best_name if matched_cat != "off_osm" else "",
            "water_ids": near_water_ids,
        })

    # Compute drivable road bailout distance on ~1km samples (fast even with thousands of drivable segs)
    def min_drivable_km(px: float, py: float) -> Optional[float]:
        if not drivable_segs:
            return None
        best = float("inf")
        for x1, y1, x2, y2 in drivable_segs:
            d2 = _point_to_seg_dist_sq(px, py, x1, y1, x2, y2)
            if d2 < best:
                best = d2
        return math.sqrt(best) / 1000.0

    # Anchor OSM POIs (peaks, villages, attractions) to nearest km on the track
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

    # Aggregate by segment
    by_segment: Dict[int, Dict[str, Any]] = {}
    all_bailouts = []
    for seg in track["segments"]:
        evs = [e for e in point_evals if seg["start_km"] <= e["km"] <= seg["end_km"]]
        if not evs:
            continue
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
        # Bailout check at 3 representative points per segment (start/mid/end)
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

    overall_match = sum(1 for e in point_evals if e["cat"] != "off_osm") / max(1, len(point_evals))
    return {
        "valid": True,
        "mirror_used": mirror_used,
        "summary": {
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
        },
        "by_segment": by_segment,
    }


# ---------------------------------------------------------------------------
# Layer 3b: OpenStreetMap Public GPS Traces (Level-3 Real Human Historical GPS!)
# ---------------------------------------------------------------------------

def _fetch_osm_trace_tile(s_lat: float, w_lon: float, n_lat: float, e_lon: float, max_pages: int) -> List[Dict[str, Any]]:
    """Fetch public human-recorded GPS trace segments from OSM v0.6 trackpoints API."""
    traces: List[Dict[str, Any]] = []
    bbox = f"{w_lon:.5f},{s_lat:.5f},{e_lon:.5f},{n_lat:.5f}"
    for page in range(max_pages):
        url = f"https://api.openstreetmap.org/api/0.6/trackpoints?bbox={bbox}&page={page}"
        raw = None
        for attempt in range(2):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(req, timeout=20) as r:
                    raw = r.read()
                break
            except Exception:
                time.sleep(0.7 * (attempt + 1))
        if not raw:
            break
        try:
            root = ET.fromstring(raw)
        except Exception:
            break

        page_pts = 0
        for trk_idx, trk in enumerate(el for el in root if el.tag.endswith("trk")):
            trk_name = ""
            for ch in trk:
                if ch.tag.endswith("name") and ch.text:
                    trk_name = ch.text.strip()
            for seg_idx, seg in enumerate(ch for ch in trk if ch.tag.endswith("trkseg")):
                pts = []
                years = set()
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
                                years.add(yr)
                            except ValueError:
                                pass
                    pts.append((lat, lon, yr))
                    page_pts += 1
                if len(pts) < 3:
                    continue
                # Split anonymous stitched segments whenever consecutive points jump > 350m
                sub_start = 0
                sub_id = 0
                for k in range(1, len(pts)):
                    d = haversine_m(pts[k - 1][0], pts[k - 1][1], pts[k][0], pts[k][1])
                    if d > 350.0:
                        chunk = pts[sub_start:k]
                        if len(chunk) >= 3:
                            c_yrs = sorted({p[2] for p in chunk if p[2] is not None})
                            traces.append({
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
                    traces.append({
                        "id": f"p{page}_t{trk_idx}_s{seg_idx}_c{sub_id}",
                        "name": trk_name,
                        "years": c_yrs,
                        "pts": [[round(p[0], 6), round(p[1], 6), p[2]] for p in tail],
                    })

        if page_pts < 4950:
            break
        time.sleep(0.2)
    return traces


def enrich_with_osm_traces(track: Dict[str, Any], cfg: EngineConfig, cache_dir: str) -> Dict[str, Any]:
    """Spatially match user's track against real historical human GPS traces from OSM Public Traces API."""
    bb = track["summary"]["bbox"]
    pad = 0.006
    s_lat = bb["min_lat"] - pad
    n_lat = bb["max_lat"] + pad
    w_lon = bb["min_lon"] - pad
    e_lon = bb["max_lon"] + pad
    tile_deg = min(0.24, cfg.osm_trace_tile_deg)

    # Tile the bbox so every API call respects OSM's 0.25x0.25 deg limit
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

    cache_key = _hash_key(
        "osm_traces_v1",
        f"{s_lat:.4f}_{w_lon:.4f}_{n_lat:.4f}_{e_lon:.4f}_p{cfg.osm_trace_max_pages_per_tile}",
    )
    cached_raw = _cache_read(cache_dir, cache_key)
    if cached_raw is None:
        all_traces: List[Dict[str, Any]] = []
        tile_idx = 0
        for la0, la1 in lat_edges:
            for lo0, lo1 in lon_edges:
                t_list = _fetch_osm_trace_tile(la0, lo0, la1, lo1, cfg.osm_trace_max_pages_per_tile)
                for tr in t_list:
                    tr["id"] = f"tile{tile_idx}_{tr['id']}"
                    all_traces.append(tr)
                tile_idx += 1
        cached_raw = {"tile_count": tile_idx, "traces": all_traces}
        _cache_write(cache_dir, cache_key, cached_raw)

    traces = cached_raw.get("traces", [])
    lat0 = (bb["min_lat"] + bb["max_lat"]) / 2.0
    lon0 = (bb["min_lon"] + bb["max_lon"]) / 2.0
    cos0 = math.cos(math.radians(lat0))

    def to_xy(lat: float, lon: float) -> Tuple[float, float]:
        return (lon - lon0) * 111320.0 * cos0, (lat - lat0) * 111320.0

    # Grid index trace segments (CELL = 100m) for fast exact distance lookup.
    # Strictly separate identifiable individual tracks (have name or valid >=2005 timestamp)
    # from OSM's privacy-stripped anonymous point clouds so fragmented anonymous chunks NEVER inflate track counts!
    CELL = 100.0
    grid: Dict[Tuple[int, int], List[Tuple[float, float, float, float, str, Optional[int], bool, bool]]] = {}
    total_raw_pts = 0
    trace_years_map: Dict[str, Optional[int]] = {}
    for tr in traces:
        raw_id = tr["id"]  # format: tile{t}_p{page}_t{trk}_s{seg}_c{sub}
        parts = raw_id.split("_")
        pts = tr["pts"]
        total_raw_pts += len(pts)
        valid_yrs = [y for y in (tr.get("years") or []) if 2005 <= y <= 2030]
        max_yr = max(valid_yrs) if valid_yrs else None
        raw_name = (tr.get("name") or "").strip()
        # Deduplicate informative GPX filenames split across OSM 5000-point page boundaries
        has_specific_name = any(ch.isalnum() for ch in raw_name.replace(".gpx", ""))
        if has_specific_name and max_yr is not None:
            parent_trk_id = f"file_{raw_name}_{max_yr}"
        else:
            parent_trk_id = "_".join(parts[:3]) if len(parts) >= 3 else raw_id
        is_identifiable = bool(raw_name or valid_yrs)
        is_recent_3y = (max_yr is not None and max_yr >= cfg.osm_trace_recent_min_year)
        if is_identifiable:
            prev_yr = trace_years_map.get(parent_trk_id)
            if max_yr is not None and (prev_yr is None or max_yr > prev_yr):
                trace_years_map[parent_trk_id] = max_yr
            elif parent_trk_id not in trace_years_map:
                trace_years_map[parent_trk_id] = None
        xy_pts = [(to_xy(p[0], p[1]), (p[2] if (p[2] is not None and 2005 <= p[2] <= 2030) else None)) for p in pts]
        for ((x1, y1), y1_yr), ((x2, y2), y2_yr) in zip(xy_pts, xy_pts[1:]):
            seg_yr = y2_yr or y1_yr or max_yr
            seg_recent = (seg_yr is not None and seg_yr >= cfg.osm_trace_recent_min_year) or is_recent_3y
            min_cx = int(math.floor(min(x1, x2) / CELL))
            max_cx = int(math.floor(max(x1, x2) / CELL))
            min_cy = int(math.floor(min(y1, y2) / CELL))
            max_cy = int(math.floor(max(y1, y2) / CELL))
            for cx in range(min_cx, max_cx + 1):
                for cy in range(min_cy, max_cy + 1):
                    grid.setdefault((cx, cy), []).append((x1, y1, x2, y2, parent_trk_id, seg_yr, is_identifiable, seg_recent))

    xs = track["resampled"]["xs"]
    r_lats = track["resampled"]["lats"]
    r_lons = track["resampled"]["lons"]
    r2 = cfg.osm_trace_radius_m ** 2

    # Evaluate every 50m along user's track
    sample_hits = []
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
        sample_hits.append({
            "km": xs[i] / 1000.0,
            "id_trks": matched_id_trks,
            "recent_trks": matched_recent_trks,
            "any_hit": bool(matched_id_trks) or matched_anon,
            "recent_hit": bool(matched_recent_trks),
            "anon_hit": matched_anon,
            "max_yr": max(matched_yrs) if matched_yrs else None,
        })

    by_segment: Dict[int, Dict[str, Any]] = {}
    all_matched_tids = set()
    all_matched_recent_tids = set()
    all_matched_yrs = []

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

        # Distinct identifiable tracks meaningfully overlapping this segment (>=3 samples ~ >=150m)
        meaningful_tids = {tid for tid, cnt in tid_counts.items() if cnt >= 3}
        continuous_tids = {tid for tid, cnt in tid_counts.items() if cnt >= max(4, int(0.60 * n))}
        # Strictly <= 3 years recent overlapping tracks & continuous passes
        recent_3y_tids = {tid for tid, cnt in recent_tid_counts.items() if cnt >= 3}
        recent_3y_cont_tids = {tid for tid, cnt in recent_tid_counts.items() if cnt >= max(4, int(0.60 * n))}

        all_matched_tids.update(meaningful_tids)
        all_matched_recent_tids.update(recent_3y_tids)
        all_matched_yrs.extend(seg_yrs)

        by_segment[seg["seg_idx"]] = {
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

    overall_cov = sum(1 for h in sample_hits if h["any_hit"]) / max(1, len(sample_hits))
    overall_rec_cov = sum(1 for h in sample_hits if h["recent_hit"]) / max(1, len(sample_hits))
    return {
        "valid": True,
        "provider": "OpenStreetMap Public GPS Traces API v0.6",
        "summary": {
            "tiles_queried": cached_raw.get("tile_count", 1),
            "raw_trace_segments_fetched": len(traces),
            "raw_trace_points_fetched": total_raw_pts,
            "overall_trace_coverage_ratio": round(overall_cov, 3),
            "overall_trace_coverage_pct": round(overall_cov * 100.0, 1),
            "overall_recent_3y_coverage_pct": round(overall_rec_cov * 100.0, 1),
            "matched_distinct_traces": len(all_matched_tids),
            "matched_recent_3y_traces": len(all_matched_recent_tids),
            "latest_verified_year": max(all_matched_yrs) if all_matched_yrs else None,
            "has_anonymous_point_cloud": any(v.get("has_anonymous_point_cloud") for v in by_segment.values()),
        },
        "by_segment": by_segment,
    }


# ---------------------------------------------------------------------------
# Layer 4a: Nominatim Coordinate Reverse Geocoding (Zero Filename Guessing!)
# ---------------------------------------------------------------------------

def enrich_with_nominatim(track: Dict[str, Any], cache_dir: str) -> Dict[str, Any]:
    """Reverse-geocode start, quarter points, peaks, and end to real Chinese place anchors."""
    xs = track["resampled"]["xs"]
    r_lats = track["resampled"]["lats"]
    r_lons = track["resampled"]["lons"]
    total_m = xs[-1]

    targets: List[Tuple[str, float, float, float]] = []
    for frac, label in [(0.0, "起点"), (0.25, "25%"), (0.5, "50%"), (0.75, "75%"), (1.0, "终点")]:
        idx = min(len(xs) - 1, int(round(frac * (len(xs) - 1))))
        targets.append((label, round(xs[idx] / 1000.0, 2), r_lats[idx], r_lons[idx]))
    # Also add top 2 highest peaks
    top_peaks = sorted(track["peaks"], key=lambda p: -p["ele_m"])[:2]
    for k, pk in enumerate(top_peaks, 1):
        targets.append((f"高峰{k}", pk["km"], pk["lat"], pk["lon"]))

    cache_key = _hash_key("nom_v1", f"{track['file_name']}_{r_lats[0]:.4f}_{r_lons[-1]:.4f}")
    cached = _cache_read(cache_dir, cache_key)
    if cached is not None:
        return cached

    anchors = []
    for label, km, lat, lon in targets:
        url = (
            f"https://nominatim.openstreetmap.org/reverse?format=jsonv2"
            f"&lat={lat:.6f}&lon={lon:.6f}&zoom=14&accept-language=zh-CN"
        )
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=15) as r:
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
                    "village_or_road": addr.get("village") or addr.get("hamlet") or addr.get("road") or addr.get("natural") or "",
                })
            time.sleep(1.05)  # Respect Nominatim 1 req/sec policy
        except Exception as e:
            anchors.append({"label": label, "km": km, "error": str(e)})

    result = {"valid": any("display_name" in a for a in anchors), "anchors": anchors}
    _cache_write(cache_dir, cache_key, result)
    return result


# ---------------------------------------------------------------------------
# Layer 4b: Level-1 Segmented Web Corroboration Store
# ---------------------------------------------------------------------------

def load_web_evidence(evidence_dir: str, file_name: str) -> Dict[str, Any]:
    """Load pre-retrieved Level-1 web corroboration JSON keyed by track stem."""
    stem = os.path.splitext(file_name)[0]
    path = os.path.join(evidence_dir, f"{stem}.json")
    if not os.path.exists(path):
        return {"valid": False, "reason": "no_web_evidence_file", "items": [], "segment_notes": {}}
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    data["valid"] = True
    return data
