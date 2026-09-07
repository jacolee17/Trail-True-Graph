"""Normalize editorial place mappings into a deterministic segment ledger."""

from __future__ import annotations

from datetime import date
from typing import Dict, Iterable, List, Optional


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


def empty_place_node_mapping(
    report: Dict,
    status: str = "not_available",
    provider: Optional[str] = None,
    model: Optional[str] = None,
    limitation: str = "没有可用于地名节点映射的网页路线信息。",
) -> Dict:
    return {
        "status": status,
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
    bounds = _segment_bounds(report)
    ordered_ids = list(bounds)
    allowed_urls = {
        str(item.get("source_url") or "").strip()
        for item in sources
        if item.get("source_url")
    }
    source_metadata = {
        str(item.get("source_url") or "").strip(): item
        for item in sources
        if item.get("source_url")
    }

    normalized_routes = []
    seen_urls = set()
    for item in model_result.get("source_routes", [])[:32]:
        if not isinstance(item, dict):
            continue
        urls = _unique(
            url
            for url in item.get("source_urls", [])
            if url in allowed_urls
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
        segment_ids = _contiguous_segment_ids(
            item.get("target_segment_ids", []),
            ordered_ids,
        )
        if evidence_kind in {"brand_only", "mismatched"}:
            corridor_role = "mismatch"
            segment_ids = []
        confidence = str(item.get("mapping_confidence") or "")
        if confidence not in VALID_CONFIDENCE:
            confidence = "low"
        normalized_routes.append(
            {
                "label": str(
                    item.get("label")
                    or metadata.get("source_title")
                    or "来源路线"
                )[:200],
                "ordered_nodes": _unique(item.get("ordered_nodes", []), 24),
                "distance_km": (
                    round(float(item["distance_km"]), 2)
                    if isinstance(item.get("distance_km"), (int, float))
                    and float(item["distance_km"]) >= 0
                    else None
                ),
                "activity_date": (
                    _parse_date(item.get("activity_date"))
                    or _parse_date(metadata.get("activity_date"))
                ),
                "evidence_kind": evidence_kind,
                "corridor_role": corridor_role,
                "target_segment_ids": segment_ids,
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
        segment_ids = _contiguous_segment_ids(
            item.get("target_segment_ids", []),
            ordered_ids,
        )
        urls = _unique(
            url
            for url in item.get("source_urls", [])
            if url in allowed_urls
        )
        if not segment_ids or not urls:
            continue
        confidence = str(item.get("confidence") or "")
        if confidence not in VALID_CONFIDENCE:
            confidence = "low"
        min_km = min(bounds[segment_id][0] for segment_id in segment_ids)
        max_km = max(bounds[segment_id][1] for segment_id in segment_ids)
        normalized_nodes.append(
            {
                "name": node_name[:100],
                "aliases": _unique(item.get("aliases", []), 12),
                "target_km_min": round(min_km, 1),
                "target_km_max": round(max_km, 1),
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
                route["source_urls"][0]
                for route in supporting
                if route["corridor_role"] == "core"
            }
        )
        peripheral_count = len(
            {
                route["source_urls"][0]
                for route in supporting
                if route["corridor_role"] == "peripheral"
            }
        )
        weak_count = len(
            {
                route["source_urls"][0]
                for route in supporting
                if route["corridor_role"] == "weak"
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
                        route["source_urls"][0]
                        for route in supporting
                    }
                ),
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

    return {
        "status": "completed",
        "method": "structured_editorial_mapping",
        "provider": provider,
        "model": model,
        "nodes": normalized_nodes,
        "source_routes": normalized_routes,
        "segment_ledger": ledger,
        "conflicts": _unique(model_result.get("conflicts", []), 12),
        "limitations": _unique(model_result.get("limitations", []), 12),
    }
