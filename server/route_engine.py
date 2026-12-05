"""Deterministic GPX/KML parsing and route report construction."""

from __future__ import annotations

import bisect
import math
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

try:
    from geo_anchors import build_anchor_queries, extract_geographic_anchors
    from report_semantics import refresh_report_semantics, terrain_focus
except ModuleNotFoundError:
    from .geo_anchors import build_anchor_queries, extract_geographic_anchors
    from .report_semantics import refresh_report_semantics, terrain_focus

EARTH_RADIUS_M = 6_371_000
ELEVATION_SAMPLE_INTERVAL_M = 25.0
SLOPE_WINDOW_M = 100.0
SLOPE_THRESHOLDS = (15, 20, 25, 30)
SEGMENT_LENGTH_KM = 5.0
MICRO_SEGMENT_LENGTH_M = 200.0
PROFILE_POINT_LIMIT = 120
DUPLICATE_DISTANCE_M = 1.5
ISOLATED_SPIKE_DISTANCE_M = 2000.0
ISOLATED_SPIKE_RETURN_M = 250.0
BREAK_DISTANCE_M = 2500.0
WAYPOINT_PROJECTION_LIMIT_M = 750.0
GEOMETRY_VERSION = "python-stdlib/4.0"
TERRAIN_METHOD_VERSION = "absolute-window-mean/2.0"


@dataclass
class RoutePoint:
    latitude: float
    longitude: float
    elevation: Optional[float]
    timestamp: Optional[str]
    cumulative_distance_m: float = 0.0
    break_before: bool = False


@dataclass
class TerrainSample:
    distance_m: float
    elevation_m: float
    grade_percent: float = 0.0
    component_id: int = 0
    break_before: bool = False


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
    points = []
    track_segments = [
        node for node in root.iter() if _local_name(node.tag) == "trkseg"
    ]
    if track_segments:
        for segment_index, segment in enumerate(track_segments):
            segment_point_index = 0
            for node in segment:
                if _local_name(node.tag) != "trkpt":
                    continue
                point = _normalize_point(
                    node.attrib.get("lat"),
                    node.attrib.get("lon"),
                    _child_text(node, "ele"),
                    _child_text(node, "time"),
                )
                if point:
                    point.break_before = (
                        segment_index > 0 and segment_point_index == 0
                    )
                    points.append(point)
                    segment_point_index += 1
    else:
        for node in root.iter():
            if _local_name(node.tag) != "rtept":
                continue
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
            for parent in root.iter()
            if _local_name(parent.tag) in {"trk", "rte"}
            for child in parent
            if _local_name(child.tag) == "name" and child.text and child.text.strip()
        ),
        None,
    )
    if not name:
        name = next(
            (
                child.text.strip()
                for parent in root.iter()
                if _local_name(parent.tag) == "metadata"
                for child in parent
                if _local_name(child.tag) == "name"
                and child.text
                and child.text.strip()
            ),
            "导入的 GPX 路线",
        )
    return name, points


def _parse_kml(root: ET.Element) -> Tuple[str, List[RoutePoint]]:
    points: List[RoutePoint] = []
    for geometry in root.iter():
        kind = _local_name(geometry.tag)
        if kind not in {"LineString", "Track"}:
            continue
        component = []
        times = [
            node.text.strip() for node in geometry
            if _local_name(node.tag) == "when" and node.text
        ]
        coordinate_index = 0
        for node in geometry:
            tag = _local_name(node.tag)
            if not node.text or tag not in {"coordinates", "coord"}:
                continue
            tokens = re.split(r"\s+", node.text.strip()) if tag == "coordinates" else [node.text.strip()]
            for token in tokens:
                parts = token.split(",") if tag == "coordinates" else token.split()
                timestamp = times[coordinate_index] if coordinate_index < len(times) else None
                coordinate_index += 1
                if len(parts) < 2:
                    continue
                point = _normalize_point(
                    parts[1], parts[0], parts[2] if len(parts) > 2 else None,
                    timestamp,
                )
                if point:
                    component.append(point)
        if len(component) >= 2:
            component[0].break_before = bool(points)
            points.extend(component)
    route_name = next(
        (
            _child_text(node, "name")
            for node in root.iter()
            if _local_name(node.tag) == "Placemark"
            and _child_text(node, "name")
            and any(_local_name(child.tag) in {"LineString", "Track"} for child in node.iter())
        ),
        next(
            (_child_text(node, "name") for node in root.iter()
             if _local_name(node.tag) == "Document" and _child_text(node, "name")),
            "导入的 KML 路线",
        ),
    )
    return route_name, points


