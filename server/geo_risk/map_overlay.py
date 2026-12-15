"""Lightweight WGS-84 risk-colored map overlay builder and spatial report index."""

from __future__ import annotations

import bisect
import json
import math
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .storage_codec import iter_json_files, read_json_auto, resolve_json_path

MAP_OVERLAY_SCHEMA = "map-overlay/1.0"
EARTH_RADIUS_KM = 6371.0088


def _badge_to_tone(badge: str) -> str:
    if badge in ("🔴🔴", "🔴"):
        return "critical"
    if badge == "🟠":
        return "uncertain"
    if badge == "🟡":
        return "caution"
    if badge == "🟢":
        return "safe"
    return "unknown"


def _zone_risk_label(z: Dict[str, Any], badge: str, coupled: bool) -> str:
    if coupled or badge == "🔴🔴":
        return "极高风险"
    if badge == "🔴":
        return "高风险"
    if badge == "🟠":
        return "谨慎通行"
    if badge == "🟡":
        max_fwd_grade = float(z.get("max_fwd_grade") or z.get("forward_50m_max_pct") or 0.0)
        if max_fwd_grade >= 35.0 or bool(z.get("cliff_events")) or bool(z.get("osm_cliffs")):
            return "局部较陡"
        return "基本可通"
    if badge == "🟢":
        return "安全可通"
    return "状态待核验"


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    rlat1 = math.radians(lat1)
    rlat2 = math.radians(lat2)
    dlat = rlat2 - rlat1
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat * 0.5) ** 2 + math.cos(rlat1) * math.cos(rlat2) * math.sin(dlon * 0.5) ** 2
    return 2.0 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(max(0.0, a))))


def _perp_distance_m(
    p: Tuple[float, float],
    a: Tuple[float, float],
    b: Tuple[float, float],
    cos_lat: float,
) -> float:
    m_per_deg_lat = 111_320.0
    m_per_deg_lon = 111_320.0 * max(0.05, cos_lat)
    px = (p[1] - a[1]) * m_per_deg_lon
    py = (p[0] - a[0]) * m_per_deg_lat
    bx = (b[1] - a[1]) * m_per_deg_lon
    by = (b[0] - a[0]) * m_per_deg_lat
    seg_len_sq = bx * bx + by * by
    if seg_len_sq <= 1e-9:
        return math.hypot(px, py)
    t = max(0.0, min(1.0, (px * bx + py * by) / seg_len_sq))
    dx = px - t * bx
    dy = py - t * by
    return math.hypot(dx, dy)


def _rdp_indices(points: Sequence[Tuple[float, float]], epsilon_m: float, cos_lat: float) -> List[int]:
    n = len(points)
    if n <= 2:
        return list(range(n))
    keep = [False] * n
    keep[0] = True
    keep[-1] = True
    stack: List[Tuple[int, int]] = [(0, n - 1)]
    while stack:
        start, end = stack.pop()
        if end - start <= 1:
            continue
        a = points[start]
        b = points[end]
        max_dist = -1.0
        max_idx = -1
        for idx in range(start + 1, end):
            d = _perp_distance_m(points[idx], a, b, cos_lat)
            if d > max_dist:
                max_dist = d
                max_idx = idx
        if max_dist > epsilon_m and max_idx != -1:
            keep[max_idx] = True
            stack.append((start, max_idx))
            stack.append((max_idx, end))
    return [i for i, flag in enumerate(keep) if flag]


