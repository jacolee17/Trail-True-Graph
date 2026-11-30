"""Normalize editorial place mappings into a deterministic segment ledger."""

from __future__ import annotations

from datetime import date
from math import ceil
from typing import Dict, Iterable, List, Optional

from search_cache import canonical_source_url


VALID_CONFIDENCE = {"high", "medium", "low"}
VALID_CORRIDOR_ROLES = {"core", "peripheral", "weak", "mismatch"}
VALID_EVIDENCE_KINDS = {
    "route_page",
    "activity_page",
    "regional_reference",
    "brand_only",
    "mismatched",
}
SUPPORTING_KINDS = {
    "route_page",
    "activity_page",
    "regional_reference",
}
MAPPING_VERSION = "evidence-ledger/2.0"


def _unique(values: Iterable[str], limit: int = 32) -> List[str]:
    result = []
    seen = set()
    for value in values:
        normalized = str(value or "").strip()
        if normalized and normalized not in seen:
            seen.add(normalized)
            result.append(normalized)
            if len(result) >= limit:
                break
    return result


def _parse_date(value: object) -> Optional[str]:
    text = str(value or "").strip()
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        return None


def _segment_bounds(report: Dict) -> Dict[str, tuple]:
    return {
        str(item["id"]): (
            float(item.get("start_km") or 0),
            float(item.get("end_km") or 0),
        )
        for item in report.get("segments", [])
        if item.get("id")
    }


def _contiguous_segment_ids(
    values: Iterable[str],
    ordered_ids: List[str],
) -> List[str]:
    allowed = set(ordered_ids)
    selected = {
        str(value)
        for value in values
        if str(value) in allowed
    }
    runs: List[List[str]] = []
    current: List[str] = []
    for segment_id in ordered_ids:
        if segment_id in selected:
            current.append(segment_id)
        elif current:
            runs.append(current)
            current = []
    if current:
        runs.append(current)
    if not runs:
        return []
    if runs[0][0] == ordered_ids[0]:
        return runs[0]
    return max(runs, key=lambda run: (len(run), -ordered_ids.index(run[0])))


def _coverage_cap_km(
    distance_km: Optional[float],
    route_distance_km: float,
) -> Optional[float]:
    if distance_km is None:
        return None
    return round(
        min(
            route_distance_km,
            distance_km + max(5.0, distance_km * 0.25),
        ),
        2,
    )


