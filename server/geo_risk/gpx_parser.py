"""Pure-Python GPX/KML parser, provenance auditor, and forward-cliff geometry analyzer."""

from __future__ import annotations

import bisect
import datetime
import hashlib
import math
import os
import re
import statistics
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .config import EngineConfig


EARTH_R = 6371000.0
MAX_PROFILE_POINTS = 180


def _format_fixed_half_up(value: float, decimals: int) -> str:
    """Deterministic round-half-away-from-zero formatter matching JS Math.floor(|v|*scale+0.5)."""
    scale = 10 ** decimals
    scaled = int(math.floor(abs(value) * scale + 0.5))
    if scaled == 0:
        return "0." + ("0" * decimals) if decimals > 0 else "0"
    sign = "-" if value < 0 else ""
    whole = scaled // scale
    if decimals <= 0:
        return f"{sign}{whole}"
    frac = str(scaled % scale).zfill(decimals)
    return f"{sign}{whole}.{frac}"


def compute_canonical_track_md5(points: Sequence[Any]) -> str:
    """Compute canonical 32-char lowercase MD5 hex digest over track geometry (lat, lon, ele).

    Produces identical digests across raw GPX/KML XML, compact_route/1.0 JSON, and frontend TS:
    - Filters invalid/out-of-range coordinates
    - Formats lat/lon to 6 decimals (~0.11m) and ele to 1 decimal using deterministic half-up rounding
    - Collapses strictly identical consecutive formatted points (matching lossless client cleaner)
    """
    hasher = hashlib.md5()
    hasher.update(b"ttg-track-v1")
    prev_line: Optional[str] = None
    for item in points:
        lat_raw: Any = None
        lon_raw: Any = None
        ele_raw: Any = None
        if isinstance(item, dict):
            lat_raw = item.get("lat")
            if lat_raw is None:
                lat_raw = item.get("latitude")
            lon_raw = item.get("lon")
            if lon_raw is None:
                lon_raw = item.get("longitude")
            ele_raw = item.get("ele")
            if ele_raw is None:
                ele_raw = item.get("elevation")
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            lat_raw = item[0]
            lon_raw = item[1]
            ele_raw = item[2] if len(item) >= 3 else None
        else:
            continue

        try:
            lat = float(lat_raw)
            lon = float(lon_raw)
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(lat) and math.isfinite(lon) and -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            continue

        ele_str = ""
        if ele_raw is not None:
            try:
                ele = float(ele_raw)
                if math.isfinite(ele):
                    ele_str = _format_fixed_half_up(ele, 1)
            except (TypeError, ValueError):
                ele_str = ""

        line = f"{_format_fixed_half_up(lat, 6)},{_format_fixed_half_up(lon, 6)},{ele_str}"
        if line == prev_line:
            continue
        prev_line = line
        hasher.update(b"\n")
        hasher.update(line.encode("ascii"))
    return hasher.hexdigest()


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    h = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * EARTH_R * math.asin(min(1.0, math.sqrt(h)))


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].split(":", 1)[-1]


def _parse_iso_time(ts: Optional[str]) -> Optional[float]:
    if not ts:
        return None
    s = ts.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        return datetime.datetime.fromisoformat(s).timestamp()
    except Exception:
        return None


def _quantile(sorted_vals: List[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = q * (len(sorted_vals) - 1)
    lo = int(math.floor(idx))
    hi = min(len(sorted_vals) - 1, lo + 1)
    frac = idx - lo
    return sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo])


def _smoothed_gain_loss(eles: List[float], deadband_m: float) -> Tuple[float, float]:
    if len(eles) < 2:
        return 0.0, 0.0
    anchor = eles[0]
    gain = 0.0
    loss = 0.0
    for e in eles[1:]:
        diff = e - anchor
        if diff >= deadband_m:
            gain += diff
            anchor = e
        elif diff <= -deadband_m:
            loss += -diff
            anchor = e
    return gain, loss


