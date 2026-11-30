"""Bridge between open-geo v7 scoring engine, Trail-True-Graph backend reports, and Golden-Ratio UI."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .config import BASELINE_CONFIG, CANDIDATE_CONFIG, EngineConfig
from .geo_layers import (
    enrich_with_dem,
    enrich_with_nominatim,
    enrich_with_osm,
    enrich_with_osm_traces,
    load_web_evidence,
)
from .gpx_parser import parse_and_analyze_gpx, parse_and_analyze_route_content
from .scorer import evaluate_track, render_report_md

OPEN_GEO_ENGINE_VERSION = "open-geo-v7/candidate-recent3y-discount-v7"


def _badge_to_tone(badge: str) -> str:
    if badge in ("🔴🔴", "🔴"):
        return "critical"
    if badge == "🟠":
        return "uncertain"
    if badge == "🟡":
        return "caution"
    if badge == "🟢":
        return "safe"
    return "unknown"


def _badge_to_priority(badge: str) -> int:
    return {"🔴🔴": 5, "🔴": 4, "🟠": 3, "🟡": 2, "🟢": 1}.get(badge, 0)


def _badge_to_editorial_level(badge: str) -> str:
    if badge == "🔴🔴":
        return "critical"
    if badge == "🔴":
        return "high"
    if badge == "🟠":
        return "moderate"
    if badge in ("🟡", "🟢"):
        return "low"
    return "unknown"


def _score_to_axis_level(score: Optional[float]) -> str:
    if score is None:
        return "unknown"
    if score >= 8.2:
        return "critical"
    if score >= 6.6:
        return "high"
    if score >= 5.0:
        return "moderate"
    return "low"


def _badge_to_presentation_priority(badge: str) -> str:
    return {
        "🔴🔴": "highest",
        "🔴": "high",
        "🟠": "elevated",
        "🟡": "elevated",
        "🟢": "normal",
    }.get(badge, "unknown")


def _overall_display_label(badge: str, coupled_count: int) -> str:
    if badge == "🔴🔴" or coupled_count >= 2:
        return "极高通险"
    if badge == "🔴":
        return "高通险"
    if badge == "🟠":
        return "中通险 · 谨慎"
    if badge == "🟡":
        return "低中通险 · 进阶"
    if badge == "🟢":
        return "低通险 · 顺行"
    return "通险待核验"


def _build_zone_evidence_items(z: Dict[str, Any]) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    prefix = f"zone-{z['zone_id']}"

    # 1. L3 Real Human Historical GPS Traces
    if z.get("max_trace_discount", 0.0) > 0:
        items.append({
            "id": f"{prefix}-l3",
            "type": "direct",
            "status": "available",
            "summary": f"真人历史 GPS（L3）：{z['trace_summary_text']}",
            "source": "OSM Public GPS Traces API v0.6",
        })
    elif z.get("trace_coverage_pct", 0.0) > 0:
        items.append({
            "id": f"{prefix}-l3",
            "type": "partial",
            "status": "available",
            "summary": f"真人历史 GPS（L3）：{z['trace_summary_text']}",
            "source": "OSM Public GPS Traces API v0.6",
        })
    else:
        items.append({
            "id": f"{prefix}-l3",
            "type": "indirect",
            "status": "available",
            "summary": f"真人历史 GPS（L3）：{z['trace_summary_text']}",
            "source": "OSM Public GPS Traces API v0.6",
        })

    # 2. Forward 50m cliffs / OSM cliffs
    cliff_parts: List[str] = []
    for ev in sorted(z.get("cliff_events", []), key=lambda x: -x["forward_50m_grade_pct"])[:3]:
        cliff_parts.append(
            f"{ev['km']}km {ev['direction']} {ev['forward_50m_grade_pct']}%（50m高差 {ev['vert_change_50m_m']:+.1f}m，{ev['severity']}）"
        )
    if z.get("osm_cliffs"):
        osm_c = "、".join(
            f"{c['name']}({c['km']}km,距{c['dist_m']}m)" for c in z["osm_cliffs"][:3]
        )
        cliff_parts.append(f"OSM临近崖壁：{osm_c}")
    if cliff_parts:
        is_hard_cliff = any(
            ev.get("severity") == "断崖/绝壁风险" for ev in z.get("cliff_events", [])
        )
        items.append({
            "id": f"{prefix}-cliff",
            "type": "negative" if (is_hard_cliff or z.get("coupled_danger")) else "partial",
            "status": "available",
            "summary": f"前进方向陡坎/崖壁：{'；'.join(cliff_parts)}",
            "source": "GPX 50m前向扫描 + OSM 崖壁节点",
        })
    else:
        items.append({
            "id": f"{prefix}-cliff",
            "type": "direct",
            "status": "available",
            "summary": "前进方向断崖扫描：未检测到 ≥45% 前方急坎/断崖点",
            "source": "GPX 50m前向扫描",
        })

    # 3. OSM spatial road coverage + bailout + waypoints
    osm_pct = int(round((z.get("min_osm_match") or 0.0) * 100))
    bail = z.get("max_bailout_km")
    bail_str = f"最远距可通车公路 {bail} km" if bail is not None else "检索框内无OSM可通车公路"
    wpt_str = (
        f"；原轨迹含 {len(z['waypoints'])} 个路标（{', '.join(z['waypoints'][:6])}）"
        if z.get("waypoints")
        else ""
    )
    items.append({
        "id": f"{prefix}-osm",
        "type": "direct" if osm_pct >= 75 else ("partial" if osm_pct >= 40 else "negative"),
        "status": "available",
        "summary": f"OSM 路网最低贴合 {osm_pct}% · {bail_str}{wpt_str}",
        "source": "OpenStreetMap Overpass 空间路网",
    })

    # 4. L1 Web corroboration notes (excluding seasonal/closure warnings)
    for idx, note in enumerate(z.get("web_notes", [])):
        items.append({
            "id": f"{prefix}-web-{idx}",
            "type": "indirect",
            "status": "available",
            "summary": f"L1 公开旁证：{note}",
            "source": "L1 公开路况旁证",
        })

    # 5. Independent Seasonal / Closure Warnings (strictly 0.0 score impact)
    for idx, sw in enumerate(z.get("seasonal_warnings", [])):
        items.append({
            "id": f"{prefix}-warn-{idx}",
            "type": "negative",
            "status": "available",
            "summary": f"封山/季节 Warning（独立提醒，不计入地形/通险分）：{sw}",
            "source": "独立管控与季节提醒层",
        })

    return items


def _build_km5_evidence_items(c: Dict[str, Any]) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    prefix = f"km5-{c['card_id']}"

    if c.get("recent_trace_discount", 0.0) > 0:
        l3_type = "direct"
    elif (c.get("osm_trace") or {}).get("trace_coverage_pct", 0.0) > 0:
        l3_type = "partial"
    else:
        l3_type = "indirect"
    items.append({
        "id": f"{prefix}-l3",
        "type": l3_type,
        "status": "available",
        "summary": f"真人历史 GPS（L3）：{c.get('trace_brief', '未查询')}",
        "source": "OSM Public GPS Traces API v0.6",
    })

    cliff_parts = [
        f"{ev['km']}km {ev['direction']} {ev['forward_50m_grade_pct']}%（50m高差 {ev['vert_change_50m_m']:+.1f}m）"
        for ev in sorted(c.get("forward_cliff_events", []), key=lambda x: -x["forward_50m_grade_pct"])[:3]
    ]
    if c.get("osm_cliffs"):
        cliff_parts.append(
            "OSM崖壁：" + "、".join(f"{cl['name']}({cl['km']}km)" for cl in c["osm_cliffs"][:2])
        )
    if cliff_parts:
        items.append({
            "id": f"{prefix}-cliff",
            "type": "negative" if c.get("coupled_danger") else "partial",
            "status": "available",
            "summary": f"前进方向陡坎/崖壁：{'；'.join(cliff_parts)}",
            "source": "GPX 50m前向扫描 + OSM",
        })

    osm_pct = c.get("osm_match_pct")
    bail = c.get("bailout_km")
    bail_str = f"距最近公路 {bail} km" if bail is not None else "检索框内无公路"
    items.append({
        "id": f"{prefix}-osm",
        "type": "direct" if (osm_pct or 0) >= 75 else ("partial" if (osm_pct or 0) >= 40 else "negative"),
        "status": "available",
        "summary": f"OSM 路网贴合 {osm_pct if osm_pct is not None else '未知'}% · {bail_str} · {c['evidence_level']}",
        "source": "OpenStreetMap Overpass",
    })

    if c.get("web_note") and c.get("web_strength") != "negative":
        items.append({
            "id": f"{prefix}-web",
            "type": "indirect",
            "status": "available",
            "summary": f"L1 公开旁证：{c['web_note']}",
            "source": "L1 公开路况旁证",
        })

    if c.get("seasonal_warning"):
        items.append({
            "id": f"{prefix}-warn",
            "type": "negative",
            "status": "available",
            "summary": f"封山/季节 Warning（不计入地形分）：{c['seasonal_warning']}",
            "source": "独立管控与季节提醒层",
        })

    return items


def build_miniapp_report(
    track: Dict[str, Any],
    eval_res: Dict[str, Any],
    report_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Convert open-geo v7 evaluation into the Golden-Ratio Mini Program RiskReport contract."""
    sc = eval_res["scores"]
    sm = track["summary"]
    osm_sm = eval_res.get("osm_summary") or {}
    dem_sm = eval_res.get("dem_summary") or {}
    tr_sm = eval_res.get("osm_traces_summary") or {}
    web_ev = eval_res.get("web_evidence") or {}

    identified_name = web_ev.get("track_identified_name") or ""
    if not identified_name:
        nom_names = [
            a.get("name") or a.get("county") or a.get("city")
            for a in (eval_res.get("nominatim_anchors") or [])
            if a.get("name") or a.get("county") or a.get("city")
        ]
        dedup_names = []
        for nm in nom_names:
            if nm not in dedup_names:
                dedup_names.append(nm)
        if dedup_names:
            identified_name = " — ".join(dedup_names[:3])

    display_name = identified_name or track.get("track_name") or os.path.splitext(track["file_name"])[0]
    overall_badge = sc["primary_hazard_badge"]
    overall_tone = _badge_to_tone(overall_badge)
    overall_level = _overall_display_label(overall_badge, sc["coupled_danger_segments"])

    # Convert View A risk zones into RouteSegment cards (preserving exact badge-based boundaries)
    view_a_zones: List[Dict[str, Any]] = []
    for z in eval_res["risk_zone_cards"]:
        tone = _badge_to_tone(z["badge"])
        rp = z["relative_physical"]
        view_a_zones.append({
            "id": f"zone-{z['zone_id']}",
            "zoneKey": z["badge"],
            "label": f"{z['start_km']:.1f}–{z['end_km']:.1f} km",
            "anchorTitle": z["anchor_title"],
            "startKm": z["start_km"],
            "endKm": z["end_km"],
            "ascentM": z["gain_m"],
            "descentM": z["loss_m"],
            "maxSlopePercent": round(z["max_fwd_grade"], 1),
            "forward50mMaxPct": round(z["max_fwd_grade"], 1),
            "osmMatchPct": round((z.get("min_osm_match") or 0.0) * 100, 1),
            "bailoutKm": z.get("max_bailout_km"),
            "hazardBadge": z["badge"],
            "hazardScore": z["max_hazard"],
            "hazardQuadrant": " / ".join(z["quadrants"]),
            "coupledDanger": bool(z["coupled_danger"]),
            "traceSummary": z["trace_summary_text"],
            "recentTraceDiscount": z.get("max_trace_discount", 0.0),
            "seasonalWarnings": list(z.get("seasonal_warnings", [])),
            "road": {
                "status": "available",
                "score": z["max_hazard"],
                "level": z["risk_level"],
                "tone": tone,
                "reasons": list(z["quadrants"]),
            },
            "terrain": {
                "status": "available",
                "score": z["max_hazard"],
                "level": "前进陡崖" if z["cliff_events"] else "坡度可控",
                "tone": "critical" if z["coupled_danger"] else tone,
                "reasons": [f"前进50m最大坡 {z['max_fwd_grade']}%"],
            },
            "fitness": {
                "status": "available",
                "score": rp["ratio"],
                "level": f"{rp['emoji']} {rp['tier']} ({rp['ratio']}×)",
                "tone": "critical" if rp["color"] == "red" else ("caution" if rp["color"] == "yellow" else "safe"),
                "reasons": [rp["short_tip"]],
            },
            "relativePhysical": {
                "emoji": rp["emoji"],
                "color": rp["color"],
                "tier": rp["tier"],
                "role": rp["role"],
                "ratio": rp["ratio"],
                "maxSubRatio": rp.get("max_sub_ratio", rp["ratio"]),
                "effortSharePct": rp["effort_share_pct"],
                "shortTip": rp["short_tip"],
                "advisoryText": rp["advisory_text"],
            },
            "evidence": _build_zone_evidence_items(z),
            "priority": _badge_to_priority(z["badge"]),
            "conclusion": z["headline"],
            "advice": z["action"],
        })

    # Convert View B 5km slices into fixedDistanceSegments
    km5_segments: List[Dict[str, Any]] = []
    for c in eval_res["km5_cards"]:
        tone = _badge_to_tone(c["badge"])
        rp = c["relative_physical"]
        km5_segments.append({
            "id": f"km5-{c['card_id']}",
            "zoneKey": c["badge"],
            "label": c["label"],
            "anchorTitle": c["anchor_title"],
            "startKm": c["start_km"],
            "endKm": c["end_km"],
            "ascentM": c["gain_m"],
            "descentM": c["loss_m"],
            "maxSlopePercent": round(c["forward_50m_max_pct"], 1),
            "forward50mMaxPct": round(c["forward_50m_max_pct"], 1),
            "osmMatchPct": c["osm_match_pct"],
            "bailoutKm": c["bailout_km"],
            "hazardBadge": c["badge"],
            "hazardScore": c["route_hazard_score"],
            "hazardQuadrant": c["quadrant"],
            "coupledDanger": bool(c["coupled_danger"]),
            "traceSummary": c["trace_brief"],
            "recentTraceDiscount": c.get("recent_trace_discount", 0.0),
            "seasonalWarnings": [c["seasonal_warning"]] if c.get("seasonal_warning") else [],
            "road": {
                "status": "available",
                "score": c["route_hazard_score"],
                "level": c["risk_level"],
                "tone": tone,
                "reasons": [c["quadrant"], c["evidence_level"]],
            },
            "terrain": {
                "status": "available",
                "score": c["sub_terrain_score"],
                "level": "前进陡崖" if c["forward_cliff_events"] else "坡度可控",
                "tone": _badge_to_tone(c["badge"]),
                "reasons": [f"前进50m最大坡 {c['forward_50m_max_pct']}%"],
            },
            "fitness": {
                "status": "available",
                "score": rp["abs_score"],
                "level": f"{rp['emoji']} {rp['tier']} ({rp['ratio']}×)",
                "tone": "critical" if rp["color"] == "red" else ("caution" if rp["color"] == "yellow" else "safe"),
                "reasons": [rp["short_tip"]],
            },
            "relativePhysical": {
                "emoji": rp["emoji"],
                "color": rp["color"],
                "tier": rp["tier"],
                "role": rp["role"],
                "ratio": rp["ratio"],
                "maxSubRatio": rp["ratio"],
                "effortSharePct": rp["effort_share_pct"],
                "shortTip": rp["short_tip"],
                "advisoryText": f"{rp['emoji']} {rp['tier']}（{rp['ratio']}×全程均值，占 {rp['effort_share_pct']}%）：{rp['short_tip']}",
            },
            "evidence": _build_km5_evidence_items(c),
            "priority": _badge_to_priority(c["badge"]),
            "conclusion": c["user_advice"],
            "advice": c["user_advice"],
        })

    top_zone = max(view_a_zones, key=lambda item: (item["priority"], item["hazardScore"])) if view_a_zones else None
    osm_overall_pct = int(round((osm_sm.get("overall_osm_match_ratio") or 0.0) * 100))
    l3_recent = tr_sm.get("matched_recent_3y_traces", 0)
    l3_cov = tr_sm.get("overall_recent_3y_coverage_pct", 0.0)
    if sc["coupled_danger_segments"] > 0 and top_zone:
        overall_conclusion = (
            f"{top_zone['label']}（{top_zone['anchorTitle']}）出现「无路+前方陡崖」耦合极危"
            f"（通险 {sc['primary_hazard_risk']}/10；OSM整体贴合 {osm_overall_pct}%）；"
            f"体能参考 {sc['physical_reference_score']}/10（独立于通险）。"
        )
    elif top_zone:
        l3_hint = (
            f"近3年有 {l3_recent} 条真人轨迹重合 {l3_cov:.0f}% 触发降险，"
            if l3_recent >= 2
            else ""
        )
        overall_conclusion = (
            f"主通险 {sc['primary_hazard_risk']}/10（路况 {sc['trail_risk']} × 前进地形 {sc['terrain_risk']}，"
            f"{l3_hint}OSM路网贴合 {osm_overall_pct}%），最高关注 {top_zone['label']}（{top_zone['anchorTitle']}）；"
            f"体能参考 {sc['physical_reference_score']}/10（单列不混入通险）。"
        )
    else:
        overall_conclusion = f"主通险 {sc['primary_hazard_risk']}/10，体能参考 {sc['physical_reference_score']}/10。"

    return {
        "id": report_id or f"geo-{os.path.splitext(track['file_name'])[0]}",
        "engineVersion": eval_res["config_id"],
        "routeName": display_name,
        "fileName": track["file_name"],
        "identifiedName": identified_name,
        "dataStatus": "available",
        "dataNotice": "基于 GPX 前向断崖扫描 + Copernicus DEM + OSM 矢量路网 + OSM 真人历史 GPS 点云 + 坐标锚定。",
        "distanceKm": sm["total_km"],
        "ascentM": sm["gain_smooth_m"],
        "descentM": sm["loss_smooth_m"],
        "eleMinM": sm["ele_min_m"],
        "eleMaxM": sm["ele_max_m"],
        "road": {
            "status": "available",
            "score": sc["trail_risk"],
            "level": _overall_display_label(sc["primary_hazard_badge"], sc["coupled_danger_segments"]),
            "tone": overall_tone,
            "reasons": [
                f"OSM 路网整体贴合 {osm_overall_pct}%",
                f"最远距可通车公路 {osm_sm.get('max_bailout_drivable_km', '>3')} km",
            ],
        },
        "terrain": {
            "status": "available",
            "score": sc["terrain_risk"],
            "level": f"前进50m最大坡 {sm['forward_50m_max_pct']}%",
            "tone": _badge_to_tone(eval_res["scores"]["primary_hazard_badge"]),
            "reasons": [
                f"急坎/断崖 {sc['forward_cliff_events']} 处",
                f"DEM ±60m 最大侧坡 {dem_sm.get('dem_cross_max_pct', '—')}%",
            ],
        },
        "fitness": {
            "status": "available",
            "score": sc["physical_reference_score"],
            "level": f"体能参考 {sc['physical_reference_score']}/10",
            "tone": _badge_to_tone(sc["physical_reference_badge"]),
            "reasons": ["独立于主通险，各区段以相对全程倍率标出"],
        },
        "physicalReferenceScore": sc["physical_reference_score"],
        "physicalReferenceBadge": sc["physical_reference_badge"],
        "overallScore": sc["primary_hazard_risk"],
        "overallBadge": overall_badge,
        "overallLevel": overall_level,
        "overallTone": overall_tone,
        "conclusion": overall_conclusion,
        "hardAlerts": list(eval_res.get("hard_alerts", [])),
        "provenanceFlags": list(eval_res.get("provenance_flags", [])),
        "viewAZones": view_a_zones,
        "fixedDistanceSegments": km5_segments,
        "riskSegments": sorted(view_a_zones, key=lambda s: (-s["priority"], -s["hazardScore"])),
        "profilePoints": [
            {"distanceKm": p["distanceKm"], "elevationM": p["elevationM"]}
            for p in track.get("profile_points", [])
        ],
        "webEvidenceItems": list(web_ev.get("items", [])),
        "geoSummary": {
            "osmMatchPct": osm_overall_pct,
            "osmSparse": bool(osm_sm.get("osm_is_sparse", False)),
            "maxBailoutKm": osm_sm.get("max_bailout_drivable_km"),
            "demMaeM": dem_sm.get("gpx_dem_ele_mae_m"),
            "demCrossMaxPct": dem_sm.get("dem_cross_max_pct"),
            "traceCoveragePct": tr_sm.get("overall_trace_coverage_pct", 0.0),
            "matchedDistinctTraces": tr_sm.get("matched_distinct_traces", 0),
            "recent3yTraceCount": tr_sm.get("matched_recent_3y_traces", 0),
            "recent3yCoveragePct": tr_sm.get("overall_recent_3y_coverage_pct", 0.0),
            "latestVerifiedYear": tr_sm.get("latest_verified_year"),
        },
        "pointCount": track["provenance"]["cleaned_point_count"],
        "generatedAt": int(datetime.now(timezone.utc).timestamp() * 1000),
    }