def _cap_segment_run(
    segment_ids: List[str],
    bounds: Dict[str, tuple],
    coverage_cap_km: Optional[float],
    unknown_limit: int = 2,
    anchor_ids: Optional[Iterable[str]] = None,
) -> List[str]:
    if not segment_ids:
        return []
    widths = [
        max(0.001, bounds[segment_id][1] - bounds[segment_id][0])
        for segment_id in segment_ids
    ]
    typical_width = sorted(widths)[len(widths) // 2]
    max_segments = (
        unknown_limit if coverage_cap_km is None
        else max(1, int(ceil(coverage_cap_km / typical_width)))
    )
    anchors = set(anchor_ids or [])
    if not anchors:
        return segment_ids[:max_segments]
    windows = [
        segment_ids[start:start + max_segments]
        for start in range(max(1, len(segment_ids) - max_segments + 1))
    ]
    windows = [window for window in windows if anchors.issubset(window)]
    if not windows:
        return []
    center = sum(segment_ids.index(value) for value in anchors) / len(anchors)
    return min(windows, key=lambda window: abs(
        (segment_ids.index(window[0]) + segment_ids.index(window[-1])) / 2 - center
    ))


def empty_place_node_mapping(
    report: Dict,
    status: str = "not_available",
    provider: Optional[str] = None,
    model: Optional[str] = None,
    limitation: str = "没有可用于地名节点映射的网页路线信息。",
) -> Dict:
    return {
        "status": status,
        "version": MAPPING_VERSION,
        "method": "structured_editorial_mapping",
        "provider": provider,
        "model": model,
        "nodes": [],
        "source_routes": [],
        "segment_ledger": [
            {
                "segment_id": str(segment.get("id")),
                "evidence_strength": "none",
                "mapping_confidence": "low",
                "supporting_route_count": 0,
                "qualifying_core_route_count": 0,
                "latest_activity_date": None,
                "support_types": [],
                "node_names": [],
                "facts": [],
                "source_urls": [],
            }
            for segment in report.get("segments", [])
            if segment.get("id")
        ],
        "conflicts": [],
        "limitations": [limitation],
    }


def normalize_place_node_mapping(
    report: Dict,
    model_result: Dict,
    sources: List[Dict],
    provider: str,
    model: str,
) -> Dict:
    # #region debug-point A-B:mapping-input
    try:
        import json as _dj, urllib.request as _du; _dp = {"sessionId": "evidence-mapping-drift", "runId": __import__("os").environ.get("TRAIL_DEBUG_RUN_ID", "pre-fix"), "hypothesisId": "A-B", "location": "place_node_mapper.normalize:input", "msg": "[DEBUG] Raw place mapping before deterministic normalization", "data": {"route_distance_km": (report.get("route") or {}).get("distance_km"), "nodes": model_result.get("nodes", []), "source_routes": [{"label": item.get("label"), "distance_km": item.get("distance_km"), "target_segment_ids": item.get("target_segment_ids"), "ordered_nodes": item.get("ordered_nodes")} for item in model_result.get("source_routes", [])]}}; _du.urlopen(_du.Request("http://127.0.0.1:7778/event", data=_dj.dumps(_dp, ensure_ascii=False).encode(), headers={"Content-Type": "application/json"}), timeout=1).read()
    except Exception:
        pass
    # #endregion
    bounds = _segment_bounds(report)
    ordered_ids = list(bounds)
    route_distance_km = float(
        (report.get("route") or {}).get("distance_km")
        or max((end for _, end in bounds.values()), default=0)
    )
    allowed_urls = {
        canonical_source_url(item.get("source_url", ""))
        for item in sources
        if item.get("source_url")
    }
    source_metadata = {
        canonical_source_url(item.get("source_url", "")): item
        for item in sources
        if item.get("source_url")
    }

    normalized_routes = []
    seen_urls = set()
    for item in model_result.get("source_routes", [])[:32]:
        if not isinstance(item, dict):
            continue
        urls = _unique(
            canonical_source_url(url)
            for url in item.get("source_urls", [])
            if canonical_source_url(url) in allowed_urls
        )[:1]
        if not urls:
            continue
        primary_url = urls[0]
        if primary_url in seen_urls:
            continue
        seen_urls.add(primary_url)
        metadata = source_metadata.get(primary_url, {})
        evidence_kind = str(item.get("evidence_kind") or "")
        if evidence_kind not in VALID_EVIDENCE_KINDS:
            evidence_kind = "regional_reference"
        corridor_role = str(item.get("corridor_role") or "")
        if corridor_role not in VALID_CORRIDOR_ROLES:
            corridor_role = "weak"
        model_segment_ids = _contiguous_segment_ids(
            item.get("target_segment_ids", []),
            ordered_ids,
        )
        distance_km = (
            round(float(item["distance_km"]), 2)
            if isinstance(item.get("distance_km"), (int, float))
            and float(item["distance_km"]) >= 0
            else None
        )
        coverage_cap = _coverage_cap_km(distance_km, route_distance_km)
        node_names = {str(name).strip().casefold() for name in item.get("ordered_nodes", [])}
        anchor_ids = {
            str(point.get("segment_id"))
            for point in report.get("search_context", {}).get("route_waypoints", [])
            if str(point.get("name", "")).strip().casefold() in node_names
            and point.get("segment_id") in bounds
        }
        segment_ids = _cap_segment_run(
            model_segment_ids,
            bounds,
            coverage_cap,
            anchor_ids=anchor_ids,
        )
        if evidence_kind in {"brand_only", "mismatched"}:
            corridor_role = "mismatch"
            segment_ids = []
        confidence = str(item.get("mapping_confidence") or "")
        if confidence not in VALID_CONFIDENCE:
            confidence = "low"
        if distance_km is None and corridor_role != "mismatch":
            corridor_role = "weak"
            confidence = "low"
        verification = metadata.get("verification_status", "unknown")
        if corridor_role != "mismatch":
            if evidence_kind == "regional_reference" or verification != "verified_page_body":
                corridor_role = "weak"
                confidence = "low"
            elif evidence_kind == "activity_page" and corridor_role == "core":
                corridor_role = "peripheral"
            if segment_ids != model_segment_ids:
                confidence = "low"
        identity = metadata.get("content_hash") or primary_url
        normalized_routes.append(
            {
                "label": str(
                    item.get("label")
                    or metadata.get("source_title")
                    or "来源路线"
                )[:200],
                "ordered_nodes": _unique(item.get("ordered_nodes", []), 24),
                "distance_km": distance_km,
                "activity_date": (
                    _parse_date(item.get("activity_date"))
                    or _parse_date(metadata.get("activity_date"))
                ),
                "evidence_kind": evidence_kind,
                "verification_status": verification,
                "source_identity": identity,
                "anchor_segment_ids": sorted(anchor_ids),
                "anchor_conflict": bool(anchor_ids and not anchor_ids.issubset(segment_ids)),
                "corridor_role": corridor_role,
                "model_target_segment_ids": model_segment_ids,
                "target_segment_ids": segment_ids,
                "coverage_cap_km": coverage_cap,
                "coverage_truncated": segment_ids != model_segment_ids,
                "mapping_confidence": confidence,
                "facts": _unique(item.get("facts", []), 8),
                "mapping_basis": str(item.get("mapping_basis") or "")[:500],
                "source_urls": urls,
            }
        )

    normalized_nodes = [
        {
            "name": str(item.get("name") or "")[:100],
            "aliases": [],
            "target_km_min": float(item.get("distance_km") or 0),
            "target_km_max": float(item.get("distance_km") or 0),
            "target_segment_ids": [str(item.get("segment_id"))],
            "placement_method": "route_waypoint_projection",
            "confidence": "high",
            "basis": "上传路线中的命名路点投影，偏移{}米。".format(
                item.get("offset_m", 0)
            ),
            "source_urls": [],
        }
        for item in report.get("search_context", {}).get(
            "route_waypoints",
            [],
        )
        if item.get("name") and item.get("segment_id") in bounds
    ]
    exact_names = {
        item["name"].strip().casefold()
        for item in normalized_nodes
    }
    for item in model_result.get("nodes", [])[:48]:
        if not isinstance(item, dict):
            continue
        node_name = str(item.get("name") or "").strip()
        if not node_name or node_name.casefold() in exact_names:
            continue
        model_segment_ids = _contiguous_segment_ids(
            item.get("target_segment_ids", []),
            ordered_ids,
        )
        urls = _unique(
            canonical_source_url(url)
            for url in item.get("source_urls", [])
            if canonical_source_url(url) in allowed_urls
        )[:1]
        supported_ids = {
            segment_id
            for route in normalized_routes
            if route["source_urls"]
            and route["source_urls"][0] in urls
            for segment_id in route["target_segment_ids"]
        }
        segment_ids = _contiguous_segment_ids(
            [
                segment_id
                for segment_id in model_segment_ids
                if segment_id in supported_ids
            ],
            ordered_ids,
        )[:2]
        if not segment_ids or not urls:
            continue
        confidence = str(item.get("confidence") or "")
        if confidence not in VALID_CONFIDENCE:
            confidence = "low"
        if len(segment_ids) > 1:
            confidence = "low"
        min_km = min(bounds[segment_id][0] for segment_id in segment_ids)
        max_km = max(bounds[segment_id][1] for segment_id in segment_ids)
        normalized_nodes.append(
            {
                "name": node_name[:100],
                "aliases": _unique(item.get("aliases", []), 12),
                "target_km_min": round(min_km, 1),
                "target_km_max": round(max_km, 1),
                "model_target_segment_ids": model_segment_ids,
                "target_segment_ids": segment_ids,
                "placement_method": "editorial_approximation",
                "confidence": confidence,
                "basis": str(item.get("basis") or "")[:500],
                "source_urls": urls,
            }
        )

    ledger = []
    for segment in report.get("segments", []):
        segment_id = str(segment.get("id") or "")
        if not segment_id:
            continue
        supporting = [
            route
            for route in normalized_routes
            if segment_id in route["target_segment_ids"]
            and route["evidence_kind"] in SUPPORTING_KINDS
            and route["corridor_role"] != "mismatch"
        ]
        core_count = len(
            {
                route["source_identity"]
                for route in supporting
                if route["corridor_role"] == "core"
                and route["mapping_confidence"] in {"medium", "high"}
                and route["evidence_kind"] == "route_page"
                and route["verification_status"] == "verified_page_body"
            }
        )
        peripheral_count = len(
            {
                route["source_identity"]
                for route in supporting
                if route["corridor_role"] == "peripheral"
                and route["mapping_confidence"] in {"medium", "high"}
            }
        )
        weak_count = len(
            {
                route["source_identity"]
                for route in supporting
                if route["corridor_role"] == "weak"
                or route["mapping_confidence"] == "low"
            }
        )
        if core_count >= 2:
            strength = "core_route"
        elif core_count or peripheral_count:
            strength = "peripheral"
        elif weak_count:
            strength = "weak"
        else:
            strength = "none"
        confidences = [
            route["mapping_confidence"]
            for route in supporting
        ]
        confidence = (
            "high"
            if "high" in confidences
            else "medium"
            if "medium" in confidences
            else "low"
        )
        dates = [
            route["activity_date"]
            for route in supporting
            if route["activity_date"]
        ]
        ledger.append(
            {
                "segment_id": segment_id,
                "evidence_strength": strength,
                "mapping_confidence": confidence,
                "supporting_route_count": len(
                    {
                        route["source_identity"]
                        for route in supporting
                    }
                ),
                "source_page_count": len({route["source_urls"][0] for route in supporting}),
                "qualifying_core_route_count": core_count,
                "latest_activity_date": max(dates) if dates else None,
                "support_types": _unique(
                    route["evidence_kind"] for route in supporting
                ),
                "node_names": _unique(
                    node
                    for route in supporting
                    for node in route["ordered_nodes"]
                ),
                "facts": _unique(
                    fact
                    for route in supporting
                    for fact in route["facts"]
                ),
                "source_urls": _unique(
                    url
                    for route in supporting
                    for url in route["source_urls"]
                ),
            }
        )

    result = {
        "status": "completed",
        "version": MAPPING_VERSION,
        "method": "structured_editorial_mapping",
        "provider": provider,
        "model": model,
        "nodes": normalized_nodes,
        "source_routes": normalized_routes,
        "segment_ledger": ledger,
        "conflicts": _unique(model_result.get("conflicts", []), 12),
        "limitations": _unique(model_result.get("limitations", []), 12),
    }
    # #region debug-point A-B:mapping-output
    try:
        import json as _dj, urllib.request as _du; _dp = {"sessionId": "evidence-mapping-drift", "runId": __import__("os").environ.get("TRAIL_DEBUG_RUN_ID", "pre-fix"), "hypothesisId": "A-B", "location": "place_node_mapper.normalize:output", "msg": "[DEBUG] Normalized mapping and ledger spans", "data": {"nodes": [{"name": item.get("name"), "km_min": item.get("target_km_min"), "km_max": item.get("target_km_max"), "segments": item.get("target_segment_ids")} for item in result["nodes"]], "source_routes": [{"label": item.get("label"), "distance_km": item.get("distance_km"), "segments": item.get("target_segment_ids")} for item in result["source_routes"]], "ledger": [{"segment_id": item.get("segment_id"), "strength": item.get("evidence_strength"), "count": item.get("supporting_route_count")} for item in result["segment_ledger"]]}}; _du.urlopen(_du.Request("http://127.0.0.1:7778/event", data=_dj.dumps(_dp, ensure_ascii=False).encode(), headers={"Content-Type": "application/json"}), timeout=1).read()
    except Exception:
        pass
    # #endregion
    return result
