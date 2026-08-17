"""Facts-only report copy and independent terrain/evidence focus selection."""

from __future__ import annotations

from typing import Dict, List


def terrain_focus(terrain: Dict) -> Dict:
    p95 = terrain.get("grade_abs_p95_percent") or 0
    max_slope = terrain.get("max_slope_percent") or 0
    spans = terrain.get("continuous_steep_m") or {}
    continuous_20 = spans.get("20", 0) or 0
    continuous_15 = spans.get("15", 0) or 0
    if p95 >= 30 or continuous_20 >= 500:
        level = "high"
    elif p95 >= 20 or continuous_15 >= 500:
        level = "notable"
    else:
        level = "normal"
    facts: List[str] = []
    if p95:
        facts.append("P95坡度{}%".format(p95))
    if max_slope:
        facts.append("100米窗口最大坡度{}%".format(max_slope))
    if continuous_20:
        facts.append("连续≥20%约{}米".format(continuous_20))
    return {"level": level, "facts": facts}


def _terrain_rank(segment: Dict):
    terrain = segment.get("terrain", {})
    focus = segment.get("terrain_focus") or terrain_focus(terrain)
    return (
        {"normal": 0, "notable": 1, "high": 2}.get(focus["level"], 0),
        terrain.get("max_slope_percent") or 0,
        terrain.get("grade_abs_p95_percent") or 0,
        terrain.get("ascent_m") or 0,
    )


def refresh_report_semantics(report: Dict) -> Dict:
    segments = report.get("segments", [])
    if not segments:
        return report
    for segment in segments:
        segment["terrain_focus"] = terrain_focus(segment.get("terrain", {}))
        status = segment.get("route_status", "insufficient_evidence")
        if status == "confirmed_traversed":
            segment["priority"] = "normal"
            segment["conclusion"] = "有重复通过记录"
            segment["summary"] = "多条独立轨迹连续覆盖这一段。"
        elif status == "partially_supported":
            segment["priority"] = "elevated"
            segment["conclusion"] = "找到部分对应轨迹"
            segment["summary"] = "已有轨迹文件与这一段形成部分几何重合。"
        elif status == "possible_no_route":
            high_terrain = segment["terrain_focus"]["level"] == "high"
            segment["priority"] = "highest" if high_terrain else "high"
            segment["conclusion"] = "存在明确的连接异常证据"
            segment["summary"] = "可核验的负面证据与目标路段直接相关。"
        else:
            segment["priority"] = "unknown"
            segment["conclusion"] = "暂无逐段轨迹文件证据"
            segment["summary"] = (
                "这一段的地形指标已计算，暂时没有可逐段比对的轨迹文件。"
            )

    terrain_segment = max(segments, key=_terrain_rank)
    negative_segments = [
        segment
        for segment in segments
        if segment.get("route_status") == "possible_no_route"
    ]
    evidence_segment = (
        max(negative_segments, key=_terrain_rank)
        if negative_segments
        else None
    )
    priority_segment = evidence_segment or terrain_segment
    summary = report.setdefault("evidence_summary", {})
    admitted = summary.get("admitted_count", 0) or 0
    clues = summary.get("clue_count", 0) or 0
    if admitted:
        conclusion = "已用 {} 条轨迹文件完成逐段比对".format(admitted)
    elif clues:
        conclusion = "找到 {} 条相关网页线索，尚不能确认具体重合路段".format(
            clues
        )
    else:
        conclusion = "暂时没有能与目标路线逐段比对的轨迹文件"
    report["overall"] = {
        "conclusion": conclusion,
        "summary": "{}–{} km 的确定性地形指标最突出。".format(
            terrain_segment["start_km"],
            terrain_segment["end_km"],
        ),
        "terrain_focus_segment_id": terrain_segment["id"],
        "evidence_focus_segment_id": (
            evidence_segment["id"] if evidence_segment else None
        ),
        "priority_segment_id": priority_segment["id"],
    }
    summary["priority_segment_admitted_count"] = len(
        {
            item.get("source", {}).get("track_id")
            or item.get("source", {}).get("entity_id")
            for item in report.get("evidence", [])
            if item.get("segment_id") == priority_segment["id"]
            and item.get("status") == "admitted"
        }
    )
    return report