def parse_route_xml(content: str, file_name: str) -> Tuple[str, List[RoutePoint]]:
    if not content.strip():
        raise ValueError("路线文件为空")
    if len(content.encode("utf-8")) > 32 * 1024 * 1024:
        raise ValueError("文件超过 32 MB，请先简化路线")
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
    if len(points) > 500_000:
        raise ValueError("轨迹点超过 500,000 个，请先简化路线")
    return source_format + ":" + route_name, points


def _named_waypoints(
    content: str,
    source_format: str,
) -> List[Tuple[str, RoutePoint]]:
    root = ET.fromstring(content)
    waypoints: List[Tuple[str, RoutePoint]] = []
    if source_format == "gpx":
        for node in root.iter():
            if _local_name(node.tag) != "wpt":
                continue
            name = _child_text(node, "name")
            point = _normalize_point(
                node.attrib.get("lat"),
                node.attrib.get("lon"),
                _child_text(node, "ele"),
            )
            if name and point:
                waypoints.append((name, point))
        return waypoints

    for placemark in root.iter():
        if _local_name(placemark.tag) != "Placemark":
            continue
        name = _child_text(placemark, "name")
        if not name:
            continue
        point_node = next(
            (
                node
                for node in placemark.iter()
                if _local_name(node.tag) == "Point"
            ),
            None,
        )
        if point_node is None:
            continue
        coordinates = next(
            (
                node.text.strip()
                for node in point_node.iter()
                if _local_name(node.tag) in {"coordinates", "coord"}
                and node.text
                and node.text.strip()
            ),
            "",
        )
        parts = re.split(r"[,\s]+", coordinates)
        if len(parts) < 2:
            continue
        point = _normalize_point(
            parts[1],
            parts[0],
            parts[2] if len(parts) > 2 else None,
        )
        if point:
            waypoints.append((name, point))
    return waypoints


def _project_named_waypoints(
    content: str,
    source_format: str,
    route_points: Sequence[RoutePoint],
    segment_count: int,
) -> List[Dict]:
    projected = []
    for name, waypoint in _named_waypoints(content, source_format):
        nearest = min(
            route_points,
            key=lambda point: _haversine_m(point, waypoint),
        )
        offset_m = _haversine_m(nearest, waypoint)
        if offset_m > WAYPOINT_PROJECTION_LIMIT_M:
            continue
        segment_index = min(
            segment_count - 1,
            int(nearest.cumulative_distance_m / (SEGMENT_LENGTH_KM * 1000)),
        )
        projected.append(
            {
                "name": name[:100],
                "distance_km": round(nearest.cumulative_distance_m / 1000, 1),
                "segment_id": "seg_{:02d}".format(segment_index + 1),
                "offset_m": round(offset_m),
                "placement_method": "route_waypoint_projection",
                "confidence": "high",
            }
        )
    return projected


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


def _with_distances(points: Sequence[RoutePoint]) -> List[RoutePoint]:
    cumulative = 0.0
    normalized: List[RoutePoint] = []
    for index, point in enumerate(points):
        break_before = False
        if index:
            distance = _haversine_m(points[index - 1], point)
            break_before = point.break_before or distance > BREAK_DISTANCE_M
            if not break_before:
                cumulative += distance
        normalized.append(
            RoutePoint(
                latitude=point.latitude,
                longitude=point.longitude,
                elevation=point.elevation,
                timestamp=point.timestamp,
                cumulative_distance_m=cumulative,
                break_before=break_before,
            )
        )
    return normalized


