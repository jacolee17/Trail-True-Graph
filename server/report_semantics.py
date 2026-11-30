"""Facts-only report copy and independent terrain/evidence focus selection."""

from __future__ import annotations

from typing import Dict, List


TEXT_RISK_RANK = {
    "unknown": 0,
    "low": 1,
    "moderate": 2,
    "high": 3,
}

TEXT_RISK_LABEL = {
    "unknown": "风险信息不足",
    "low": "较低风险",
    "moderate": "中等风险",
    "high": "较高风险",
}

EDITORIAL_PRIORITY = {
    "unknown": "unknown",
    "low": "normal",
    "moderate": "elevated",
    "high": "high",
    "critical": "highest",
}

EDITORIAL_LABEL = {
    "unknown": "风险待定",
    "low": "较低风险",
    "moderate": "中等风险",
    "high": "高风险",
    "critical": "最高风险",
}


def _format_km(value) -> str:
    number = float(value)
    return str(int(number)) if number.is_integer() else str(number)


def terrain_focus(terrain: Dict) -> Dict:
    mean = terrain.get("grade_abs_mean_percent") or 0
    p95 = terrain.get("grade_abs_p95_percent") or 0
    spans = terrain.get("continuous_steep_m") or {}
    continuous_20 = spans.get("20", 0) or 0
    continuous_15 = spans.get("15", 0) or 0
    if (
        terrain.get("grade_abs_mean_percent") is None
        and terrain.get("grade_abs_p95_percent") is None
    ) or terrain.get("elevation_coverage_ratio", 1) < 0.999999:
        level = "unknown"
    elif p95 >= 30 or continuous_20 >= 500:
        level = "high"
    elif p95 >= 20 or continuous_15 >= 500:
        level = "notable"
    else:
        level = "normal"
    facts: List[str] = []
    if mean:
        facts.append("平均坡度{}%".format(mean))
    if p95:
        facts.append("P95坡度{}%".format(p95))
    if continuous_20:
        facts.append("连续≥20%约{}米".format(continuous_20))
    return {"level": level, "facts": facts}


