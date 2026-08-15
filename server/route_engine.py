"""Deterministic GPX/KML parsing and route report construction."""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

EARTH_RADIUS_M = 6_371_000
ELEVATION_NOISE_M = 3.0
MIN_SLOPE_DISTANCE_M = 8.0
SEGMENT_LENGTH_KM = 5.0
PROFILE_POINT_LIMIT = 120


@dataclass
class RoutePoint:
    latitude: float
    longitude: float
    elevation: Optional[float]
    timestamp: Optional[str]
    cumulative_distance_m: float = 0.0


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].split(":", 1)[-1]


def _number(value: Optional[str]) -> Optional[float]:
    if value is None:
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _child_text(node: ET.Element, name: str) -> Optional[str]:
    for child in node:
        if _local_name(child.tag) == name and child.text:
            return child.text.strip()
    return None


def _normalize_point(
    latitude: Optional[str],
    longitude: Optional[str],
    elevation: Optional[str] = None,
    timestamp: Optional[str] = None,
) -> Optional[RoutePoint]:
    lat = _number(latitude)
    lon = _number(longitude)
    if lat is None or lon is None or abs(lat) > 90 or abs(lon) > 180:
        return None
    return RoutePoint(
        latitude=lat,
        longitude=lon,
        elevation=_number(elevation),
        timestamp=timestamp.strip() if timestamp else None,
    )


def _parse_gpx(root: ET.Element) -> Tuple[str, List[RoutePoint]]:
    track_points = [
        node for node in root.iter() if _local_name(node.tag) == "trkpt"
    ]
    point_nodes = track_points or [
        node for node in root.iter() if _local_name(node.tag) == "rtept"
    ]
    points = []
    for node in point_nodes:
        point = _normalize_point(
            node.attrib.get("lat"),
            node.attrib.get("lon"),
            _child_text(node, "ele"),
            _child_text(node, "time"),
        )
        if point:
            points.append(point)

    name = next(
        (
            child.text.strip()
            for child in root.iter()
            if _local_name(child.tag) == "name" and child.text and child.text.strip()
        ),
        "导入的 GPX 路线",
    )
    return name, points


def _parse_kml(root: ET.Element) -> Tuple[str, List[RoutePoint]]:
    points: List[RoutePoint] = []
    for node in root.iter():
        name = _local_name(node.tag)
        if name == "coordinates" and node.text:
            for token in re.split(r"\s+", node.text.strip()):
                parts = token.split(",")
                if len(parts) < 2:
                    continue
                point = _normalize_point(
                    parts[1],
                    parts[0],
                    parts[2] if len(parts) > 2 else None,
                )
                if point:
                    points.append(point)
        elif name == "coord" and node.text:
            parts = re.split(r"\s+", node.text.strip())
            if len(parts) >= 2:
                point = _normalize_point(
                    parts[1],
                    parts[0],
                    parts[2] if len(parts) > 2 else None,
                )
                if point:
                    points.append(point)

    route_name = next(
        (
            child.text.strip()
            for child in root.iter()
            if _local_name(child.tag) == "name" and child.text and child.text.strip()
        ),
        "导入的 KML 路线",
    )
    return route_name, points


def parse_route_xml(content: str, file_name: str) -> Tuple[str, List[RoutePoint]]:
    if not content.strip():
        raise ValueError("路线文件为空")
    if len(content.encode("utf-8")) > 8 * 1024 * 1024:
        raise ValueError("文件超过 8 MB，请先简化路线")
    try:
        root = ET.fromstring(content)
    except ET.ParseError as error:
        raise ValueError("路线 XML 无法解析") from error

    extension = file_name.lower().rsplit(".", 1)[-1]
    root_name = _local_name(root.tag).lower()
    if extension == "kml" or root_name == "kml":
        route_name, points = _parse_kml(root)
        source_format = "kml"
    elif extension == "gpx" or root_name == "gpx":
        route_name, points = _parse_gpx(root)
        source_format = "gpx"
    else:
        raise ValueError("仅支持 GPX 或 KML")

    if len(points) < 2:
        raise ValueError("有效轨迹点少于 2 个，无法形成路线")
    if len(points) > 50_000:
        raise ValueError("轨迹点超过 50,000 个，请先简化路线")
    return source_format + ":" + route_name, points


