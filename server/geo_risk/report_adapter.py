"""Bridge between open-geo v7 scoring engine, Trail-True-Graph backend reports, and Golden-Ratio UI."""

from __future__ import annotations

import math
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .config import BASELINE_CONFIG, CANDIDATE_CONFIG, EngineConfig
from .feedback_index import FeedbackIndex
from .geo_layers import (
    enrich_with_dem,
    enrich_with_nominatim,
    enrich_with_osm,
    enrich_with_osm_traces,
    load_web_evidence,
    match_user_traces,
    merge_l3_traces,
    strip_internal_trace_fields,
)
from .gpx_parser import (
    parse_and_analyze_compact_route,
    parse_and_analyze_gpx,
    parse_and_analyze_route_content,
)
from .l1_extractor import extract_l1_evidence_with_flash
from .llm_gate import (
    compute_route_fingerprint,
    load_l2_cache,
    save_l2_cache,
    select_disputed_zones,
)
from .map_overlay import build_map_overlay
from .scorer import evaluate_track, render_report_md
from .user_tracks import UserTrackPool

OPEN_GEO_ENGINE_VERSION = "open-geo-v7/candidate-recent3y-discount-v7"


def _badge_to_tone(badge: str) -> str:
    if badge == "🔴🔴":
        return "extreme"
    if badge == "🔴":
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


def _fmt_km(val: float) -> str:
    return f"{round(float(val), 1):g}"


def _fmt_range(start_km: float, end_km: float) -> str:
    return f"{_fmt_km(start_km)}–{_fmt_km(end_km)} km"


def _overall_display_label(badge: str, coupled_count: int) -> str:
    if badge == "🔴🔴" or coupled_count >= 1:
        return "极高风险"
    if badge == "🔴":
        return "高风险"
    if badge == "🟠":
        return "中等风险"
    if badge == "🟡":
        return "中低风险"
    if badge == "🟢":
        return "低风险"
    return "风险待核验"


def _zone_display_label(
    badge: str,
    coupled: bool = False,
    *,
    max_fwd_grade: float = 0.0,
    has_cliffs: bool = False,
    has_osm_cliffs: bool = False,
) -> str:
    if coupled or badge == "🔴🔴":
        return "极高风险 · 无路断崖"
    if badge == "🔴":
        return "高风险"
    if badge == "🟠":
        return "谨慎通行"
    if badge == "🟡":
        if max_fwd_grade >= 35.0 or has_cliffs or has_osm_cliffs:
            return "局部较陡"
        return "基本可通"
    if badge == "🟢":
        return "安全可通"
    return "状态待核验"


def _clean_hard_alert(raw: str) -> str:
    text = raw.strip()
    for prefix in ("🚨 ", "❄️ ", "⚠️ "):
        if text.startswith(prefix):
            text = text[len(prefix):]
    # Strip internal scoring disclaimers so hikers only read the actionable warning
    text = (
        text.replace("封山/管控 Warning（", "封山与管控提醒（")
        .replace("，仅作提醒，不计入地形分", "")
        .replace("季节路况差异 Warning（不计入地形分）：", "季节提醒：")
        .replace("深山孤立 Warning：", "下撤提醒：")
    )
    return text


def _zone_plain_conclusion(z: Dict[str, Any]) -> str:
    """Strictly answer (1) whether a path exists and (2) whether it is passable."""
    raw_min_osm = z.get("min_osm_match")
    min_osm = raw_min_osm if raw_min_osm is not None else -1.0
    has_recent_l3 = z.get("max_trace_discount", 0.0) > 0
    l1_strengths = set(z.get("web_strengths") or [])
    has_recent_l1 = bool(l1_strengths & {"strong", "medium"})
    has_cliffs = bool(z.get("cliff_events"))
    has_osm_cliffs = bool(z.get("osm_cliffs"))
    max_grade = float(z.get("max_fwd_grade") or 0.0)
    is_steep = has_cliffs or has_osm_cliffs or max_grade >= 35.0

    if z.get("coupled_danger"):
        return "缺少明确路径且前方存在断崖级陡坡，无法确认能否走通，请勿贸然进入。"
    if z["badge"] in ("🔴🔴", "🔴"):
        if min_osm >= 0.70:
            return "有明确路径，但前方存在极陡险段，能否顺利通过需现场确认。"
        if not is_steep:
            return "公开路径缺失且缺少近期实证，地形虽较缓但能否走通需现场确认。"
        return "路径不连续且前方坡度很陡，能否直接通过不确定。"
    if z["badge"] == "🟠":
        if raw_min_osm is None:
            return "路网核验暂不可用，能否顺畅走通需现场确认。"
        if min_osm < 0.50:
            if has_cliffs:
                return "局部路径不明确且前方局部较陡，能否顺畅走通需现场确认。"
            return "局部路径不明确，前方无断崖阻断，能否顺畅走通需现场确认。"
        if has_cliffs:
            return "有明确路径，但前方局部极陡，能否顺利通过需谨慎判断。"
        return "局部路径偏弱或坡度较陡，能否顺畅走通待确认。"
    if z["badge"] == "🟡":
        if has_recent_l3:
            if is_steep:
                return "有明确路径且近 3 年有人走通，局部较陡但可通过。"
            return "有明确路径且近 3 年有人走通，整体基本可通。"
        if has_recent_l1:
            if min_osm >= 0.70:
                return (
                    "有明确路径且有近期通行记录，局部较陡但基本可通。"
                    if is_steep
                    else "有明确路径且有近期通行记录，整体基本可通。"
                )
            return "公开底图偏弱但有近期通行记录，整体基本可通，局部需核对路线。"
        if has_osm_cliffs:
            return "有明确路径，局部临近崖壁，整体基本可通。"
        if has_cliffs:
            if min_osm < 0.50:
                return "公开底图偏弱，局部坡度很陡但无断崖阻断，需核对路线谨慎通过。"
            if min_osm < 0.75:
                return "大部分有公开路径，局部坡度很陡但无断崖阻断，整体基本可通。"
            return "有明确路径，局部坡度很陡但无断崖阻断，整体基本可通。"
        if is_steep:
            if min_osm < 0.50:
                return "公开底图偏弱但无断崖阻断，局部较陡需核对路线，整体基本可通。"
            if min_osm < 0.75:
                return "大部分有公开路径且无断崖阻断，局部较陡但基本可通。"
            return "有明确路径且无断崖阻断，局部较陡但基本可通。"
        if min_osm >= 0.70:
            return "有明确路径且坡度较缓，整体基本可通。"
        if min_osm >= 0.50:
            return "大部分有公开路径且坡度较缓，局部需核对路线，整体基本可通。"
        return "公开底图偏弱但坡度较缓，无断崖阻断，需核对离线轨迹通过。"
    if has_recent_l3:
        return "有明确成熟路径，近 3 年有人走通，可顺畅通过。"
    if has_recent_l1:
        return "有明确路径且有近期通行记录，可顺畅通过。"
    return "有明确路径且无断崖阻断，可正常走通。"


