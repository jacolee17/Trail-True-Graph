"""Deterministic calibration for AI-authored editorial risk reports."""

from __future__ import annotations

from copy import deepcopy
import math
import re
from typing import Dict, List

CALIBRATION_VERSION = "ledger-terrain-endurance/2.0"


LEVEL_RANK = {
    "unknown": -1,
    "low": 0,
    "moderate": 1,
    "high": 2,
    "critical": 3,
}
LEVEL_LABEL = {
    "unknown": "风险待定",
    "low": "低风险",
    "moderate": "中等风险",
    "high": "高风险",
    "critical": "最高风险",
}
AXIS_LABEL = {
    "unknown": "待定",
    "low": "低",
    "moderate": "中",
    "high": "高",
    "critical": "很高",
}
EVIDENCE_LABEL = {
    "core_route": "核心路线旁证",
    "peripheral": "外围路线旁证",
    "weak": "弱旁证",
    "none": "无分段旁证",
}


def _score(value: object) -> float:
    try:
        number = float(value or 0)
        return max(0.0, min(10.0, number)) if math.isfinite(number) else 0.0
    except (TypeError, ValueError):
        return 0.0


def _terrain_floor(report: Dict) -> float:
    terrain = report.get("terrain_summary") or {}
    try:
        mean = max(
            0.0,
            float(terrain.get("grade_abs_mean_percent") or 0),
        )
        p95 = max(0.0, float(terrain.get("grade_abs_p95_percent") or 0))
        steep_30 = max(
            0.0,
            float((terrain.get("continuous_steep_m") or {}).get("30") or 0),
        )
    except (TypeError, ValueError):
        return 0.0
    if not mean and not p95:
        return 0.0
    return min(10.0, 2.3 + mean / 10 + p95 / 10 + steep_30 / 1000)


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
    segments = {item["id"]: item for item in report.get("segments", [])}
    value = sum(
        2.0 if segments.get(item.get("segment_id"), {}).get("route_status") == "confirmed_traversed"
        and not _has_negative(item) else weights.get(item.get("evidence_strength"), 9.0)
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
    has_negative = any(_has_negative(item) for item in ledger)
    return min(10.0 if has_negative else 8.0, value)


def _terrain_level(terrain: Dict) -> str:
    if (
        terrain.get("grade_abs_mean_percent") is None
        and terrain.get("grade_abs_p95_percent") is None
    ) or terrain.get("elevation_coverage_ratio", 1) < 0.999999:
        return "unknown"
    mean = float(terrain.get("grade_abs_mean_percent") or 0)
    p95 = float(terrain.get("grade_abs_p95_percent") or 0)
    steep = terrain.get("continuous_steep_m") or {}
    steep_20 = float(steep.get("20") or 0)
    steep_30 = float(steep.get("30") or 0)
    if p95 >= 35 and steep_30 >= 250:
        return "critical"
    if mean >= 10 or p95 >= 30 or steep_20 >= 500:
        return "high"
    if mean >= 6 or p95 >= 18:
        return "moderate"
    return "low"


def _endurance_level(segment: Dict, route_distance: float) -> str:
    terrain = segment.get("terrain") or {}
    if (
        terrain.get("ascent_m") is None or terrain.get("descent_m") is None
        or terrain.get("elevation_coverage_ratio", 1) < 0.999999
    ):
        return "unknown"
    ascent = float(terrain.get("ascent_m") or 0)
    descent = float(terrain.get("descent_m") or 0)
    progress = float(segment.get("start_km") or 0) / max(route_distance, 1)
    if progress >= 0.5 and (ascent >= 350 or descent >= 450):
        return "high"
    if ascent >= 350 or descent >= 450 or progress >= 0.75:
        return "moderate"
    return "low"


def _terrain_rationale(terrain: Dict) -> str:
    facts = []
    coverage = terrain.get("elevation_coverage_ratio")
    if coverage is not None and coverage < 0.999999:
        facts.append("有效高程覆盖{}%".format(round(coverage * 100, 1)))
    mean = terrain.get("grade_abs_mean_percent")
    p95 = terrain.get("grade_abs_p95_percent")
    steep_20 = (terrain.get("continuous_steep_m") or {}).get("20")
    if mean is not None:
        facts.append("平均坡度{}%".format(mean))
    if p95 is not None:
        facts.append("P95坡度{}%".format(p95))
    if steep_20:
        facts.append("连续≥20%约{}米".format(steep_20))
    return "、".join(facts) if facts else "坡度数据不足"


def _has_negative(item: Dict) -> bool:
    for fact in item.get("facts", []):
        for clause in re.split(r"[，。；;]", str(fact)):
            if re.search(r"(无|没有|未发现|未见|不存在|未发生).{0,8}(封路|断路|重复终止|连接异常|无法通行)", clause):
                continue
            if any(marker in clause for marker in ("封路", "断路", "重复终止", "连接异常", "无法通行")):
                return True
    return False


def _road_levels(ledger: List[Dict], report: Dict, models: Dict) -> Dict[str, str]:
    segments = {s["id"]: s for s in report.get("segments", [])}
    levels = {}
    for item in ledger:
        segment_id = item.get("segment_id")
        strength = item.get("evidence_strength")
        status = segments.get(segment_id, {}).get("route_status")
        model_level = models.get(segment_id, {}).get("road_condition_level", "unknown")
        if _has_negative(item) or status == "possible_no_route":
            levels[segment_id] = "high"
        elif status == "confirmed_traversed":
            levels[segment_id] = "low"
        elif status == "partially_supported":
            levels[segment_id] = "moderate"
        elif strength == "core_route":
            levels[segment_id] = model_level if model_level in {"low", "moderate"} else "moderate"
        elif strength == "peripheral":
            levels[segment_id] = "high" if model_level in {"high", "critical"} else "moderate"
        else:
            levels[segment_id] = "high"
    return levels


def calibrate_editorial_risk(report: Dict, editorial: Dict) -> Dict:
    if (report.get("place_node_mapping") or {}).get("status") in {
        "failed", "pending", "needs_reanalysis",
    }:
        return {
            "status": "not_available", "scope": "editorial_risk",
            "scores": {}, "segments": [],
            "conclusion": "地名归段未完成，综合风险待定",
            "summary": "几何事实仍可查看，归段失败不代表没有旁证。",
            "limitations": list((report.get("place_node_mapping") or {}).get("limitations", [])),
        }
    # #region debug-point C:calibration-input
    try:
        import json as _dj, urllib.request as _du; _dp = {"sessionId": "evidence-mapping-drift", "runId": __import__("os").environ.get("TRAIL_DEBUG_RUN_ID", "pre-fix"), "hypothesisId": "C", "location": "editorial_scoring.calibrate:input", "msg": "[DEBUG] Editorial levels and narratives before calibration", "data": {"segments": [{"segment_id": item.get("segment_id"), "risk_level": item.get("risk_level"), "overall_level": item.get("overall_level"), "conclusion": item.get("conclusion")} for item in editorial.get("segments", [])]}}; _du.urlopen(_du.Request("http://127.0.0.1:7778/event", data=_dj.dumps(_dp, ensure_ascii=False).encode(), headers={"Content-Type": "application/json"}), timeout=1).read()
    except Exception:
        pass
    # #endregion
    if "model_output" not in editorial:
        editorial["model_output"] = deepcopy({
            key: editorial.get(key) for key in ("scores", "segments", "conclusion", "summary")
        })
    original = editorial["model_output"]
    original_segments = {
        item.get("segment_id"): item for item in original.get("segments", []) or []
    }
    model_scores = {
        key: round(_score((original.get("scores") or {}).get(key)), 1)
        for key in ("road_condition", "terrain", "endurance", "overall")
    }
    road = max(model_scores["road_condition"], _road_floor(report))
    if not any(_has_negative(row) for row in (report.get("place_node_mapping") or {}).get("segment_ledger", [])):
        road = min(8.0, road)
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
    if "最大坡度" in str(editorial.get("conclusion") or ""):
        editorial["conclusion"] = (
            "路况、地形与体能已按分段证据账本和确定性路线指标校准。"
        )
    if "最大坡度" in str(editorial.get("summary") or ""):
        editorial["summary"] = editorial["conclusion"]
    editorial["score_calibration"] = {
        "method": CALIBRATION_VERSION,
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
    road_levels = _road_levels(ledger, report, original_segments)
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
        model_item = original_segments.get(segment_id, {})
        segment = report_segments.get(segment_id, {})
        terrain_data = segment.get("terrain") or {}
        terrain_level = _terrain_level(terrain_data)
        endurance_level = _endurance_level(segment, route_distance)
        road_level = road_levels.get(
            segment_id,
            model_item.get("road_condition_level", "unknown"),
        )
        critical_coupling = (
            road_level in {"high", "critical"}
            and terrain_level in {"high", "critical"}
        )
        if critical_coupling:
            overall_level = "critical"
        elif "unknown" in (road_level, terrain_level, endurance_level):
            overall_level = "unknown"
        else:
            overall_level = max(
                (road_level, terrain_level, endurance_level),
                key=lambda value: LEVEL_RANK[value],
            )
        model_conclusion = str(model_item.get("conclusion") or "").strip()
        evidence_strength = ledger_by_id.get(
            segment_id,
            {},
        ).get("evidence_strength", "none")
        factual_basis = [
            value
            for value in model_item.get("factual_basis", [])
            if "最大坡度" not in str(value)
        ]
        mean = terrain_data.get("grade_abs_mean_percent")
        if mean is not None:
            factual_basis.insert(0, "平均坡度{}%".format(mean))
        factual_basis = list(dict.fromkeys(factual_basis))
        rationale = str(model_item.get("rationale") or "").strip()
        # Retain source-grounded explanation; only stale metric clauses are removed.
        rationale = "；".join(
            clause for clause in re.split(r"[；;]", rationale) if "最大坡度" not in clause
        )
        correction = any(
            model_item.get(key) != value for key, value in (
                ("road_condition_level", road_level), ("terrain_level", terrain_level),
                ("endurance_level", endurance_level), ("overall_level", overall_level),
            )
        )
        if correction:
            if rationale:
                rationale = "模型原始依据：" + rationale
            rationale += (
                " 校准后：路况{}、地形{}、体能{}；{}。".format(
                    AXIS_LABEL[road_level], AXIS_LABEL[terrain_level],
                    AXIS_LABEL[endurance_level], _terrain_rationale(terrain_data),
                )
            )
        item.update(
            {
                "road_condition_level": road_level,
                "terrain_level": terrain_level,
                "endurance_level": endurance_level,
                "overall_level": overall_level,
                "risk_level": overall_level,
                "evidence_strength": evidence_strength,
                "model_conclusion": model_conclusion,
                "rationale": rationale or _terrain_rationale(terrain_data),
                "factual_basis": factual_basis[:10],
                "conclusion": (
                    "{}：路况{}、地形{}、体能{}；{}。".format(
                        LEVEL_LABEL[overall_level],
                        AXIS_LABEL[road_level],
                        AXIS_LABEL[terrain_level],
                        AXIS_LABEL[endurance_level],
                        EVIDENCE_LABEL[evidence_strength],
                    )
                ),
            }
        )
    incomplete = any(
        _terrain_level(s.get("terrain") or {}) == "unknown"
        or _endurance_level(s, route_distance) == "unknown"
        for s in report.get("segments", [])
    )
    if incomplete:
        for key in ("terrain", "endurance", "overall"):
            editorial["scores"][key] = None
        editorial["conclusion"] = "高程数据不完整，综合风险待定"
        editorial["summary"] = "已知路况与有效高程区间仍可查看，缺测不代表低风险。"
    editorial["method"] = "editorial_inference_calibrated"
    # #region debug-point C:calibration-output
    try:
        import json as _dj, urllib.request as _du; _dp = {"sessionId": "evidence-mapping-drift", "runId": __import__("os").environ.get("TRAIL_DEBUG_RUN_ID", "pre-fix"), "hypothesisId": "C", "location": "editorial_scoring.calibrate:output", "msg": "[DEBUG] Editorial levels and narratives after calibration", "data": {"segments": [{"segment_id": item.get("segment_id"), "risk_level": item.get("risk_level"), "overall_level": item.get("overall_level"), "conclusion": item.get("conclusion")} for item in editorial.get("segments", [])]}}; _du.urlopen(_du.Request("http://127.0.0.1:7778/event", data=_dj.dumps(_dp, ensure_ascii=False).encode(), headers={"Content-Type": "application/json"}), timeout=1).read()
    except Exception:
        pass
    # #endregion
    return editorial