def _detect_peaks_and_troughs(
    xs: List[float],
    eles: List[float],
    lats: List[float],
    lons: List[float],
    min_spacing_m: float,
    min_prominence_m: float,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    n = len(xs)
    if n < 5:
        return [], []
    step = xs[1] - xs[0] if n > 1 and xs[1] > xs[0] else 25.0
    half_win = max(2, int(round((min_spacing_m / 2.0) / step)))

    def find_extrema(is_peak: bool) -> List[Dict[str, Any]]:
        raw = []
        for i in range(half_win, n - half_win):
            val = eles[i]
            lo = max(0, i - half_win)
            hi = min(n, i + half_win + 1)
            window = eles[lo:hi]
            if is_peak:
                if val == max(window):
                    left_min = min(eles[max(0, i - half_win * 2) : i + 1])
                    right_min = min(eles[i : min(n, i + half_win * 2 + 1)])
                    prom = val - max(left_min, right_min)
                    if prom >= min_prominence_m:
                        raw.append((i, prom))
            else:
                if val == min(window):
                    left_max = max(eles[max(0, i - half_win * 2) : i + 1])
                    right_max = max(eles[i : min(n, i + half_win * 2 + 1)])
                    prom = min(left_max, right_max) - val
                    if prom >= min_prominence_m:
                        raw.append((i, prom))
        raw.sort(key=lambda t: -t[1])
        chosen: List[Tuple[int, float]] = []
        for i, prom in raw:
            if all(abs(xs[i] - xs[j]) >= min_spacing_m for j, _ in chosen):
                chosen.append((i, prom))
        chosen.sort(key=lambda t: t[0])
        return [
            {
                "km": round(xs[i] / 1000.0, 2),
                "ele_m": round(eles[i], 1),
                "prominence_m": round(prom, 1),
                "lat": round(lats[i], 6),
                "lon": round(lons[i], 6),
            }
            for i, prom in chosen
        ]

    return find_extrema(True), find_extrema(False)


def _downsample_profile(
    xs: List[float],
    eles: List[float],
    has_elevation: bool,
    limit: int = MAX_PROFILE_POINTS,
) -> List[Dict[str, Any]]:
    if not xs:
        return []
    n = len(xs)
    if n <= limit:
        indices = list(range(n))
    else:
        step = (n - 1) / (limit - 1)
        indices = [
            n - 1 if i == limit - 1 else int(round(i * step))
            for i in range(limit)
        ]
    return [
        {
            "distanceKm": round(xs[i] / 1000.0, 3),
            "distance_m": round(xs[i], 1),
            "elevationM": round(eles[i], 1) if has_elevation else None,
            "elevation_m": round(eles[i], 1) if has_elevation else None,
        }
        for i in indices
    ]


def _extract_xml_route(
    root: ET.Element, file_name: str
) -> Tuple[str, Optional[str], str, str, List[Dict[str, Any]], List[Dict[str, Any]]]:
    creator = root.attrib.get("creator", "")
    metadata_time = None
    track_name = ""
    track_type = ""
    wpts: List[Dict[str, Any]] = []
    raw_pts: List[Dict[str, Any]] = []

    root_tag = _local_tag(root.tag).lower()
    is_kml = file_name.lower().endswith(".kml") or root_tag == "kml"

    if is_kml:
        for node in root.iter():
            tag = _local_tag(node.tag)
            if tag == "Placemark":
                pm_name = ""
                for ch in node:
                    if _local_tag(ch.tag) == "name" and ch.text:
                        pm_name = ch.text.strip()
                        break
                has_line = any(
                    _local_tag(sub.tag) in {"LineString", "Track", "LinearRing"}
                    for sub in node.iter()
                )
                if has_line:
                    if pm_name and not track_name:
                        track_name = pm_name
                    for geom in node.iter():
                        gtag = _local_tag(geom.tag)
                        if gtag not in {"LineString", "Track", "LinearRing"}:
                            continue
                        whens = [
                            sub.text.strip()
                            for sub in geom
                            if _local_tag(sub.tag) == "when" and sub.text
                        ]
                        c_idx = 0
                        for sub in geom:
                            stag = _local_tag(sub.tag)
                            if not sub.text or stag not in {"coordinates", "coord"}:
                                continue
                            coord_text = (
                                re.sub(r"\s*,\s*", ",", sub.text.strip())
                                if stag == "coordinates"
                                else sub.text.strip()
                            )
                            tokens = (
                                re.split(r"\s+", coord_text)
                                if stag == "coordinates"
                                else [coord_text]
                            )
                            for tok in tokens:
                                parts = (
                                    tok.split(",")
                                    if stag == "coordinates"
                                    else (re.split(r"\s*,\s*", tok) if "," in tok else tok.split())
                                )
                                ts = whens[c_idx] if c_idx < len(whens) else None
                                c_idx += 1
                                if len(parts) < 2:
                                    continue
                                try:
                                    lon = float(parts[0])
                                    lat = float(parts[1])
                                    ele = float(parts[2]) if len(parts) > 2 else None
                                except ValueError:
                                    continue
                                raw_pts.append(
                                    {"lat": lat, "lon": lon, "ele": ele, "time": ts, "hr": None}
                                )
                else:
                    for pt in node.iter():
                        if _local_tag(pt.tag) == "Point":
                            for sub in pt:
                                if _local_tag(sub.tag) == "coordinates" and sub.text:
                                    parts = sub.text.strip().split(",")
                                    if len(parts) >= 2:
                                        try:
                                            wpts.append(
                                                {
                                                    "lat": float(parts[1]),
                                                    "lon": float(parts[0]),
                                                    "ele": float(parts[2]) if len(parts) > 2 else None,
                                                    "name": pm_name,
                                                    "time": None,
                                                }
                                            )
                                        except ValueError:
                                            pass
        if not track_name:
            for node in root.iter():
                if _local_tag(node.tag) == "Document":
                    for ch in node:
                        if _local_tag(ch.tag) == "name" and ch.text:
                            track_name = ch.text.strip()
                            break
                    if track_name:
                        break
        return creator, metadata_time, track_name, track_type, wpts, raw_pts

    # GPX parsing
    for child in root:
        lt = _local_tag(child.tag)
        if lt == "metadata":
            for mc in child:
                ml = _local_tag(mc.tag)
                if ml == "time" and mc.text:
                    metadata_time = mc.text.strip()
                elif ml == "name" and mc.text and not track_name:
                    track_name = mc.text.strip()
        elif lt == "wpt":
            w = {
                "lat": float(child.attrib["lat"]),
                "lon": float(child.attrib["lon"]),
                "ele": None,
                "name": "",
                "time": None,
            }
            for wc in child:
                wl = _local_tag(wc.tag)
                if wl == "ele" and wc.text:
                    w["ele"] = float(wc.text)
                elif wl == "name" and wc.text:
                    w["name"] = wc.text.strip()
                elif wl == "time" and wc.text:
                    w["time"] = wc.text.strip()
            wpts.append(w)
        elif lt == "trk":
            for tc in child:
                tl = _local_tag(tc.tag)
                if tl == "name" and tc.text:
                    track_name = tc.text.strip()
                elif tl == "type" and tc.text:
                    track_type = tc.text.strip()
                elif tl == "trkseg":
                    for pt in tc:
                        if _local_tag(pt.tag) != "trkpt":
                            continue
                        lat = float(pt.attrib["lat"])
                        lon = float(pt.attrib["lon"])
                        ele = None
                        ts = None
                        hr = None
                        for pc in pt:
                            pl = _local_tag(pc.tag)
                            if pl == "ele" and pc.text:
                                ele = float(pc.text)
                            elif pl == "time" and pc.text:
                                ts = pc.text.strip()
                            elif pl == "extensions":
                                for ext in pc.iter():
                                    if _local_tag(ext.tag) == "hr" and ext.text:
                                        try:
                                            hr = float(ext.text)
                                        except ValueError:
                                            pass
                        raw_pts.append({"lat": lat, "lon": lon, "ele": ele, "time": ts, "hr": hr})
        elif lt == "rte" and not raw_pts:
            for rc in child:
                rl = _local_tag(rc.tag)
                if rl == "name" and rc.text and not track_name:
                    track_name = rc.text.strip()
                elif rl == "rtept":
                    lat = float(rc.attrib["lat"])
                    lon = float(rc.attrib["lon"])
                    ele = None
                    ts = None
                    for pc in rc:
                        pl = _local_tag(pc.tag)
                        if pl == "ele" and pc.text:
                            ele = float(pc.text)
                        elif pl == "time" and pc.text:
                            ts = pc.text.strip()
                    raw_pts.append({"lat": lat, "lon": lon, "ele": ele, "time": ts, "hr": None})

    return creator, metadata_time, track_name, track_type, wpts, raw_pts


def _analyze_parsed_route(
    file_path: str,
    file_name: str,
    creator: str,
    metadata_time: Optional[str],
    track_name: str,
    track_type: str,
    wpts: List[Dict[str, Any]],
    raw_pts: List[Dict[str, Any]],
    cfg: EngineConfig,
    precomputed_time_audit: Optional[Dict[str, Any]] = None,
    raw_point_count_override: Optional[int] = None,
) -> Dict[str, Any]:
    if len(raw_pts) < 2:
        raise ValueError(f"Route has fewer than 2 trackpoints: {file_name}")

    # Detect jump glitches (e.g., straight-line jump at start/end or GPS teleport)
    step_dists = [
        haversine_m(raw_pts[i]["lat"], raw_pts[i]["lon"], raw_pts[i + 1]["lat"], raw_pts[i + 1]["lon"])
        for i in range(len(raw_pts) - 1)
    ]
    non_zero_steps = sorted(d for d in step_dists if d > 0.01)
    median_step = statistics.median(non_zero_steps) if non_zero_steps else 0.0

    jump_anomalies = []
    drop_indices = set()
    for i, d in enumerate(step_dists):
        if d > cfg.jump_threshold_m:
            jump_anomalies.append({
                "index": i,
                "jump_m": round(d, 1),
                "from": (round(raw_pts[i]["lat"], 6), round(raw_pts[i]["lon"], 6)),
                "to": (round(raw_pts[i + 1]["lat"], 6), round(raw_pts[i + 1]["lon"], 6)),
            })
            if i == 0:
                drop_indices.add(0)
            elif i == len(step_dists) - 1:
                drop_indices.add(len(raw_pts) - 1)

    pts = [p for idx, p in enumerate(raw_pts) if idx not in drop_indices]
    if len(pts) < 2:
        pts = raw_pts

    # Cumulative distance & elevation arrays
    cum_m = [0.0]
    seg_deltas: List[Tuple[float, float]] = []
    valid_ele_count = sum(1 for p in pts if p["ele"] is not None)
    has_elevation = valid_ele_count >= max(2, int(0.5 * len(pts)))
    last_ele = next((p["ele"] for p in pts if p["ele"] is not None), 0.0)
    eles_raw: List[float] = []
    for p in pts:
        if p["ele"] is not None:
            last_ele = p["ele"]
        eles_raw.append(last_ele)

    for i in range(len(pts) - 1):
        d = haversine_m(pts[i]["lat"], pts[i]["lon"], pts[i + 1]["lat"], pts[i + 1]["lon"])
        cum_m.append(cum_m[-1] + d)
        seg_deltas.append((d, eles_raw[i + 1] - eles_raw[i]))

    total_m = cum_m[-1]
    raw_gain = sum(max(0.0, de) for _, de in seg_deltas)
    raw_loss = sum(max(0.0, -de) for _, de in seg_deltas)

    # Timestamps, speed & HR provenance audit
    epoch_times = [_parse_iso_time(p["time"]) for p in pts]
    valid_times = [t for t in epoch_times if t is not None]
    has_timestamps = len(valid_times) >= max(2, int(0.8 * len(pts)))
    hr_vals = [p["hr"] for p in pts if p["hr"] is not None and p["hr"] > 0]

    time_audit: Dict[str, Any] = {
        "has_trackpoint_timestamps": has_timestamps,
        "timestamp_ratio": round(len(valid_times) / len(pts), 4),
        "metadata_time": metadata_time,
        "start_time_utc": None,
        "end_time_utc": None,
        "elapsed_hours": None,
        "moving_hours": None,
        "days_spanned": None,
        "speed_p95_kmh": None,
        "high_speed_segments_gt25kmh": 0,
        "has_hr": len(hr_vals) > 0,
        "hr_avg": round(statistics.mean(hr_vals), 1) if hr_vals else None,
        "hr_max": round(max(hr_vals), 1) if hr_vals else None,
        "source_classification": "real_recorded_activity" if has_timestamps else "planned_or_stripped_route",
    }

    if has_timestamps:
        t0, t1 = min(valid_times), max(valid_times)
        dt0 = datetime.datetime.fromtimestamp(t0, tz=datetime.timezone.utc)
        dt1 = datetime.datetime.fromtimestamp(t1, tz=datetime.timezone.utc)
        time_audit["start_time_utc"] = dt0.isoformat()
        time_audit["end_time_utc"] = dt1.isoformat()
        time_audit["elapsed_hours"] = round((t1 - t0) / 3600.0, 2)
        tz8 = datetime.timezone(datetime.timedelta(hours=8))
        d_start = dt0.astimezone(tz8).date()
        d_end = dt1.astimezone(tz8).date()
        time_audit["days_spanned"] = (d_end - d_start).days + 1

        speeds_kmh = []
        moving_sec = 0.0
        high_speed_cnt = 0
        j = 0
        for i in range(1, len(pts)):
            if epoch_times[i] is None or epoch_times[j] is None:
                j = i
                continue
            dt = epoch_times[i] - epoch_times[j]
            dd = cum_m[i] - cum_m[j]
            if dt >= 10.0 or dd >= 50.0:
                if dt > 0:
                    spd_ms = dd / dt
                    spd_kmh = spd_ms * 3.6
                    if dt < 600.0:
                        if spd_ms >= 0.25:
                            moving_sec += dt
                            speeds_kmh.append(spd_kmh)
                        if spd_kmh > 25.0 and dd >= 100.0:
                            high_speed_cnt += 1
                j = i
        time_audit["moving_hours"] = round(moving_sec / 3600.0, 2)
        if speeds_kmh:
            speeds_kmh.sort()
            time_audit["speed_p95_kmh"] = round(_quantile(speeds_kmh, 0.95), 2)
        time_audit["high_speed_segments_gt25kmh"] = high_speed_cnt
    elif isinstance(precomputed_time_audit, dict):
        # Reuse validated client-side streaming provenance summary when per-point tags were stripped
        pre_has_ts = bool(precomputed_time_audit.get("has_trackpoint_timestamps"))
        time_audit["has_trackpoint_timestamps"] = pre_has_ts
        ts_ratio = precomputed_time_audit.get("timestamp_ratio")
        if isinstance(ts_ratio, (int, float)) and 0.0 <= float(ts_ratio) <= 1.0:
            time_audit["timestamp_ratio"] = round(float(ts_ratio), 4)
        for str_key in ("metadata_time", "start_time_utc", "end_time_utc"):
            val = precomputed_time_audit.get(str_key)
            if isinstance(val, str) and val.strip():
                time_audit[str_key] = val.strip()[:64]
        for num_key in ("elapsed_hours", "moving_hours", "speed_p95_kmh"):
            val = precomputed_time_audit.get(num_key)
            if isinstance(val, (int, float)) and math.isfinite(float(val)) and float(val) >= 0:
                time_audit[num_key] = round(float(val), 2)
        days_val = precomputed_time_audit.get("days_spanned")
        if isinstance(days_val, int) and 1 <= days_val <= 365:
            time_audit["days_spanned"] = days_val
        hs_val = precomputed_time_audit.get("high_speed_segments_gt25kmh")
        if isinstance(hs_val, int) and hs_val >= 0:
            time_audit["high_speed_segments_gt25kmh"] = hs_val
        if precomputed_time_audit.get("has_hr"):
            time_audit["has_hr"] = True
            for hr_key in ("hr_avg", "hr_max"):
                hv = precomputed_time_audit.get(hr_key)
                if isinstance(hv, (int, float)) and 20.0 <= float(hv) <= 260.0:
                    time_audit[hr_key] = round(float(hv), 1)
        time_audit["source_classification"] = (
            "real_recorded_activity" if pre_has_ts else "planned_or_stripped_route"
        )

    # Equal-distance resampling at resample_step_m (25m)
    step = cfg.resample_step_m
    xs = [i * step for i in range(int(total_m // step) + 1)]
    if total_m - xs[-1] > 1.0:
        xs.append(total_m)

    def interp_at(x: float) -> Tuple[float, float, float]:
        idx = max(0, min(len(cum_m) - 2, bisect.bisect_right(cum_m, x) - 1))
        span = cum_m[idx + 1] - cum_m[idx]
        if span <= 0:
            return pts[idx]["lat"], pts[idx]["lon"], eles_raw[idx]
        f = (x - cum_m[idx]) / span
        lat = pts[idx]["lat"] + f * (pts[idx + 1]["lat"] - pts[idx]["lat"])
        lon = pts[idx]["lon"] + f * (pts[idx + 1]["lon"] - pts[idx]["lon"])
        ele = eles_raw[idx] + f * (eles_raw[idx + 1] - eles_raw[idx])
        return lat, lon, ele

    r_lats: List[float] = []
    r_lons: List[float] = []
    r_eles: List[float] = []
    for x in xs:
        la, lo, el = interp_at(x)
        r_lats.append(la)
        r_lons.append(lo)
        r_eles.append(el)

    # Total smoothed gain/loss computed on the exact same 25m resampled array as segments
    smooth_gain, smooth_loss = _smoothed_gain_loss(r_eles, cfg.ele_smooth_deadband_m)

    # Centered-window along-track slope (100m) + forward 50m cliff gradient
    half_w = cfg.slope_window_m / 2.0
    fwd_w = cfg.forward_cliff_window_m
    signed_grades: List[float] = []
    fwd_signed_grades: List[float] = []
    fwd_vert_changes: List[float] = []
    for x in xs:
        x1 = max(0.0, x - half_w)
        x2 = min(total_m, x + half_w)
        if x2 <= x1:
            signed_grades.append(0.0)
        else:
            _, _, e1 = interp_at(x1)
            _, _, e2 = interp_at(x2)
            signed_grades.append((e2 - e1) / (x2 - x1))

        xf2 = min(total_m, x + fwd_w)
        if xf2 - x >= fwd_w * 0.6:
            _, _, ef1 = interp_at(x)
            _, _, ef2 = interp_at(xf2)
            dv = ef2 - ef1
            fwd_vert_changes.append(dv)
            fwd_signed_grades.append(dv / (xf2 - x))
        else:
            fwd_vert_changes.append(0.0)
            fwd_signed_grades.append(0.0)

    abs_grades = [abs(g) for g in signed_grades]
    abs_fwd_grades = [abs(g) for g in fwd_signed_grades]
    sorted_abs = sorted(abs_grades)
    sorted_abs_fwd = sorted(abs_fwd_grades)

    forward_cliff_events: List[Dict[str, Any]] = []
    steep_th = cfg.forward_steep_threshold_pct / 100.0
    cliff_th = cfg.forward_cliff_threshold_pct / 100.0
    i = 0
    while i < len(xs):
        if abs_fwd_grades[i] >= steep_th:
            j = i
            peak_idx = i
            while j < len(xs) and (
                abs_fwd_grades[j] >= steep_th * 0.85
                or (xs[j] - xs[peak_idx] <= 150.0 and abs_fwd_grades[j] >= steep_th * 0.7)
            ):
                if abs_fwd_grades[j] > abs_fwd_grades[peak_idx]:
                    peak_idx = j
                j += 1
            peak_g = abs_fwd_grades[peak_idx]
            signed_g = fwd_signed_grades[peak_idx]
            dv = fwd_vert_changes[peak_idx]
            severity = "断崖/绝壁风险" if peak_g >= cliff_th else "前进极陡坡/急坎"
            forward_cliff_events.append({
                "km": round(xs[peak_idx] / 1000.0, 2),
                "span_km": [round(xs[i] / 1000.0, 2), round(xs[min(j, len(xs) - 1)] / 1000.0, 2)],
                "span_m": round(xs[min(j, len(xs) - 1)] - xs[i]),
                "ele_m": round(r_eles[peak_idx], 1),
                "forward_50m_grade_pct": round(peak_g * 100.0, 1),
                "vert_change_50m_m": round(dv, 1),
                "direction": "前方陡升" if signed_g > 0 else "前方陡降/断坎",
                "severity": severity,
                "lat": round(r_lats[peak_idx], 6),
                "lon": round(r_lons[peak_idx], 6),
            })
            i = max(j, i + 1)
        else:
            i += 1

    def longest_over(th: float) -> Dict[str, Any]:
        best_len = 0.0
        best_span = None
        cur_len = 0.0
        cur_start = 0.0
        for idx, g in enumerate(abs_grades):
            if g >= th:
                if cur_len == 0.0:
                    cur_start = xs[idx]
                cur_len += step if idx < len(abs_grades) - 1 else 0.0
                if cur_len > best_len:
                    best_len = cur_len
                    best_span = (round(cur_start / 1000.0, 2), round(xs[idx] / 1000.0, 2))
            else:
                cur_len = 0.0
        return {"length_m": round(best_len), "span_km": best_span}

    peaks, troughs = _detect_peaks_and_troughs(
        xs, r_eles, r_lats, r_lons, cfg.peak_min_spacing_m, cfg.peak_min_prominence_m
    )

    projected_wpts = []
    for w in wpts:
        best_d = float("inf")
        best_km = 0.0
        for idx in range(len(xs)):
            d = haversine_m(w["lat"], w["lon"], r_lats[idx], r_lons[idx])
            if d < best_d:
                best_d = d
                best_km = xs[idx] / 1000.0
        projected_wpts.append({
            "name": w["name"] or "(unnamed)",
            "km": round(best_km, 2),
            "offset_m": round(best_d, 1),
            "lat": round(w["lat"], 6),
            "lon": round(w["lon"], 6),
            "ele": w["ele"],
        })
    projected_wpts.sort(key=lambda item: item["km"])

    total_km = total_m / 1000.0
    if total_km <= cfg.short_track_threshold_km:
        seg_km = cfg.short_segment_km
    elif total_km <= cfg.mid_track_threshold_km:
        seg_km = cfg.mid_segment_km
    else:
        seg_km = cfg.long_segment_km
    seg_m = seg_km * 1000.0
    n_segs = max(1, math.ceil(total_m / seg_m))

    def _fmt_seg_km(val_km: float) -> str:
        rounded = round(val_km, 2)
        if abs(rounded - round(rounded)) < 1e-6:
            return str(int(round(rounded)))
        if abs(rounded * 10 - round(rounded * 10)) < 1e-6:
            return f"{rounded:.1f}"
        return f"{rounded:.2f}"

    segments = []
    for k in range(n_segs):
        lo = k * seg_m
        hi = min((k + 1) * seg_m, total_m)
        s_indices = [idx for idx, x in enumerate(xs) if lo <= x <= hi]
        if not s_indices:
            continue
        seg_eles = [r_eles[idx] for idx in s_indices]
        sg, sl = _smoothed_gain_loss(seg_eles, cfg.ele_smooth_deadband_m)
        raw_sg = sum(max(0.0, seg_eles[idx + 1] - seg_eles[idx]) for idx in range(len(seg_eles) - 1))
        raw_sl = sum(max(0.0, seg_eles[idx] - seg_eles[idx + 1]) for idx in range(len(seg_eles) - 1))
        seg_abs_g = sorted(abs_grades[idx] for idx in s_indices)
        seg_abs_fwd = sorted(abs_fwd_grades[idx] for idx in s_indices)
        seg_mean_g = statistics.mean(seg_abs_g) if seg_abs_g else 0.0
        seg_max_vert_50m = max(abs(fwd_vert_changes[idx]) for idx in s_indices)
        seg_cliffs = [c for c in forward_cliff_events if lo / 1000.0 <= c["km"] <= hi / 1000.0]
        mid_idx = s_indices[len(s_indices) // 2]
        seg_wpts = [
            w["name"]
            for w in projected_wpts
            if lo / 1000.0 <= w["km"] <= hi / 1000.0 and w["offset_m"] <= 200.0
        ]
        segments.append({
            "seg_idx": k,
            "label": f"{_fmt_seg_km(lo / 1000.0)}–{_fmt_seg_km(hi / 1000.0)} km",
            "start_km": round(lo / 1000.0, 2),
            "end_km": round(hi / 1000.0, 2),
            "length_km": round((hi - lo) / 1000.0, 2),
            "mid_lat": round(r_lats[mid_idx], 6),
            "mid_lon": round(r_lons[mid_idx], 6),
            "ele_min_m": round(min(seg_eles), 1),
            "ele_max_m": round(max(seg_eles), 1),
            "gain_smooth_m": round(sg),
            "loss_smooth_m": round(sl),
            "gain_raw_m": round(raw_sg),
            "loss_raw_m": round(raw_sl),
            "grade_mean_pct": round(seg_mean_g * 100.0, 1),
            "grade_p95_pct": round(_quantile(seg_abs_g, 0.95) * 100.0, 1),
            "grade_max_pct": round(max(seg_abs_g) * 100.0, 1),
            "forward_50m_max_pct": round(max(seg_abs_fwd) * 100.0, 1),
            "forward_50m_max_vert_m": round(seg_max_vert_50m, 1),
            "forward_cliff_events": seg_cliffs,
            "waypoints": seg_wpts,
        })

    start_end_dist_m = haversine_m(r_lats[0], r_lons[0], r_lats[-1], r_lons[-1])
    route_shape = "loop" if start_end_dist_m <= 500.0 else "point_to_point"

    return {
        "file_path": file_path,
        "file_name": file_name,
        "track_name": track_name,
        "track_type": track_type,
        "creator": creator,
        "track_md5": compute_canonical_track_md5(raw_pts),
        "provenance": {
            **time_audit,
            "raw_point_count": raw_point_count_override if (raw_point_count_override and raw_point_count_override >= len(raw_pts)) else len(raw_pts),
            "cleaned_point_count": len(pts),
            "valid_ele_ratio": round(valid_ele_count / len(pts), 4),
            "median_point_spacing_m": round(median_step, 2),
            "jump_anomalies": jump_anomalies,
            "waypoint_count": len(wpts),
            "route_shape": route_shape,
            "start_end_dist_m": round(start_end_dist_m, 1),
        },
        "summary": {
            "total_km": round(total_km, 2),
            "ele_min_m": round(min(eles_raw), 1),
            "ele_max_m": round(max(eles_raw), 1),
            "ele_span_m": round(max(eles_raw) - min(eles_raw), 1),
            "gain_smooth_m": round(smooth_gain),
            "loss_smooth_m": round(smooth_loss),
            "gain_raw_m": round(raw_gain),
            "loss_raw_m": round(raw_loss),
            "grade_mean_pct": round((statistics.mean(abs_grades) if abs_grades else 0.0) * 100.0, 1),
            "grade_p50_pct": round(_quantile(sorted_abs, 0.50) * 100.0, 1),
            "grade_p75_pct": round(_quantile(sorted_abs, 0.75) * 100.0, 1),
            "grade_p90_pct": round(_quantile(sorted_abs, 0.90) * 100.0, 1),
            "grade_p95_pct": round(_quantile(sorted_abs, 0.95) * 100.0, 1),
            "grade_p99_pct": round(_quantile(sorted_abs, 0.99) * 100.0, 1),
            "grade_max_pct": round(max(sorted_abs) * 100.0, 1),
            "forward_50m_p99_pct": round(_quantile(sorted_abs_fwd, 0.99) * 100.0, 1),
            "forward_50m_max_pct": round(max(sorted_abs_fwd) * 100.0, 1),
            "forward_cliff_event_count": len(forward_cliff_events),
            "continuous_ge15": longest_over(0.15),
            "continuous_ge20": longest_over(0.20),
            "continuous_ge25": longest_over(0.25),
            "continuous_ge30": longest_over(0.30),
            "segment_step_km": seg_km,
            "bbox": {
                "min_lat": round(min(r_lats), 6),
                "max_lat": round(max(r_lats), 6),
                "min_lon": round(min(r_lons), 6),
                "max_lon": round(max(r_lons), 6),
            },
        },
        "peaks": peaks,
        "troughs": troughs,
        "forward_cliff_events": forward_cliff_events,
        "waypoints": projected_wpts,
        "segments": segments,
        "profile_points": _downsample_profile(xs, r_eles, has_elevation),
        "resampled": {
            "xs": xs,
            "lats": r_lats,
            "lons": r_lons,
            "eles": r_eles,
            "abs_grades": abs_grades,
        },
    }


MAX_COMPACT_ROUTE_POINTS = 500_000


def _validate_compact_route(compact_route: Dict[str, Any]) -> Tuple[str, str, str, Optional[str], str, List[Dict[str, Any]], List[Dict[str, Any]], Optional[Dict[str, Any]], Optional[int]]:
    if not isinstance(compact_route, dict):
        raise ValueError("compact_route 必须为 JSON 对象")
    schema = str(compact_route.get("schema") or "")
    if schema != "compact-route/1.0":
        raise ValueError("不支持的 compact_route 协议版本")
    raw_pts_in = compact_route.get("pts")
    if not isinstance(raw_pts_in, list) or len(raw_pts_in) < 2:
        raise ValueError("compact_route 有效轨迹点少于 2 个")
    if len(raw_pts_in) > MAX_COMPACT_ROUTE_POINTS:
        raise ValueError(f"compact_route 轨迹点超过上限 ({MAX_COMPACT_ROUTE_POINTS})")

    raw_pts: List[Dict[str, Any]] = []
    for item in raw_pts_in:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        try:
            lat = float(item[0])
            lon = float(item[1])
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(lat) and math.isfinite(lon) and -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            continue
        ele: Optional[float] = None
        if len(item) >= 3 and item[2] is not None:
            try:
                ev = float(item[2])
                if math.isfinite(ev):
                    ele = ev
            except (TypeError, ValueError):
                pass
        raw_pts.append({"lat": lat, "lon": lon, "ele": ele, "time": None, "hr": None})

    if len(raw_pts) < 2:
        raise ValueError("compact_route 有效轨迹点少于 2 个")

    wpts: List[Dict[str, Any]] = []
    for w in compact_route.get("wpts") or []:
        if not isinstance(w, (list, tuple)) or len(w) < 2:
            continue
        try:
            wlat = float(w[0])
            wlon = float(w[1])
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(wlat) and math.isfinite(wlon) and -90.0 <= wlat <= 90.0 and -180.0 <= wlon <= 180.0):
            continue
        wele: Optional[float] = None
        if len(w) >= 3 and w[2] is not None:
            try:
                wev = float(w[2])
                if math.isfinite(wev):
                    wele = wev
            except (TypeError, ValueError):
                pass
        wname = str(w[3]).strip()[:120] if len(w) >= 4 and w[3] is not None else ""
        wpts.append({"lat": wlat, "lon": wlon, "ele": wele, "name": wname})

    file_name = os.path.basename(str(compact_route.get("file_name") or "route.gpx").strip()) or "route.gpx"
    track_name = str(compact_route.get("track_name") or os.path.splitext(file_name)[0]).strip()[:160]
    track_type = "kml" if str(compact_route.get("track_type") or "").lower() == "kml" else "gpx"
    creator = str(compact_route.get("creator") or "").strip()[:120]
    meta_time_raw = compact_route.get("metadata_time")
    metadata_time = str(meta_time_raw).strip()[:64] if isinstance(meta_time_raw, str) and meta_time_raw.strip() else None
    prov = compact_route.get("provenance") if isinstance(compact_route.get("provenance"), dict) else None
    raw_override = None
    if prov and isinstance(prov.get("raw_point_count"), int) and prov["raw_point_count"] >= len(raw_pts):
        raw_override = prov["raw_point_count"]
    return file_name, creator, track_name, metadata_time, track_type, wpts, raw_pts, prov, raw_override


def parse_and_analyze_compact_route(
    compact_route: Dict[str, Any], cfg: EngineConfig
) -> Dict[str, Any]:
    """Analyze a client-cleaned lossless compact_route/1.0 payload directly without XML overhead."""
    file_name, creator, track_name, metadata_time, track_type, wpts, raw_pts, prov, raw_override = (
        _validate_compact_route(compact_route)
    )
    return _analyze_parsed_route(
        file_path="",
        file_name=file_name,
        creator=creator,
        metadata_time=metadata_time,
        track_name=track_name,
        track_type=track_type,
        wpts=wpts,
        raw_pts=raw_pts,
        cfg=cfg,
        precomputed_time_audit=prov,
        raw_point_count_override=raw_override,
    )


def compact_route_to_gpx(compact_route: Dict[str, Any]) -> str:
    """Serialize a validated compact_route/1.0 payload back into lossless minimal GPX XML."""
    file_name, creator, track_name, metadata_time, _track_type, wpts, raw_pts, _prov, _raw_override = (
        _validate_compact_route(compact_route)
    )

    def _xml_esc(val: str) -> str:
        return (
            val.replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;")
        )

    parts = [f'<?xml version="1.0" encoding="UTF-8"?><gpx version="1.1" creator="{_xml_esc(creator)}">']
    if metadata_time:
        parts.append(f"<metadata><time>{_xml_esc(metadata_time)}</time></metadata>")
    for w in wpts:
        ele_s = f"<ele>{w['ele']!r}</ele>" if w.get("ele") is not None else ""
        nm_s = f"<name>{_xml_esc(w['name'])}</name>" if w.get("name") else ""
        parts.append(f'<wpt lat="{w["lat"]!r}" lon="{w["lon"]!r}">{ele_s}{nm_s}</wpt>')
    parts.append(f"<trk><name>{_xml_esc(track_name or file_name)}</name><trkseg>")
    for pt in raw_pts:
        ele_s = f"<ele>{pt['ele']!r}</ele>" if pt.get("ele") is not None else ""
        parts.append(f'<trkpt lat="{pt["lat"]!r}" lon="{pt["lon"]!r}">{ele_s}</trkpt>')
    parts.append("</trkseg></trk></gpx>")
    return "".join(parts)


def parse_and_analyze_route_content(
    content: str, file_name: str, cfg: EngineConfig
) -> Dict[str, Any]:
    """Parse raw GPX or KML text and compute provenance + forward-cliff geometry."""
    if not content or not content.strip():
        raise ValueError("Route content is empty")
    try:
        root = ET.fromstring(content)
    except ET.ParseError as err:
        raise ValueError("Route XML cannot be parsed") from err
    creator, metadata_time, track_name, track_type, wpts, raw_pts = _extract_xml_route(
        root, file_name
    )
    return _analyze_parsed_route(
        file_path="",
        file_name=os.path.basename(file_name),
        creator=creator,
        metadata_time=metadata_time,
        track_name=track_name,
        track_type=track_type,
        wpts=wpts,
        raw_pts=raw_pts,
        cfg=cfg,
    )


def parse_and_analyze_gpx(path: str, cfg: EngineConfig) -> Dict[str, Any]:
    """Parse a GPX/KML file from disk and compute provenance + forward-cliff geometry."""
    root = ET.parse(path).getroot()
    file_name = os.path.basename(path)
    creator, metadata_time, track_name, track_type, wpts, raw_pts = _extract_xml_route(
        root, file_name
    )
    return _analyze_parsed_route(
        file_path=path,
        file_name=file_name,
        creator=creator,
        metadata_time=metadata_time,
        track_name=track_name,
        track_type=track_type,
        wpts=wpts,
        raw_pts=raw_pts,
        cfg=cfg,
    )
