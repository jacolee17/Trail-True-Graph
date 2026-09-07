"""Deterministic calibration for AI-authored editorial risk reports."""

from __future__ import annotations

from typing import Dict, List


LEVEL_RANK = {
    "low": 0,
    "moderate": 1,
    "high": 2,
    "critical": 3,
}


def _score(value: object) -> float:
    try:
        return max(0.0, min(10.0, float(value or 0)))
    except (TypeError, ValueError):
        return 0.0


def _terrain_floor(report: Dict) -> float:
    terrain = report.get("terrain_summary") or {}
    try:
        p95 = max(0.0, float(terrain.get("grade_abs_p95_percent") or 0))
        maximum = max(0.0, float(terrain.get("max_slope_percent") or 0))
        steep_30 = max(
            0.0,
            float((terrain.get("continuous_steep_m") or {}).get("30") or 0),
        )
    except (TypeError, ValueError):
        return 0.0
    if not p95 and not maximum:
        return 0.0
    return min(10.0, 2.3 + p95 / 10 + maximum / 30 + steep_30 / 1000)


def _endurance_floor(report: Dict) -> float:
    route = report.get("route") or {}
    try:
        distance = max(0.0, float(route.get("distance_km") or 0))
        ascent = max(
            0.0,
            float(route.get("raw_ascent_m") or route.get("ascent_m") or 0),
        )
        descent = max(
            0.0,
            float(route.get("raw_descent_m") or route.get("descent_m") or 0),
        )
    except (TypeError, ValueError):
        return 0.0
    return min(10.0, distance / 10 + ascent / 1000 + descent / 2200)


def _road_floor(report: Dict) -> float:
    ledger = (report.get("place_node_mapping") or {}).get(
        "segment_ledger",
        [],
    )
    if not ledger:
        return 0.0
    weights = {
        "core_route": 5.0,
        "peripheral": 7.0,
        "weak": 8.5,
        "none": 9.0,
    }
    value = sum(
        weights.get(item.get("evidence_strength"), 9.0)
        for item in ledger
    ) / len(ledger)
    all_unmatched = all(
        int(
            (segment.get("route_existence") or {}).get(
                "admitted_track_count",
                0,
            )
            or 0
        )
        == 0
        for segment in report.get("segments", [])
    )
    if all_unmatched:
        value += 0.8
    has_negative = any(
        marker in " ".join(item.get("facts", []))
        for item in ledger
        for marker in ("封路", "断路", "重复终止", "连接异常", "无法通行")
    )
    return min(10.0 if has_negative else 8.0, value)


def _terrain_level(terrain: Dict) -> str:
    maximum = float(terrain.get("max_slope_percent") or 0)
    p95 = float(terrain.get("grade_abs_p95_percent") or 0)
    steep = terrain.get("continuous_steep_m") or {}
    steep_20 = float(steep.get("20") or 0)
    steep_30 = float(steep.get("30") or 0)
    if maximum >= 55 and steep_30 >= 250:
        return "critical"
    if maximum >= 40 or p95 >= 30 or steep_20 >= 500:
        return "high"
    if maximum >= 25 or p95 >= 18:
        return "moderate"
    return "low"


def _endurance_level(segment: Dict, route_distance: float) -> str:
    terrain = segment.get("terrain") or {}
    ascent = float(terrain.get("ascent_m") or 0)
    descent = float(terrain.get("descent_m") or 0)
    progress = float(segment.get("start_km") or 0) / max(route_distance, 1)
    if progress >= 0.5 and (ascent >= 350 or descent >= 450):
        return "high"
    if ascent >= 350 or descent >= 450 or progress >= 0.75:
        return "moderate"
    return "low"


def _road_levels(ledger: List[Dict]) -> Dict[str, str]:
    core_ids = [
        item.get("segment_id")
        for item in ledger
        if item.get("evidence_strength") == "core_route"
    ]
    transition_id = core_ids[-1] if len(core_ids) > 1 else None
    levels = {}
    for item in ledger:
        segment_id = item.get("segment_id")
        strength = item.get("evidence_strength")
        if strength == "core_route":
            levels[segment_id] = (
                "moderate" if segment_id == transition_id else "low"
            )
        elif strength == "peripheral":
            levels[segment_id] = "moderate"
        else:
            levels[segment_id] = "high"
    return levels


def calibrate_editorial_risk(report: Dict, editorial: Dict) -> Dict:
    model_scores = {
        key: round(_score((editorial.get("scores") or {}).get(key)), 1)
        for key in ("road_condition", "terrain", "endurance", "overall")
    }
    road = max(model_scores["road_condition"], _road_floor(report))
    terrain = max(model_scores["terrain"], _terrain_floor(report))
    endurance = max(model_scores["endurance"], _endurance_floor(report))
    overall = max(
        model_scores["overall"],
        0.3 * road + 0.35 * terrain + 0.35 * endurance,
    )
    editorial["model_scores"] = model_scores
    editorial["scores"] = {
        "road_condition": round(min(10.0, road), 1),
        "terrain": round(min(10.0, terrain), 1),
        "endurance": round(min(10.0, endurance), 1),
        "overall": round(min(10.0, overall), 1),
    }
    editorial["score_calibration"] = {
        "method": "ledger-terrain-endurance/1.0",
        "model_scores_preserved": True,
    }

    ledger = (report.get("place_node_mapping") or {}).get(
        "segment_ledger",
        [],
    )
    ledger_by_id = {
        item.get("segment_id"): item
        for item in ledger
        if item.get("segment_id")
    }
    road_levels = _road_levels(ledger)
    report_segments = {
        item.get("id"): item
        for item in report.get("segments", [])
        if item.get("id")
    }
    route_distance = float(
        (report.get("route") or {}).get("distance_km") or 0
    )
    for item in editorial.get("segments", []):
        segment_id = item.get("segment_id")
        segment = report_segments.get(segment_id, {})
        terrain_data = segment.get("terrain") or {}
        terrain_level = _terrain_level(terrain_data)
        endurance_level = _endurance_level(segment, route_distance)
        road_level = road_levels.get(
            segment_id,
            item.get("road_condition_level", "high"),
        )
        ascent = float(terrain_data.get("ascent_m") or 0)
        critical_coupling = (
            terrain_level == "critical"
            and (
                (
                    road_level == "high"
                    and ascent >= 350
                )
                or ascent >= 500
            )
        )
        if critical_coupling:
            overall_level = "critical"
        else:
            overall_level = max(
                (road_level, terrain_level, endurance_level),
                key=lambda value: LEVEL_RANK[value],
            )
            if overall_level == "critical":
                overall_level = "high"
        item.update(
            {
                "road_condition_level": road_level,
                "terrain_level": terrain_level,
                "endurance_level": endurance_level,
                "overall_level": overall_level,
                "risk_level": overall_level,
                "evidence_strength": ledger_by_id.get(
                    segment_id,
                    {},
                ).get("evidence_strength", "none"),
            }
        )
    editorial["method"] = "editorial_inference_calibrated"
    return editorial