def _haversine_m(a: RoutePoint, b: RoutePoint) -> float:
    lat_delta = math.radians(b.latitude - a.latitude)
    lon_delta = math.radians(b.longitude - a.longitude)
    lat_1 = math.radians(a.latitude)
    lat_2 = math.radians(b.latitude)
    value = (
        math.sin(lat_delta / 2) ** 2
        + math.cos(lat_1) * math.cos(lat_2) * math.sin(lon_delta / 2) ** 2
    )
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(value)))


def _elevation_delta(a: RoutePoint, b: RoutePoint) -> Optional[float]:
    if a.elevation is None or b.elevation is None:
        return None
    delta = b.elevation - a.elevation
    return delta if abs(delta) >= ELEVATION_NOISE_M else 0.0


def _with_distances(points: Sequence[RoutePoint]) -> List[RoutePoint]:
    cumulative = 0.0
    normalized: List[RoutePoint] = []
    for index, point in enumerate(points):
        if index:
            cumulative += _haversine_m(points[index - 1], point)
        normalized.append(
            RoutePoint(
                latitude=point.latitude,
                longitude=point.longitude,
                elevation=point.elevation,
                timestamp=point.timestamp,
                cumulative_distance_m=cumulative,
            )
        )
    return normalized


def _segment_metrics(
    points: Sequence[RoutePoint], start_km: float, end_km: float
) -> Dict[str, Optional[float]]:
    start_m, end_m = start_km * 1000, end_km * 1000
    selected = [
        point
        for point in points
        if start_m <= point.cumulative_distance_m <= end_m
    ]
    if points and start_m > 0:
        before = max(
            (point for point in points if point.cumulative_distance_m < start_m),
            key=lambda point: point.cumulative_distance_m,
            default=None,
        )
        if before:
            selected.insert(0, before)

    ascent = descent = max_slope = 0.0
    has_elevation = False
    for previous, point in zip(selected, selected[1:]):
        distance = point.cumulative_distance_m - previous.cumulative_distance_m
        delta = _elevation_delta(previous, point)
        if delta is None:
            continue
        has_elevation = True
        if delta > 0:
            ascent += delta
        elif delta < 0:
            descent += abs(delta)
        if distance >= MIN_SLOPE_DISTANCE_M:
            max_slope = max(max_slope, abs(delta / distance * 100))

    return {
        "max_slope_percent": round(max_slope) if has_elevation else None,
        "ascent_m": round(ascent) if has_elevation else None,
        "descent_m": round(descent) if has_elevation else None,
    }


def _profile(points: Sequence[RoutePoint]) -> List[Dict[str, Optional[float]]]:
    step = max(1, math.ceil(len(points) / PROFILE_POINT_LIMIT))
    selected = list(points[::step])
    if selected[-1] is not points[-1]:
        selected.append(points[-1])
    return [
        {
            "distance_m": round(point.cumulative_distance_m),
            "elevation_m": (
                round(point.elevation, 1) if point.elevation is not None else None
            ),
        }
        for point in selected
    ]


def _search_sample(points: Sequence[RoutePoint], start_km: float, end_km: float):
    start_m, end_m = start_km * 1000, end_km * 1000
    selected = [
        point
        for point in points
        if start_m <= point.cumulative_distance_m <= end_m
    ]
    if not selected:
        selected = [min(points, key=lambda p: abs(p.cumulative_distance_m - start_m))]
    step = max(1, math.ceil(len(selected) / 12))
    return [
        {
            "latitude": round(point.latitude, 6),
            "longitude": round(point.longitude, 6),
            "distance_m": round(point.cumulative_distance_m),
        }
        for point in selected[::step]
    ]