def _normalize_route_points(
    points: Sequence[RoutePoint],
) -> Tuple[List[RoutePoint], List[RoutePoint], Dict[str, int]]:
    cleaned: List[RoutePoint] = []
    spike_count = 0
    for index, point in enumerate(points):
        if 0 < index < len(points) - 1:
            previous = points[index - 1]
            following = points[index + 1]
            if (
                _haversine_m(previous, point) > ISOLATED_SPIKE_DISTANCE_M
                and _haversine_m(point, following) > ISOLATED_SPIKE_DISTANCE_M
                and _haversine_m(previous, following) < ISOLATED_SPIKE_RETURN_M
            ):
                spike_count += 1
                continue
        cleaned.append(point)

    full_geometry = _with_distances(cleaned)
    deduplicated = [full_geometry[0]]
    for point in full_geometry[1:-1]:
        if (
            not point.break_before
            and _haversine_m(deduplicated[-1], point) < DUPLICATE_DISTANCE_M
        ):
            continue
        deduplicated.append(point)
    if len(full_geometry) > 1:
        deduplicated.append(full_geometry[-1])

    return deduplicated, full_geometry, {
        "raw_point_count": len(points),
        "normalized_point_count": len(deduplicated),
        "duplicates_removed": len(full_geometry) - len(deduplicated),
        "spikes_removed": spike_count,
        "break_count": sum(point.break_before for point in full_geometry),
    }


def _continuous_components(
    points: Sequence[RoutePoint],
) -> List[List[RoutePoint]]:
    components: List[List[RoutePoint]] = []
    for point in points:
        if point.break_before or not components:
            components.append([point])
        else:
            components[-1].append(point)
    return [component for component in components if len(component) >= 2]


def _interpolate_component_elevation(
    component: Sequence[RoutePoint],
    component_distances: Sequence[float],
    distance_m: float,
) -> Optional[float]:
    if distance_m <= component[0].cumulative_distance_m:
        return component[0].elevation
    if distance_m >= component[-1].cumulative_distance_m:
        return component[-1].elevation
    index = max(
        0,
        min(
            len(component) - 2,
            bisect.bisect_right(component_distances, distance_m) - 1,
        ),
    )
    previous, point = component[index], component[index + 1]
    start = previous.cumulative_distance_m
    end = point.cumulative_distance_m
    if end <= start or previous.elevation is None or point.elevation is None:
        return None
    ratio = (distance_m - start) / (end - start)
    return previous.elevation + (point.elevation - previous.elevation) * ratio


def _terrain_samples(points: Sequence[RoutePoint]) -> List[TerrainSample]:
    samples: List[TerrainSample] = []
    valid_runs = []
    run = []
    for point in points:
        if point.break_before or point.elevation is None:
            if len(run) >= 2:
                valid_runs.append(run)
            run = []
        if point.elevation is not None:
            run.append(point)
    if len(run) >= 2:
        valid_runs.append(run)
    for component_id, component in enumerate(valid_runs):
        start_m = component[0].cumulative_distance_m
        end_m = component[-1].cumulative_distance_m
        component_distances = [
            point.cumulative_distance_m for point in component
        ]
        if end_m <= start_m:
            continue
        distances = [start_m]
        distance = start_m + ELEVATION_SAMPLE_INTERVAL_M
        while distance < end_m:
            distances.append(distance)
            distance += ELEVATION_SAMPLE_INTERVAL_M
        if not math.isclose(distances[-1], end_m):
            distances.append(end_m)

        component_samples = []
        half_window = SLOPE_WINDOW_M / 2
        for index, sample_distance in enumerate(distances):
            elevation = _interpolate_component_elevation(
                component,
                component_distances,
                sample_distance,
            )
            if elevation is None:
                continue
            window_start = max(start_m, sample_distance - half_window)
            window_end = min(end_m, sample_distance + half_window)
            start_elevation = _interpolate_component_elevation(
                component,
                component_distances,
                window_start,
            )
            end_elevation = _interpolate_component_elevation(
                component,
                component_distances,
                window_end,
            )
            grade = 0.0
            if (
                start_elevation is not None
                and end_elevation is not None
                and window_end > window_start
            ):
                grade = (
                    (end_elevation - start_elevation)
                    / (window_end - window_start)
                    * 100
                )
            component_samples.append(
                TerrainSample(
                    distance_m=sample_distance,
                    elevation_m=elevation,
                    grade_percent=grade,
                    component_id=component_id,
                    break_before=index == 0 and bool(samples),
                )
            )
        samples.extend(component_samples)
    return samples


