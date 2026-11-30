"""Deterministic publication checks for report semantics."""

from __future__ import annotations

from typing import Dict, List

from search_cache import canonical_source_url


INTEGRITY_VERSION = "report-integrity/2.0"
VALID_LEVELS = {"unknown", "low", "moderate", "high", "critical"}
LEVEL_LABELS = {
    "unknown": "风险待定",
    "low": "低风险",
    "moderate": "中等风险",
    "high": "高风险",
    "critical": "最高风险",
}


def _violation(code: str, message: str, **details) -> Dict:
    return {
        "code": code,
        "message": message,
        "details": details,
    }


def _segment_bounds(report: Dict) -> Dict[str, tuple]:
    return {
        str(item.get("id")): (
            float(item.get("start_km") or 0),
            float(item.get("end_km") or 0),
        )
        for item in report.get("segments", [])
        if item.get("id")
    }


def validate_report_integrity(report: Dict) -> Dict:
    violations: List[Dict] = []
    bounds = _segment_bounds(report)
    mapping = report.get("place_node_mapping") or {}
    ledger_ids = {
        str(item.get("segment_id"))
        for item in mapping.get("segment_ledger", [])
        if item.get("segment_id")
    }
    if len(ledger_ids) != len(mapping.get("segment_ledger", [])) or ledger_ids != set(bounds):
        violations.append(_violation("LEDGER_SEGMENT_MISMATCH", "证据账本必须与目标分段一一对应。"))
    for segment_id in bounds:
        if segment_id not in ledger_ids:
            violations.append(
                _violation(
                    "MISSING_LEDGER_ROW",
                    "每个路线分段必须有证据账本行。",
                    segment_id=segment_id,
                )
            )

    for route in mapping.get("source_routes", []):
        cap = route.get("coverage_cap_km")
        if cap is None:
            continue
        accepted = [
            segment_id
            for segment_id in route.get("target_segment_ids", [])
            if segment_id in bounds
        ]
        span = sum(
            max(0.0, bounds[segment_id][1] - bounds[segment_id][0])
            for segment_id in accepted
        )
        typical_width = max(
            (
                max(0.001, end - start)
                for start, end in bounds.values()
            ),
            default=5.0,
        )
        if span > float(cap) + typical_width - 1e-6:
            violations.append(
                _violation(
                    "SOURCE_COVERAGE_EXCEEDED",
                    "来源覆盖超过其公开里程允许范围。",
                    source_url=(route.get("source_urls") or [None])[0],
                    accepted_span_km=round(span, 2),
                    coverage_cap_km=float(cap),
                )
            )
        if route.get("anchor_segment_ids") and accepted and not set(
            route["anchor_segment_ids"]
        ).issubset(accepted):
            violations.append(_violation("SOURCE_ANCHOR_CONFLICT", "来源覆盖不能排除已知共享锚点。"))
        if mapping.get("version") == "evidence-ledger/2.0" and route.get("corridor_role") == "core":
            if route.get("evidence_kind") != "route_page" or route.get("verification_status") != "verified_page_body":
                violations.append(_violation("INVALID_CORE_SOURCE", "核心证据必须保留已核验路线来源。"))

    canonical_urls = [
        canonical_source_url((item.get("source") or {}).get("url", ""))
        for item in report.get("clues", [])
    ]
    canonical_urls = [item for item in canonical_urls if item]
    if len(canonical_urls) != len(set(canonical_urls)):
        violations.append(
            _violation(
                "DUPLICATE_EVIDENCE_URL",
                "网页证据必须按 canonical URL 唯一。",
            )
        )
    summary = report.get("evidence_summary") or {}
    expected_status_counts = {
        "clue_count": len(canonical_urls),
        "verified_web_clue_count": sum(
            item.get("status") == "verified"
            for item in report.get("clues", [])
        ),
        "search_result_only_count": sum(
            item.get("status") == "search_result_only"
            for item in report.get("clues", [])
        ),
        "blocked_web_clue_count": sum(
            item.get("status") == "blocked"
            for item in report.get("clues", [])
        ),
    }
    for key, expected in expected_status_counts.items():
        actual = int(summary.get(key) or 0)
        if actual != expected:
            violations.append(
                _violation(
                    "EVIDENCE_COUNT_MISMATCH",
                    "网页证据计数必须与 canonical URL 集合一致。",
                    field=key,
                    expected=expected,
                    actual=actual,
                )
            )
    candidate_count = int(summary.get("candidate_count") or 0)
    observation_count = int(
        summary.get("candidate_observation_count") or 0
    )
    if candidate_count < len(canonical_urls) or observation_count < candidate_count:
        violations.append(
            _violation(
                "EVIDENCE_COUNT_ORDER_INVALID",
                "搜索观测数、候选数和线索数的数量关系无效。",
                candidate_observation_count=observation_count,
                candidate_count=candidate_count,
                clue_count=len(canonical_urls),
            )
        )

    editorial = report.get("editorial_risk") or {}
    if editorial.get("status") == "completed":
        ids = [str(item.get("segment_id") or "") for item in editorial.get("segments", [])]
        if len(ids) != len(bounds) or set(ids) != set(bounds):
            violations.append(_violation("EDITORIAL_SEGMENT_MISMATCH", "风险结果必须与目标分段一一对应。"))
        if mapping.get("status") in {"failed", "pending", "needs_reanalysis"}:
            violations.append(_violation("MAPPING_NOT_READY", "归段未完成不能发布已完成风险评分。"))
        for item in editorial.get("segments", []):
            segment_id = str(item.get("segment_id") or "")
            risk_level = item.get("risk_level")
            overall_level = item.get("overall_level")
            for axis in ("road_condition_level", "terrain_level", "endurance_level"):
                if item.get(axis) not in VALID_LEVELS:
                    violations.append(_violation("INVALID_AXIS_LEVEL", "风险轴等级无效。", segment_id=segment_id, axis=axis))
            if risk_level not in VALID_LEVELS or overall_level not in VALID_LEVELS:
                violations.append(
                    _violation(
                        "INVALID_RISK_LEVEL",
                        "风险等级不在允许枚举内。",
                        segment_id=segment_id,
                    )
                )
                continue
            if risk_level != overall_level:
                violations.append(
                    _violation(
                        "RISK_LEVEL_MISMATCH",
                        "risk_level 必须与 overall_level 一致。",
                        segment_id=segment_id,
                    )
                )
            expected = LEVEL_LABELS[overall_level]
            if not str(item.get("conclusion") or "").startswith(expected):
                violations.append(
                    _violation(
                        "NARRATIVE_LEVEL_MISMATCH",
                        "结论文案必须与最终风险等级一致。",
                        segment_id=segment_id,
                        expected_label=expected,
                    )
                )

    return {
        "version": INTEGRITY_VERSION,
        "status": "failed" if violations else "passed",
        "violations": violations,
    }