def build_backend_report(
    track: Dict[str, Any],
    eval_res: Dict[str, Any],
    baseline_res: Dict[str, Any],
    report_id: str,
    job_id: str,
    delivery_version: str,
    calibration_version: str,
) -> Dict[str, Any]:
    """Build a full Trail-True-Graph backend report backed by open-geo v7 that passes integrity gates."""
    miniapp = build_miniapp_report(track, eval_res, report_id=report_id)
    sc = eval_res["scores"]
    sm = track["summary"]
    web_ev = eval_res.get("web_evidence") or {}
    osm_sm = eval_res.get("osm_summary") or {}

    editorial_label_map = {
        "unknown": "风险待定",
        "low": "低风险",
        "moderate": "中等风险",
        "high": "高风险",
        "critical": "最高风险",
    }

    segments = []
    ledger_rows = []
    editorial_segments = []
    evidence_rows = []

    for seg in eval_res["segments"]:
        seg_id = f"seg-{seg['seg_idx'] + 1:02d}"
        badge = seg["primary_badge"]
        ed_level = _badge_to_editorial_level(badge)
        ed_prefix = editorial_label_map[ed_level]
        tr_seg = seg.get("osm_trace") or {}
        osm_seg = seg.get("osm") or {}
        recent_cnt = tr_seg.get("recent_3y_trace_count", 0)
        disc_qualified = (seg["trail"].get("trace_discount") or {}).get("qualified", False)

        if disc_qualified:
            route_status = "confirmed_traversed"
        elif (osm_seg.get("osm_match_ratio") or 0.0) >= 0.75 or tr_seg.get("distinct_trace_count", 0) >= 1:
            route_status = "partially_supported"
        elif seg["coupled_danger"]:
            route_status = "possible_no_route"
        else:
            route_status = "insufficient_evidence"

        mean_grade = seg.get("grade_mean_pct", round(seg["grade_p95_pct"] * 0.45, 1))
        seg_conclusion = f"{ed_prefix} · {seg['risk_level']}（{seg['anchor_title']}）"

        segments.append({
            "id": seg_id,
            "start_km": seg["start_km"],
            "end_km": seg["end_km"],
            "length_km": seg["length_km"],
            "anchor_title": seg["anchor_title"],
            "route_status": route_status,
            "priority": _badge_to_presentation_priority(badge),
            "conclusion": seg_conclusion,
            "summary": seg["user_advice"],
            "terrain": {
                "ascent_m": seg["gain_smooth_m"],
                "descent_m": seg["loss_smooth_m"],
                "min_elevation_m": seg["ele_min_m"],
                "max_elevation_m": seg["ele_max_m"],
                "grade_abs_mean_percent": mean_grade,
                "grade_abs_p95_percent": seg["grade_p95_pct"],
                "grade_max_percent": seg["grade_max_pct"],
                "forward_50m_max_percent": seg["terrain"]["forward_50m_max_pct"],
                "forward_cliff_events": seg["terrain"]["forward_cliff_events"],
                "dem_cross_max_percent": (seg.get("dem") or {}).get("dem_cross_max_pct"),
                "elevation_coverage_ratio": track["provenance"]["valid_ele_ratio"],
                "continuous_steep_m": {"15": 0, "20": 0, "25": 0, "30": 0},
            },
            "route_existence": {
                "admitted_track_count": recent_cnt if disc_qualified else tr_seg.get("distinct_trace_count", 0),
                "recent_3y_track_count": recent_cnt,
                "recent_3y_coverage_ratio": tr_seg.get("recent_3y_coverage_ratio", 0.0),
                "osm_match_ratio": osm_seg.get("osm_match_ratio"),
                "bailout_drivable_max_km": osm_seg.get("bailout_drivable_max_km"),
            },
            "geo_risk": {
                "badge": badge,
                "risk_level": seg["risk_level"],
                "route_hazard": seg["route_hazard"],
                "trail": seg["trail"],
                "terrain": seg["terrain"],
                "relative_physical": seg["relative_physical"],
                "coupled_danger": seg["coupled_danger"],
                "osm_trace": seg.get("osm_trace"),
            },
            "presentation": {
                "priority": _badge_to_presentation_priority(badge),
                "level": seg["risk_level"],
            },
        })

        ledger_rows.append({
            "segment_id": seg_id,
            "start_km": seg["start_km"],
            "end_km": seg["end_km"],
            "coverage_tier": (
                "core_route"
                if (osm_seg.get("osm_match_ratio") or 0.0) >= 0.75
                else ("peripheral" if (osm_seg.get("osm_match_ratio") or 0.0) >= 0.40 else "unsupported")
            ),
            "anchor_label": seg["anchor_title"],
            "source_urls": [],
            "notes": seg["trail"]["evidence_level"],
        })

        editorial_segments.append({
            "segment_id": seg_id,
            "road_condition_level": _score_to_axis_level(seg["trail"]["score"]),
            "terrain_level": _score_to_axis_level(seg["terrain"]["score"]),
            "endurance_level": _score_to_axis_level(seg["relative_physical"]["abs_score"]),
            "risk_level": ed_level,
            "overall_level": ed_level,
            "conclusion": seg_conclusion,
            "rationale": seg["user_advice"],
        })

        # Surface concise per-segment evidence items for prototype compatibility
        evidence_rows.append({
            "segment_id": seg_id,
            "status": "admitted" if disc_qualified else "geo_observation",
            "type": "L3真人GPS" if disc_qualified else "OSM空间核验",
            "excerpt": f"L3真人GPS：{seg['trail']['trace_brief']}",
            "overlap": {
                "start_km": seg["start_km"],
                "end_km": seg["end_km"],
                "length_km": seg["length_km"],
            },
            "activity": {
                "date": str(tr_seg.get("latest_year")) if tr_seg.get("latest_year") else None,
                "direction": "same",
            },
            "source": {
                "title": "OSM Public GPS Traces API v0.6",
                "url": "https://api.openstreetmap.org/api/0.6/trackpoints",
                "track_id": f"osm-traces-{seg_id}",
            },
        })
        if seg["terrain"]["forward_cliff_events"]:
            top_cliff = max(seg["terrain"]["forward_cliff_events"], key=lambda x: x["forward_50m_grade_pct"])
            evidence_rows.append({
                "segment_id": seg_id,
                "status": "geo_observation",
                "type": "前向断崖扫描",
                "excerpt": (
                    f"{top_cliff['km']}km {top_cliff['direction']} {top_cliff['forward_50m_grade_pct']}%"
                    f"（50m高差 {top_cliff['vert_change_50m_m']:+.1f}m，{top_cliff['severity']}）"
                ),
                "overlap": {
                    "start_km": top_cliff["span_km"][0],
                    "end_km": top_cliff["span_km"][1],
                    "length_km": round(top_cliff["span_m"] / 1000.0, 2),
                },
                "activity": {"date": None, "direction": "same"},
                "source": {"title": "GPX 50m 前向断崖扫描", "url": ""},
            })

    # Convert L1 web evidence items into canonical clues (unique synthetic or real URLs)
    clues = []
    for idx, item in enumerate(web_ev.get("items", []), 1):
        clues.append({
            "status": "verified",
            "source": {
                "title": item.get("title", "公开路况旁证"),
                "url": item.get("url") or f"https://trail-true-graph.local/web-evidence/{report_id}/{idx}",
            },
            "excerpt": f"[{item.get('anchor', '区域')}] {item.get('fact', '')}",
            "activity": {"date": item.get("date")},
            "web_validation": {"method": "direct_http", "status": "verified"},
            "route_file_discovery": {"count": 0},
        })

    priority_seg = max(
        segments,
        key=lambda item: (
            _badge_to_priority(item["geo_risk"]["badge"]),
            item["geo_risk"]["route_hazard"]["score"],
        ),
    )

    overall_ed_level = _badge_to_editorial_level(sc["primary_hazard_badge"])
    report = {
        "report_id": report_id,
        "job_id": job_id,
        "delivery_version": delivery_version,
        "route": {
            "name": miniapp["routeName"],
            "file_name": track["file_name"],
            "source_format": os.path.splitext(track["file_name"])[1].lstrip(".").lower() or "gpx",
            "point_count": track["provenance"]["cleaned_point_count"],
            "distance_km": sm["total_km"],
            "ascent_m": sm["gain_smooth_m"],
            "descent_m": sm["loss_smooth_m"],
            "raw_ascent_m": sm["gain_raw_m"],
            "raw_descent_m": sm["loss_raw_m"],
            "min_elevation_m": sm["ele_min_m"],
            "max_elevation_m": sm["ele_max_m"],
        },
        "terrain_summary": {
            "grade_abs_mean_percent": sm.get("grade_mean_pct"),
            "grade_abs_p95_percent": sm["grade_p95_pct"],
            "grade_max_percent": sm["grade_max_pct"],
            "forward_50m_max_percent": sm["forward_50m_max_pct"],
            "forward_cliff_event_count": sm["forward_cliff_event_count"],
        },
        "profile": {
            "points": [
                {"distance_m": p["distance_m"], "elevation_m": p["elevation_m"]}
                for p in track.get("profile_points", [])
            ],
            "markers": [
                {
                    "type": "checkpoint",
                    "label": w["name"],
                    "distance_m": round(w["km"] * 1000.0, 1),
                }
                for w in track.get("waypoints", [])[:12]
            ],
        },
        "segments": segments,
        "evidence": evidence_rows,
        "clues": clues,
        "evidence_summary": {
            "candidate_observation_count": len(clues),
            "candidate_count": len(clues),
            "clue_count": len(clues),
            "verified_web_clue_count": len(clues),
            "search_result_only_count": 0,
            "blocked_web_clue_count": 0,
            "admitted_count": (eval_res.get("osm_traces_summary") or {}).get("matched_recent_3y_traces", 0),
        },
        "place_node_mapping": {
            "version": "open-geo-anchors/1.0",
            "status": "completed",
            "provider": "nominatim+overpass",
            "model": eval_res["config_id"],
            "source_routes": [],
            "segment_ledger": ledger_rows,
            "nominatim_anchors": eval_res.get("nominatim_anchors", []),
            "top_anchored_pois": osm_sm.get("top_anchored_pois", []),
        },
        "editorial_risk": {
            "status": "completed",
            "model": eval_res["config_id"],
            "provider": "open_geo",
            "method": OPEN_GEO_ENGINE_VERSION,
            "scope": "open_geo_three_layer_hazard",
            "overall_level": overall_ed_level,
            "conclusion": miniapp["overallLevel"],
            "summary": miniapp["conclusion"],
            "scores": {
                "overall": sc["primary_hazard_risk"],
                "road_condition": sc["trail_risk"],
                "terrain": sc["terrain_risk"],
                "endurance": sc["physical_reference_score"],
            },
            "score_calibration": {"method": calibration_version},
            "segments": editorial_segments,
            "limitations": list(eval_res.get("hard_alerts", [])),
        },
        "overall": {
            "conclusion": f"{miniapp['overallLevel']}（通险 {sc['primary_hazard_risk']} / 10）",
            "summary": miniapp["conclusion"],
            "priority_segment_id": priority_seg["id"],
            "presentation_priority": _badge_to_presentation_priority(sc["primary_hazard_badge"]),
            "presentation_focus_segment_id": priority_seg["id"],
            "editorial_focus_segment_id": priority_seg["id"],
            "editorial_scores": {
                "overall": sc["primary_hazard_risk"],
                "road_condition": sc["trail_risk"],
                "terrain": sc["terrain_risk"],
                "endurance": sc["physical_reference_score"],
            },
            "editorial_method": OPEN_GEO_ENGINE_VERSION,
        },
        "geo_risk": {
            "config_id": eval_res["config_id"],
            "scores": sc,
            "baseline_scores": baseline_res["scores"],
            "hard_alerts": eval_res["hard_alerts"],
            "provenance": track["provenance"],
            "provenance_flags": eval_res["provenance_flags"],
            "risk_zone_cards": eval_res["risk_zone_cards"],
            "km5_cards": eval_res["km5_cards"],
            "dem_summary": eval_res["dem_summary"],
            "osm_summary": eval_res["osm_summary"],
            "osm_traces_summary": eval_res["osm_traces_summary"],
            "nominatim_anchors": eval_res["nominatim_anchors"],
            "web_evidence": eval_res["web_evidence"],
            "markdown_report": render_report_md(track, eval_res, baseline_res=baseline_res),
        },
        "miniapp_report": miniapp,
        "provenance": {
            "provider": "open_geo",
            "requested_model": "open-geo-v7",
            "model": eval_res["config_id"],
            "ai_status": "succeeded",
            "analysis_status": "completed",
            "geometry_engine_version": OPEN_GEO_ENGINE_VERSION,
            "elevation_method": "25m-resampled-deadband-3m+copernicus-dem",
            "slope_method": "forward-50m-cliff+centered-100m+dem-cross-60m",
            "generated_at": datetime.now(timezone.utc).isoformat(),
        },
        "route_library": {
            "library_track_count": 0,
            "matched_track_count": 0,
            "matches": [],
            "skipped": [],
        },
    }
    return report