def _percentile(values: Sequence[float], percentile: float) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * percentile
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    fraction = position - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def _point_at_distance(
    points: Sequence[RoutePoint], distance_m: float
) -> RoutePoint:
    if distance_m <= 0:
        return points[0]
    if distance_m >= points[-1].cumulative_distance_m:
        return points[-1]
    for previous, point in zip(points, points[1:]):
        start = previous.cumulative_distance_m
        end = point.cumulative_distance_m
        if point.break_before or end <= start or not (start <= distance_m <= end):
            continue
        ratio = (distance_m - start) / (end - start)
        elevation = None
        if previous.elevation is not None and point.elevation is not None:
            elevation = previous.elevation + (point.elevation - previous.elevation) * ratio
        return RoutePoint(
            latitude=previous.latitude + (point.latitude - previous.latitude) * ratio,
            longitude=previous.longitude + (point.longitude - previous.longitude) * ratio,
            elevation=elevation,
            timestamp=None,
            cumulative_distance_m=distance_m,
        )
    return min(
        points,
        key=lambda point: abs(point.cumulative_distance_m - distance_m),
    )


def _coordinate(point: RoutePoint) -> Dict[str, float]:
    return {
        "latitude": round(point.latitude, 6),
        "longitude": round(point.longitude, 6),
    }