def rdp_simplify_latlon(
    points: Sequence[Tuple[float, float]],
    epsilon_m: float = 15.0,
    max_points: int = 120,
) -> List[List[float]]:
    """Iterative Douglas-Peucker simplification keeping exact start & end coordinates."""
    n = len(points)
    if n == 0:
        return []
    if n == 1:
        p = points[0]
        return [[round(p[0], 6), round(p[1], 6)]]

    mid_lat = points[n // 2][0]
    cos_lat = math.cos(math.radians(mid_lat))
    eps = max(1.0, float(epsilon_m))
    idxs = _rdp_indices(points, eps, cos_lat)

    # Adaptively widen tolerance if zone still exceeds point budget
    for _ in range(5):
        if len(idxs) <= max_points:
            break
        eps *= 1.75
        idxs = _rdp_indices(points, eps, cos_lat)

    if len(idxs) > max_points and max_points >= 2:
        step = (len(idxs) - 1) / float(max_points - 1)
        picked = [idxs[0]]
        for k in range(1, max_points - 1):
            picked.append(idxs[int(round(k * step))])
        picked.append(idxs[-1])
        idxs = sorted(set(picked))

    result: List[List[float]] = []
    for i in idxs:
        lat, lon = points[i]
        coord = [round(lat, 6), round(lon, 6)]
        if not result or result[-1] != coord:
            result.append(coord)

    # Always guarantee at least 2 points if input had >= 2 points
    if len(result) == 1:
        end_lat, end_lon = points[-1]
        result.append([round(end_lat, 6), round(end_lon, 6)])
    return result


def build_map_overlay(
    track: Dict[str, Any],
    eval_res: Dict[str, Any],
    max_total_points: int = 360,
) -> Dict[str, Any]:
    """Build a compact WGS-84 risk-colored map overlay from resampled track + risk zones."""
    resampled = track.get("resampled") or {}
    xs: List[float] = list(resampled.get("xs") or [])
    lats: List[float] = list(resampled.get("lats") or [])
    lons: List[float] = list(resampled.get("lons") or [])
    abs_grades: List[float] = list(resampled.get("abs_grades") or [])

    if len(lats) < 2 or len(lats) != len(lons) or len(xs) != len(lats):
        return {
            "schema": MAP_OVERLAY_SCHEMA,
            "coordSystem": "wgs84",
            "bbox": [0.0, 0.0, 0.0, 0.0],
            "startPoint": [0.0, 0.0],
            "endPoint": [0.0, 0.0],
            "center": [0.0, 0.0],
            "pointCount": 0,
            "zones": [],
            "markers": [],
        }

    total_m = max(1.0, float(xs[-1]))
    raw_zones = list(eval_res.get("risk_zone_cards") or [])
    if not raw_zones:
        badge = (eval_res.get("scores") or {}).get("primary_hazard_badge", "🟡")
        raw_zones = [
            {
                "zone_id": 1,
                "start_km": 0.0,
                "end_km": round(total_m / 1000.0, 2),
                "badge": badge,
                "hazard_max": (eval_res.get("scores") or {}).get("primary_hazard_risk"),
                "coupled_danger": False,
                "anchor_title": track.get("track_name") or track.get("file_name") or "全程",
            }
        ]

    overlay_zones: List[Dict[str, Any]] = []
    hazard_candidates: List[Tuple[float, Dict[str, Any]]] = []
    total_simplified_pts = 0
    prev_end_idx = 0

    for z_idx, z in enumerate(raw_zones):
        start_m = float(z.get("start_km", 0.0)) * 1000.0
        end_m = float(z.get("end_km", total_m / 1000.0)) * 1000.0

        # Ensure exact index continuity with previous zone so polylines never show gaps
        s_idx = prev_end_idx if z_idx > 0 else max(0, bisect.bisect_left(xs, start_m))
        if z_idx == len(raw_zones) - 1:
            e_idx = len(xs) - 1
        else:
            e_idx = min(len(xs) - 1, max(s_idx + 1, bisect.bisect_right(xs, end_m) - 1))
            if e_idx <= s_idx and s_idx + 1 < len(xs):
                e_idx = s_idx + 1
        prev_end_idx = e_idx

        slice_coords = [(lats[i], lons[i]) for i in range(s_idx, e_idx + 1)]
        if len(slice_coords) < 2:
            continue

        zone_len_m = max(1.0, xs[e_idx] - xs[s_idx])
        budget = max(6, int(round(max_total_points * (zone_len_m / total_m))))
        simplified = rdp_simplify_latlon(slice_coords, epsilon_m=15.0, max_points=budget)
        if len(simplified) < 2:
            continue

        badge = str(z.get("badge") or "🟡")
        tone = _badge_to_tone(badge)
        s_km = float(z.get("start_km", xs[s_idx] / 1000.0))
        e_km = float(z.get("end_km", xs[e_idx] / 1000.0))
        label = f"{s_km:.1f}–{e_km:.1f} km"
        anchor_title = str(z.get("anchor_title") or "")
        hazard_score = z.get("hazard_max")
        coupled = bool(z.get("coupled_danger", False))
        risk_level = _zone_risk_label(z, badge, coupled)

        overlay_zones.append(
            {
                "zoneId": f"zone-{z.get('zone_id', z_idx + 1)}",
                "label": label,
                "anchorTitle": anchor_title,
                "startKm": round(s_km, 2),
                "endKm": round(e_km, 2),
                "tone": tone,
                "badge": badge,
                "riskLevel": risk_level,
                "hazardScore": round(float(hazard_score), 2) if hazard_score is not None else None,
                "coupledDanger": coupled,
                "points": simplified,
            }
        )
        total_simplified_pts += len(simplified)

        # Pick notable hazard marker for critical / coupled / extreme-cliff zones
        max_slope = float(z.get("forward_50m_max_pct") or 0.0)
        if coupled or tone == "critical" or max_slope >= 55.0:
            peak_i = (s_idx + e_idx) // 2
            if abs_grades and len(abs_grades) == len(lats):
                peak_g = -1.0
                for idx in range(s_idx, e_idx + 1):
                    g = abs_grades[idx]
                    if g > peak_g:
                        peak_g = g
                        peak_i = idx
            severity = (20.0 if coupled else 0.0) + float(hazard_score or 0.0) + max_slope * 0.05
            marker_title = anchor_title.split("·")[0].strip() if anchor_title else label
            if coupled:
                short_tag = f"无路陡坡 · {marker_title[:10]}"
            elif max_slope >= 55.0:
                short_tag = f"急陡坡 {int(round(max_slope))}% · {marker_title[:8]}"
            else:
                short_tag = f"高危段 · {marker_title[:10]}"
            hazard_candidates.append(
                (
                    severity,
                    {
                        "id": f"haz-{z.get('zone_id', z_idx + 1)}",
                        "kind": "hazard",
                        "label": short_tag,
                        "tone": tone,
                        "lat": round(lats[peak_i], 6),
                        "lon": round(lons[peak_i], 6),
                        "km": round(xs[peak_i] / 1000.0, 2),
                        "badge": badge,
                    },
                )
            )

    min_lat = round(min(lats), 6)
    max_lat = round(max(lats), 6)
    min_lon = round(min(lons), 6)
    max_lon = round(max(lons), 6)
    start_pt = [round(lats[0], 6), round(lons[0], 6)]
    end_pt = [round(lats[-1], 6), round(lons[-1], 6)]
    center_pt = [round((min_lat + max_lat) * 0.5, 6), round((min_lon + max_lon) * 0.5, 6)]

    markers: List[Dict[str, Any]] = [
        {
            "id": "start",
            "kind": "start",
            "label": "起点",
            "tone": "safe",
            "lat": start_pt[0],
            "lon": start_pt[1],
            "km": 0.0,
        },
        {
            "id": "end",
            "kind": "end",
            "label": "终点",
            "tone": "safe",
            "lat": end_pt[0],
            "lon": end_pt[1],
            "km": round(total_m / 1000.0, 2),
        },
    ]
    hazard_candidates.sort(key=lambda item: -item[0])
    markers.extend(item[1] for item in hazard_candidates[:5])

    return {
        "schema": MAP_OVERLAY_SCHEMA,
        "coordSystem": "wgs84",
        "bbox": [min_lon, min_lat, max_lon, max_lat],
        "startPoint": start_pt,
        "endPoint": end_pt,
        "center": center_pt,
        "pointCount": total_simplified_pts,
        "zones": overlay_zones,
        "markers": markers,
    }


def compute_overlay_distances_km(
    lat: float,
    lon: float,
    overlay: Dict[str, Any],
) -> Tuple[float, float]:
    """Return (distance_to_track_km, distance_to_start_km) in WGS-84."""
    start_pt = overlay.get("startPoint") or [0.0, 0.0]
    dist_start = haversine_km(lat, lon, float(start_pt[0]), float(start_pt[1]))

    cos_lat = math.cos(math.radians(lat))
    best_m = dist_start * 1000.0
    zones = overlay.get("zones") or []
    for z in zones:
        pts = z.get("points") or []
        for idx in range(len(pts) - 1):
            a = (float(pts[idx][0]), float(pts[idx][1]))
            b = (float(pts[idx + 1][0]), float(pts[idx + 1][1]))
            d_m = _perp_distance_m((lat, lon), a, b, cos_lat)
            if d_m < best_m:
                best_m = d_m
    return round(best_m / 1000.0, 3), round(dist_start, 3)


def bbox_intersects(a: Sequence[float], b: Sequence[float], pad_deg: float = 0.02) -> bool:
    if len(a) != 4 or len(b) != 4:
        return False
    return not (
        a[2] + pad_deg < b[0]
        or a[0] - pad_deg > b[2]
        or a[3] + pad_deg < b[1]
        or a[1] - pad_deg > b[3]
    )


def _extract_top_hazard_summary(miniapp: Dict[str, Any]) -> str:
    alerts = miniapp.get("hardAlerts") or []
    if alerts:
        return str(alerts[0])[:64]
    zones = miniapp.get("riskSegments") or miniapp.get("viewAZones") or []
    if zones:
        top = zones[0]
        anchor = top.get("anchorTitle") or top.get("label") or ""
        concl = top.get("conclusion") or ""
        if anchor and concl:
            return f"{anchor}：{concl}"[:68]
        return (concl or anchor or miniapp.get("conclusion") or "")[:68]
    return str(miniapp.get("conclusion") or "")[:68]


def build_index_entry_from_report(
    report: Dict[str, Any],
    source: str = "public",
) -> Optional[Dict[str, Any]]:
    """Build a compact spatial index record from a backend report or miniapp report."""
    miniapp = report.get("miniapp_report") if isinstance(report.get("miniapp_report"), dict) else report
    if not isinstance(miniapp, dict):
        return None
    overlay = report.get("map_overlay") or miniapp.get("mapOverlay")
    if not isinstance(overlay, dict) or not (overlay.get("zones") or []):
        return None

    report_id = str(report.get("report_id") or miniapp.get("id") or "").strip()
    if not report_id:
        return None

    # Lightweight sample polyline points (every ~3rd point, <= 45 pts) stored right in index for O(1) track distance
    sample_pts: List[List[float]] = []
    all_pts: List[List[float]] = []
    for z in overlay.get("zones") or []:
        all_pts.extend(z.get("points") or [])
    if len(all_pts) <= 45:
        sample_pts = all_pts
    else:
        step = (len(all_pts) - 1) / 44.0
        sample_pts = [all_pts[int(round(i * step))] for i in range(45)]

    track_md5 = (
        str(
            report.get("track_md5")
            or (report.get("route") or {}).get("track_md5")
            or miniapp.get("trackMd5")
            or ""
        )
        .strip()
        .lower()
        or None
    )
    fallback_dedup_key = (
        f"{str(miniapp.get('fileName') or miniapp.get('routeName') or report_id).strip().lower()}"
        f"::{round(float(miniapp.get('distanceKm') or 0.0), 1)}"
    )

    return {
        "reportId": report_id,
        "trackMd5": track_md5,
        "source": source,
        "dedupKey": f"md5:{track_md5}" if track_md5 else fallback_dedup_key,
        "routeName": str(miniapp.get("routeName") or "未命名路线"),
        "identifiedName": miniapp.get("identifiedName") or None,
        "distanceKm": float(miniapp.get("distanceKm") or 0.0),
        "ascentM": miniapp.get("ascentM"),
        "descentM": miniapp.get("descentM"),
        "overallScore": miniapp.get("overallScore"),
        "overallBadge": miniapp.get("overallBadge") or "",
        "overallLevel": str(miniapp.get("overallLevel") or "风险评估"),
        "overallTone": str(miniapp.get("overallTone") or "unknown"),
        "topHazardSummary": _extract_top_hazard_summary(miniapp),
        "zoneColorBar": [
            {
                "startKm": z.get("startKm"),
                "endKm": z.get("endKm"),
                "tone": z.get("tone"),
            }
            for z in (overlay.get("zones") or [])
        ],
        "bbox": overlay["bbox"],
        "startPoint": overlay["startPoint"],
        "endPoint": overlay["endPoint"],
        "center": overlay["center"],
        "sampleTrackPoints": sample_pts,
        "generatedAt": int(miniapp.get("generatedAt") or 0),
    }


def _distance_to_sample_track_km(lat: float, lon: float, entry: Dict[str, Any]) -> Tuple[float, float]:
    start_pt = entry.get("startPoint") or [0.0, 0.0]
    dist_start = haversine_km(lat, lon, float(start_pt[0]), float(start_pt[1]))
    pts = entry.get("sampleTrackPoints") or []
    if len(pts) < 2:
        return round(dist_start, 3), round(dist_start, 3)
    cos_lat = math.cos(math.radians(lat))
    best_m = dist_start * 1000.0
    for i in range(len(pts) - 1):
        d_m = _perp_distance_m(
            (lat, lon),
            (float(pts[i][0]), float(pts[i][1])),
            (float(pts[i + 1][0]), float(pts[i + 1][1])),
            cos_lat,
        )
        if d_m < best_m:
            best_m = d_m
    return round(best_m / 1000.0, 3), round(dist_start, 3)


class ReportGeoIndex:
    """Thread-safe spatial index combining curated public seed reports + analyzed runtime reports."""

    def __init__(
        self,
        reports_dir: Path,
        index_path: Path,
        seed_reports_path: Optional[Path] = None,
        archive_dir: Optional[Path] = None,
    ) -> None:
        self.reports_dir = Path(reports_dir)
        self.index_path = Path(index_path)
        self.seed_reports_path = Path(seed_reports_path) if seed_reports_path else None
        self.archive_dir = Path(archive_dir) if archive_dir else None
        self._lock = threading.Lock()
        self._entries: Dict[str, Dict[str, Any]] = {}
        self._seed_reports: Dict[str, Dict[str, Any]] = {}
        self._load_initial()

    def _prune_duplicate_md5_locked(self, remove_superseded_files: bool = False) -> List[str]:
        """Keep only the latest runtime report per canonical trackMd5.

        When ``archive_dir`` is configured, superseded report files are moved to
        ``archive_dir`` for post-mortem version comparison instead of being deleted.
        """
        best_by_md5: Dict[str, Tuple[int, str]] = {}
        for rid, entry in self._entries.items():
            if rid in self._seed_reports:
                continue
            md5 = str(entry.get("trackMd5") or "").strip().lower()
            if not md5:
                continue
            gen_at = int(entry.get("generatedAt") or 0)
            prev = best_by_md5.get(md5)
            if prev is None or (gen_at, rid) > prev:
                best_by_md5[md5] = (gen_at, rid)

        evicted: List[str] = []
        for rid in list(self._entries.keys()):
            if rid in self._seed_reports:
                continue
            entry = self._entries[rid]
            md5 = str(entry.get("trackMd5") or "").strip().lower()
            if not md5:
                continue
            winner_rid = best_by_md5[md5][1]
            if rid != winner_rid:
                self._entries.pop(rid, None)
                evicted.append(rid)
                if remove_superseded_files:
                    for cand_name in (f"{rid}.json.gz", f"{rid}.json"):
                        src = self.reports_dir / cand_name
                        if not src.is_file():
                            continue
                        if self.archive_dir is not None:
                            try:
                                self.archive_dir.mkdir(parents=True, exist_ok=True)
                                dst = self.archive_dir / src.name
                                src.replace(dst)
                            except OSError:
                                try:
                                    src.unlink(missing_ok=True)
                                except OSError:
                                    pass
                        else:
                            try:
                                src.unlink(missing_ok=True)
                            except OSError:
                                pass
        return evicted

    def _load_initial(self) -> None:
        # 1. Load curated public seed reports (bundled in server/)
        if self.seed_reports_path and self.seed_reports_path.is_file():
            try:
                raw_seeds = read_json_auto(self.seed_reports_path)
                for item in raw_seeds if isinstance(raw_seeds, list) else []:
                    if not isinstance(item, dict):
                        continue
                    entry = build_index_entry_from_report(item, source="public")
                    if entry:
                        self._seed_reports[entry["reportId"]] = item
                        self._entries[entry["reportId"]] = entry
            except (OSError, json.JSONDecodeError):
                pass

        # 2. Load cached runtime geo index if present
        if self.index_path.is_file():
            try:
                cached = json.loads(self.index_path.read_text(encoding="utf-8"))
                for entry in cached.get("items", []) if isinstance(cached, dict) else []:
                    rid = str(entry.get("reportId") or "")
                    if rid and rid not in self._seed_reports:
                        if resolve_json_path(self.reports_dir, rid) is not None:
                            self._entries[rid] = entry
            except (OSError, json.JSONDecodeError):
                pass

        # 3. Backfill any runtime report files (.json.gz or legacy .json) that contain map_overlay
        changed = False
        for rid, rpt_file in iter_json_files(self.reports_dir):
            if rid in self._entries:
                continue
            try:
                data = read_json_auto(rpt_file)
            except (OSError, json.JSONDecodeError):
                continue
            integrity = data.get("integrity") or {}
            if integrity.get("status") != "passed":
                continue
            entry = build_index_entry_from_report(data, source="public")
            if entry:
                self._entries[entry["reportId"]] = entry
                changed = True

        if self._prune_duplicate_md5_locked(remove_superseded_files=False):
            changed = True
        if changed:
            self._persist_locked()

    def _persist_locked(self) -> None:
        try:
            self.index_path.parent.mkdir(parents=True, exist_ok=True)
            runtime_items = [
                v for rid, v in self._entries.items() if rid not in self._seed_reports
            ]
            tmp = self.index_path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps({"schema": "reports-geo-index/1.0", "items": runtime_items}, ensure_ascii=False),
                encoding="utf-8",
            )
            tmp.replace(self.index_path)
        except OSError:
            pass

    def upsert_report(
        self,
        report: Dict[str, Any],
        source: str = "public",
        *,
        evict_superseded_files: bool = False,
    ) -> Optional[Dict[str, Any]]:
        entry = build_index_entry_from_report(report, source=source)
        if not entry:
            return None
        with self._lock:
            self._entries[entry["reportId"]] = entry
            self._prune_duplicate_md5_locked(remove_superseded_files=evict_superseded_files)
            self._persist_locked()
        return entry

    def get_seed_report(self, report_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            return self._seed_reports.get(report_id)

    def get_map_overlay(self, report_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            seed = self._seed_reports.get(report_id)
        if seed is not None:
            return seed.get("map_overlay") or (seed.get("miniapp_report") or {}).get("mapOverlay")
        rpt_file = resolve_json_path(self.reports_dir, report_id)
        if rpt_file is None and self.archive_dir is not None:
            rpt_file = resolve_json_path(self.archive_dir, report_id)
        if rpt_file is None:
            return None
        try:
            data = read_json_auto(rpt_file)
        except (OSError, json.JSONDecodeError):
            return None
        return data.get("map_overlay") or (data.get("miniapp_report") or {}).get("mapOverlay")

    def _deduplicated_entries_locked(self) -> List[Dict[str, Any]]:
        by_key: Dict[str, Dict[str, Any]] = {}
        for entry in self._entries.values():
            md5 = str(entry.get("trackMd5") or "").strip().lower()
            key = f"md5:{md5}" if md5 else (entry.get("dedupKey") or entry["reportId"])
            existing = by_key.get(key)
            if existing is None or int(entry.get("generatedAt", 0)) > int(existing.get("generatedAt", 0)):
                by_key[key] = entry
        return list(by_key.values())

    def query_nearby(
        self,
        lat: Optional[float] = None,
        lon: Optional[float] = None,
        radius_km: float = 50.0,
        limit: int = 15,
        bbox: Optional[Sequence[float]] = None,
        include_overlay: bool = False,
    ) -> Dict[str, Any]:
        radius_km = max(1.0, min(500.0, float(radius_km)))
        limit = max(1, min(30, int(limit)))

        with self._lock:
            entries = self._deduplicated_entries_locked()

        ref_lat = lat
        ref_lon = lon
        if (ref_lat is None or ref_lon is None) and bbox and len(bbox) == 4:
            ref_lon = (float(bbox[0]) + float(bbox[2])) * 0.5
            ref_lat = (float(bbox[1]) + float(bbox[3])) * 0.5

        scored: List[Tuple[float, Dict[str, Any]]] = []
        matched: List[Tuple[float, Dict[str, Any]]] = []

        for entry in entries:
            if ref_lat is not None and ref_lon is not None:
                dist_track, dist_start = _distance_to_sample_track_km(ref_lat, ref_lon, entry)
            else:
                dist_track, dist_start = None, None

            item = {k: v for k, v in entry.items() if k not in {"sampleTrackPoints", "dedupKey"}}
            item["distanceToTrackKm"] = dist_track
            item["distanceToStartKm"] = dist_start

            sort_key = dist_track if dist_track is not None else float(-int(entry.get("generatedAt", 0)))
            scored.append((sort_key, item))

            if bbox and len(bbox) == 4:
                if bbox_intersects(entry["bbox"], bbox):
                    matched.append((sort_key, item))
            elif dist_track is not None:
                if dist_track <= radius_km:
                    matched.append((sort_key, item))
            else:
                matched.append((sort_key, item))

        matched.sort(key=lambda pair: pair[0])
        scored.sort(key=lambda pair: pair[0])

        has_geo_filter = (ref_lat is not None and ref_lon is not None) or bool(
            bbox and len(bbox) == 4
        )
        fallback: Optional[str] = None
        if has_geo_filter:
            # Strict spatial filter: never return reports farther than radius_km (default 50 km)
            chosen = [item for _, item in matched[:limit]]
        else:
            fallback = "catalog"
            chosen = [item for _, item in scored[:limit]]

        if include_overlay:
            for item in chosen:
                ov = self.get_map_overlay(item["reportId"])
                if ov:
                    item["mapOverlay"] = ov

        return {
            "items": chosen,
            "matchedCount": len(matched),
            "totalIndexed": len(entries),
            "radiusKm": radius_km,
            "fallback": fallback,
        }
