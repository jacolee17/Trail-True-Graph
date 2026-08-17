"""Deterministic matching between route analysis units and private tracks."""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional, Sequence

try:
    from route_engine import RoutePoint
except ModuleNotFoundError:
    from .route_engine import RoutePoint

OVERLAP_TOLERANCE_M = 80.0
CONTINUOUS_RATIO = 0.8


def _point_to_segment_m(
    latitude: float,
    longitude: float,
    start: RoutePoint,
    end: RoutePoint,
) -> float:
    reference_latitude = math.radians(latitude)
    scale_x = 111_320 * math.cos(reference_latitude)
    scale_y = 110_540
    start_x = (start.longitude - longitude) * scale_x
    start_y = (start.latitude - latitude) * scale_y
    end_x = (end.longitude - longitude) * scale_x
    end_y = (end.latitude - latitude) * scale_y
    delta_x = end_x - start_x
    delta_y = end_y - start_y
    length_squared = delta_x * delta_x + delta_y * delta_y
    if length_squared <= 0:
        return math.hypot(start_x, start_y)
    ratio = max(
        0.0,
        min(1.0, -(start_x * delta_x + start_y * delta_y) / length_squared),
    )
    return math.hypot(
        start_x + ratio * delta_x,
        start_y + ratio * delta_y,
    )


def _distance_to_route_m(
    coordinate: Dict[str, float],
    candidate_points: Sequence[RoutePoint],
) -> float:
    latitude = coordinate["latitude"]
    longitude = coordinate["longitude"]
    nearest = float("inf")
    for start, end in zip(candidate_points, candidate_points[1:]):
        if end.break_before:
            continue
        if (
            abs(start.latitude - latitude) > 0.02
            and abs(end.latitude - latitude) > 0.02
        ) or (
            abs(start.longitude - longitude) > 0.02
            and abs(end.longitude - longitude) > 0.02
        ):
            continue
        nearest = min(
            nearest,
            _point_to_segment_m(latitude, longitude, start, end),
        )
        if nearest <= OVERLAP_TOLERANCE_M:
            return nearest
    return nearest


def match_segment(
    search_package: Dict,
    candidate_points: Sequence[RoutePoint],
) -> Optional[Dict]:
    candidate_parts: List[List[RoutePoint]] = []
    for point in candidate_points:
        if point.break_before or not candidate_parts:
            candidate_parts.append([point])
        else:
            candidate_parts[-1].append(point)
    candidate_parts = [part for part in candidate_parts if len(part) >= 2]

    covered_by_id: Dict[str, Dict] = {}
    runs: List[List[Dict]] = []
    for part in candidate_parts:
        part_covered = [
            unit
            for unit in search_package.get("micro_segments", [])
            if _distance_to_route_m(unit["center"], part)
            <= OVERLAP_TOLERANCE_M
        ]
        for unit in part_covered:
            covered_by_id[unit["id"]] = unit
        part_runs: List[List[Dict]] = []
        for unit in sorted(part_covered, key=lambda item: item["start_m"]):
            if (
                not part_runs
                or unit["start_m"] > part_runs[-1][-1]["end_m"] + 1
            ):
                part_runs.append([unit])
            else:
                part_runs[-1].append(unit)
        runs.extend(part_runs)

    covered = list(covered_by_id.values())
    if not covered:
        return None
    longest = max(runs, key=lambda run: sum(item["length_m"] for item in run))
    covered_m = sum(unit["length_m"] for unit in covered)
    continuous_m = sum(unit["length_m"] for unit in longest)
    segment_m = max(
        1,
        (search_package["end_km"] - search_package["start_km"]) * 1000,
    )
    return {
        "start_km": round(min(item["start_m"] for item in covered) / 1000, 2),
        "end_km": round(max(item["end_m"] for item in covered) / 1000, 2),
        "length_km": round(covered_m / 1000, 2),
        "coverage_ratio": round(min(1.0, covered_m / segment_m), 3),
        "longest_continuous_km": round(continuous_m / 1000, 2),
        "continuous_start_km": round(longest[0]["start_m"] / 1000, 2),
        "continuous_end_km": round(longest[-1]["end_m"] / 1000, 2),
        "continuous_ratio": round(min(1.0, continuous_m / segment_m), 3),
        "continuous": continuous_m / segment_m >= CONTINUOUS_RATIO,
        "method": "backend_geometry_v2",
        "covered_unit_ids": [unit["id"] for unit in covered],
    }