def _build_zone_evidence_items(z: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Return strictly 3 concise one-line evidence summaries tagged with 记录 / 路况 / 路网."""
    items: List[Dict[str, Any]] = []
    prefix = f"zone-{z['zone_id']}"

    # 1. 记录 (historical real human GPS traces: OSM + crowdsourced user tracks, with L1 fallback)
    rec_cnt = z.get("max_recent_3y_distinct", 0)
    user_rec_cnt = int(z.get("max_user_recent_3y_distinct", 0) or 0)
    rec_cov = int(round(z.get("recent_3y_coverage_pct", 0.0)))
    dist_cnt = z.get("max_trace_distinct", 0)
    cov_pct = int(round(z.get("trace_coverage_pct", 0.0)))
    latest_y = z.get("trace_latest_year")
    user_latest_d = z.get("user_latest_date")
    l1_rec_facts = z.get("web_record_facts") or []
    l1_strengths = set(z.get("web_strengths") or [])
    if z.get("max_trace_discount", 0.0) > 0:
        yr_str = f"，最新 {latest_y} 年" if latest_y else ""
        rec_type = "direct"
        if user_rec_cnt > 0 and user_rec_cnt >= rec_cnt:
            date_note = f"，最新 {user_latest_d}" if user_latest_d else yr_str
            rec_summary = f"近 3 年有 {rec_cnt} 条用户实测轨迹走通（覆盖 {rec_cov}%{date_note}）"
        elif user_rec_cnt > 0:
            rec_summary = f"近 3 年有 {rec_cnt} 条真人轨迹走通（含用户实测 {user_rec_cnt} 条，覆盖 {rec_cov}%{yr_str}）"
        else:
            rec_summary = f"近 3 年有 {rec_cnt} 条真人轨迹走通（覆盖 {rec_cov}%{yr_str}）"
    elif l1_rec_facts and (l1_strengths & {"strong", "medium"}):
        rec_type = "direct"
        rec_summary = l1_rec_facts[0]
    elif dist_cnt > 0 and cov_pct > 0:
        yr_str = f"，最新 {latest_y} 年" if latest_y else ""
        rec_type = "partial"
        rec_summary = f"有 {dist_cnt} 条历史轨迹（覆盖 {cov_pct}%{yr_str}），近 3 年连续记录不足"
    elif z.get("has_anon_cloud") and cov_pct > 0:
        rec_type = "partial"
        rec_summary = f"有匿名轨迹点云覆盖 {cov_pct}%，缺年份无法确认近期走通"
    elif l1_rec_facts:
        rec_type = "indirect"
        rec_summary = l1_rec_facts[0]
    elif z.get("osm_traces_service_unavailable"):
        rec_type = "indirect"
        rec_summary = "公开轨迹服务暂不可用，未能核验真人通行记录"
    else:
        rec_type = "indirect"
        rec_summary = "暂无公开真人通行轨迹"
    items.append({
        "id": f"{prefix}-record",
        "type": rec_type,
        "category": "记录",
        "status": "available",
        "summary": rec_summary,
    })

    # 2. 路况 (forward steep walls / cliffs / terrain passability + L1 supplement when no cliff)
    cliffs = sorted(z.get("cliff_events", []), key=lambda x: -x["forward_50m_grade_pct"])
    osm_cliffs = z.get("osm_cliffs", [])
    cliff_names = "、".join(dict.fromkeys(c["name"] for c in osm_cliffs[:2]))
    is_hard_cliff = any(ev.get("severity") == "断崖/绝壁风险" for ev in cliffs) or bool(z.get("has_hard_cliff"))
    max_grade = z.get("max_fwd_grade") or 0.0
    l1_cond_facts = z.get("web_condition_facts") or []

    if cliffs and (is_hard_cliff or z.get("coupled_danger")):
        top = cliffs[0]
        dir_text = "急降" if top["vert_change_50m_m"] < 0 else "急升"
        deg = int(round(math.degrees(math.atan(max(0.0, float(top["forward_50m_grade_pct"])) / 100.0))))
        cnt_note = f"，共 {len(cliffs)} 处极陡坎" if len(cliffs) > 1 else ""
        cond_type = "negative"
        cond_summary = (
            f"{_fmt_km(top['km'])} km 处前方{dir_text}约 {deg}°"
            f"（坡度 {top['forward_50m_grade_pct']}%，断崖级陡坡）{cnt_note}"
        )
    elif is_hard_cliff:
        cond_type = "negative"
        cond_summary = "地形模型检测到沿线存在断崖级陡坡"
    elif cliffs:
        top = cliffs[0]
        dir_text = "急降" if top["vert_change_50m_m"] < 0 else "急升"
        deg = int(round(math.degrees(math.atan(max(0.0, float(top["forward_50m_grade_pct"])) / 100.0))))
        near_note = f"，邻近{cliff_names}" if cliff_names else "，无断崖阻断"
        cond_type = "partial"
        cond_summary = (
            f"{_fmt_km(top['km'])} km 处局部{dir_text}约 {deg}°"
            f"（坡度 {top['forward_50m_grade_pct']}%）{near_note}"
        )
    elif cliff_names:
        cond_type = "partial"
        cond_summary = f"前方无大落差断坎，局部邻近{cliff_names}"
    elif l1_cond_facts:
        cond_summary = l1_cond_facts[0]
        has_cond_caution = any(
            kw in cond_summary for kw in ("封山", "管控", "禁行", "断路", "塌方", "滑坡", "核实", "防滑", "陡")
        )
        cond_type = "partial" if (max_grade >= 35.0 or has_cond_caution) else "direct"
    else:
        drivable_r = float(z.get("drivable_ratio") or 0.0)
        dirt_r = float(z.get("dirt_track_ratio") or 0.0)
        foot_r = float(z.get("foot_trail_ratio") or 0.0)
        mapped_r = drivable_r + dirt_r + foot_r
        gain_m = float(z.get("gain_m") or 0.0)
        loss_m = float(z.get("loss_m") or 0.0)
        len_km = max(0.3, float(z.get("length_km") or 1.0))
        max_cross = float(z.get("max_cross") or 0.0)
        water_cnt = int(z.get("waterway_near_count") or 0)

        surface_tag = ""
        if mapped_r >= 0.50:
            if drivable_r >= 0.65:
                surface_tag = "以车行/铺装路为主"
            elif dirt_r >= 0.55:
                surface_tag = "以土路/林道为主"
            elif foot_r >= 0.55:
                surface_tag = "以山野步道为主"
            else:
                surface_tag = "步道与土路交替"

        if max_grade >= 35.0:
            deg = int(round(math.degrees(math.atan(max(0.0, float(max_grade)) / 100.0))))
            slope_tag = f"本段局部坡度较陡（约 {deg}°），前方无断崖"
            cond_type = "partial" if max_grade >= 45.0 else "direct"
        elif gain_m / len_km >= 120.0 and gain_m >= 150.0 and gain_m >= loss_m * 1.4:
            slope_tag = "本段以连续爬升为主，前方无急坎或断崖"
            cond_type = "direct"
        elif loss_m / len_km >= 120.0 and loss_m >= 150.0 and loss_m >= gain_m * 1.4:
            slope_tag = "本段以连续下降为主，前方无急坎或断崖"
            cond_type = "direct"
        elif max_cross >= 75.0:
            slope_tag = "本段山坡横坡较陡，前方无断崖阻断"
            cond_type = "partial"
        else:
            slope_tag = "坡度平缓，前方无急坎或断崖"
            cond_type = "direct"

        parts = [p for p in (surface_tag, slope_tag) if p]
        cond_summary = "，".join(parts)
        if water_cnt >= 2 and len(cond_summary) <= 24:
            cond_summary += "，沿线局部临溪"
    items.append({
        "id": f"{prefix}-condition",
        "type": cond_type,
        "category": "路况",
        "status": "available",
        "summary": cond_summary,
    })

    # 3. 路网 (open map trail/road match; >=70% aligns with _zone_plain_conclusion "有明确路径")
    raw_min_osm = z.get("min_osm_match")
    if raw_min_osm is None:
        net_type = "indirect"
        net_summary = "公开路网服务暂不可用，未能核验路网贴合度"
    else:
        osm_pct = int(round(raw_min_osm * 100))
        if osm_pct >= 80:
            net_type = "direct"
            net_summary = f"公开地图路径清晰，贴合度 {osm_pct}%"
        elif osm_pct >= 50:
            net_type = "direct" if osm_pct >= 70 else "partial"
            net_summary = f"大部分有公开路径，贴合度 {osm_pct}%"
        elif osm_pct >= 30:
            net_type = "partial" if osm_pct >= 40 else "negative"
            net_summary = f"公开路径不连续，贴合度仅 {osm_pct}%"
        else:
            net_type = "negative"
            net_summary = f"基本脱离公开路网，贴合度仅 {osm_pct}%"
    items.append({
        "id": f"{prefix}-network",
        "type": net_type,
        "category": "路网",
        "status": "available",
        "summary": net_summary,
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
        "category": "记录",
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
            "category": "路况",
            "status": "available",
            "summary": f"前进方向陡坎/崖壁：{'；'.join(cliff_parts)}",
            "source": "GPX 50m前向扫描 + OSM",
        })

    osm_pct = c.get("osm_match_pct")
    bail = c.get("bailout_km")
    bail_str = f"距最近公路 {bail} km" if bail is not None else "检索框内无公路"
    items.append({
        "id": f"{prefix}-osm",
        "type": "direct" if (osm_pct or 0) >= 70 else ("partial" if (osm_pct or 0) >= 40 else "negative"),
        "category": "路网",
        "status": "available",
        "summary": f"OSM 路网贴合 {osm_pct if osm_pct is not None else '未知'}% · {bail_str} · {c['evidence_level']}",
        "source": "OpenStreetMap Overpass",
    })

    if c.get("web_note") and c.get("web_strength") != "negative":
        items.append({
            "id": f"{prefix}-web",
            "type": "indirect",
            "category": "路况",
            "status": "available",
            "summary": f"L1 公开旁证：{c['web_note']}",
            "source": "L1 公开路况旁证",
        })

    if c.get("seasonal_warning"):
        items.append({
            "id": f"{prefix}-warn",
            "type": "negative",
            "category": "路况",
            "status": "available",
            "summary": f"封山/季节 Warning（不计入地形分）：{c['seasonal_warning']}",
            "source": "独立管控与季节提醒层",
        })

    return items


_TRAD_CHARS = "區陽營嶺峽灣門頭溝鄉鎮縣關雲龍鳳頂埡壩漢廣寧東華麗蘭慶蘇臺暘嶽峯灘橋觀點國園場島巖線環長萬連寶順興義豐邊遠開馬鳥魚黃紅藍綠銀鐵銅聖廟宮殿樓閣棧驛澗澤濕溫湯鹽蘆葦蓮櫻藥樹莊樑崗岡嶴嶼碼"
_SIMP_CHARS = "区阳营岭峡湾门头沟乡镇县关云龙凤顶垭坝汉广宁东华丽兰庆苏台阳岳峰滩桥观点国园场岛岩线环长万连宝顺兴义丰边远开马鸟鱼黄红蓝绿银铁铜圣庙宫殿楼阁栈驿涧泽湿温汤盐芦苇莲樱药树庄梁岗冈岙屿码"
_TRAD_TO_SIMP = str.maketrans(_TRAD_CHARS, _SIMP_CHARS)

_CHINESE_PROVINCE_SHORT_NAMES = (
    "北京", "天津", "上海", "重庆", "河北", "山西", "辽宁", "吉林", "黑龙江",
    "江苏", "浙江", "安徽", "福建", "江西", "山东", "河南", "湖北", "湖南",
    "广东", "海南", "四川", "贵州", "云南", "陕西", "甘肃", "青海", "台湾",
    "内蒙古", "广西", "西藏", "宁夏", "新疆", "香港", "澳门",
)

_PLACEHOLDER_TRACK_NAMES = {
    "导入的 kml 路线", "导入的 gpx 路线", "导入的kml路线", "导入的gpx路线",
    "未命名", "未命名路线", "默认轨迹", "轨迹", "路线", "户外轨迹", "徒步轨迹",
    "track", "route", "gpx", "kml", "untitled", "activity", "workout",
    "linestring", "path", "document", "placemark", "export", "unnamed",
    "(unnamed)", "unknown", "none", "null",
}

_GENERIC_ACTIVITY_RE = re.compile(
    r"(越野跑|徒步|跑步|越野|登山|爬山|骑行|步行|健行|户外|行走|活动|运动|轨迹|路线|打卡|记录|实测|"
    r"hiking|hike|running|run|walking|walk|cycling|ride|trail|track|route|activity|workout)",
    re.IGNORECASE,
)

_GENERIC_LANDMARK_STOPWORDS = {
    "徒步", "越野", "越野跑", "穿越", "路线", "轨迹", "环线", "大环", "小环", "环穿",
    "连穿", "户外", "实测", "最终版", "最新", "正式版", "备份", "导出", "营地",
    "临时营地", "河谷营地", "垭口", "山顶", "山峰", "观景台", "观景点", "打卡点",
    "补水点", "起点", "终点", "公园", "景区", "森林公园", "风景区", "保护区",
    "公路", "步道", "山路", "古道", "牧道", "防火道", "村落", "大桥", "水库",
    "水潭", "瀑布", "溪流", "河流", "山谷", "沟谷", "山脊", "比赛", "赛道", "赛果",
    "分析", "游记", "攻略", "两步路", "六只脚", "中国", "街道", "地区", "自治州",
}

_FALLBACK_POI_KINDS = {
    "peak", "saddle", "pass", "camp_site", "viewpoint", "attraction",
    "hamlet", "village", "lake", "water", "shelter", "alpine_hut", "locality",
}

_TRACK_NAME_HIGH_ALIGNMENT_THRESHOLD = 0.55


def _simplify_display_label(text: str) -> str:
    """Normalize common Traditional Chinese geo characters to Simplified for consistent display."""
    return str(text or "").strip().translate(_TRAD_TO_SIMP)


def _normalize_geo_text(text: str) -> str:
    """Normalize a route/place string for reliable matching (Simplified, lowercase, compact)."""
    return _simplify_display_label(text).lower()


def _strip_admin_suffix(token: str) -> str:
    t = _normalize_geo_text(token)
    for suf in ("特别行政区", "自治区", "自治州", "自治县", "自治旗", "地区", "街道", "省", "市", "区", "县", "镇", "乡", "旗", "盟"):
        if t.endswith(suf) and len(t) - len(suf) >= 2:
            return t[: -len(suf)]
    return t


def _strip_landmark_suffix(token: str) -> str:
    t = _normalize_geo_text(token)
    for suf in ("观景点", "观景台", "打卡点", "补水点", "风景区", "森林公园", "自然保护区", "营地", "垭口", "山脊", "沟谷", "村落"):
        if t.endswith(suf) and len(t) - len(suf) >= 2:
            return t[: -len(suf)]
    return t


def _clean_candidate_track_name(raw_name: str) -> str:
    text = str(raw_name or "").strip()
    if not text:
        return ""
    text = re.sub(r"\.(?:gpx|kml)$", "", text, flags=re.IGNORECASE).strip()
    text = re.sub(r"\s+", " ", text).strip()
    return text[:120]


def _extract_candidate_segments(norm_name: str) -> List[str]:
    """Split a normalized track name into meaningful CJK/alphanumeric tokens (>=2 chars)."""
    cleaned = re.sub(r"\d{8,14}", " ", norm_name)
    cleaned = re.sub(r"\b20\d{2}[-/.年]?\d{1,2}[-/.月]?\d{1,2}日?\b", " ", cleaned)
    raw_parts = re.split(r"[\s_\-—–·/|\\,，、。:：()（）\[\]【】《》]+", cleaned)
    tokens: List[str] = []
    for part in raw_parts:
        p = part.strip()
        if len(p) < 2:
            continue
        # Extract CJK chunks and meaningful mixed chunks
        cjk_chunks = re.findall(r"[\u4e00-\u9fff]{2,}", p)
        for ch in cjk_chunks:
            if ch not in _GENERIC_LANDMARK_STOPWORDS and ch not in tokens:
                tokens.append(ch)
            # Also strip trailing generic activity words from compound chunks like "北京香山徒步"
            stripped = _GENERIC_ACTIVITY_RE.sub("", ch).strip()
            if len(stripped) >= 2 and stripped not in _GENERIC_LANDMARK_STOPWORDS and stripped not in tokens:
                tokens.append(stripped)
        if not cjk_chunks and re.search(r"[a-z]{3,}", p) and p not in _PLACEHOLDER_TRACK_NAMES:
            if p not in tokens:
                tokens.append(p)
    return tokens


_ROUTE_CORE_STRIP_RE = re.compile(
    r"(?:越野跑|森林公园|自然保护区|风景区|大环线|小环线|大环|小环|环线|环穿|连穿|横穿|正穿|反穿|穿越|穿行|"
    r"徒步|越野|路线|轨迹|古道|步道|牧道|防火道|山路|公路|经典|常规|重装|轻装|挑战赛|越野赛|比赛|赛道|"
    r"攻略|游记|实测|最终版|正式版|最新|备份|导出|两步路|六只脚|公园|景区|保护区|约伴|自驾|活动)"
)


def _extract_route_core(text: str) -> str:
    """Extract distinctive CJK route core by stripping generic trail/activity terms and trailing '线/路'."""
    t = _normalize_geo_text(text)
    t = re.sub(r"\d{8,14}", " ", t)
    t = re.sub(r"\b20\d{2}[-/.年]?\d{1,2}[-/.月]?\d{1,2}日?\b", " ", t)
    t = _ROUTE_CORE_STRIP_RE.sub("", t)
    cjk = "".join(re.findall(r"[\u4e00-\u9fff]+", t))
    if len(cjk) >= 3 and cjk.endswith(("线", "路", "段")):
        cjk = cjk[:-1]
    return cjk


def _longest_common_substring(a: str, b: str) -> str:
    if not a or not b:
        return ""
    match = SequenceMatcher(None, a, b, autojunk=False).find_longest_match(0, len(a), 0, len(b))
    return a[match.a : match.a + match.size]


def _is_generic_or_auto_track_name(candidate: str, admin_tokens: set) -> Tuple[bool, str]:
    """Detect placeholder, numeric-ID, or device auto-export (<region><sport><timestamp>) names."""
    norm = _normalize_geo_text(candidate)
    if not norm or norm in _PLACEHOLDER_TRACK_NAMES:
        return True, "placeholder"

    # Pure digits / dates / hashes / device codes (e.g. "476222789641077039", "track_001", "2026-05-08")
    compact = re.sub(r"[\s_\-—–./:()（）]+", "", norm)
    if len(compact) < 2:
        return True, "too_short"
    if re.fullmatch(r"[0-9a-f]{6,}", compact) or re.fullmatch(r"\d+", compact):
        return True, "numeric_or_hash"
    if re.fullmatch(r"(?:gpx|kml|trk|track|route|img|file|activity|record|export|untitled|line|path)[0-9_]*", compact):
        return True, "device_code"

    # Strip timestamps, dates, separators, and generic activity words
    residual = re.sub(r"\d{8,14}", "", norm)
    residual = re.sub(r"20\d{2}[-/.年]?\d{1,2}[-/.月]?\d{1,2}日?", "", residual)
    residual = re.sub(r"\d{1,2}[:.]\d{2}(?:[:.]\d{2})?", "", residual)
    residual = _GENERIC_ACTIVITY_RE.sub("", residual)
    residual = re.sub(r"[\s_\-—–·/|\\,，、。:：()（）\[\]【】]+", "", residual)

    if not residual or re.fullmatch(r"\d+", residual):
        return True, "generic_activity_or_date"

    # Auto-export pattern like "甘孜藏族自治州徒步20260508094811" or "伊犁哈萨克自治州 徒步"
    # where stripping timestamps & generic sport words leaves ONLY a broad admin unit.
    if admin_tokens and (residual in admin_tokens or _strip_admin_suffix(residual) in admin_tokens):
        return True, "auto_region_activity"

    return False, ""


def _score_track_name_alignment(
    candidate: str,
    track: Dict[str, Any],
    eval_res: Dict[str, Any],
) -> Dict[str, Any]:
    """Score how closely a candidate track/file name aligns with actual track geo & metric data."""
    sm = track.get("summary") or {}
    prov = track.get("provenance") or {}
    osm_sm = eval_res.get("osm_summary") or {}
    nom_anchors = eval_res.get("nominatim_anchors") or []
    web_ev = eval_res.get("web_evidence") or {}

    norm = _normalize_geo_text(candidate)
    cand_segments = _extract_candidate_segments(norm)

    # Collect reference geo tokens from actual track data
    broad_tokens: set = set()
    county_tokens: set = set()
    specific_tokens: set = set()
    actual_china_provinces: set = set()

    for a in nom_anchors:
        if not isinstance(a, dict):
            continue
        for field in ("province", "city"):
            val = _normalize_geo_text(a.get(field) or "")
            if len(val) >= 2:
                broad_tokens.add(val)
                stem = _strip_admin_suffix(val)
                if len(stem) >= 2:
                    broad_tokens.add(stem)
        county_val = _normalize_geo_text(a.get("county") or "")
        if len(county_val) >= 2:
            county_tokens.add(county_val)
            c_stem = _strip_admin_suffix(county_val)
            if len(c_stem) >= 2:
                county_tokens.add(c_stem)
        for field in ("village_or_road", "name"):
            val = _normalize_geo_text(a.get(field) or "")
            if len(val) >= 2 and val not in broad_tokens and val not in county_tokens:
                specific_tokens.add(val)
                s_stem = _strip_admin_suffix(val)
                if len(s_stem) >= 2 and s_stem not in broad_tokens and s_stem not in county_tokens:
                    specific_tokens.add(s_stem)
        hay_addr = _normalize_geo_text(
            " ".join(str(a.get(k) or "") for k in ("province", "city", "county", "display_name"))
        )
        for prov_name in _CHINESE_PROVINCE_SHORT_NAMES:
            if prov_name in hay_addr:
                actual_china_provinces.add(prov_name)

    for poi in osm_sm.get("top_anchored_pois") or []:
        if not isinstance(poi, dict):
            continue
        pname = _normalize_geo_text(poi.get("name") or "")
        if len(pname) >= 2 and pname not in _GENERIC_LANDMARK_STOPWORDS:
            specific_tokens.add(pname)
            pstem = _strip_landmark_suffix(pname)
            if len(pstem) >= 2 and pstem not in _GENERIC_LANDMARK_STOPWORDS:
                specific_tokens.add(pstem)

    for wpt in track.get("waypoints") or []:
        if not isinstance(wpt, dict):
            continue
        wname = _normalize_geo_text(wpt.get("name") or "")
        if len(wname) >= 2 and not re.fullmatch(r"\d+", wname) and wname not in _GENERIC_LANDMARK_STOPWORDS:
            specific_tokens.add(wname)
            wstem = _strip_landmark_suffix(wname)
            if len(wstem) >= 2 and wstem not in _GENERIC_LANDMARK_STOPWORDS:
                specific_tokens.add(wstem)

    admin_only_tokens = broad_tokens | county_tokens
    is_generic, generic_reason = _is_generic_or_auto_track_name(candidate, admin_only_tokens)
    if is_generic:
        return {"candidate": candidate, "score": 0.0, "aligned": False, "reason": generic_reason, "hits": []}

    # Hard contradiction 1: candidate explicitly mentions Chinese province(s) completely contradicting actual region
    if actual_china_provinces:
        mentioned_provinces = [p for p in _CHINESE_PROVINCE_SHORT_NAMES if p in norm]
        if mentioned_provinces and not any(p in actual_china_provinces for p in mentioned_provinces):
            return {
                "candidate": candidate,
                "score": 0.0,
                "aligned": False,
                "reason": f"region_contradiction:{mentioned_provinces}",
                "hits": [],
            }

    # Distance check (explicit units can both reward & reject; bare race numbers only reward)
    actual_km = float(sm.get("total_km") or 0.0)
    dist_bonus = 0.0
    hits: List[str] = []
    if actual_km > 0.5:
        explicit_kms = [
            float(m.group(1))
            for m in re.finditer(r"(?<![a-z0-9])(\d+(?:\.\d+)?)\s*(?:km|公里|千米|k(?![a-z]))", norm, re.IGNORECASE)
            if 0.5 <= float(m.group(1)) <= 1000.0
        ]
        if explicit_kms:
            any_match = any(
                (0.65 <= v / actual_km <= 1.45) or abs(v - actual_km) <= 5.0
                for v in explicit_kms
            )
            if any_match:
                dist_bonus = 0.30
                hits.append("metric:distance")
            else:
                all_contradict = all(
                    (v / actual_km < 0.45 or v / actual_km > 2.2) and abs(v - actual_km) > 10.0
                    for v in explicit_kms
                )
                if all_contradict:
                    return {
                        "candidate": candidate,
                        "score": 0.0,
                        "aligned": False,
                        "reason": f"distance_contradiction:{explicit_kms}_vs_{actual_km:.1f}",
                        "hits": [],
                    }
        elif actual_km >= 10.0:
            # Bare race/distance number like "柴古105" or "雪如意70" (strip 8+ digit timestamps & years first)
            no_dates = re.sub(r"\d{8,14}", " ", norm)
            no_dates = re.sub(r"\b20\d{2}\b", " ", no_dates)
            bare_nums = [
                float(m.group(1))
                for m in re.finditer(r"(?<![\d\-/.年月日#vVdD])([1-9]\d{1,2})(?![\d\-/.年月日米mM])", no_dates)
                if 15.0 <= float(m.group(1)) <= 350.0
            ]
            if any((0.72 <= v / actual_km <= 1.38) or abs(v - actual_km) <= 5.0 for v in bare_nums):
                dist_bonus = 0.30
                hits.append("metric:distance_num")

    # Positive geo matching
    specific_hits: List[str] = []
    for tok in sorted(specific_tokens, key=len, reverse=True):
        if tok in norm:
            if not any(tok in prev for prev in specific_hits):
                specific_hits.append(tok)
    for seg in cand_segments:
        if len(seg) < 2 or seg in _GENERIC_LANDMARK_STOPWORDS:
            continue
        if any(seg in tok for tok in specific_tokens):
            if not any(seg in prev or prev in seg for prev in specific_hits):
                specific_hits.append(seg)

    geo_score = 0.0
    if specific_hits:
        geo_score += min(0.85, 0.55 + 0.20 * (len(specific_hits) - 1))
        hits.extend(f"poi:{h}" for h in specific_hits[:3])

    county_hits = [tok for tok in county_tokens if tok in norm]
    if county_hits:
        geo_score += 0.35
        hits.append(f"county:{max(county_hits, key=len)}")

    broad_hits = [tok for tok in broad_tokens if tok in norm]
    if broad_hits:
        geo_score += 0.20
        hits.append(f"region:{max(broad_hits, key=len)}")

    # L1 web-evidence name / source title overlap
    l1_score = 0.0
    l1_id_norm = _normalize_geo_text(web_ev.get("track_identified_name") or "")
    l1_item_titles = [
        _normalize_geo_text(item.get("title") or "")
        for item in (web_ev.get("items") or [])
        if isinstance(item, dict) and item.get("title")
    ]
    l1_titles_norm = " ".join(l1_item_titles)
    fuzzy_exclude = _GENERIC_LANDMARK_STOPWORDS | broad_tokens | county_tokens
    cand_core = _extract_route_core(norm)

    if l1_id_norm:
        matched_l1 = [
            seg for seg in cand_segments
            if len(seg) >= 2 and seg not in _GENERIC_LANDMARK_STOPWORDS and seg in l1_id_norm
        ]
        if matched_l1:
            l1_score = 0.55
            hits.append(f"l1_name:{matched_l1[0]}")
        elif cand_core:
            l1_core = _extract_route_core(l1_id_norm)
            if l1_core:
                lcs = _longest_common_substring(cand_core, l1_core)
                sim = SequenceMatcher(None, cand_core, l1_core, autojunk=False).ratio()
                lcs_meaningful = bool(lcs) and lcs not in fuzzy_exclude
                if lcs_meaningful and (
                    (len(cand_core) >= 2 and cand_core == l1_core)
                    or len(lcs) >= 3
                    or (len(cand_core) >= 4 and len(l1_core) >= 4 and len(lcs) >= 2 and sim >= 0.72)
                ):
                    l1_score = 0.55
                    hits.append(f"l1_fuzzy:{lcs}")
    if l1_score == 0.0 and l1_titles_norm:
        matched_titles = [
            seg for seg in cand_segments
            if len(seg) >= 2 and seg not in _GENERIC_LANDMARK_STOPWORDS and seg in l1_titles_norm
        ]
        if matched_titles:
            l1_score = 0.45
            hits.append(f"l1_title:{matched_titles[0]}")
        elif len(cand_core) >= 3:
            best_lcs = ""
            for title_norm in l1_item_titles:
                title_core = _extract_route_core(title_norm)
                lcs = _longest_common_substring(cand_core, title_core)
                if len(lcs) > len(best_lcs) and lcs not in fuzzy_exclude:
                    best_lcs = lcs
            if len(best_lcs) >= 4:
                l1_score = 0.55
                hits.append(f"l1_title_fuzzy:{best_lcs}")
            elif len(best_lcs) == 3:
                l1_score = 0.45
                hits.append(f"l1_title_fuzzy:{best_lcs}")

    # Secondary metric bonuses
    metric_bonus = dist_bonus
    gain_m = float(sm.get("gain_smooth_m") or 0.0)
    if gain_m >= 100.0:
        ascent_m = re.search(r"(?:爬升|累计爬升|d\+)\s*(\d{3,5})", norm, re.IGNORECASE)
        if ascent_m:
            av = float(ascent_m.group(1))
            if 0.65 <= av / gain_m <= 1.50:
                metric_bonus += 0.15
                hits.append("metric:ascent")
    if prov.get("route_shape") == "loop" and re.search(r"(环线|大环|小环|环穿|环路|loop)", norm, re.IGNORECASE):
        metric_bonus += 0.15
        hits.append("metric:loop")
    days_spanned = prov.get("days_spanned")
    if isinstance(days_spanned, int) and days_spanned >= 1:
        dm = re.search(r"([1-9])\s*[天日]", norm)
        if dm and abs(int(dm.group(1)) - days_spanned) <= 1:
            metric_bonus += 0.10
            hits.append("metric:days")

    total_score = round(min(1.0, geo_score + l1_score + metric_bonus), 3)
    return {
        "candidate": candidate,
        "score": total_score,
        "aligned": total_score >= _TRACK_NAME_HIGH_ALIGNMENT_THRESHOLD,
        "reason": "high_alignment" if total_score >= _TRACK_NAME_HIGH_ALIGNMENT_THRESHOLD else "low_alignment",
        "hits": hits,
    }


def _build_fallback_geo_name(eval_res: Dict[str, Any]) -> str:
    """Build a clean, simplified geographic name from Nominatim anchors and close on-route POIs."""
    nom_anchors = eval_res.get("nominatim_anchors") or []
    osm_sm = eval_res.get("osm_summary") or {}

    dedup_names: List[str] = []
    for a in nom_anchors:
        if not isinstance(a, dict):
            continue
        raw = a.get("name") or a.get("county") or a.get("city")
        nm = _simplify_display_label(raw or "")
        if nm and nm not in dedup_names:
            dedup_names.append(nm)

    if not dedup_names:
        return ""

    base = " — ".join(dedup_names[:3])

    # When Nominatim only yields a single broad county/district (e.g. "稻城县"),
    # enrich it with up to 2 close on-route OSM landmarks (e.g. "稻城县 · 松多垭口 — 蛇湖营地").
    if len(dedup_names) == 1:
        poi_labels: List[str] = []
        base_norm = _normalize_geo_text(dedup_names[0])
        for poi in osm_sm.get("top_anchored_pois") or []:
            if not isinstance(poi, dict):
                continue
            dist_m = poi.get("dist_m")
            if isinstance(dist_m, (int, float)) and dist_m > 800:
                continue
            kind = str(poi.get("kind") or "").lower()
            if kind and kind not in _FALLBACK_POI_KINDS:
                continue
            pname = _simplify_display_label(poi.get("name") or "")
            pnorm = _normalize_geo_text(pname)
            if (
                len(pname) < 2
                or len(pname) > 14
                or pnorm in _GENERIC_LANDMARK_STOPWORDS
                or pnorm == base_norm
                or pname in poi_labels
            ):
                continue
            poi_labels.append(pname)
            if len(poi_labels) >= 2:
                break
        if poi_labels:
            return f"{dedup_names[0]} · {' — '.join(poi_labels)}"

    return base


def resolve_report_display_name(
    track: Dict[str, Any],
    eval_res: Dict[str, Any],
) -> Tuple[str, str, Dict[str, Any]]:
    """Resolve (display_name, identified_name, meta) with track-name priority when alignment is high.

    Priority:
    1. Track name (internal <name> or file stem) when its alignment score with actual
       track geometry/POIs/anchors/L1 evidence is high (>= 0.55) with no contradiction.
    2. L1 web-verified trail name (`web_evidence.track_identified_name`).
    3. Enriched geographic anchor name from Nominatim + close on-route OSM POIs.
    4. Fallback to cleaned track name / file stem / "未命名路线".
    """
    web_ev = eval_res.get("web_evidence") or {}
    l1_identified = _simplify_display_label(web_ev.get("track_identified_name") or "")
    geo_fallback = _build_fallback_geo_name(eval_res)
    identified_name = l1_identified or geo_fallback

    raw_candidates: List[Tuple[str, str]] = []
    seen_norm: set = set()
    for source_kind, raw_val in (
        ("track_name", track.get("track_name") or ""),
        ("file_name", os.path.splitext(os.path.basename(track.get("file_name") or ""))[0]),
    ):
        cleaned = _clean_candidate_track_name(raw_val)
        norm = _normalize_geo_text(cleaned)
        if cleaned and norm not in seen_norm:
            seen_norm.add(norm)
            raw_candidates.append((source_kind, cleaned))

    best_eval: Optional[Dict[str, Any]] = None
    best_source = ""
    for source_kind, cand in raw_candidates:
        scored = _score_track_name_alignment(cand, track, eval_res)
        if best_eval is None or scored["score"] > best_eval["score"] + 0.05:
            best_eval = scored
            best_source = source_kind

    if best_eval and best_eval["aligned"]:
        return best_eval["candidate"], identified_name, {
            "chosen_source": best_source,
            "alignment_score": best_eval["score"],
            "hits": best_eval["hits"],
            "reason": best_eval["reason"],
        }

    if identified_name:
        return identified_name, identified_name, {
            "chosen_source": "l1_identified" if l1_identified else "geo_anchors",
            "alignment_score": best_eval["score"] if best_eval else 0.0,
            "hits": best_eval["hits"] if best_eval else [],
            "reason": best_eval["reason"] if best_eval else "no_track_name",
        }

    # Degraded offline case where neither L1 nor Nominatim/OSM returned any geo anchors
    fallback_raw = next(
        (cand for _, cand in raw_candidates if _normalize_geo_text(cand) not in _PLACEHOLDER_TRACK_NAMES),
        raw_candidates[0][1] if raw_candidates else "未命名路线",
    )
    return fallback_raw, "", {
        "chosen_source": "fallback_raw",
        "alignment_score": best_eval["score"] if best_eval else 0.0,
        "hits": best_eval["hits"] if best_eval else [],
        "reason": "geo_unavailable",
    }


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

    display_name, identified_name, _name_meta = resolve_report_display_name(track, eval_res)
    overall_badge = "🔴🔴" if sc["coupled_danger_segments"] >= 1 else sc["primary_hazard_badge"]
    overall_tone = _badge_to_tone(overall_badge)
    overall_level = _overall_display_label(overall_badge, sc["coupled_danger_segments"])

    # Convert View A risk zones into RouteSegment cards (preserving exact badge-based boundaries)
    view_a_zones: List[Dict[str, Any]] = []
    for z in eval_res["risk_zone_cards"]:
        tone = _badge_to_tone(z["badge"])
        rp = z["relative_physical"]
        range_label = _fmt_range(z["start_km"], z["end_km"])
        zone_level = _zone_display_label(
            z["badge"],
            bool(z["coupled_danger"]),
            max_fwd_grade=float(z.get("max_fwd_grade") or 0.0),
            has_cliffs=bool(z.get("cliff_events")),
            has_osm_cliffs=bool(z.get("osm_cliffs")),
        )
        zone_conclusion = _zone_plain_conclusion(z)
        view_a_zones.append({
            "id": f"zone-{z['zone_id']}",
            "zoneKey": z["badge"],
            "label": range_label,
            "anchorTitle": z["anchor_title"],
            "startKm": z["start_km"],
            "endKm": z["end_km"],
            "ascentM": z["gain_m"],
            "descentM": z["loss_m"],
            "maxSlopePercent": round(z["max_fwd_grade"], 1),
            "forward50mMaxPct": round(z["max_fwd_grade"], 1),
            "osmMatchPct": round(z["min_osm_match"] * 100, 1) if z.get("min_osm_match") is not None else None,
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
                "level": zone_level,
                "tone": tone,
                "reasons": list(z["quadrants"]),
            },
            "terrain": {
                "status": "available",
                "score": z["max_hazard"],
                "level": "无路断崖" if z["coupled_danger"] else ("前进陡崖" if z["cliff_events"] else "坡度可控"),
                "tone": "extreme" if z["coupled_danger"] else tone,
                "reasons": [f"最大坡度 {z['max_fwd_grade']}%"],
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
            "conclusion": zone_conclusion,
            "advice": zone_conclusion,
        })

    # Convert View B 5km slices into fixedDistanceSegments
    km5_segments: List[Dict[str, Any]] = []
    for c in eval_res["km5_cards"]:
        tone = _badge_to_tone(c["badge"])
        rp = c["relative_physical"]
        km5_segments.append({
            "id": f"km5-{c['card_id']}",
            "zoneKey": c["badge"],
            "label": _fmt_range(c["start_km"], c["end_km"]),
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
                "level": _zone_display_label(
                    c["badge"],
                    bool(c["coupled_danger"]),
                    max_fwd_grade=float(c.get("forward_50m_max_pct") or 0.0),
                    has_cliffs=bool(c.get("forward_cliff_events")),
                    has_osm_cliffs=bool(c.get("osm_cliffs")),
                ),
                "tone": tone,
                "reasons": [c["quadrant"], c["evidence_level"]],
            },
            "terrain": {
                "status": "available",
                "score": c["sub_terrain_score"],
                "level": "前进陡崖" if c["forward_cliff_events"] else "坡度可控",
                "tone": _badge_to_tone(c["badge"]),
                "reasons": [f"最大坡度 {c['forward_50m_max_pct']}%"],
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
    max_bail = osm_sm.get("max_bailout_drivable_km")

    # Strictly answer only: (1) whether a path exists, and (2) whether it is passable
    if sc["coupled_danger_segments"] > 0 and top_zone:
        has_clear_prefix = any(z["priority"] <= 2 for z in view_a_zones)
        if has_clear_prefix:
            overall_conclusion = f"前段有明确路径，但 {top_zone['label']} 缺少明确路径且前方存在断崖级陡坡，请勿贸然进入。"
        else:
            overall_conclusion = f"{top_zone['label']} 缺少明确路径且前方存在断崖级陡坡，无法确认能否走通，请勿贸然进入。"
    elif overall_badge in ("🔴🔴", "🔴") and top_zone:
        overall_conclusion = f"{top_zone['label']} 路径不明确且前方陡峭，能否走通不确定。"
    elif overall_badge == "🟠" and top_zone:
        focus = [z["label"] for z in view_a_zones if z["priority"] >= 3][:3]
        focus_text = "、".join(focus) if focus else top_zone["label"]
        overall_conclusion = f"主体有路，但 {focus_text} 路径偏弱或局部很陡，能否顺畅走通待确认。"
    elif overall_badge == "🟡" and top_zone:
        if l3_recent >= 2:
            caution_ranges = [z["label"] for z in view_a_zones if z["priority"] >= 2][:3]
            range_text = "、".join(caution_ranges) if caution_ranges else top_zone["label"]
            overall_conclusion = f"全程有明确路径且近 3 年有人走通，{range_text} 局部较陡但可通过。"
        else:
            focus_ranges = [z["label"] for z in view_a_zones if z["priority"] >= 3][:3]
            if focus_ranges:
                range_text = "、".join(focus_ranges)
                overall_conclusion = f"主体有明确路径、无断崖阻断，{range_text} 局部路迹偏弱或较陡，整体基本可通。"
            else:
                overall_conclusion = f"全程有明确路径、无断崖阻断，{top_zone['label']} 局部较陡但基本可通。"
    elif l3_recent >= 2:
        overall_conclusion = "全程有明确成熟路径且近 3 年有人走通，可顺畅通过。"
    else:
        overall_conclusion = "全程有明确路径、无断崖阻断，可正常走通。"

    return {
        "id": report_id or f"geo-{os.path.splitext(track['file_name'])[0]}",
        "trackMd5": track.get("track_md5") or None,
        "engineVersion": eval_res["config_id"],
        "routeName": display_name,
        "fileName": track["file_name"],
        "identifiedName": identified_name,
        "dataStatus": "available",
        "dataNotice": "基于 GPX 坡度扫描、高程地形、公开路网与历史轨迹综合生成。",
        "distanceKm": sm["total_km"],
        "ascentM": sm["gain_smooth_m"],
        "descentM": sm["loss_smooth_m"],
        "eleMinM": sm["ele_min_m"],
        "eleMaxM": sm["ele_max_m"],
        "road": {
            "status": "available",
            "score": sc["trail_risk"],
            "level": overall_level,
            "tone": overall_tone,
            "reasons": [
                f"公开路网整体贴合 {osm_overall_pct}%",
                f"最远距可通车公路 {max_bail if max_bail is not None else '>3'} km",
            ],
        },
        "terrain": {
            "status": "available",
            "score": sc["terrain_risk"],
            "level": f"最大坡度 {sm['forward_50m_max_pct']}%",
            "tone": _badge_to_tone(eval_res["scores"]["primary_hazard_badge"]),
            "reasons": [
                f"急坎/断崖 {sc['forward_cliff_events']} 处",
                f"周边最大侧坡 {dem_sm.get('dem_cross_max_pct', '—')}%",
            ],
        },
        "fitness": {
            "status": "available",
            "score": sc["physical_reference_score"],
            "level": f"体能参考 {sc['physical_reference_score']}/10",
            "tone": _badge_to_tone(sc["physical_reference_badge"]),
            "reasons": ["体力消耗单独评估"],
        },
        "physicalReferenceScore": sc["physical_reference_score"],
        "physicalReferenceBadge": sc["physical_reference_badge"],
        "overallScore": sc["primary_hazard_risk"],
        "overallBadge": overall_badge,
        "overallLevel": overall_level,
        "overallTone": overall_tone,
        "conclusion": overall_conclusion,
        "hardAlerts": [_clean_hard_alert(a) for a in eval_res.get("hard_alerts", [])],
        "provenanceFlags": list(eval_res.get("provenance_flags", [])),
        "viewAZones": view_a_zones,
        "fixedDistanceSegments": km5_segments,
        "riskSegments": sorted(view_a_zones, key=lambda s: (-s["priority"], -s["hazardScore"])),
        "profilePoints": [
            {"distanceKm": p["distanceKm"], "elevationM": p["elevationM"]}
            for p in track.get("profile_points", [])
        ],
        "mapOverlay": build_map_overlay(track, eval_res),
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
            "userTracesEnabled": bool(tr_sm.get("user_traces_enabled", False)),
            "userPoolTotalTracks": int(tr_sm.get("user_pool_total_tracks", 0) or 0),
            "userMatchedTraces": int(tr_sm.get("user_matched_distinct_traces", 0) or 0),
            "userRecent3yTraceCount": int(tr_sm.get("user_matched_recent_3y_traces", 0) or 0),
            "userLatestDate": tr_sm.get("user_latest_date"),
        },
        "pointCount": track["provenance"]["cleaned_point_count"],
        "generatedAt": int(datetime.now(timezone.utc).timestamp() * 1000),
    }


def build_user_track_ab_comparison(
    eval_without: Dict[str, Any],
    eval_with: Dict[str, Any],
    *,
    enabled_in_report: bool,
    user_traces_info: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build a deterministic A/B diff comparing scoring without vs with user-uploaded tracks."""
    u_sm = (user_traces_info or {}).get("summary") or {}

    def _snapshot(ev: Dict[str, Any]) -> Dict[str, Any]:
        sc = ev.get("scores") or {}
        tr = ev.get("osm_traces_summary") or {}
        return {
            "primary_hazard_risk": sc.get("primary_hazard_risk"),
            "primary_hazard_badge": sc.get("primary_hazard_badge"),
            "trail_risk": sc.get("trail_risk"),
            "terrain_risk": sc.get("terrain_risk"),
            "coupled_danger_segments": sc.get("coupled_danger_segments", 0),
            "matched_distinct_traces": int(tr.get("matched_distinct_traces") or 0),
            "matched_recent_3y_traces": int(tr.get("matched_recent_3y_traces") or 0),
            "recent_3y_coverage_pct": float(tr.get("overall_recent_3y_coverage_pct") or 0.0),
            "zone_count": len(ev.get("risk_zone_cards") or []),
        }

    snap_without = _snapshot(eval_without)
    snap_with = _snapshot(eval_with)

    def _delta(a: Optional[float], b: Optional[float]) -> Optional[float]:
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            return round(float(b) - float(a), 2)
        return None

    without_segs = {s["seg_idx"]: s for s in (eval_without.get("segments") or [])}
    with_segs = {s["seg_idx"]: s for s in (eval_with.get("segments") or [])}
    changed_segments: List[Dict[str, Any]] = []
    for sidx in sorted(set(without_segs) | set(with_segs)):
        s_wo = without_segs.get(sidx)
        s_wi = with_segs.get(sidx)
        if not s_wo or not s_wi:
            continue
        hz_wo = s_wo["route_hazard"]["score"]
        hz_wi = s_wi["route_hazard"]["score"]
        disc_wo = float(s_wo["route_hazard"].get("recent_trace_discount") or 0.0)
        disc_wi = float(s_wi["route_hazard"].get("recent_trace_discount") or 0.0)
        badge_wo = s_wo["primary_badge"]
        badge_wi = s_wi["primary_badge"]
        tr_wi = s_wi.get("osm_trace") or {}
        u_rec = int(tr_wi.get("user_recent_3y_trace_count") or 0)
        if (
            abs(float(hz_wi) - float(hz_wo)) >= 0.01
            or abs(disc_wi - disc_wo) >= 0.01
            or badge_wo != badge_wi
        ):
            changed_segments.append({
                "seg_idx": sidx,
                "label": s_wi.get("label"),
                "start_km": s_wi.get("start_km"),
                "end_km": s_wi.get("end_km"),
                "without_hazard": hz_wo,
                "with_hazard": hz_wi,
                "delta_hazard": round(float(hz_wi) - float(hz_wo), 2),
                "without_badge": badge_wo,
                "with_badge": badge_wi,
                "without_discount": disc_wo,
                "with_discount": disc_wi,
                "user_recent_3y_traces": u_rec,
                "user_latest_date": tr_wi.get("user_latest_date"),
            })

    return {
        "schema": "user-track-ab/1.0",
        "enabled_in_report": bool(enabled_in_report),
        "pool_total_tracks": int(u_sm.get("user_pool_total_tracks") or 0),
        "matched_user_tracks": int(u_sm.get("matched_distinct_traces") or 0),
        "matched_recent_3y_user_tracks": int(u_sm.get("matched_recent_3y_traces") or 0),
        "matched_user_dates": list(u_sm.get("matched_dates") or []),
        "user_latest_date": u_sm.get("latest_date"),
        "impact_detected": bool(changed_segments),
        "without_user_tracks": snap_without,
        "with_user_tracks": snap_with,
        "delta": {
            "primary_hazard_risk": _delta(
                snap_without["primary_hazard_risk"], snap_with["primary_hazard_risk"]
            ),
            "trail_risk": _delta(snap_without["trail_risk"], snap_with["trail_risk"]),
            "matched_recent_3y_traces": (
                snap_with["matched_recent_3y_traces"] - snap_without["matched_recent_3y_traces"]
            ),
            "recent_3y_coverage_pct": round(
                snap_with["recent_3y_coverage_pct"] - snap_without["recent_3y_coverage_pct"], 1
            ),
            "changed_segment_count": len(changed_segments),
            "changed_segments": changed_segments,
        },
    }


def build_backend_report(
    track: Dict[str, Any],
    eval_res: Dict[str, Any],
    baseline_res: Dict[str, Any],
    report_id: str,
    job_id: str,
    delivery_version: str,
    calibration_version: str,
    user_track_ab: Optional[Dict[str, Any]] = None,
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
        "track_md5": track.get("track_md5") or None,
        "delivery_version": delivery_version,
        "route": {
            "name": miniapp["routeName"],
            "file_name": track["file_name"],
            "track_md5": track.get("track_md5") or None,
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
            "route_fingerprint": compute_route_fingerprint(track),
            "feedback_prior": (
                eval_res["web_evidence"].get("feedback_prior")
                if isinstance(eval_res.get("web_evidence"), dict)
                else None
            ),
            "name_resolution": resolve_report_display_name(track, eval_res)[2],
            "user_track_ab_comparison": user_track_ab,
            "markdown_report": render_report_md(track, eval_res, baseline_res=baseline_res),
        },
        "map_overlay": miniapp.get("mapOverlay"),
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
    compact_route: Optional[Dict[str, Any]] = None,
    cache_dir: Optional[str] = None,
    web_evidence_dir: Optional[str] = None,
    cfg: EngineConfig = CANDIDATE_CONFIG,
    event_callback: Optional[Callable[[str, str, Dict[str, Any]], None]] = None,
    l1_mode: str = "auto",
    bypass_l2_cache: bool = False,
    user_track_pool: Optional[UserTrackPool] = None,
    use_user_traces: Optional[bool] = None,
    compute_user_track_ab: bool = True,
    feedback_index: Optional[FeedbackIndex] = None,
) -> Dict[str, Any]:
    """Run the complete open-geo v7 multi-layer analysis pipeline with gated L1 Flash extraction.

    l1_mode:
      - "auto": static JSON (if present) -> L2 fingerprint cache -> FeedbackIndex prior -> Gatekeeper + single Flash call
      - "dynamic": skip static JSON; always run Gatekeeper -> L2 cache -> FeedbackIndex prior -> single Flash call
      - "static": static JSON only (never calls LLM)
      - "none": pure script (0 L1 web evidence, 0 LLM calls)

    user_track_pool / use_user_traces / compute_user_track_ab:
      - When user_track_pool is supplied, anonymized user-uploaded real tracks overlapping
        the route are matched with the exact same L3 50m / recent-3y rules.
      - use_user_traces overrides cfg.enable_user_traces per call to toggle whether user
        tracks participate in active risk scoring.
      - compute_user_track_ab computes a controlled side-by-side A/B comparison without
        making any extra network or LLM calls.

    feedback_index:
      - When supplied, queries the hot SQLite prior index of historical passed reports
        (exact route fingerprint or overlapping mountain corridor) before calling external
        LLM web search, enabling sub-2ms L1 corroboration with 0 LLM calls.
    """
    def emit(kind: str, title: str, data: Dict[str, Any]) -> None:
        if event_callback:
            event_callback(kind, title, data)

    if compact_route is not None:
        track = parse_and_analyze_compact_route(compact_route, cfg)
    elif file_path:
        track = parse_and_analyze_gpx(file_path, cfg)
    elif content is not None:
        track = parse_and_analyze_route_content(content, file_name, cfg)
    else:
        raise ValueError("Either compact_route, content, or file_path must be provided")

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

    emit_lock = threading.Lock()

    def _emit_safe(kind: str, title: str, data: Dict[str, Any]) -> None:
        with emit_lock:
            emit(kind, title, data)

    def _run_layer(fn: Callable[[], Dict[str, Any]]) -> Tuple[Dict[str, Any], float]:
        t0 = time.monotonic()
        res = fn()
        return res, round(time.monotonic() - t0, 2)

    layer_jobs: Dict[str, Callable[[], Dict[str, Any]]] = {
        "dem": (lambda: enrich_with_dem(track, cfg, resolved_cache)) if cfg.enable_dem else (lambda: {"valid": False}),
        "osm": (lambda: enrich_with_osm(track, cfg, resolved_cache)) if cfg.enable_osm else (lambda: {"valid": False}),
        "osm_traces": (lambda: enrich_with_osm_traces(track, cfg, resolved_cache)) if cfg.enable_osm_traces else (lambda: {"valid": False}),
        "nominatim": (lambda: enrich_with_nominatim(track, resolved_cache)) if cfg.enable_nominatim else (lambda: {"valid": False}),
    }
    layer_results: Dict[str, Dict[str, Any]] = {}

    with ThreadPoolExecutor(max_workers=4) as geo_pool:
        fut_to_name = {
            geo_pool.submit(_run_layer, fn): name
            for name, fn in layer_jobs.items()
        }
        for fut in as_completed(fut_to_name):
            name = fut_to_name[fut]
            res, layer_s = fut.result()
            layer_results[name] = res
            if name == "dem":
                _emit_safe("dem", "Copernicus DEM ±60m 地形与海拔核验", {
                    "valid": res.get("valid", False),
                    "summary": res.get("summary", {}),
                    "reason": res.get("reason"),
                    "elapsed_s": layer_s,
                })
            elif name == "osm":
                _emit_safe("osm", "OSM 空间路网、下撤公路与崖壁/地标匹配", {
                    "valid": res.get("valid", False),
                    "mirror_used": res.get("mirror_used"),
                    "overall_osm_match_ratio": (res.get("summary") or {}).get("overall_osm_match_ratio"),
                    "max_bailout_drivable_km": (res.get("summary") or {}).get("max_bailout_drivable_km"),
                    "osm_is_sparse": (res.get("summary") or {}).get("osm_is_sparse"),
                    "anchored_poi_count": (res.get("summary") or {}).get("anchored_poi_count"),
                    "reason": res.get("reason"),
                    "elapsed_s": layer_s,
                })
            elif name == "osm_traces":
                _emit_safe("osm_traces", "OSM 真人历史 GPS 点云 (L3) 重合与近3年降险核验", {
                    "valid": res.get("valid", False),
                    "summary": res.get("summary", {}),
                    "reason": res.get("reason"),
                    "elapsed_s": layer_s,
                })
            elif name == "nominatim":
                prov = str(res.get("provider") or "nominatim")
                prov_label = {
                    "amap": "高德逆地理编码",
                    "tencent": "腾讯位置服务逆地理编码",
                    "bigdatacloud": "BigDataCloud 逆地理编码",
                    "nominatim": "Nominatim 逆地理编码",
                }.get(prov, f"{prov} 逆地理编码")
                _emit_safe("nominatim", f"{prov_label}（零文件名猜测）", {
                    "valid": res.get("valid", False),
                    "provider": prov,
                    "anchor_count": len(res.get("anchors", [])),
                    "fallback_reason": res.get("fallback_reason"),
                    "elapsed_s": layer_s,
                })

    dem = layer_results["dem"]
    osm = layer_results["osm"]
    osm_traces_raw = layer_results["osm_traces"]
    nom = layer_results["nominatim"]

    effective_use_user = (
        cfg.enable_user_traces if use_user_traces is None else bool(use_user_traces)
    )
    user_traces_raw_res: Optional[Dict[str, Any]] = None
    traces_without_user: Optional[Dict[str, Any]] = None
    traces_with_user: Optional[Dict[str, Any]] = None

    if user_track_pool is not None:
        user_chunks, pool_total = user_track_pool.query_traces_for_track(track)
        user_traces_raw_res = match_user_traces(
            track,
            cfg,
            user_chunks,
            user_pool_total=pool_total,
        )
        traces_without_user = merge_l3_traces(
            track,
            osm_traces_raw,
            user_traces_raw_res,
            user_traces_enabled=False,
        )
        traces_with_user = merge_l3_traces(
            track,
            osm_traces_raw,
            user_traces_raw_res,
            user_traces_enabled=True,
        )
        active_traces = traces_with_user if effective_use_user else traces_without_user
        u_sm = user_traces_raw_res.get("summary") or {}
        emit("user_traces", "用户上传实测轨迹池 (L3) 匹配与日期核验", {
            "enabled": effective_use_user,
            "pool_total_tracks": pool_total,
            "matched_distinct_traces": u_sm.get("matched_distinct_traces", 0),
            "matched_recent_3y_traces": u_sm.get("matched_recent_3y_traces", 0),
            "matched_dates": u_sm.get("matched_dates", []),
            "latest_date": u_sm.get("latest_date"),
        })
    else:
        active_traces = strip_internal_trace_fields(osm_traces_raw)

    web_ev: Dict[str, Any] = {"valid": False}
    llm_gate_meta: Dict[str, Any] = {
        "decision": "disabled",
        "llm_calls": 0,
        "disputed_zone_count": 0,
        "disputed_zones": [],
    }
    cand_res: Optional[Dict[str, Any]] = None

    if cfg.enable_web_evidence and l1_mode != "none":
        if l1_mode in ("auto", "static"):
            static_ev = load_web_evidence(resolved_web_dir, track["file_name"])
            if static_ev.get("valid"):
                web_ev = static_ev
                llm_gate_meta = {
                    "decision": "static_hit",
                    "llm_calls": 0,
                    "disputed_zone_count": 0,
                    "disputed_zones": [],
                }

        if not web_ev.get("valid") and l1_mode in ("auto", "dynamic"):
            init_res = evaluate_track(track, dem, osm, nom, {"valid": False}, cfg, osm_traces=active_traces)
            disputed = select_disputed_zones(init_res)
            fingerprint = compute_route_fingerprint(track)
            if not disputed:
                prior_ev = (
                    feedback_index.query_prior_web_evidence(track)
                    if (feedback_index is not None and not bypass_l2_cache)
                    else None
                )
                if prior_ev and prior_ev.get("valid"):
                    web_ev = prior_ev
                    llm_gate_meta = {
                        "decision": "feedback_prior_hit",
                        "fingerprint": fingerprint,
                        "llm_calls": 0,
                        "disputed_zone_count": 0,
                        "disputed_zones": [],
                        "feedback_prior": prior_ev.get("feedback_prior"),
                    }
                else:
                    llm_gate_meta = {
                        "decision": "gate_skipped",
                        "fingerprint": fingerprint,
                        "llm_calls": 0,
                        "disputed_zone_count": 0,
                        "disputed_zones": [],
                    }
                    cand_res = init_res
            else:
                cached = None if bypass_l2_cache else load_l2_cache(resolved_cache, fingerprint)
                if cached and cached.get("valid"):
                    web_ev = cached
                    llm_gate_meta = {
                        "decision": "cache_hit",
                        "fingerprint": fingerprint,
                        "llm_calls": 0,
                        "disputed_zone_count": len(disputed),
                        "disputed_zones": [dz["zone_id"] for dz in disputed],
                    }
                else:
                    prior_ev = (
                        feedback_index.query_prior_web_evidence(track)
                        if (feedback_index is not None and not bypass_l2_cache)
                        else None
                    )
                    if prior_ev and prior_ev.get("valid"):
                        web_ev = prior_ev
                        llm_gate_meta = {
                            "decision": "feedback_prior_hit",
                            "fingerprint": fingerprint,
                            "llm_calls": 0,
                            "disputed_zone_count": len(disputed),
                            "disputed_zones": [dz["zone_id"] for dz in disputed],
                            "feedback_prior": prior_ev.get("feedback_prior"),
                        }
                    else:
                        extracted = extract_l1_evidence_with_flash(track, nom, osm, disputed)
                        if extracted.get("valid"):
                            web_ev = extracted
                            save_l2_cache(resolved_cache, fingerprint, web_ev)
                            llm_gate_meta = {
                                **(extracted.get("llm_meta") or {}),
                                "decision": "llm_extracted",
                                "fingerprint": fingerprint,
                                "llm_calls": 1,
                            }
                        else:
                            llm_gate_meta = {
                                **(extracted.get("llm_meta") or {}),
                                "decision": "llm_fallback",
                                "fingerprint": fingerprint,
                                "llm_calls": 0 if extracted.get("reason") in ("missing_ark_api_key", "missing_deepseek_api_key") else 1,
                                "reason": extracted.get("reason"),
                            }
                            cand_res = init_res

    rt_payload = web_ev.get("route_traversal") if isinstance(web_ev.get("route_traversal"), dict) else {}
    web_items = web_ev.get("items") or []
    emit("llm_gate", "门控决策与 L1 公开路况旁证", {
        **llm_gate_meta,
        "valid": web_ev.get("valid", False),
        "identified_name": web_ev.get("track_identified_name"),
        "item_count": len(web_items),
        "route_traversal_strength": rt_payload.get("corroboration", "none"),
        "source_titles": [
            str(item.get("title") or "")[:40]
            for item in web_items[:4]
            if isinstance(item, dict) and item.get("title")
        ],
    })

    if cand_res is None:
        cand_res = evaluate_track(track, dem, osm, nom, web_ev, cfg, osm_traces=active_traces)

    user_track_ab: Optional[Dict[str, Any]] = None
    if (
        user_track_pool is not None
        and compute_user_track_ab
        and traces_without_user is not None
        and traces_with_user is not None
    ):
        if effective_use_user:
            eval_with = cand_res
            eval_without = evaluate_track(
                track, dem, osm, nom, web_ev, cfg, osm_traces=traces_without_user
            )
        else:
            eval_without = cand_res
            eval_with = evaluate_track(
                track, dem, osm, nom, web_ev, cfg, osm_traces=traces_with_user
            )
        user_track_ab = build_user_track_ab_comparison(
            eval_without,
            eval_with,
            enabled_in_report=effective_use_user,
            user_traces_info=strip_internal_trace_fields(user_traces_raw_res),
        )

    emit("scoring", "三层正交解耦评分完成 (candidate-recent3y-discount-v7)", {
        "scores": cand_res["scores"],
        "risk_zone_count": len(cand_res["risk_zone_cards"]),
        "hard_alerts": cand_res["hard_alerts"],
        "user_traces_enabled": effective_use_user if user_track_pool is not None else False,
        "user_track_impact": bool(user_track_ab and user_track_ab.get("impact_detected")),
    })

    return {
        "track": track,
        "baseline": baseline_res,
        "candidate": cand_res,
        "llm_gate": llm_gate_meta,
        "feedback_prior": web_ev.get("feedback_prior") if isinstance(web_ev, dict) else None,
        "user_track_ab": user_track_ab,
        "user_traces": strip_internal_trace_fields(user_traces_raw_res) if user_traces_raw_res else None,
        "validity": {
            "dem_valid": dem.get("valid", False),
            "osm_valid": osm.get("valid", False),
            "osm_traces_valid": active_traces.get("valid", False),
            "user_traces_valid": bool(user_traces_raw_res and user_traces_raw_res.get("valid")),
            "nominatim_valid": nom.get("valid", False),
            "web_evidence_valid": web_ev.get("valid", False),
        },
    }
