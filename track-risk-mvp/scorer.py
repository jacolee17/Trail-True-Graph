"""Hazard-primary outdoor route risk engine (View A primary, View B 5km backup).

Key separation:
- Primary risk & View A zone splitting are driven STRICTLY by Route Hazard (通险度 = 路况 x 前进地形/断崖 + 封山管控).
- Physical Load (体能) is decoupled as a WARNING / ADVICE layer expressed RELATIVE to the whole track's own
  average effort intensity, marked with colored triangle emojis (🔺 / ⚠️ / 🔼 / 🔽) + color metadata for UI SVG rendering.
"""

from typing import Any, Dict, List, Optional

from config import EngineConfig


def _clamp(v: float, lo: float = 0.0, hi: float = 10.0) -> float:
    return round(max(lo, min(hi, v)), 2)


def risk_badge(score: Optional[float]) -> str:
    if score is None:
        return "⚪ 未评估"
    if score >= 8.2:
        return "🔴🔴"
    if score >= 6.6:
        return "🔴"
    if score >= 5.0:
        return "🟠"
    if score >= 3.3:
        return "🟡"
    return "🟢"


def risk_level_name(score: Optional[float], coupled: bool = False) -> str:
    if score is None:
        return "未评估"
    if coupled or score >= 8.2:
        return "极高通险段"
    if score >= 6.6:
        return "高通险段"
    if score >= 5.0:
        return "中通险谨慎段"
    if score >= 3.3:
        return "低中通险进阶段"
    return "安全顺行段"


def relative_physical_badge(rel_ratio: float) -> Dict[str, Any]:
    """Classify segment/zone physical intensity relative to the whole track's own average."""
    if rel_ratio >= 1.25:
        return {
            "emoji": "🔺",
            "color": "red",
            "tier": "相对高负荷",
            "role": "warning",
            "short_tip": "全程最吃体力段（高于均值≥25%），提前补水降速控心率",
        }
    if rel_ratio >= 1.05:
        return {
            "emoji": "⚠️",
            "color": "yellow",
            "tier": "相对偏高负荷",
            "role": "warning",
            "short_tip": "体力消耗略高于全程均值，注意配速与腿部保护",
        }
    if rel_ratio >= 0.80:
        return {
            "emoji": "🔼",
            "color": "blue",
            "tier": "相对常规负荷",
            "role": "advice",
            "short_tip": "接近全程平均体力消耗，按常规节奏推进即可",
        }
    return {
        "emoji": "🔽",
        "color": "green",
        "tier": "相对轻松恢复",
        "role": "advice",
        "short_tip": "低于全程平均消耗，适合调整呼吸、吃路餐与恢复",
    }


def _segment_effort_km(seg: Dict[str, Any], total_km: float) -> float:
    """ITRA/Naismith-style equivalent effort-km adjusted for altitude & late-route fatigue."""
    length_km = max(0.1, seg["length_km"])
    base_effort = length_km + (seg["gain_smooth_m"] / 100.0) + (seg["loss_smooth_m"] / 250.0)
    alt_mult = 1.0 + max(0.0, (seg["ele_max_m"] - 2500.0) / 2500.0)
    progress = seg["end_km"] / max(1.0, total_km)
    fatigue_mult = 1.15 if (total_km >= 20.0 and progress >= 0.65) else 1.0
    return base_effort * alt_mult * fatigue_mult


def _score_segment_terrain(
    seg: Dict[str, Any],
    dem_seg: Optional[Dict[str, Any]],
    osm_seg: Optional[Dict[str, Any]],
    cfg: EngineConfig,
) -> Dict[str, Any]:
    """Focus on FORWARD-direction cliffs/steep walls; de-weight lateral DEM cross-slope."""
    g95 = seg["grade_p95_pct"]
    gmax = seg["grade_max_pct"]
    fwd_50_max = seg.get("forward_50m_max_pct", gmax)
    fwd_50_vert = seg.get("forward_50m_max_vert_m", 0.0)
    fwd_events = seg.get("forward_cliff_events", [])

    # 1. Forward cliff / sudden dropoff component (0..10) — PRIMARY focus
    dem_along_max = (dem_seg or {}).get("dem_along_max_pct", 0.0)
    eff_fwd_max = max(fwd_50_max, dem_along_max * 0.9)
    cliff_count = sum(1 for e in fwd_events if e["severity"] == "断崖/绝壁风险")
    steep_count = len(fwd_events)
    fwd_score = min(
        10.0,
        (eff_fwd_max / 75.0) * 7.2
        + (fwd_50_vert / 35.0) * 1.6
        + min(1.8, cliff_count * 1.1 + steep_count * 0.25),
    )

    # 2. Sustained along-track gradient (100m window)
    sustained_score = min(10.0, (g95 / 35.0) * 6.8 + (gmax / 68.0) * 3.2)

    # 3. DEM lateral cross-slope (de-weighted to 12%; dampened on mapped trails)
    osm_match = (osm_seg or {}).get("osm_match_ratio", 0.5)
    if dem_seg and dem_seg.get("dem_samples", 0) > 0:
        cs90 = dem_seg["dem_cross_p90_pct"]
        csmax = dem_seg["dem_cross_max_pct"]
        raw_cross = min(10.0, (cs90 / 60.0) * 5.5 + (csmax / 110.0) * 4.5)
        cross_score = raw_cross * (0.55 if osm_match >= 0.75 else 1.0)
        score = (
            cfg.forward_cliff_weight * fwd_score
            + cfg.along_sustained_weight * sustained_score
            + cfg.dem_cross_weight * cross_score
        )
        basis = f"前进50m断崖({int(cfg.forward_cliff_weight*100)}%) + 沿线持续坡度({int(cfg.along_sustained_weight*100)}%) + DEM侧坡辅助({int(cfg.dem_cross_weight*100)}%)"
    else:
        w_sum = cfg.forward_cliff_weight + cfg.along_sustained_weight
        score = (cfg.forward_cliff_weight * fwd_score + cfg.along_sustained_weight * sustained_score) / w_sum
        basis = "仅GPX前进断崖 + 沿线坡度(无DEM)"

    osm_cliffs = (osm_seg or {}).get("nearby_cliffs", [])
    if osm_cliffs and eff_fwd_max >= 38.0:
        score += 0.6

    score = _clamp(score)
    has_forward_cliff = (eff_fwd_max >= cfg.forward_cliff_threshold_pct) or (len(osm_cliffs) > 0 and eff_fwd_max >= 40.0)
    return {
        "score": score,
        "badge": risk_badge(score),
        "basis": basis,
        "forward_50m_max_pct": fwd_50_max,
        "forward_50m_max_vert_m": fwd_50_vert,
        "dem_along_max_pct": dem_along_max,
        "forward_cliff_events": fwd_events,
        "osm_cliffs": osm_cliffs,
        "has_forward_cliff": has_forward_cliff,
    }