def _micro_segments(
    points: Sequence[RoutePoint],
    terrain_samples: Optional[Sequence[TerrainSample]] = None,
) -> List[Dict]:
    total_distance = points[-1].cumulative_distance_m
    count = max(1, math.ceil(total_distance / MICRO_SEGMENT_LENGTH_M))
    units = []
    for index in range(count):
        start_m = index * MICRO_SEGMENT_LENGTH_M
        end_m = min((index + 1) * MICRO_SEGMENT_LENGTH_M, total_distance)
        center_m = (start_m + end_m) / 2
        start = _point_at_distance(points, start_m)
        center = _point_at_distance(points, center_m)
        end = _point_at_distance(points, end_m)
        units.append(
            {
                "id": "micro_{:04d}".format(index + 1),
                "display_segment_id": "seg_{:02d}".format(
                    int(start_m // (SEGMENT_LENGTH_KM * 1000)) + 1
                ),
                "start_m": round(start_m),
                "end_m": round(end_m),
                "length_m": round(end_m - start_m),
                "start": _coordinate(start),
                "center": _coordinate(center),
                "end": _coordinate(end),
                "terrain": _terrain_metrics(
                    terrain_samples or [],
                    start_m / 1000,
                    end_m / 1000,
                ),
            }
        )
    return units


def parse_route_geometry(content: str, file_name: str) -> List[RoutePoint]:
    _, raw_points = parse_route_xml(content, file_name)
    points, _, _ = _normalize_route_points(raw_points)
    return points


def _terrain_metrics(
    samples: Sequence[TerrainSample],
    start_km: float,
    end_km: float,
) -> Dict:
    start_m, end_m = start_km * 1000, end_km * 1000
    ascent = descent = 0.0
    covered_m = 0.0
    selected_grades = [
        abs(sample.grade_percent)
        for sample in samples
        if start_m <= sample.distance_m <= end_m
    ]
    threshold_spans = {str(value): 0.0 for value in SLOPE_THRESHOLDS}
    current_spans = {str(value): 0.0 for value in SLOPE_THRESHOLDS}

    for previous, sample in zip(samples, samples[1:]):
        if sample.break_before or sample.component_id != previous.component_id:
            for key in current_spans:
                current_spans[key] = 0.0
            continue
        interval_start = max(start_m, previous.distance_m)
        interval_end = min(end_m, sample.distance_m)
        overlap = interval_end - interval_start
        interval_length = sample.distance_m - previous.distance_m
        if overlap <= 0 or interval_length <= 0:
            if sample.distance_m > end_m:
                for key in current_spans:
                    current_spans[key] = 0.0
            continue
        covered_m += overlap
        delta = (
            sample.elevation_m - previous.elevation_m
        ) * overlap / interval_length
        if delta > 0:
            ascent += delta
        else:
            descent += abs(delta)
        for threshold in SLOPE_THRESHOLDS:
            key = str(threshold)
            if abs(previous.grade_percent) >= threshold:
                current_spans[key] += overlap
                threshold_spans[key] = max(
                    threshold_spans[key],
                    current_spans[key],
                )
            else:
                current_spans[key] = 0.0

    has_elevation = bool(selected_grades)
    return {
        "method": TERRAIN_METHOD_VERSION,
        "elevation_coverage_ratio": round(
            min(1.0, covered_m / max(0.001, end_m - start_m)), 6
        ),
        "grade_abs_mean_percent": (
            round(sum(selected_grades) / len(selected_grades), 1)
            if has_elevation
            else None
        ),
        "max_slope_percent": (
            round(max(selected_grades), 1) if has_elevation else None
        ),
        "grade_abs_p50_percent": (
            round(_percentile(selected_grades, 0.50), 1)
            if has_elevation
            else None
        ),
        "grade_abs_p75_percent": (
            round(_percentile(selected_grades, 0.75), 1)
            if has_elevation
            else None
        ),
        "grade_abs_p90_percent": (
            round(_percentile(selected_grades, 0.90), 1)
            if has_elevation
            else None
        ),
        "grade_abs_p95_percent": (
            round(_percentile(selected_grades, 0.95), 1)
            if has_elevation
            else None
        ),
        "grade_abs_p99_percent": (
            round(_percentile(selected_grades, 0.99), 1)
            if has_elevation
            else None
        ),
        "ascent_m": round(ascent) if has_elevation else None,
        "descent_m": round(descent) if has_elevation else None,
        "continuous_steep_m": {
            key: round(value) for key, value in threshold_spans.items()
        },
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
    sampled = list(selected[::step])
    if sampled[-1] is not selected[-1]:
        sampled.append(selected[-1])
    return [
        {
            "latitude": round(point.latitude, 6),
            "longitude": round(point.longitude, 6),
            "distance_m": round(point.cumulative_distance_m),
        }
        for point in sampled
    ]


def analyze_route(content: str, file_name: str) -> Tuple[Dict, List[Dict]]:
    identified_name, raw_points = parse_route_xml(content, file_name)
    source_format, route_name = identified_name.split(":", 1)
    points, metric_points, normalization = _normalize_route_points(raw_points)
    distance_km = points[-1].cumulative_distance_m / 1000
    if distance_km <= 0:
        raise ValueError("标准化后路线长度为 0，无法分析")
    terrain_samples = _terrain_samples(metric_points)
    micro_segments = _micro_segments(points, terrain_samples)
    anchors = extract_geographic_anchors(route_name)
    anchor_queries = build_anchor_queries(route_name, anchors)

    raw_ascent = raw_descent = 0.0
    for previous, point in zip(metric_points, metric_points[1:]):
        if point.break_before:
            continue
        if previous.elevation is None or point.elevation is None:
            continue
        delta = point.elevation - previous.elevation
        if delta > 0:
            raw_ascent += delta
        elif delta < 0:
            raw_descent += abs(delta)
    route_terrain = _terrain_metrics(terrain_samples, 0, distance_km)
    has_elevation = bool(terrain_samples)
    ascent = route_terrain["ascent_m"]
    descent = route_terrain["descent_m"]

    segment_count = max(1, math.ceil(distance_km / SEGMENT_LENGTH_KM))
    route_waypoints = _project_named_waypoints(
        content,
        source_format,
        points,
        segment_count,
    )
    segments = []
    search_packages = []
    for index in range(segment_count):
        start_km = index * SEGMENT_LENGTH_KM
        end_km = min((index + 1) * SEGMENT_LENGTH_KM, distance_km)
        segment_id = "seg_{:02d}".format(index + 1)
        terrain = _terrain_metrics(terrain_samples, start_km, end_km)
        segments.append(
            {
                "id": segment_id,
                "start_km": round(start_km, 1),
                "end_km": round(end_km, 1),
                "route_status": "insufficient_evidence",
                "conclusion": "暂无逐段轨迹文件证据",
                "priority": "unknown",
                "summary": "这一段的地形指标已计算，暂时没有可逐段比对的轨迹文件。",
                "terrain": terrain,
                "terrain_focus": terrain_focus(terrain),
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
                "schema_version": "trail-search-package/2.0",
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
                "micro_segments": [
                    unit
                    for unit in micro_segments
                    if unit["display_segment_id"] == segment_id
                ],
                "place_names": [route_name],
                "terrain": terrain,
                "normalization": normalization,
            }
        )

    started_at = next(
        (point.timestamp for point in metric_points if point.timestamp),
        None,
    )
    component_samples = {}
    for sample in terrain_samples:
        component_samples.setdefault(sample.component_id, []).append(sample)
    component_net_change = sum(
        values[-1].elevation_m - values[0].elevation_m
        for values in component_samples.values()
    )
    elevations = [
        point.elevation for point in metric_points if point.elevation is not None
    ]
    start_elevation = next(
        (point.elevation for point in metric_points if point.elevation is not None),
        None,
    )
    finish_elevation = next(
        (
            point.elevation
            for point in reversed(metric_points)
            if point.elevation is not None
        ),
        None,
    )
    report = {
        "schema_version": "trail-report/1.0",
        "report_id": "",
        "job_id": "",
        "route": {
            "name": route_name or file_name.rsplit(".", 1)[0],
            "source_format": source_format,
            "point_count": len(points),
            "raw_point_count": normalization["raw_point_count"],
            "distance_km": round(distance_km, 1),
            "ascent_m": round(ascent) if has_elevation else None,
            "descent_m": round(descent) if has_elevation else None,
            "raw_ascent_m": round(raw_ascent) if has_elevation else None,
            "raw_descent_m": round(raw_descent) if has_elevation else None,
            "start_elevation_m": start_elevation,
            "finish_elevation_m": finish_elevation,
            "min_elevation_m": min(elevations) if elevations else None,
            "max_elevation_m": max(elevations) if elevations else None,
            "elevation_balance_residual_m": (
                round(ascent - descent - component_net_change, 1)
                if has_elevation
                else None
            ),
            "has_elevation": has_elevation,
            "started_at": started_at,
        },
        "terrain_summary": route_terrain,
        "overall": {},
        "profile": {
            "sample_interval_m": (
                round(
                    distance_km * 1000
                    / max(1, len(_profile(metric_points)) - 1)
                )
            ),
            "points": _profile(metric_points),
            "markers": [
                {"type": "start", "label": "起点", "distance_m": 0},
                {
                    "type": "finish",
                    "label": "终点",
                    "distance_m": round(points[-1].cumulative_distance_m),
                },
            ],
        },
        "normalization": normalization,
        "analysis_grid": {
            "micro_segment_length_m": MICRO_SEGMENT_LENGTH_M,
            "micro_segment_count": len(micro_segments),
        },
        "search_context": {
            "geographic_anchors": anchors,
            "queries": anchor_queries,
            "route_waypoints": route_waypoints,
        },
        "segments": segments,
        "evidence_summary": {
            "candidate_count": 0,
            "candidate_observation_count": 0,
            "admitted_count": 0,
            "recent_count": 0,
            "priority_segment_admitted_count": 0,
            "clue_count": 0,
            "verified_web_clue_count": 0,
            "search_result_only_count": 0,
            "blocked_web_clue_count": 0,
            "discovered_route_file_count": 0,
            "rejected_count": 0,
        },
        "evidence": [],
        "clues": [],
        "place_node_mapping": {
            "status": "pending",
            "method": "structured_editorial_mapping",
            "provider": None,
            "model": None,
            "nodes": [],
            "source_routes": [],
            "segment_ledger": [],
            "conflicts": [],
            "limitations": [],
        },
        "web_text_risk": {
            "status": "pending",
            "model": None,
            "input_source_count": 0,
            "input_verified_source_count": 0,
            "input_search_excerpt_count": 0,
            "scope": "web_text_to_cumulative_segments",
            "overall_level": "unknown",
            "overall_summary": "等待已核验网页正文。",
            "segments": [],
            "conflicts": [],
            "limitations": [
                "该实验不使用原始 GPX、坐标、高程或坡度；只使用累计里程段。"
            ],
        },
        "editorial_risk": {
            "status": "pending",
            "model": None,
            "provider": None,
            "scope": "editorial_risk",
            "conclusion": "等待 AI 综合风险推理。",
            "summary": "",
            "scores": {},
            "segments": [],
            "limitations": [],
        },
        "provenance": {
            "geometry_engine_version": GEOMETRY_VERSION,
            "elevation_method": "distance-resample-25m/1.0",
            "slope_method": "centered-window-100m/1.0",
            "evidence_policy_version": "route-existence/3.0",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "ai_status": "pending",
            "model": "deepseek-v4-pro",
        },
    }
    return refresh_report_semantics(report), search_packages