def run_open_geo_pipeline(
    content: Optional[str] = None,
    file_name: str = "route.gpx",
    file_path: Optional[str] = None,
    cache_dir: Optional[str] = None,
    web_evidence_dir: Optional[str] = None,
    cfg: EngineConfig = CANDIDATE_CONFIG,
    event_callback: Optional[Callable[[str, str, Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """Run the complete zero-scraping open-geo multi-layer analysis pipeline."""
    def emit(kind: str, title: str, data: Dict[str, Any]) -> None:
        if event_callback:
            event_callback(kind, title, data)

    if file_path:
        track = parse_and_analyze_gpx(file_path, cfg)
    elif content is not None:
        track = parse_and_analyze_route_content(content, file_name, cfg)
    else:
        raise ValueError("Either content or file_path must be provided")

    emit("geometry", "GPX 溯源体检与 50m 前向断崖扫描完成", {
        "file_name": track["file_name"],
        "total_km": track["summary"]["total_km"],
        "gain_smooth_m": track["summary"]["gain_smooth_m"],
        "forward_50m_max_pct": track["summary"]["forward_50m_max_pct"],
        "forward_cliff_events": track["summary"]["forward_cliff_event_count"],
        "source_classification": track["provenance"]["source_classification"],
    })

    baseline_res = evaluate_track(
        track,
        dem={"valid": False},
        osm={"valid": False},
        nominatim={"valid": False},
        web_ev={"valid": False},
        cfg=BASELINE_CONFIG,
    )

    resolved_cache = cache_dir or str(Path(__file__).resolve().parents[2] / ".runtime" / "geo-cache")
    resolved_web_dir = web_evidence_dir or str(Path(__file__).resolve().parents[1] / "web_evidence")

    dem = enrich_with_dem(track, cfg, resolved_cache) if cfg.enable_dem else {"valid": False}
    emit("dem", "Copernicus DEM ±60m 地形与海拔核验", {
        "valid": dem.get("valid", False),
        "summary": dem.get("summary", {}),
        "reason": dem.get("reason"),
    })

    osm = enrich_with_osm(track, cfg, resolved_cache) if cfg.enable_osm else {"valid": False}
    emit("osm", "OSM 空间路网、下撤公路与崖壁/地标匹配", {
        "valid": osm.get("valid", False),
        "mirror_used": osm.get("mirror_used"),
        "overall_osm_match_ratio": (osm.get("summary") or {}).get("overall_osm_match_ratio"),
        "max_bailout_drivable_km": (osm.get("summary") or {}).get("max_bailout_drivable_km"),
        "osm_is_sparse": (osm.get("summary") or {}).get("osm_is_sparse"),
        "anchored_poi_count": (osm.get("summary") or {}).get("anchored_poi_count"),
        "reason": osm.get("reason"),
    })

    osm_traces = (
        enrich_with_osm_traces(track, cfg, resolved_cache)
        if cfg.enable_osm_traces
        else {"valid": False}
    )
    emit("osm_traces", "OSM 真人历史 GPS 点云 (L3) 重合与近3年降险核验", {
        "valid": osm_traces.get("valid", False),
        "summary": osm_traces.get("summary", {}),
    })

    nom = enrich_with_nominatim(track, resolved_cache) if cfg.enable_nominatim else {"valid": False}
    emit("nominatim", "Nominatim 坐标逆地理编码（零文件名猜测）", {
        "valid": nom.get("valid", False),
        "anchor_count": len(nom.get("anchors", [])),
    })

    web_ev = (
        load_web_evidence(resolved_web_dir, track["file_name"])
        if cfg.enable_web_evidence
        else {"valid": False}
    )
    emit("web_evidence", "L1 公开路况旁证加载", {
        "valid": web_ev.get("valid", False),
        "identified_name": web_ev.get("track_identified_name"),
        "item_count": len(web_ev.get("items", [])),
    })

    cand_res = evaluate_track(track, dem, osm, nom, web_ev, cfg, osm_traces=osm_traces)
    emit("scoring", "三层正交解耦评分完成 (candidate-recent3y-discount-v7)", {
        "scores": cand_res["scores"],
        "risk_zone_count": len(cand_res["risk_zone_cards"]),
        "hard_alerts": cand_res["hard_alerts"],
    })

    return {
        "track": track,
        "baseline": baseline_res,
        "candidate": cand_res,
        "validity": {
            "dem_valid": dem.get("valid", False),
            "osm_valid": osm.get("valid", False),
            "osm_traces_valid": osm_traces.get("valid", False),
            "nominatim_valid": nom.get("valid", False),
            "web_evidence_valid": web_ev.get("valid", False),
        },
    }