def _score_segment_physical_abs(seg: Dict[str, Any], track_summary: Dict[str, Any]) -> float:
    """Absolute segment physical load (0..10) used solely for track-level overall stamina context."""
    length_km = max(0.5, seg["length_km"])
    gain_per_km = seg["gain_smooth_m"] / length_km
    loss_per_km = seg["loss_smooth_m"] / length_km
    total_km = max(1.0, track_summary["total_km"])
    progress = seg["end_km"] / total_km

    fatigue_mult = 1.0
    if total_km >= 20.0 and progress >= 0.65:
        fatigue_mult = 1.18 if total_km < 35.0 else 1.28

    ele_max = seg["ele_max_m"]
    alt_penalty = min(2.5, (ele_max - 2800.0) / 600.0) if ele_max > 2800.0 else 0.0
    raw = (
        (gain_per_km / 110.0) * 5.0
        + (loss_per_km / 140.0) * 2.5
        + (total_km / 50.0) * 2.0
    ) * fatigue_mult + alt_penalty
    return _clamp(raw)


def _bailout_isolation_score(bailout_km: Optional[float]) -> float:
    if bailout_km is None:
        return 2.6
    if bailout_km <= 1.0:
        return 0.4 * bailout_km
    if bailout_km <= 5.0:
        return 0.4 + 1.2 * ((bailout_km - 1.0) / 4.0)
    return min(3.4, 1.6 + 1.8 * ((bailout_km - 5.0) / 10.0))


def _compute_recent_trace_discount(
    trace_seg: Optional[Dict[str, Any]],
    cfg: EngineConfig,
) -> Dict[str, Any]:
    """Rule: ONLY when multiple (>=2) real human GPS traces <=3 years old overlap this segment
    (>=35% coverage), lower this segment's risk score proportionally. Old (>3y), single, or
    undated anonymous traces give EXACTLY 0.0 discount.
    """
    if not trace_seg:
        return {"qualified": False, "discount": 0.0, "reason": "无真人历史GPS数据"}

    rec_cnt = trace_seg.get("recent_3y_trace_count", 0)
    rec_cov = trace_seg.get("recent_3y_coverage_ratio", 0.0)
    rec_cont = trace_seg.get("recent_3y_continuous_count", 0)
    latest_yr = trace_seg.get("latest_year")

    if rec_cnt < cfg.osm_trace_min_recent_count or rec_cov < cfg.osm_trace_min_recent_coverage:
        if trace_seg.get("distinct_trace_count", 0) > 0 and rec_cnt < cfg.osm_trace_min_recent_count:
            reason = f"近3年仅 {rec_cnt} 条重合（不足{cfg.osm_trace_min_recent_count}条，旧于3年轨迹不降分）"
        elif trace_seg.get("has_anonymous_point_cloud"):
            reason = "仅匹配匿名无年份点云（无法确认≤3年，不降分）"
        else:
            reason = f"近3年重合不足（{rec_cnt}条 / {int(rec_cov*100)}%，不降分）"
        return {"qualified": False, "discount": 0.0, "reason": reason}

    count_factor = min(1.0, (rec_cnt - 1) / 4.0)  # 2->0.25, 3->0.50, 4->0.75, 5+->1.0
    cov_factor = min(1.0, rec_cov / 0.85)         # 0.35->0.41 .. 0.85+->1.0
    cont_bonus = 0.30 if rec_cont >= 1 else 0.0
    discount = round(
        min(
            cfg.osm_trace_max_hazard_discount,
            0.55 + 1.15 * (0.5 * count_factor + 0.5 * cov_factor) + cont_bonus,
        ),
        2,
    )
    return {
        "qualified": True,
        "discount": discount,
        "recent_count": rec_cnt,
        "recent_cov_pct": round(rec_cov * 100.0, 1),
        "recent_cont": rec_cont,
        "latest_year": latest_yr,
        "reason": f"近3年有 {rec_cnt} 条真人轨迹重合 {int(rec_cov*100)}%（连续通过{rec_cont}条，最新{latest_yr}年），通险降 {discount} 分",
    }


def _format_trace_brief(trace_seg: Optional[Dict[str, Any]], discount_info: Optional[Dict[str, Any]] = None) -> str:
    if not trace_seg:
        return "未查询"
    cov = trace_seg.get("trace_coverage_pct", 0.0)
    cnt = trace_seg.get("distinct_trace_count", 0)
    rec_cnt = trace_seg.get("recent_3y_trace_count", 0)
    rec_cov = trace_seg.get("recent_3y_coverage_pct", 0.0)
    rec_cont = trace_seg.get("recent_3y_continuous_count", 0)
    yr = trace_seg.get("latest_year")
    anon = trace_seg.get("has_anonymous_point_cloud", False)
    if cov <= 0.0:
        return "0%（OSM国内库稀疏，无点云≠没人走，不扣分）"
    if cnt == 0 and anon:
        return f"匿名GPS点云覆盖 {cov:.0f}%（无时间戳，无法确认≤3年，不降分）"
    yr_s = f"{yr}年" if yr else "无年份"
    disc_s = (
        f" → ✅ 触发降险 `-{discount_info['discount']}`"
        if (discount_info and discount_info.get("qualified"))
        else "（未达近3年多条重合降险门槛）"
    )
    return f"近3年 {rec_cnt}条重合 {rec_cov:.0f}%(连续{rec_cont}条) / 历史共 {cnt}条覆盖 {cov:.0f}% · 最新{yr_s}{disc_s}"