def analyze_route(content: str, file_name: str) -> Tuple[Dict, List[Dict]]:
    identified_name, raw_points = parse_route_xml(content, file_name)
    source_format, route_name = identified_name.split(":", 1)
    points = _with_distances(raw_points)
    distance_km = points[-1].cumulative_distance_m / 1000

    ascent = descent = 0.0
    has_elevation = False
    for previous, point in zip(points, points[1:]):
        delta = _elevation_delta(previous, point)
        if delta is None:
            continue
        has_elevation = True
        if delta > 0:
            ascent += delta
        elif delta < 0:
            descent += abs(delta)

    segment_count = max(1, math.ceil(distance_km / SEGMENT_LENGTH_KM))
    segments = []
    search_packages = []
    for index in range(segment_count):
        start_km = index * SEGMENT_LENGTH_KM
        end_km = min((index + 1) * SEGMENT_LENGTH_KM, distance_km)
        segment_id = "seg_{:02d}".format(index + 1)
        terrain = _segment_metrics(points, start_km, end_km)
        segments.append(
            {
                "id": segment_id,
                "start_km": round(start_km, 1),
                "end_km": round(end_km, 1),
                "route_status": "insufficient_evidence",
                "conclusion": "公开轨迹证据待核验",
                "priority": "normal",
                "summary": "已完成轨迹几何计算，历史通过证据尚未形成可核验结论。",
                "terrain": terrain,
                "route_existence": {
                    "admitted_track_count": 0,
                    "recent_track_count": 0,
                    "latest_activity_date": None,
                    "continuous_traversal_status": "insufficient_evidence",
                },
                "evidence_ids": [],
            }
        )
        sample = _search_sample(points, start_km, end_km)
        latitudes = [item["latitude"] for item in sample]
        longitudes = [item["longitude"] for item in sample]
        search_packages.append(
            {
                "schema_version": "trail-search-package/1.0",
                "route_id": "pending",
                "segment_id": segment_id,
                "start_km": round(start_km, 1),
                "end_km": round(end_km, 1),
                "start": sample[0],
                "end": sample[-1],
                "bbox": [
                    min(longitudes),
                    min(latitudes),
                    max(longitudes),
                    max(latitudes),
                ],
                "sampled_points": sample,
                "place_names": [route_name],
                "terrain": terrain,
            }
        )

    started_at = next((point.timestamp for point in points if point.timestamp), None)
    report = {
        "schema_version": "trail-report/1.0",
        "report_id": "",
        "job_id": "",
        "route": {
            "name": route_name or file_name.rsplit(".", 1)[0],
            "source_format": source_format,
            "point_count": len(points),
            "distance_km": round(distance_km, 1),
            "ascent_m": round(ascent) if has_elevation else None,
            "descent_m": round(descent) if has_elevation else None,
            "has_elevation": has_elevation,
            "started_at": started_at,
        },
        "overall": {
            "conclusion": "历史轨迹证据待 AI 核验",
            "summary": "路线距离与高程指标已由后台计算，公开通过证据尚未完成检索。",
            "priority_segment_id": segments[0]["id"],
        },
        "profile": {
            "sample_interval_m": (
                round(distance_km * 1000 / max(1, len(_profile(points)) - 1))
            ),
            "points": _profile(points),
            "markers": [
                {"type": "start", "label": "起点", "distance_m": 0},
                {
                    "type": "finish",
                    "label": "终点",
                    "distance_m": round(points[-1].cumulative_distance_m),
                },
            ],
        },
        "segments": segments,
        "evidence_summary": {
            "admitted_count": 0,
            "recent_count": 0,
            "priority_segment_admitted_count": 0,
            "clue_count": 0,
            "rejected_count": 0,
        },
        "evidence": [],
        "provenance": {
            "geometry_engine_version": "python-stdlib/1.0",
            "evidence_policy_version": "route-existence/1.0",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "ai_status": "pending",
            "model": "deepseek-v4-pro",
        },
    }
    return report, search_packages