def _terrain_rank(segment: Dict):
    terrain = segment.get("terrain", {})
    focus = segment.get("terrain_focus") or terrain_focus(terrain)
    return (
        {"unknown": -1, "normal": 0, "notable": 1, "high": 2}.get(focus["level"], 0),
        terrain.get("grade_abs_mean_percent") or 0,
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


def apply_web_text_segment_inference(report: Dict) -> Dict:
    text_result = report.get("web_text_risk") or {}
    if text_result.get("status") != "completed":
        return report

    target_segments = {
        segment.get("id"): segment
        for segment in report.get("segments", [])
        if segment.get("id")
    }
    mapped_by_target: Dict[str, List[Dict]] = {}
    for inference in text_result.get("segments", []):
        if (
            not isinstance(inference, dict)
            or inference.get("mapping_status")
            != "approximate_target_segments"
        ):
            continue
        for segment_id in inference.get("target_segment_ids", []):
            if segment_id in target_segments:
                mapped_by_target.setdefault(segment_id, []).append(inference)

    applied_segments = []
    for segment_id, inferences in mapped_by_target.items():
        segment = target_segments[segment_id]
        if segment.get("route_status") != "insufficient_evidence":
            continue
        strongest = max(
            inferences,
            key=lambda item: TEXT_RISK_RANK.get(
                item.get("risk_level", "unknown"),
                0,
            ),
        )
        risk_level = strongest.get("risk_level", "unknown")
        facts = [
            fact
            for item in inferences
            for fact in item.get("facts", [])
            if fact
        ]
        urls = sorted(
            {
                url
                for item in inferences
                for url in item.get("source_urls", [])
                if url
            }
        )
        segment["text_inference"] = {
            "status": "approximate_text_mapping",
            "risk_level": risk_level,
            "source_count": len(urls),
            "source_urls": urls,
            "facts": facts[:8],
            "mapping_basis": strongest.get("mapping_basis", ""),
        }
        segment["conclusion"] = "网页文本推断：{}".format(
            TEXT_RISK_LABEL[risk_level]
        )
        fact_summary = facts[0] if facts else strongest.get("mapping_basis", "")
        if fact_summary.startswith("原文："):
            fact_summary = fact_summary[3:].strip()
        fact_copy = (
            "原文事实：{}。".format(fact_summary)
            if fact_summary
            else ""
        )
        segment["summary"] = (
            "按路线名称、途经节点和总里程推断，这些网页描述大致覆盖本段。"
            "{}这不是轨迹几何重合。".format(fact_copy)
        )
        applied_segments.append(segment)

    text_result["applied_target_segment_count"] = len(applied_segments)
    if not applied_segments:
        return report

    known_risk_segments = [
        segment
        for segment in applied_segments
        if segment["text_inference"]["risk_level"] != "unknown"
    ]
    if known_risk_segments:
        focus = max(
            known_risk_segments,
            key=lambda segment: (
                TEXT_RISK_RANK.get(
                    segment.get("text_inference", {}).get(
                        "risk_level",
                        "unknown",
                    ),
                    0,
                ),
                _terrain_rank(segment),
            ),
        )
        risk_label = TEXT_RISK_LABEL[
            focus["text_inference"]["risk_level"]
        ]
        conclusion = "网页文本推断：{}–{} km 为{}".format(
            _format_km(focus["start_km"]),
            _format_km(focus["end_km"]),
            risk_label,
        )
        priority_segment_id = focus["id"]
    else:
        start_km = min(segment["start_km"] for segment in applied_segments)
        end_km = max(segment["end_km"] for segment in applied_segments)
        conclusion = (
            "网页文本推断：{}–{} km 可能有相关路线描述，风险信息不足"
        ).format(_format_km(start_km), _format_km(end_km))
        priority_segment_id = report.get("overall", {}).get(
            "priority_segment_id",
            applied_segments[0]["id"],
        )
    report["overall"] = {
        **report.get("overall", {}),
        "conclusion": conclusion,
        "summary": (
            "按网页路线名称、途经节点、总里程和活动描述推断覆盖段；"
            "未使用候选轨迹坐标，不代表几何重合。"
        ),
        "text_inference_focus_segment_id": priority_segment_id,
        "priority_segment_id": priority_segment_id,
    }
    return report


def apply_editorial_risk(report: Dict) -> Dict:
    editorial = report.get("editorial_risk") or {}
    if editorial.get("status") != "completed":
        if editorial.get("status") in {"not_available", "failed", "needs_reanalysis"}:
            for segment in report.get("segments", []):
                segment.pop("editorial_risk", None)
            report.setdefault("overall", {}).update(
                conclusion=editorial.get("conclusion") or "综合风险待定",
                summary=editorial.get("summary") or "轨迹与地形事实仍可查看。",
            )
        return report
    segment_map = {
        item.get("id"): item
        for item in report.get("segments", [])
        if item.get("id")
    }
    applied = []
    for assessment in editorial.get("segments", []):
        segment = segment_map.get(assessment.get("segment_id"))
        if not segment:
            continue
        segment["editorial_risk"] = assessment
        segment["conclusion"] = (
            assessment.get("conclusion")
            or EDITORIAL_LABEL.get(
                assessment.get("risk_level"),
                "风险待判断",
            )
        )
        segment["summary"] = assessment.get("rationale") or (
            "AI 将网页路线旁证与确定性地形、体能数据综合判断。"
        )
        applied.append(segment)

    scores = editorial.get("scores") or {}
    overall_score = scores.get("overall")
    overall = report.setdefault("overall", {})
    if overall_score is not None:
        overall["conclusion"] = "综合风险 {} / 10".format(overall_score)
        overall["summary"] = (
            editorial.get("conclusion")
            or editorial.get("summary")
            or ""
        )
        overall["editorial_scores"] = scores
        overall["editorial_method"] = editorial.get(
            "method",
            "editorial_inference",
        )
    else:
        overall["conclusion"] = editorial.get("conclusion") or "综合风险待定"
        overall["summary"] = editorial.get("summary") or "部分数据缺失，不能给出完整风险评分。"
        overall.pop("editorial_scores", None)
    if applied:
        focus = max(
            applied,
            key=lambda item: (
                {
                    "low": 0,
                    "moderate": 1,
                    "high": 2,
                    "critical": 3,
                }.get(
                    item.get("editorial_risk", {}).get("risk_level"),
                    0,
                ),
                _terrain_rank(item),
            ),
        )
        overall["editorial_focus_segment_id"] = focus["id"]
        overall["priority_segment_id"] = focus["id"]
    return report


def apply_report_presentation(report: Dict) -> Dict:
    """Map independent facts into the visual vocabulary of the backed-up UI."""
    display_rank = {
        "unknown": 0,
        "normal": 1,
        "elevated": 2,
        "high": 3,
        "highest": 4,
    }
    for segment in report.get("segments", []):
        route_status = segment.get("route_status", "insufficient_evidence")
        terrain_level = segment.get("terrain_focus", {}).get("level", "normal")
        text_level = segment.get("text_inference", {}).get(
            "risk_level",
            "unknown",
        )
        editorial_level = segment.get("editorial_risk", {}).get("risk_level")
        if editorial_level in EDITORIAL_PRIORITY:
            display_priority = EDITORIAL_PRIORITY[editorial_level]
            display_level = EDITORIAL_LABEL[editorial_level]
        elif route_status == "confirmed_traversed":
            display_priority = "normal"
            display_level = "重复通过"
        elif route_status == "partially_supported":
            display_priority = "elevated"
            display_level = "部分重合"
        elif route_status == "possible_no_route":
            display_priority = (
                "highest" if terrain_level == "high" else "high"
            )
            display_level = (
                "异常叠加"
                if display_priority == "highest"
                else "连接异常"
            )
        elif text_level == "high":
            display_priority = (
                "highest" if terrain_level == "high" else "high"
            )
            display_level = "文本高风险"
        elif text_level == "moderate":
            display_priority = (
                "high" if terrain_level == "high" else "elevated"
            )
            display_level = "文本中风险"
        elif terrain_level == "high":
            display_priority = "high"
            display_level = "地形突出"
        elif terrain_level == "notable":
            display_priority = "elevated"
            display_level = "地形关注"
        else:
            display_priority = "unknown"
            display_level = (
                "相关路线描述"
                if segment.get("text_inference")
                else "暂无轨迹文件"
            )
        segment["presentation"] = {
            "priority": display_priority,
            "level": display_level,
        }

    segments = report.get("segments", [])
    if not segments:
        return report
    focus = max(
        segments,
        key=lambda segment: (
            display_rank.get(
                segment.get("presentation", {}).get("priority", "unknown"),
                0,
            ),
            _terrain_rank(segment),
        ),
    )
    overall = report.setdefault("overall", {})
    overall["presentation_priority"] = focus["presentation"]["priority"]
    overall["presentation_focus_segment_id"] = focus["id"]
    if overall.get("editorial_focus_segment_id"):
        overall["priority_segment_id"] = overall[
            "editorial_focus_segment_id"
        ]
    elif overall.get("text_inference_focus_segment_id"):
        overall["priority_segment_id"] = overall[
            "text_inference_focus_segment_id"
        ]
    else:
        overall["priority_segment_id"] = focus["id"]
    return report