def _score_segment_trail(
    seg: Dict[str, Any],
    osm_seg: Optional[Dict[str, Any]],
    osm_sparse: bool,
    web_seg_note: Optional[Dict[str, Any]],
    cfg: EngineConfig,
    trace_seg: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    if not cfg.enable_osm and not cfg.enable_web_evidence and not cfg.enable_osm_traces:
        return {
            "score": None,
            "badge": "⚪",
            "evidence_level": "无外部证据(Baseline)",
            "verdict": "仅GPX几何，无法判断路况/通行性",
            "reasons": [],
            "web_note": None,
            "web_strength": "none",
            "seasonal_warning": None,
            "trace_brief": "未查询",
        }

    reasons = []
    if osm_seg:
        match = osm_seg["osm_match_ratio"]
        off = osm_seg["off_osm_ratio"]
        bailout = osm_seg["bailout_drivable_max_km"]
        waters = osm_seg["waterway_near_count"]

        off_weight = 4.6 if osm_sparse else 7.4
        base = off * off_weight + _bailout_isolation_score(bailout)
        if bailout is None:
            reasons.append("检索框内无OSM可通车公路")
        elif bailout >= 5.0:
            reasons.append(f"深山孤立段（距最近公路 {bailout}km）")
        if waters >= 2:
            base += min(1.0, 0.35 * waters)
            reasons.append(f"邻近{waters}处水系")
        if osm_sparse and match < 0.70:
            base = max(base, 5.0)
            reasons.append("区域OSM底图稀疏（缺数据≠无路）")
    else:
        base = 6.0
        match = None
        reasons.append("OSM不可用")

    # Level-3 Real Human Historical GPS Traces:
    # ONLY multiple (>=2) traces <= 3 years old with >=35% coverage trigger risk reduction!
    trace_disc = _compute_recent_trace_discount(trace_seg, cfg)
    trace_tag = ""
    trace_brief = _format_trace_brief(trace_seg, trace_disc)
    if trace_disc["qualified"]:
        # Also lower underlying trail uncertainty
        base -= round(trace_disc["discount"] * 0.75, 2)
        trace_tag = (
            f"L3-近3年真人实证({trace_disc['recent_count']}条/{int(trace_disc['recent_cov_pct'])}%,"
            f"最新{trace_disc['latest_year']}年,-{trace_disc['discount']})"
        )
        reasons.append(trace_disc["reason"])
    elif trace_seg and trace_seg.get("trace_coverage_ratio", 0.0) > 0:
        if trace_seg.get("distinct_trace_count", 0) > 0:
            trace_tag = f"L3-历史GPS参考({trace_seg['distinct_trace_count']}条,近3年{trace_seg.get('recent_3y_trace_count',0)}条,不降分)"
        elif trace_seg.get("has_anonymous_point_cloud"):
            trace_tag = f"L3-匿名GPS点云({int(trace_seg['trace_coverage_pct'])}%,无年份不降分)"

    web_tag = "无网页旁证"
    web_note_text = None
    seasonal_warning_text = None
    if web_seg_note:
        strength = web_seg_note.get("corroboration", "none")
        latest_yr = web_seg_note.get("latest_year")
        web_note_text = web_seg_note.get("note")
        if strength == "strong":
            base -= 1.2
            web_tag = f"L1强旁证({latest_yr or '近期'})"
        elif strength == "medium":
            base -= 0.6
            web_tag = f"L1区域旁证({latest_yr or '近期'})"
        elif strength == "weak":
            base += 0.2
            web_tag = f"L1弱旁证({latest_yr or '—'})"
        elif strength == "negative":
            web_tag = f"L1管控/季节Warning({latest_yr or '近期'})"
            seasonal_warning_text = web_note_text
        if web_note_text and strength != "negative":
            reasons.append(web_note_text)

    score = _clamp(base)
    if osm_seg and match is not None and match >= 0.75:
        ev_core = f"L2-OSM路网高贴合({int(match*100)}%)"
        verdict = "✅ 成熟明确路网" if (osm_seg.get("bailout_drivable_max_km") or 0) < 8.0 else "🟡 成熟牧道但深山孤立"
    elif osm_seg and match is not None and match >= 0.40:
        ev_core = f"L2-OSM部分贴合({int(match*100)}%)"
        verdict = "🟡 部分有路网，局部需核实"
    elif osm_sparse:
        ev_core = f"OSM稀疏({int((match or 0)*100)}%)"
        verdict = "🟠 底图稀疏，存在寻路不确定性"
    else:
        ev_core = f"L2-OSM低贴合({int((match or 0)*100)}%)"
        verdict = "🔴 脱离已知OSM路网，高概率野路"

    ev_parts = [p for p in [trace_tag, ev_core, web_tag] if p]
    return {
        "score": score,
        "badge": risk_badge(score),
        "evidence_level": " + ".join(ev_parts),
        "verdict": verdict,
        "reasons": reasons,
        "web_note": web_note_text,
        "web_strength": (web_seg_note or {}).get("corroboration", "none"),
        "seasonal_warning": seasonal_warning_text,
        "trace_brief": trace_brief,
        "trace_discount": trace_disc,
    }


def _synthesize_route_hazard(
    trail: Dict[str, Any],
    terrain: Dict[str, Any],
    cfg: EngineConfig,
) -> Dict[str, Any]:
    """Primary Risk Axis: Pure inherent Route Hazard (固有通险度 = 路况 x 前进地形),
    reduced directly when multiple recent (<=3y) real human GPS traces overlap this segment.
    """
    t_score = trail["score"]
    g_score = terrain["score"]
    trace_disc = trail.get("trace_discount") or {"qualified": False, "discount": 0.0}

    if t_score is None:
        return {
            "score": g_score,
            "raw_score_before_trace": g_score,
            "recent_trace_discount": 0.0,
            "badge": risk_badge(g_score),
            "quadrant": "仅前进地形（Baseline无路况数据）",
            "coupled_danger": False,
        }

    high_trail = t_score >= cfg.couple_trail_threshold
    high_terrain = g_score >= cfg.couple_terrain_threshold or terrain["has_forward_cliff"]
    coupled = t_score >= cfg.couple_trail_threshold and g_score >= cfg.couple_terrain_threshold

    # If >=3 recent (<=3y) real human traces cover >=60% of this segment, it is verified passable,
    # NOT an "unknown unwalked extreme danger" zone!
    if coupled and trace_disc.get("qualified") and trace_disc.get("recent_count", 0) >= 3 and trace_disc.get("recent_cov_pct", 0.0) >= 60.0:
        coupled = False

    if coupled:
        raw_hazard = _clamp(max(0.50 * t_score + 0.50 * g_score + 1.4, 8.4))
        quad = "🔴🔴 无路+前方陡崖·极危探索"
    elif high_trail and not high_terrain:
        raw_hazard = _clamp(0.68 * t_score + 0.32 * g_score)
        quad = "🟠 地形尚可·易迷野路"
    elif (not high_trail) and high_terrain:
        raw_hazard = _clamp(0.32 * t_score + 0.68 * g_score)
        if terrain["has_forward_cliff"]:
            quad = "🟠 有路但前方遇断崖/极陡坎"
        else:
            quad = "🟡 有路但坡陡·防滑护膝"
    else:
        raw_hazard = _clamp(0.55 * t_score + 0.45 * g_score)
        quad = "🟢 成熟顺行"

    # Direct segment risk reduction when multiple <=3y real human traces overlap this segment
    disc = trace_disc["discount"] if trace_disc.get("qualified") else 0.0
    hazard = _clamp(raw_hazard - disc)
    if disc > 0:
        quad = f"{quad}（近3年真人实证 -{disc}）"

    return {
        "score": hazard,
        "raw_score_before_trace": raw_hazard,
        "recent_trace_discount": disc,
        "badge": "🔴🔴" if coupled else risk_badge(hazard),
        "quadrant": quad,
        "coupled_danger": coupled,
    }


def _build_segment_advice(seg_res: Dict[str, Any]) -> str:
    hz = seg_res["route_hazard"]
    tr = seg_res["trail"]
    te = seg_res["terrain"]
    rp = seg_res["relative_physical"]
    osm_s = seg_res["osm"] or {}
    bailout = osm_s.get("bailout_drivable_max_km")
    wpts = seg_res.get("waypoints", [])

    parts = []
    if hz["coupled_danger"]:
        parts.append("【极危通险】脱离已知路网且前方陡崖/极陡坎，严禁新手或单人进入，建议强队多轨迹对照或提前下撤")
    elif tr["score"] is not None and tr["score"] >= 5.5:
        parts.append("路网贴合偏低，注意频繁核对离线轨迹防走偏")
    elif te["has_forward_cliff"]:
        parts.append("路网明确但前进方向有局部陡坎/崖壁，手脚并用防滑慢下")
    else:
        parts.append("通险度可控、路网清晰，可放心正常推进")

    parts.append(f"体能提示：{rp['emoji']}{rp['tier']}（{rp['ratio']}×全程均值，{rp['short_tip']}）")
    if tr.get("seasonal_warning"):
        parts.append(f"封山/季节Warning（不计入地形分）：{tr['seasonal_warning']}")

    if len(wpts) >= 3:
        parts.append(f"原轨迹作者在此密集打了 {len(wpts)} 个路标（{','.join(wpts[:5])}…）")
    if bailout is not None:
        if bailout <= 0.5:
            parts.append(f"距可通车公路仅 {int(bailout*1000)}m，随时可轻松下撤")
        elif bailout <= 2.0:
            parts.append(f"距最近公路约 {bailout}km，具备较快下撤条件")
        elif bailout >= 8.0:
            parts.append(f"距最近公路高达 {bailout}km，深山无快速车援")
    return "；".join(parts) + "。"


def _pick_anchor_label(start_km: float, end_km: float, nominatim_anchors: List[Dict[str, Any]], osm_pois: List[Dict[str, Any]]) -> str:
    names = []
    for p in osm_pois:
        if start_km <= p["km"] <= end_km and p["dist_m"] <= 1800:
            nm = p["name"]
            if nm not in names:
                names.append(nm)
            if len(names) >= 3:
                break
    if not names:
        for a in nominatim_anchors:
            if start_km - 1.5 <= a.get("km", -99) <= end_km + 1.5:
                nm = a.get("name") or a.get("village_or_road") or a.get("county")
                if nm and nm not in names:
                    names.append(nm)
                if len(names) >= 2:
                    break
    return " → ".join(names) if names else "山野区段"


def evaluate_track(
    track: Dict[str, Any],
    dem: Dict[str, Any],
    osm: Dict[str, Any],
    nominatim: Dict[str, Any],
    web_ev: Dict[str, Any],
    cfg: EngineConfig,
    osm_traces: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    osm_traces = osm_traces or {"valid": False}
    osm_sparse = osm.get("summary", {}).get("osm_is_sparse", False) if osm.get("valid") else False
    web_seg_notes = web_ev.get("segment_notes", {}) if web_ev.get("valid") else {}
    dem_by_seg = dem.get("by_segment", {}) if dem.get("valid") else {}
    osm_by_seg = osm.get("by_segment", {}) if osm.get("valid") else {}
    traces_by_seg = osm_traces.get("by_segment", {}) if osm_traces.get("valid") else {}
    nom_anchors = nominatim.get("anchors", []) if nominatim.get("valid") else []
    top_pois = osm.get("summary", {}).get("top_anchored_pois", []) if osm.get("valid") else []

    total_km = max(0.5, track["summary"]["total_km"])

    # Pre-compute relative physical effort across all segments of THIS track
    seg_efforts = [_segment_effort_km(seg, total_km) for seg in track["segments"]]
    total_effort = max(0.1, sum(seg_efforts))
    track_mean_intensity = total_effort / total_km

    seg_results = []
    for seg, eff_km in zip(track["segments"], seg_efforts):
        sidx = seg["seg_idx"]
        dem_seg = dem_by_seg.get(sidx) if sidx in dem_by_seg else dem_by_seg.get(str(sidx))
        osm_seg = osm_by_seg.get(sidx) if sidx in osm_by_seg else osm_by_seg.get(str(sidx))
        trace_seg = traces_by_seg.get(sidx) if sidx in traces_by_seg else traces_by_seg.get(str(sidx))

        # Strict maximum positive overlap match for L1 web evidence
        matched_web = None
        best_ov = 0.0
        for _, wn in web_seg_notes.items():
            ov = min(wn.get("end_km", -1.0), seg["end_km"]) - max(wn.get("start_km", 1e9), seg["start_km"])
            if ov > best_ov + 1e-6:
                best_ov = ov
                matched_web = wn

        terrain = _score_segment_terrain(seg, dem_seg, osm_seg, cfg)
        trail = _score_segment_trail(seg, osm_seg, osm_sparse, matched_web, cfg, trace_seg=trace_seg)
        route_hazard = _synthesize_route_hazard(trail, terrain, cfg)

        # Relative physical effort (warning/advice layer — decoupled from primary risk!)
        seg_intensity = eff_km / max(0.2, seg["length_km"])
        rel_ratio = round(seg_intensity / max(1e-6, track_mean_intensity), 2)
        eff_share_pct = round(100.0 * eff_km / total_effort, 1)
        rp_meta = relative_physical_badge(rel_ratio)
        rel_physical = {
            **rp_meta,
            "ratio": rel_ratio,
            "effort_km": round(eff_km, 2),
            "effort_share_pct": eff_share_pct,
            "abs_score": _score_segment_physical_abs(seg, track["summary"]),
        }

        # Primary segment risk = STRICTLY Route Hazard (通险度)
        primary_score = route_hazard["score"]
        primary_badge = route_hazard["badge"]

        anchor_title = _pick_anchor_label(seg["start_km"], seg["end_km"], nom_anchors, top_pois)
        seg_item = {
            **seg,
            "anchor_title": anchor_title,
            "dem": dem_seg,
            "osm": osm_seg,
            "osm_trace": trace_seg,
            "terrain": terrain,
            "trail": trail,
            "route_hazard": route_hazard,
            "relative_physical": rel_physical,
            "primary_risk_score": primary_score,
            "primary_badge": primary_badge,
            "risk_level": risk_level_name(primary_score, coupled=route_hazard["coupled_danger"]),
            "coupled_danger": route_hazard["coupled_danger"],
        }
        seg_item["user_advice"] = _build_segment_advice(seg_item)
        seg_results.append(seg_item)

    # Track-level primary risk = strictly Route Hazard (tail-weighted); track-level physical stays separate reference!
    def tail_agg(scores: List[float]) -> Optional[float]:
        valid = [s for s in scores if s is not None]
        if not valid:
            return None
        s_desc = sorted(valid, reverse=True)
        top2 = sum(s_desc[:2]) / min(2, len(s_desc))
        mean_v = sum(valid) / len(valid)
        return _clamp(0.62 * top2 + 0.38 * mean_v)

    t_terrain = tail_agg([s["terrain"]["score"] for s in seg_results])
    t_trail = tail_agg([s["trail"]["score"] for s in seg_results if s["trail"]["score"] is not None])
    t_hazard = tail_agg([s["route_hazard"]["score"] for s in seg_results])
    if any(s["coupled_danger"] for s in seg_results):
        t_hazard = _clamp(max(t_hazard, 8.0))

    # Track-level absolute physical load (reference only, separate from primary Route Hazard!)
    t_phys_seg = tail_agg([s["relative_physical"]["abs_score"] for s in seg_results]) or 0.0
    tot_gain = track["summary"]["gain_smooth_m"]
    max_ele = track["summary"]["ele_max_m"]
    global_phys = _clamp(
        min(4.5, total_km / 12.0)
        + min(3.5, tot_gain / 750.0)
        + (min(2.0, (max_ele - 2800.0) / 600.0) if max_ele > 2800.0 else 0.0)
    )
    t_physical_abs = _clamp(0.5 * t_phys_seg + 0.5 * global_phys)

    # Independent seasonal / regulatory / isolation warnings (strictly WARNING layer, zero impact on terrain/hazard score)
    hard_alerts = []
    for _, wn in web_seg_notes.items():
        if wn.get("corroboration") == "negative":
            hard_alerts.append(f"🚨 封山/管控 Warning（{wn.get('start_km')}–{wn.get('end_km')}km，仅作提醒，不计入地形分）：{wn.get('note')}")
    if track["provenance"].get("has_trackpoint_timestamps") and track["provenance"].get("start_time_utc"):
        rec_month = int(track["provenance"]["start_time_utc"][5:7])
        if rec_month in (5, 6, 7, 8, 9) and max_ele >= 2800.0:
            hard_alerts.append(
                f"❄️ 季节路况差异 Warning（不计入地形分）：原轨迹录制于 {track['provenance']['start_time_utc'][:7]}（夏秋窗口）且最高海拔 {max_ele:.0f}m，若在冬春/降雪期前往，积雪、暗冰与失温风险将与原轨迹截然不同"
            )
    if osm.get("valid") and (osm.get("summary", {}).get("max_bailout_drivable_km") or 0) >= 8.0:
        hard_alerts.append(f"🚨 深山孤立 Warning：最远段距最近可通车公路 {osm['summary']['max_bailout_drivable_km']} km，无快速机动下撤条件")

    # Provenance credibility flags
    prov = track["provenance"]
    prov_flags = []
    if prov["has_trackpoint_timestamps"]:
        prov_flags.append(
            f"✅ 真人实测录制（含逐点时间戳{'' if not prov['has_hr'] else '+心率'}，跨{prov['days_spanned']}天，移动{prov['moving_hours']}h/总耗时{prov['elapsed_hours']}h）"
        )
    else:
        prov_flags.append("⚠️ 无逐点时间戳（规划/导出路线，无法核验真实行进速度与近期是否有人刚走通）")
    if prov["jump_anomalies"]:
        prov_flags.append(f"⚠️ 检测到 {len(prov['jump_anomalies'])} 处 GPS 跳点异常")
    if prov.get("high_speed_segments_gt25kmh", 0) > 0:
        prov_flags.append(f"⚠️ 检测到 {prov['high_speed_segments_gt25kmh']} 段速度 >25km/h（疑似乘车段）")
    if dem.get("valid") and dem["summary"].get("gpx_dem_ele_mae_m") is not None:
        mae = dem["summary"]["gpx_dem_ele_mae_m"]
        prov_flags.append(f"{'✅' if mae <= 25 else '⚠️'} GPX海拔 vs Copernicus DEM 平均绝对误差 {mae}m（偏差 {dem['summary']['gpx_dem_ele_bias_m']}m）")
    if prov["waypoint_count"] >= 5:
        w_kms = [w["km"] for w in track["waypoints"]]
        prov_flags.append(f"🔍 原轨迹含 {prov['waypoint_count']} 个路标，密集分布在 {min(w_kms):.1f}–{max(w_kms):.1f}km（高概率为复杂路段/岔路提示）")

    # View A (PRIMARY): Risk-Zone Cards merged STRICTLY by primary_badge (Route Hazard ONLY!)
    risk_zone_cards: List[Dict[str, Any]] = []
    for s in seg_results:
        badge = s["primary_badge"]
        if risk_zone_cards and risk_zone_cards[-1]["badge"] == badge:
            z = risk_zone_cards[-1]
            z["end_km"] = s["end_km"]
            z["length_km"] = round(z["end_km"] - z["start_km"], 2)
            z["gain_m"] += s["gain_smooth_m"]
            z["loss_m"] += s["loss_smooth_m"]
            z["effort_km"] += s["relative_physical"]["effort_km"]
            z["max_seg_rel_ratio"] = max(z["max_seg_rel_ratio"], s["relative_physical"]["ratio"])
            z["max_hazard"] = max(z["max_hazard"], s["route_hazard"]["score"])
            z["max_fwd_grade"] = max(z["max_fwd_grade"], s["terrain"]["forward_50m_max_pct"])
            z["max_cross"] = max(z["max_cross"], (s["dem"] or {}).get("dem_cross_max_pct", 0.0))
            z["min_osm_match"] = min(z["min_osm_match"], (s["osm"] or {}).get("osm_match_ratio", 1.0))
            tr_s = s.get("osm_trace") or {}
            z["trace_cov_weighted"] += tr_s.get("trace_coverage_ratio", 0.0) * s["length_km"]
            z["recent_3y_cov_weighted"] += tr_s.get("recent_3y_coverage_ratio", 0.0) * s["length_km"]
            z["max_trace_distinct"] = max(z["max_trace_distinct"], tr_s.get("distinct_trace_count", 0))
            z["max_recent_3y_distinct"] = max(z["max_recent_3y_distinct"], tr_s.get("recent_3y_trace_count", 0))
            z["max_recent_3y_cont"] = max(z["max_recent_3y_cont"], tr_s.get("recent_3y_continuous_count", 0))
            z["max_trace_discount"] = max(z["max_trace_discount"], s["route_hazard"].get("recent_trace_discount", 0.0))
            z["max_trace_cont"] = max(z["max_trace_cont"], tr_s.get("continuous_pass_count", 0))
            if tr_s.get("has_anonymous_point_cloud"):
                z["has_anon_cloud"] = True
            if tr_s.get("latest_year") is not None:
                z["trace_latest_year"] = (
                    tr_s["latest_year"]
                    if z["trace_latest_year"] is None
                    else max(z["trace_latest_year"], tr_s["latest_year"])
                )
            b_km = (s["osm"] or {}).get("bailout_drivable_max_km")
            if b_km is not None:
                z["max_bailout_km"] = b_km if z["max_bailout_km"] is None else max(z["max_bailout_km"], b_km)
            z["cliff_events"].extend(s["terrain"]["forward_cliff_events"])
            z["osm_cliffs"].extend(s["terrain"]["osm_cliffs"])
            z["waypoints"].extend(s["waypoints"])
            z["segment_indices"].append(s["seg_idx"])
            if s["coupled_danger"]:
                z["coupled_danger"] = True
            if s["route_hazard"]["quadrant"] not in z["quadrants"]:
                z["quadrants"].append(s["route_hazard"]["quadrant"])
            if s["trail"].get("seasonal_warning") and s["trail"]["seasonal_warning"] not in z["seasonal_warnings"]:
                z["seasonal_warnings"].append(s["trail"]["seasonal_warning"])
            if s["trail"].get("web_note") and s["trail"].get("web_strength") != "negative" and s["trail"]["web_note"] not in z["web_notes"]:
                z["web_notes"].append(s["trail"]["web_note"])
        else:
            b_km = (s["osm"] or {}).get("bailout_drivable_max_km")
            tr_s = s.get("osm_trace") or {}
            risk_zone_cards.append({
                "zone_id": len(risk_zone_cards) + 1,
                "start_km": s["start_km"],
                "end_km": s["end_km"],
                "length_km": s["length_km"],
                "badge": badge,
                "risk_level": s["risk_level"],
                "coupled_danger": s["coupled_danger"],
                "gain_m": s["gain_smooth_m"],
                "loss_m": s["loss_smooth_m"],
                "effort_km": s["relative_physical"]["effort_km"],
                "max_seg_rel_ratio": s["relative_physical"]["ratio"],
                "max_hazard": s["route_hazard"]["score"],
                "max_fwd_grade": s["terrain"]["forward_50m_max_pct"],
                "max_cross": (s["dem"] or {}).get("dem_cross_max_pct", 0.0),
                "min_osm_match": (s["osm"] or {}).get("osm_match_ratio", 1.0),
                "trace_cov_weighted": tr_s.get("trace_coverage_ratio", 0.0) * s["length_km"],
                "recent_3y_cov_weighted": tr_s.get("recent_3y_coverage_ratio", 0.0) * s["length_km"],
                "max_trace_distinct": tr_s.get("distinct_trace_count", 0),
                "max_recent_3y_distinct": tr_s.get("recent_3y_trace_count", 0),
                "max_recent_3y_cont": tr_s.get("recent_3y_continuous_count", 0),
                "max_trace_discount": s["route_hazard"].get("recent_trace_discount", 0.0),
                "max_trace_cont": tr_s.get("continuous_pass_count", 0),
                "trace_latest_year": tr_s.get("latest_year"),
                "has_anon_cloud": bool(tr_s.get("has_anonymous_point_cloud")),
                "max_bailout_km": b_km,
                "cliff_events": list(s["terrain"]["forward_cliff_events"]),
                "osm_cliffs": list(s["terrain"]["osm_cliffs"]),
                "waypoints": list(s["waypoints"]),
                "quadrants": [s["route_hazard"]["quadrant"]],
                "seasonal_warnings": [s["trail"]["seasonal_warning"]] if s["trail"].get("seasonal_warning") else [],
                "web_notes": [s["trail"]["web_note"]] if (s["trail"].get("web_note") and s["trail"].get("web_strength") != "negative") else [],
                "segment_indices": [s["seg_idx"]],
            })

    # Finalize View A zone relative physical warning/advice, L3 trace summary & user headlines
    for z in risk_zone_cards:
        z["anchor_title"] = _pick_anchor_label(z["start_km"], z["end_km"], nom_anchors, top_pois)
        z_cov_pct = round(100.0 * z["trace_cov_weighted"] / max(0.1, z["length_km"]), 1)
        z_rec_cov_pct = round(100.0 * z["recent_3y_cov_weighted"] / max(0.1, z["length_km"]), 1)
        z["trace_coverage_pct"] = z_cov_pct
        z["recent_3y_coverage_pct"] = z_rec_cov_pct
        z_disc_info = {
            "qualified": z["max_trace_discount"] > 0,
            "discount": z["max_trace_discount"],
        }
        z["trace_summary_text"] = _format_trace_brief(
            {
                "trace_coverage_pct": z_cov_pct,
                "distinct_trace_count": z["max_trace_distinct"],
                "recent_3y_trace_count": z["max_recent_3y_distinct"],
                "recent_3y_coverage_pct": z_rec_cov_pct,
                "recent_3y_continuous_count": z["max_recent_3y_cont"],
                "continuous_pass_count": z["max_trace_cont"],
                "latest_year": z["trace_latest_year"],
                "has_anonymous_point_cloud": z.get("has_anon_cloud", False),
            },
            discount_info=z_disc_info,
        ) if osm_traces.get("valid") else "未查询"
        z_intensity = z["effort_km"] / max(0.2, z["length_km"])
        z_rel_ratio = round(z_intensity / max(1e-6, track_mean_intensity), 2)
        z_share_pct = round(100.0 * z["effort_km"] / total_effort, 1)
        # If a long zone has an internal peak sub-segment >=1.25x, surface both zone avg and peak warning!
        rp_z = relative_physical_badge(z_rel_ratio)
        peak_note = (
            f"（其中局部5km峰值达 {z['max_seg_rel_ratio']}×全程均值）"
            if z["max_seg_rel_ratio"] >= max(1.25, z_rel_ratio + 0.18)
            else ""
        )
        z["relative_physical"] = {
            **rp_z,
            "ratio": z_rel_ratio,
            "max_sub_ratio": round(z["max_seg_rel_ratio"], 2),
            "effort_share_pct": z_share_pct,
            "advisory_text": f"{rp_z['emoji']} **{rp_z['tier']}**（强度 `{z_rel_ratio}×` 全程均值，占全程体能 `{z_share_pct}%`{peak_note}）：{rp_z['short_tip']}",
        }

        deep_wild = (z["max_bailout_km"] is not None and z["max_bailout_km"] >= 8.0)
        if z["coupled_danger"]:
            z["headline"] = "高危未知野路 + 前方极陡坎/断崖，严禁小白贸然进入"
            z["action"] = "若非经验丰富的强队，建议在进入本段前的最近公路口提前下撤；若必须通过，务必多轨迹对照、结伴慢行、预留充足时间。"
        elif z["badge"] in ("🔴🔴", "🔴"):
            z["headline"] = "高通险区（前方陡峭且路网显著衰减），需谨慎评估"
            z["action"] = "留意前方陡坎防滑与岔路偏航，看清前后段下撤口，严禁单独行动。"
        elif z["badge"] == "🟠":
            z["headline"] = "中通险谨慎段（局部前方陡峭或路网偏弱）"
            z["action"] = "注意前方局部急坎防滑与岔口辨认，建议携带登山杖并核对离线轨迹。"
        elif z["badge"] == "🟡":
            z["headline"] = "低中通险进阶段（路网清晰，但前方有局部陡坎/崖壁）" + (" · 深山远离公路" if deep_wild else "")
            z["action"] = (
                "不易迷路但前方局部较陡且距公路较远，控制下坡速度并预留深山应急余量。"
                if deep_wild
                else "道路清晰不易迷路，遇到局部陡坎/崖壁路段防滑慢下即可。"
            )
        else:
            if deep_wild:
                z["headline"] = "安全顺行牧道段（路网清晰无前方断崖，但身处深山腹地）"
                z["action"] = "行进路况本身安全顺畅，但距最近可通车公路较远，需守好营地时间与应急联络。"
            else:
                z["headline"] = "安全成熟顺行段，路网清晰、下撤方便"
                z["action"] = "可放心正常行进，适合作为巡航段或安全撤离通道。"

    # View B (BACKUP): 5km User Cards
    km5_cards = []
    for s in seg_results:
        km5_cards.append({
            "card_id": s["seg_idx"] + 1,
            "label": s["label"],
            "anchor_title": s["anchor_title"],
            "badge": s["primary_badge"],
            "risk_level": s["risk_level"],
            "quadrant": s["route_hazard"]["quadrant"],
            "route_hazard_score": s["route_hazard"]["score"],
            "raw_hazard_before_trace": s["route_hazard"].get("raw_score_before_trace"),
            "recent_trace_discount": s["route_hazard"].get("recent_trace_discount", 0.0),
            "sub_trail_score": s["trail"]["score"],
            "sub_terrain_score": s["terrain"]["score"],
            "relative_physical": s["relative_physical"],
            "gain_m": s["gain_smooth_m"],
            "loss_m": s["loss_smooth_m"],
            "forward_50m_max_pct": s["terrain"]["forward_50m_max_pct"],
            "forward_cliff_events": s["terrain"]["forward_cliff_events"],
            "osm_cliffs": s["terrain"]["osm_cliffs"],
            "dem_cross_max_pct": (s["dem"] or {}).get("dem_cross_max_pct"),
            "osm_match_pct": round((s["osm"] or {}).get("osm_match_ratio", 0.0) * 100, 1) if s["osm"] else None,
            "osm_trace": s.get("osm_trace"),
            "trace_brief": s["trail"].get("trace_brief", "未查询"),
            "bailout_km": (s["osm"] or {}).get("bailout_drivable_max_km"),
            "waypoints": s["waypoints"],
            "seasonal_warning": s["trail"].get("seasonal_warning"),
            "evidence_level": s["trail"]["evidence_level"],
            "user_advice": s["user_advice"],
        })

    return {
        "config_id": cfg.config_id,
        "mode": cfg.mode,
        "file_name": track["file_name"],
        "scores": {
            "primary_hazard_risk": t_hazard,
            "primary_hazard_badge": risk_badge(t_hazard),
            "route_hazard": t_hazard,
            "trail_risk": t_trail,
            "terrain_risk": t_terrain,
            "physical_reference_score": t_physical_abs,
            "physical_reference_badge": risk_badge(t_physical_abs),
            "overall_risk": t_hazard,  # Primary overall = Route Hazard (decoupled from physical!)
            "overall_badge": risk_badge(t_hazard),
            "coupled_danger_segments": sum(1 for s in seg_results if s["coupled_danger"]),
            "forward_cliff_events": track["summary"]["forward_cliff_event_count"],
        },
        "hard_alerts": hard_alerts,
        "provenance_flags": prov_flags,
        "segments": seg_results,
        "risk_zone_cards": risk_zone_cards,
        "km5_cards": km5_cards,
        "dem_summary": dem.get("summary", {}) if dem.get("valid") else {},
        "osm_summary": osm.get("summary", {}) if osm.get("valid") else {},
        "osm_traces_summary": osm_traces.get("summary", {}) if osm_traces.get("valid") else {},
        "nominatim_anchors": nom_anchors,
        "web_evidence": web_ev if web_ev.get("valid") else {},
    }


def render_report_md(track: Dict[str, Any], eval_res: Dict[str, Any], baseline_res: Optional[Dict[str, Any]] = None) -> str:
    sc = eval_res["scores"]
    sm = track["summary"]
    osm_sm = eval_res["osm_summary"]
    tr_sm = eval_res.get("osm_traces_summary") or {}
    lines = []

    lines.append(f"# 轨迹分段体检报告｜{track['file_name']}")
    lines.append("")
    lines.append(
        f"> **引擎**: `{eval_res['config_id']}` | **三层解耦口径**: **①固有通险度（路况×前进地形）**为主评级与分段依据；**②相对体能**仅作 warning/advice（`🔺/⚠️/🔼/🔽`）；**③封山管控与季节差**仅作独立 Warning，**不计入**地形或通险评分"
    )
    lines.append("")

    # Section 1: Compact Executive Summary (Hazard Primary + Physical Reference Separate)
    tr_line = (
        f"L3真人历史GPS重合 `{tr_sm.get('overall_trace_coverage_pct', 0)}%`（近3年 `{tr_sm.get('matched_recent_3y_traces', 0)}` 条覆盖 `{tr_sm.get('overall_recent_3y_coverage_pct', 0)}%`，最新 `{tr_sm.get('latest_verified_year') or '无年份'}`）；"
        if tr_sm
        else ""
    )
    lines.append("## 一、全局概览（通险为主 · 体能单列 · 接入真实人类历史GPS点云）")
    lines.append("")
    lines.append("| 维度 | 评分 (0-10) | 等级 | 关键事实 |")
    lines.append("|---|---:|---|---|")
    lines.append(
        f"| **主风险：通险度（路况×前进地形）** | **{sc['primary_hazard_risk']}** | **{sc['primary_hazard_badge']}** "
        f"| 子分：路况 `{sc['trail_risk']}` × 前进地形 `{sc['terrain_risk']}`；{tr_line}OSM路网贴合 `{int(osm_sm.get('overall_osm_match_ratio', 0)*100)}%`；前进50m最大坡 `{sm['forward_50m_max_pct']}%`（急坎/断崖 `{sc['forward_cliff_events']}` 处）；危险耦合段 `{sc['coupled_danger_segments']}`；最远公路 `{osm_sm.get('max_bailout_drivable_km', '>3')} km` |"
    )
    lines.append(
        f"| **体能参考（仅作门槛提示，不混入通险）** | **{sc['physical_reference_score']}** | {sc['physical_reference_badge']} "
        f"| 全程 `{sm['total_km']} km`、平滑累爬 `↑{sm['gain_smooth_m']}m`、累降 `↓{sm['loss_smooth_m']}m`、海拔 `{sm['ele_min_m']}–{sm['ele_max_m']}m`（各区段以相对全程的 `🔺/⚠️/🔼/🔽` 标出） |"
    )
    lines.append("")

    if eval_res.get("hard_alerts"):
        lines.append("> **🚨 一票否决 / 硬预警**：")
        for ha in eval_res["hard_alerts"]:
            lines.append(f"> - {ha}")
        lines.append("")

    lines.append("**溯源体检**：" + " ｜ ".join(eval_res["provenance_flags"]))
    lines.append("")

    # Section 2: VIEW A — PRIMARY DELIVERABLE
    lines.append("## 二、首要交付｜视图 A：按通险风险切割（哪里放心走 · 哪里要命 · 体能预警）")
    lines.append("")
    lines.append(f"严格按**通险度**将整条路线切割为 **{len(eval_res['risk_zone_cards'])} 个独立区段**（体能仅作相对全程的独立提示，不干扰安全/高危判定）：")
    lines.append("")

    # Quick summary bar for View A
    lines.append("| 区段 | 起止里程 | 地标锚点 | 通险等级（主） | 相对体能（辅） | 真人历史GPS(L3) | 核心数据（↑/↓ · 前方坡 · OSM · 公路） |")
    lines.append("|---|---|---|---|---|---|---|")
    for z in eval_res["risk_zone_cards"]:
        rp = z["relative_physical"]
        bail_s = f"{z['max_bailout_km']}km" if z["max_bailout_km"] is not None else ">3km"
        warn_flag = " 🚨封山/季节Warning" if z["seasonal_warnings"] else ""
        if z["trace_coverage_pct"] <= 0:
            tr_col = "0%"
        elif z["max_trace_discount"] > 0:
            tr_col = f"近3年 {z['max_recent_3y_distinct']}条/{z['recent_3y_coverage_pct']:.0f}% (`-{z['max_trace_discount']}`)"
        elif z["max_trace_distinct"] > 0:
            tr_col = f"{z['trace_coverage_pct']:.0f}% / 近3年{z['max_recent_3y_distinct']}条 (不降分)"
        else:
            tr_col = f"{z['trace_coverage_pct']:.0f}% (匿名无年,不降分)"
        lines.append(
            f"| 区段 {z['zone_id']} | **{z['start_km']:.1f}–{z['end_km']:.1f} km** | {z['anchor_title']} "
            f"| {z['badge']} **{z['risk_level']}** (`{z['max_hazard']}`) "
            f"| {rp['emoji']} {rp['tier']} (`{rp['ratio']}×`, 占{rp['effort_share_pct']}%){warn_flag} "
            f"| {tr_col} "
            f"| ↑{z['gain_m']}/↓{z['loss_m']}m · {z['max_fwd_grade']}% · OSM {int(z['min_osm_match']*100)}% · {bail_s} |"
        )
    lines.append("")

    for z in eval_res["risk_zone_cards"]:
        rp = z["relative_physical"]
        bail_str = f"{z['max_bailout_km']} km" if z["max_bailout_km"] is not None else ">3 km"
        lines.append(
            f"### {z['badge']} 区段 {z['zone_id']}：{z['start_km']:.1f}–{z['end_km']:.1f} km（长 {z['length_km']:.1f} km）｜{z['anchor_title']} — 【{z['risk_level']}】 {rp['emoji']}"
        )
        lines.append("")
        lines.append(f"- **通险主结论**：{z['headline']}（通险峰值 `{z['max_hazard']}`｜象限：`{' / '.join(z['quadrants'])}`）")
        lines.append(f"- **体能 Warning / Advice（相对全程）**：{rp['advisory_text']}")
        lines.append(f"- **真人历史 GPS 实证（L3 · OSM Public Traces）**：{z['trace_summary_text']}")
        lines.append(
            f"- **空间硬数据**：爬升 `↑{z['gain_m']}m` 下降 `↓{z['loss_m']}m` | 前进50m最大坡 `{z['max_fwd_grade']}%` | 最低OSM贴合 `{int(z['min_osm_match']*100)}%` | 最远下撤公路 `{bail_str}`"
        )
        if z["cliff_events"] or z["osm_cliffs"]:
            ev_strs = [
                f"`{e['km']}km` {e['direction']} `{e['forward_50m_grade_pct']}%`（50m高差 {e['vert_change_50m_m']:+.1f}m，{e['severity']}）"
                for e in sorted(z["cliff_events"], key=lambda x: -x["forward_50m_grade_pct"])[:4]
            ]
            if z["osm_cliffs"]:
                ev_strs.append("OSM临近崖壁：" + "、".join(f"{c['name']}({c['km']}km,距{c['dist_m']}m)" for c in z["osm_cliffs"][:3]))
            lines.append(f"- **⚠️ 前进方向断崖/极陡坎点位**：{'；'.join(ev_strs)}")
        else:
            lines.append("- **前进方向断崖扫描**：✅ 未检测到 ≥45% 的前方陡坎/断崖点")
        if z["seasonal_warnings"]:
            lines.append(f"- **🚨 封山/季节 Warning（独立提醒，不计入地形/通险分）**：{'；'.join(z['seasonal_warnings'])}")
        if z["waypoints"]:
            lines.append(f"- **原轨迹路标**：本段含 {len(z['waypoints'])} 个路标（`{', '.join(z['waypoints'][:8])}`）")
        if z["web_notes"]:
            lines.append(f"- **L1 网页旁证**：{'；'.join(z['web_notes'])}")
        lines.append(f"- **👉 行动与下撤建议**：{z['action']}")
        lines.append("")

    # Section 3: L1 Web Evidence
    if eval_res["web_evidence"].get("items"):
        lines.append("## 三、L1 公开网页旁证库")
        lines.append("")
        lines.append("| 来源/标题 | 日期 | 覆盖锚点 | 事实摘要 |")
        lines.append("|---|---|---|---|")
        for it in eval_res["web_evidence"]["items"]:
            lines.append(f"| {it['title']} | {it.get('date','—')} | {it.get('anchor','区域')} | {it['fact']} |")
        lines.append("")

    # Section 4: VIEW B — BACKUP (Every 5km fine slices)
    lines.append(f"## 四、Backup 附录｜视图 B：按每 {sm['segment_step_km']:.0f}km 切片对照")
    lines.append("")
    lines.append("| 5km分段 | 地标锚点 | ↑/↓(m) | 前方50m坡 | OSM路网 | 真人GPS(L3) | 下撤公路 | 通险主评(路/地) | 相对体能（三角标） | 四象限 |")
    lines.append("|---|---|---:|---:|---:|---|---:|---|---|---|")
    for c in eval_res["km5_cards"]:
        osm_s = f"{int(c['osm_match_pct'])}%" if c["osm_match_pct"] is not None else "—"
        bail_s = f"{c['bailout_km']}km" if c["bailout_km"] is not None else ">3km"
        rp = c["relative_physical"]
        tr_c = c.get("osm_trace") or {}
        if c.get("recent_trace_discount", 0.0) > 0:
            tr_short = f"近3年{tr_c['recent_3y_trace_count']}条/{tr_c['recent_3y_coverage_pct']:.0f}%(-{c['recent_trace_discount']})"
        elif tr_c.get("distinct_trace_count", 0) > 0:
            tr_short = f"历史{tr_c['distinct_trace_count']}条/近3年{tr_c.get('recent_3y_trace_count',0)}条"
        elif tr_c.get("trace_coverage_pct", 0) > 0:
            tr_short = f"{tr_c['trace_coverage_pct']:.0f}%(匿名)"
        else:
            tr_short = "0%"
        lines.append(
            f"| **{c['label']}** | {c['anchor_title']} | ↑{c['gain_m']}/↓{c['loss_m']} "
            f"| {c['forward_50m_max_pct']}% | {osm_s} | {tr_short} | {bail_s} "
            f"| {c['badge']} `{c['route_hazard_score']}` ({c['sub_trail_score']}/{c['sub_terrain_score']}) "
            f"| {rp['emoji']} {rp['tier']} (`{rp['ratio']}×`, {rp['effort_share_pct']}%) | {c['quadrant']} |"
        )
    lines.append("")

    lines.append("### Backup 每 5km 逐段提示")
    lines.append("")
    for c in eval_res["km5_cards"]:
        rp = c["relative_physical"]
        cliff_brief = ""
        if c["forward_cliff_events"]:
            top_c = max(c["forward_cliff_events"], key=lambda x: x["forward_50m_grade_pct"])
            cliff_brief = f" | 前方最陡 `{top_c['km']}km` {top_c['direction']} `{top_c['forward_50m_grade_pct']}%`({top_c['vert_change_50m_m']:+.1f}m)"
        lines.append(f"- **{c['badge']} {c['label']}（{c['anchor_title']}）** {rp['emoji']}｜通险 `{c['route_hazard_score']}` · 相对体能 `{rp['ratio']}×`{cliff_brief}")
        lines.append(f"  - {c['user_advice']}（证据：`{c['evidence_level']}`）")
    lines.append("")

    if baseline_res is not None:
        bsc = baseline_res["scores"]
        lines.append("## 五、Baseline (纯GPX) vs Candidate (通险主轴v4) 对比")
        lines.append("")
        lines.append("| 指标 | Baseline (纯GPX) | Candidate (通险主轴v4) | 变化说明 |")
        lines.append("|---|---:|---:|---|")
        lines.append(f"| 主风险：通险度 | {bsc['primary_hazard_risk']} (无路况) | {sc['primary_hazard_risk']} {sc['primary_hazard_badge']} | 仅由路况×前进断崖+管控驱动，不再被体能稀释或误伤 |")
        lines.append(f"| 体能参考（单列） | {bsc['physical_reference_score']} | {sc['physical_reference_score']} | 视图A/B内全部改为相对全程的 `🔺/⚠️/🔼/🔽` 提示 |")
        lines.append(f"| 视图 A 切分区段数 | {len(baseline_res['risk_zone_cards'])} 段 | {len(eval_res['risk_zone_cards'])} 段 | 切分更干净，真正按“安不安全/通不通”划分 |")
        lines.append("")

    return "\n".join(lines)