def match_library(
    search_packages: List[Dict],
    records: List[Dict],
    point_loader,
) -> Dict:
    matches = []
    skipped = []
    for record in records:
        try:
            points = point_loader(record)
        except Exception as error:
            skipped.append(
                {
                    "track_id": record.get("track_id"),
                    "reason": type(error).__name__,
                }
            )
            continue
        segment_matches = []
        for package in search_packages:
            overlap = match_segment(package, points)
            if overlap:
                segment_matches.append(
                    {
                        "segment_id": package["segment_id"],
                        "overlap": overlap,
                    }
                )
        if segment_matches:
            matches.append(
                {
                    "track": record,
                    "segments": segment_matches,
                }
            )
    return {
        "library_track_count": len(records),
        "matched_track_count": len(matches),
        "matches": matches,
        "skipped": skipped,
    }


def _recent(value: Optional[str]) -> bool:
    if not value:
        return False
    cutoff = datetime.now(timezone.utc).date() - timedelta(days=365)
    try:
        return date.fromisoformat(value) >= cutoff
    except ValueError:
        return False


def apply_library_matches(report: Dict, result: Dict) -> Dict:
    """Merge private-library facts without deleting existing web evidence."""
    evidence = report.setdefault("evidence", [])
    segment_map = {segment["id"]: segment for segment in report["segments"]}
    known = {
        (item.get("source", {}).get("track_id"), item.get("segment_id"))
        for item in evidence
    }
    matched_dates = []
    for match in result["matches"]:
        track = match["track"]
        if track.get("activity_date"):
            matched_dates.append(track["activity_date"])
        else:
            continue
        for segment_match in match["segments"]:
            segment_id = segment_match["segment_id"]
            identity = (track["track_id"], segment_id)
            if identity in known:
                continue
            overlap = segment_match["overlap"]
            evidence_id = "ev_{:03d}".format(len(evidence) + 1)
            evidence.append(
                {
                    "id": evidence_id,
                    "segment_id": segment_id,
                    "type": (
                        "direct_overlap"
                        if overlap["continuous"]
                        else "partial_overlap"
                    ),
                    "status": "admitted",
                    "source": {
                        "provider": track.get("source_provider") or "private_import",
                        "url": track.get("source_url"),
                        "title": track["name"],
                        "entity_id": track.get("source_entity_id")
                        or track["track_id"],
                        "track_id": track["track_id"],
                        "route_file_url": None,
                    },
                    "activity": {
                        "date": track.get("activity_date"),
                        "direction": "unknown",
                    },
                    "overlap": overlap,
                    "excerpt": "私有轨迹库几何匹配。",
                    "validation": {
                        "url_retrieved": False,
                        "excerpt_matched": False,
                        "identity_deduplicated": True,
                        "geometry_conflict": False,
                    },
                    "models": {
                        "primary": None,
                        "reviewer": None,
                        "agreement": "not_applicable",
                    },
                }
            )
            segment_map[segment_id]["evidence_ids"].append(evidence_id)
            known.add(identity)

    for segment in report["segments"]:
        items = [
            item
            for item in evidence
            if item["segment_id"] == segment["id"]
            and item["overlap"].get("method", "").startswith("backend_geometry")
        ]
        track_ids = {
            item["source"].get("track_id") or item["source"].get("entity_id")
            for item in items
        }
        recent_ids = {
            item["source"].get("track_id") or item["source"].get("entity_id")
            for item in items
            if _recent(item["activity"].get("date"))
        }
        continuous_ids = {
            item["source"].get("track_id") or item["source"].get("entity_id")
            for item in items
            if item["overlap"].get("continuous")
            or item["overlap"].get("coverage_ratio", 0) >= CONTINUOUS_RATIO
        }
        if len(continuous_ids) >= 2 and recent_ids:
            status = "confirmed_traversed"
            conclusion = "有重复通过记录"
            summary = "私有轨迹库中有多条轨迹连续覆盖这一段。"
            priority = "normal"
        elif track_ids:
            status = "partially_supported"
            conclusion = "找到部分对应轨迹"
            summary = "私有轨迹库中有轨迹覆盖这一段的部分或大部分。"
            priority = "elevated"
        else:
            status = segment.get("route_status", "insufficient_evidence")
            conclusion = segment.get("conclusion", "暂时没找到对应轨迹")
            summary = segment.get("summary", "这一段暂时没有找到能对上的轨迹。")
            priority = segment.get("priority", "unknown")
        latest = max(
            (
                item["activity"]["date"]
                for item in items
                if item["activity"].get("date")
            ),
            default=None,
        )
        segment["route_status"] = status
        segment["conclusion"] = conclusion
        segment["summary"] = summary
        segment["priority"] = priority
        covered_units = {
            unit_id
            for item in items
            for unit_id in item["overlap"].get("covered_unit_ids", [])
        }
        segment_length_km = max(0.001, segment["end_km"] - segment["start_km"])
        union_ratio = min(1.0, len(covered_units) * 0.2 / segment_length_km)
        segment["route_existence"] = {
            "admitted_track_count": len(track_ids),
            "recent_track_count": len(recent_ids),
            "latest_activity_date": latest,
            "coverage_ratio": round(
                max(
                    [union_ratio]
                    + [
                        item["overlap"].get("coverage_ratio", 0)
                        for item in items
                    ]
                ),
                3,
            ),
            "longest_continuous_km": max(
                (
                    item["overlap"].get(
                        "longest_continuous_km",
                        item["overlap"].get("length_km", 0),
                    )
                    for item in items
                ),
                default=0,
            ),
            "continuous_track_count": len(continuous_ids),
            "continuous_traversal_status": status,
        }

    evidence_summary = report.setdefault("evidence_summary", {})
    admitted_ids = {
        item["source"].get("track_id") or item["source"].get("entity_id")
        for item in evidence
        if item.get("status") == "admitted"
    }
    recent_ids = {
        item["source"].get("track_id") or item["source"].get("entity_id")
        for item in evidence
        if item.get("status") == "admitted" and _recent(item["activity"].get("date"))
    }
    evidence_summary["admitted_count"] = len(admitted_ids)
    evidence_summary["recent_count"] = len(recent_ids)
    evidence_summary["candidate_count"] = max(
        evidence_summary.get("candidate_count", 0),
        len(admitted_ids) + evidence_summary.get("clue_count", 0),
    )
    report["route_library"] = {
        "track_count": result["library_track_count"],
        "matched_track_count": result["matched_track_count"],
        "latest_activity_date": max(matched_dates, default=None),
        "skipped_track_count": len(result["skipped"]),
    }
    ranked = sorted(
        report["segments"],
        key=lambda item: (
            {
                "possible_no_route": 4,
                "insufficient_evidence": 3,
                "partially_supported": 2,
                "confirmed_traversed": 1,
            }.get(item["route_status"], 0),
            item["terrain"].get("max_slope_percent") or 0,
            item["terrain"].get("descent_m") or 0,
        ),
        reverse=True,
    )
    priority = ranked[0]
    if all(
        item["route_status"] == "insufficient_evidence"
        for item in report["segments"]
    ):
        conclusion = "暂时没找到能和这条路线完整对上的轨迹"
    elif any(
        item["route_status"] == "confirmed_traversed"
        for item in report["segments"]
    ):
        conclusion = "部分路段有多条轨迹连续通过"
    else:
        conclusion = "找到部分与路线对应的历史轨迹"
    report["overall"] = {
        "conclusion": conclusion,
        "summary": "{} km–{} km：{}".format(
            priority["start_km"],
            priority["end_km"],
            priority["summary"],
        ),
        "priority_segment_id": priority["id"],
    }
    evidence_summary["priority_segment_admitted_count"] = len(
        {
            item["source"].get("track_id") or item["source"].get("entity_id")
            for item in evidence
            if item["segment_id"] == priority["id"]
            and item.get("status") == "admitted"
        }
    )
    return report
