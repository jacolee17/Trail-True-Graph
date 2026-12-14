"""Hazard-primary outdoor route risk engine (View A primary, View B 5km backup).

Key three-layer orthogonal separation (candidate-recent3y-discount-v7):
1. Primary Risk & View A splitting: strictly driven by inherent Route Hazard
   (通险度 = 路况 x 前进地形/断崖, reduced ONLY when >=2 recent <=3y real human GPS traces overlap >=35%).
2. Relative Physical Load (体能): decoupled WARNING/ADVICE layer relative to THIS track's own
   average effort intensity, marked with four-tier triangles (🔺 / ⚠️ / 🔼 / 🔽).
3. Closure/Control & Seasonal Warnings: strictly 0.0 impact on terrain/trail/hazard scores;
   surfaced only as independent hard_alerts and seasonal_warnings.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from .config import EngineConfig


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
    fwd_events = list(seg.get("forward_cliff_events", []))

    dem_along_max = (dem_seg or {}).get("dem_along_max_pct", 0.0)
    dem_samples = (dem_seg or {}).get("dem_samples", 0)

    # Cross-validate GPX/KML 50m slope spikes against Copernicus DEM to filter out
    # nearest-neighbor SRTM staircase quantization and GPS pause/barometer jumps.
    if dem_samples >= 3 and dem_along_max > 0:
        dem_cap = max(dem_along_max * 2.1, dem_along_max + 22.0)
        if fwd_50_max > dem_cap:
            fwd_50_max = round(dem_cap, 1)
            fwd_50_vert = round(min(fwd_50_vert, fwd_50_max * 0.5), 1)
            cleaned_events: List[Dict[str, Any]] = []
            for ev in fwd_events:
                if ev["forward_50m_grade_pct"] <= dem_cap:
                    cleaned_events.append(ev)
                elif dem_cap >= cfg.forward_steep_threshold_pct:
                    ev_copy = dict(ev)
                    ev_copy["forward_50m_grade_pct"] = round(dem_cap, 1)
                    sign = -1.0 if ev["vert_change_50m_m"] < 0 else 1.0
                    ev_copy["vert_change_50m_m"] = round(
                        sign * min(abs(ev["vert_change_50m_m"]), dem_cap * 0.5), 1
                    )
                    ev_copy["severity"] = (
                        "断崖/绝壁风险" if dem_cap >= cfg.forward_cliff_threshold_pct else "前进极陡坡/急坎"
                    )
                    cleaned_events.append(ev_copy)
            fwd_events = cleaned_events
            gmax = min(gmax, fwd_50_max)
            g95 = min(g95, max(dem_along_max * 1.45, dem_along_max + 12.0))

    eff_fwd_max = max(fwd_50_max, dem_along_max * 0.9)
    cliff_count = sum(1 for e in fwd_events if e["severity"] == "断崖/绝壁风险")
    steep_count = len(fwd_events)
    fwd_score = min(
        10.0,
        (eff_fwd_max / 75.0) * 7.2
        + (fwd_50_vert / 35.0) * 1.6
        + min(1.8, cliff_count * 1.1 + steep_count * 0.25),
    )

    sustained_score = min(10.0, (g95 / 35.0) * 6.8 + (gmax / 68.0) * 3.2)

    osm_match = (osm_seg or {}).get("osm_match_ratio", 0.5)
    if dem_seg and dem_samples > 0:
        cs90 = dem_seg["dem_cross_p90_pct"]
        csmax = dem_seg["dem_cross_max_pct"]
        raw_cross = min(10.0, (cs90 / 60.0) * 5.5 + (csmax / 110.0) * 4.5)
        cross_score = raw_cross * (0.55 if osm_match >= 0.75 else 1.0)
        score = (
            cfg.forward_cliff_weight * fwd_score
            + cfg.along_sustained_weight * sustained_score
            + cfg.dem_cross_weight * cross_score
        )
        basis = (
            f"前进50m断崖({int(cfg.forward_cliff_weight*100)}%) + "
            f"沿线持续坡度({int(cfg.along_sustained_weight*100)}%) + "
            f"DEM侧坡辅助({int(cfg.dem_cross_weight*100)}%)"
        )
    else:
        w_sum = cfg.forward_cliff_weight + cfg.along_sustained_weight
        score = (cfg.forward_cliff_weight * fwd_score + cfg.along_sustained_weight * sustained_score) / w_sum
        basis = "仅GPX前进断崖 + 沿线坡度(无DEM)"

    osm_cliffs = (osm_seg or {}).get("nearby_cliffs", [])
    if osm_cliffs and eff_fwd_max >= 38.0:
        score += 0.6

    score = _clamp(score)
    has_hard_cliff = (cliff_count > 0) or (eff_fwd_max >= cfg.forward_cliff_threshold_pct)
    has_forward_cliff = has_hard_cliff or (
        len(osm_cliffs) > 0 and eff_fwd_max >= 40.0
    )
    return {
        "score": score,
        "badge": risk_badge(score),
        "basis": basis,
        "forward_50m_max_pct": fwd_50_max,
        "forward_50m_max_vert_m": fwd_50_vert,
        "dem_along_max_pct": dem_along_max,
        "forward_cliff_events": fwd_events,
        "osm_cliffs": osm_cliffs,
        "has_hard_cliff": has_hard_cliff,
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


def _bailout_isolation_score(
    bailout_km: Optional[float],
    match_ratio: Optional[float] = None,
) -> float:
    if bailout_km is None:
        raw = 2.0
    elif bailout_km <= 1.0:
        raw = 0.35 * bailout_km
    elif bailout_km <= 5.0:
        raw = 0.35 + 0.85 * ((bailout_km - 1.0) / 4.0)
    else:
        raw = min(2.2, 1.2 + 1.0 * ((bailout_km - 5.0) / 10.0))

    # Deep-mountain isolation is already surfaced in hard_alerts; avoid treating
    # well-matched OSM mountain trails as missing paths purely due to road distance.
    if match_ratio is not None and match_ratio >= 0.75:
        return round(raw * 0.45, 2)
    if match_ratio is not None and match_ratio >= 0.55:
        return round(raw * 0.70, 2)
    return round(raw, 2)


def _compute_recent_trace_discount(
    trace_seg: Optional[Dict[str, Any]],
    cfg: EngineConfig,
) -> Dict[str, Any]:
    """ONLY multiple (>=2) real human GPS traces <=3 years old covering >=35% lower risk."""
    if not trace_seg:
        return {"qualified": False, "discount": 0.0, "reason": "无真人历史GPS数据"}

    rec_cnt = trace_seg.get("recent_3y_trace_count", 0)
    rec_cov = trace_seg.get("recent_3y_coverage_ratio", 0.0)
    rec_cont = trace_seg.get("recent_3y_continuous_count", 0)
    latest_yr = trace_seg.get("latest_year")
    user_rec_cnt = int(trace_seg.get("user_recent_3y_trace_count", 0) or 0)
    user_latest_date = trace_seg.get("user_latest_date")

    if rec_cnt < cfg.osm_trace_min_recent_count or rec_cov < cfg.osm_trace_min_recent_coverage:
        if trace_seg.get("distinct_trace_count", 0) > 0 and rec_cnt < cfg.osm_trace_min_recent_count:
            reason = f"近3年仅 {rec_cnt} 条重合（不足{cfg.osm_trace_min_recent_count}条，旧于3年轨迹不降分）"
        elif trace_seg.get("has_anonymous_point_cloud"):
            reason = "仅匹配匿名无年份点云（无法确认≤3年，不降分）"
        else:
            reason = f"近3年重合不足（{rec_cnt}条 / {int(rec_cov*100)}%，不降分）"
        return {"qualified": False, "discount": 0.0, "reason": reason}

    count_factor = min(1.0, (rec_cnt - 1) / 4.0)
    cov_factor = min(1.0, rec_cov / 0.85)
    cont_bonus = 0.30 if rec_cont >= 1 else 0.0
    discount = round(
        min(
            cfg.osm_trace_max_hazard_discount,
            0.55 + 1.15 * (0.5 * count_factor + 0.5 * cov_factor) + cont_bonus,
        ),
        2,
    )
    user_note = f"，含用户实测{user_rec_cnt}条" if user_rec_cnt > 0 else ""
    return {
        "qualified": True,
        "discount": discount,
        "recent_count": rec_cnt,
        "recent_cov_pct": round(rec_cov * 100.0, 1),
        "recent_cont": rec_cont,
        "user_recent_count": user_rec_cnt,
        "user_latest_date": user_latest_date,
        "latest_year": latest_yr,
        "reason": f"近3年有 {rec_cnt} 条真人轨迹重合 {int(rec_cov*100)}%（连续通过{rec_cont}条{user_note}，最新{latest_yr}年），通险降 {discount} 分",
    }


def _format_trace_brief(
    trace_seg: Optional[Dict[str, Any]],
    discount_info: Optional[Dict[str, Any]] = None,
) -> str:
    if not trace_seg:
        return "未查询"
    cov = trace_seg.get("trace_coverage_pct", 0.0)
    cnt = trace_seg.get("distinct_trace_count", 0)
    rec_cnt = trace_seg.get("recent_3y_trace_count", 0)
    rec_cov = trace_seg.get("recent_3y_coverage_pct", 0.0)
    rec_cont = trace_seg.get("recent_3y_continuous_count", 0)
    user_rec_cnt = int(trace_seg.get("user_recent_3y_trace_count", 0) or 0)
    yr = trace_seg.get("latest_year")
    anon = trace_seg.get("has_anonymous_point_cloud", False)
    if cov <= 0.0:
        return "0%（OSM国内库稀疏，无点云≠没人走，不扣分）"
    if cnt == 0 and anon:
        return f"匿名GPS点云覆盖 {cov:.0f}%（无时间戳，无法确认≤3年，不降分）"
    yr_s = f"{yr}年" if yr else "无年份"
    user_s = f"，含用户实测{user_rec_cnt}条" if user_rec_cnt > 0 else ""
    disc_s = (
        f" → 触发降险 -{discount_info['discount']}"
        if (discount_info and discount_info.get("qualified"))
        else "（未达近3年多条重合降险门槛）"
    )
    return f"近3年 {rec_cnt}条重合 {rec_cov:.0f}%（连续{rec_cont}条{user_s}） / 历史共 {cnt}条覆盖 {cov:.0f}% · 最新{yr_s}{disc_s}"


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
        base = off * off_weight + _bailout_isolation_score(bailout, match)
        if bailout is None:
            reasons.append("检索框内无OSM可通车公路")
        elif bailout >= 5.0:
            reasons.append(f"深山孤立段（距最近公路 {bailout}km）")
        if waters >= 2:
            base += min(0.8, 0.25 * waters)
            reasons.append(f"邻近{waters}处水系")
        if osm_sparse and match < 0.50:
            base = max(base, 4.6)
            reasons.append("区域OSM底图稀疏（缺数据≠无路）")
    else:
        # OSM API failure is an unknown blind spot, not confirmed off-road wilderness;
        # keep below couple_trail_threshold (6.0) to prevent false coupled_danger alarms.
        base = 5.2
        match = None
        reasons.append("OSM不可用")

    trace_disc = _compute_recent_trace_discount(trace_seg, cfg)
    trace_tag = ""
    trace_brief = _format_trace_brief(trace_seg, trace_disc)
    if trace_disc["qualified"]:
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

    score_before_web = _clamp(base)
    web_tag = "无网页旁证"
    web_note_text = None
    web_record_fact = None
    web_condition_fact = None
    seasonal_warning_text = None
    if web_seg_note:
        strength = web_seg_note.get("corroboration", "none")
        latest_yr = web_seg_note.get("latest_year")
        is_route_wide = web_seg_note.get("scope") == "route_traversal"
        web_note_text = web_seg_note.get("note")
        web_record_fact = web_seg_note.get("record_fact")
        # Route-wide condition summaries (e.g. "4 passes, road at end") describe the whole route
        # and must NEVER be pasted into an individual segment's road-condition row.
        web_condition_fact = None if is_route_wide else web_seg_note.get("condition_fact")
        if not web_record_fact and strength in ("strong", "medium", "weak"):
            if isinstance(web_note_text, str) and web_note_text.strip():
                web_record_fact = web_note_text.strip()[:34]
            elif latest_yr and str(latest_yr).strip() not in ("", "—"):
                web_record_fact = f"{str(latest_yr).strip()}年有公开通行记录"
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
    elif match is None:
        ev_core = "L2-OSM暂不可用"
        verdict = "🟠 公开路网服务暂不可用，待核实"
    elif osm_sparse:
        ev_core = f"OSM稀疏({int((match or 0)*100)}%)"
        verdict = "🟠 底图稀疏，存在寻路不确定性"
    else:
        ev_core = f"L2-OSM低贴合({int((match or 0)*100)}%)"
        verdict = "🔴 脱离已知OSM路网，高概率野路"

    ev_parts = [p for p in [trace_tag, ev_core, web_tag] if p]
    return {
        "score": score,
        "score_before_web": score_before_web,
        "osm_match_ratio": match,
        "badge": risk_badge(score),
        "evidence_level": " + ".join(ev_parts),
        "verdict": verdict,
        "reasons": reasons,
        "web_note": web_note_text,
        "web_record_fact": web_record_fact,
        "web_condition_fact": web_condition_fact,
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
    """Primary Risk Axis: Pure inherent Route Hazard (固有通险度 = 路况 x 前进地形)."""
    t_score = trail["score"]
    g_score = terrain["score"]
    trace_disc = trail.get("trace_discount") or {"qualified": False, "discount": 0.0}
    osm_match = trail.get("osm_match_ratio")
    web_strength = trail.get("web_strength", "none")

    if t_score is None:
        return {
            "score": g_score,
            "raw_score_before_trace": g_score,
            "recent_trace_discount": 0.0,
            "l1_corroboration_discount": 0.0,
            "badge": risk_badge(g_score),
            "quadrant": "仅前进地形（Baseline无路况数据）",
            "coupled_danger": False,
        }

    has_steep_or_cliff = (
        bool(terrain.get("has_hard_cliff"))
        or bool(terrain.get("forward_cliff_events"))
        or bool(terrain.get("has_forward_cliff"))
    )
    high_trail = t_score >= cfg.couple_trail_threshold
    high_terrain = g_score >= cfg.couple_terrain_threshold or terrain["has_forward_cliff"]
    coupled = (
        t_score >= cfg.couple_trail_threshold
        and g_score >= cfg.couple_terrain_threshold
        and has_steep_or_cliff
    )

    # Hard redline (Section 5.3): L1 web evidence alone cannot clear coupled_danger without L3 GPS proof
    t_before_web = trail.get("score_before_web", t_score)
    if (
        not coupled
        and t_before_web is not None
        and t_before_web >= cfg.couple_trail_threshold
        and g_score >= cfg.couple_terrain_threshold
        and has_steep_or_cliff
        and not trace_disc.get("qualified")
    ):
        coupled = True

    if (
        coupled
        and trace_disc.get("qualified")
        and trace_disc.get("recent_count", 0) >= 3
        and trace_disc.get("recent_cov_pct", 0.0) >= 60.0
    ):
        coupled = False

    clear_osm = osm_match is not None and osm_match >= 0.75
    has_hard_cliff = bool(terrain.get("has_hard_cliff"))
    osm_non_negative = osm_match is not None and int(round(osm_match * 100)) >= 40
    if coupled:
        raw_hazard = _clamp(max(0.50 * t_score + 0.50 * g_score + 1.4, 8.4))
        quad = "🔴🔴 无路+前方陡崖·极危探索"
    elif high_trail and not high_terrain:
        raw_hazard = _clamp(0.68 * t_score + 0.32 * g_score)
        quad = "🟠 地形尚可·易迷野路"
    elif (not high_trail) and high_terrain:
        # On confirmed OSM paths (>=75% match), steepness indicates caution rather than missing-path high risk.
        if clear_osm:
            raw_hazard = _clamp(min(6.2, 0.45 * t_score + 0.55 * g_score))
        else:
            raw_hazard = _clamp(0.35 * t_score + 0.65 * g_score)
        if has_hard_cliff:
            quad = "🟠 有路但前方遇断崖/极陡坎"
        else:
            quad = "🟡 有路但坡陡·防滑护膝"
    else:
        raw_hazard = _clamp(0.55 * t_score + 0.45 * g_score)
        quad = "🟢 成熟顺行"

    # Evidence-Severity Coherence: when a segment is not coupled_danger and NEITHER
    # [路网] (>=40% public map match) nor [路况] (no >=65% hard cliff) is negative/red,
    # keep raw hazard within 🟡 (<=4.85) so yellow/green evidence never renders as red/orange-red.
    if not coupled and osm_non_negative and not has_hard_cliff:
        raw_hazard = min(raw_hazard, 4.85)

    disc = trace_disc["discount"] if trace_disc.get("qualified") else 0.0
    l1_disc = 0.0
    # Validated recent L1 traversal evidence lowers non-coupled hazard when L3 GPS discount did not trigger,
    # while never clearing coupled_danger and never pushing unmapped (<50% OSM) segments into green.
    if not coupled and disc == 0.0:
        if web_strength == "strong":
            l1_disc = 1.1 if clear_osm else (0.7 if (osm_match is not None and osm_match >= 0.50) else 0.4)
        elif web_strength == "medium":
            l1_disc = 0.55 if clear_osm else (0.35 if (osm_match is not None and osm_match >= 0.50) else 0.2)

    hazard = _clamp(raw_hazard - disc - l1_disc)
    if not coupled and l1_disc > 0 and (osm_match is None or osm_match < 0.50):
        hazard = max(hazard, 3.4)

    if disc > 0:
        quad = f"{quad}（近3年真人实证 -{disc}）"
    elif l1_disc > 0:
        quad = f"{quad}（近期公开记录旁证 -{l1_disc}）"

    return {
        "score": hazard,
        "raw_score_before_trace": raw_hazard,
        "recent_trace_discount": disc,
        "l1_corroboration_discount": l1_disc,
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
    elif hz["score"] >= 6.6:
        parts.append("前方陡峭且路网显著衰减，属高通险区段，请控速防滑、结伴推进并确认下撤口")
    elif tr["score"] is not None and tr["score"] >= 5.5:
        parts.append("路网贴合偏低，注意频繁核对离线轨迹防走偏")
    elif te["has_forward_cliff"]:
        parts.append("路网明确但前进方向有局部陡坎/崖壁，手脚并用防滑慢下")
    elif hz["score"] >= 5.0:
        parts.append("局部前方陡峭或路网偏弱，注意防滑与离线轨迹核对")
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


def _pick_anchor_label(
    start_km: float,
    end_km: float,
    nominatim_anchors: List[Dict[str, Any]],
    osm_pois: List[Dict[str, Any]],
) -> str:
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
    route_traversal = web_ev.get("route_traversal") if web_ev.get("valid") else None
    has_valid_rt = (
        isinstance(route_traversal, dict)
        and route_traversal.get("corroboration") not in (None, "none")
    )
    dem_by_seg = dem.get("by_segment", {}) if dem.get("valid") else {}
    osm_by_seg = osm.get("by_segment", {}) if osm.get("valid") else {}
    traces_by_seg = osm_traces.get("by_segment", {}) if osm_traces.get("valid") else {}
    nom_anchors = nominatim.get("anchors", []) if nominatim.get("valid") else []
    top_pois = osm.get("summary", {}).get("top_anchored_pois", []) if osm.get("valid") else []

    total_km = max(0.5, track["summary"]["total_km"])

    seg_efforts = [_segment_effort_km(seg, total_km) for seg in track["segments"]]
    total_effort = max(0.1, sum(seg_efforts))
    track_mean_intensity = total_effort / total_km

    seg_results = []
    for seg, eff_km in zip(track["segments"], seg_efforts):
        sidx = seg["seg_idx"]
        dem_seg = dem_by_seg.get(sidx) if sidx in dem_by_seg else dem_by_seg.get(str(sidx))
        osm_seg = osm_by_seg.get(sidx) if sidx in osm_by_seg else osm_by_seg.get(str(sidx))
        trace_seg = traces_by_seg.get(sidx) if sidx in traces_by_seg else traces_by_seg.get(str(sidx))

        matched_web = None
        best_ov = 0.0
        for _, wn in web_seg_notes.items():
            ov = min(wn.get("end_km", -1.0), seg["end_km"]) - max(wn.get("start_km", 1e9), seg["start_km"])
            if ov > best_ov + 1e-6:
                best_ov = ov
                matched_web = wn

        if has_valid_rt:
            if matched_web is None:
                matched_web = route_traversal
            elif (
                matched_web.get("corroboration") in (None, "none")
                and not matched_web.get("condition_fact")
                and not matched_web.get("note")
            ):
                matched_web = route_traversal

        terrain = _score_segment_terrain(seg, dem_seg, osm_seg, cfg)
        trail = _score_segment_trail(seg, osm_seg, osm_sparse, matched_web, cfg, trace_seg=trace_seg)
        route_hazard = _synthesize_route_hazard(trail, terrain, cfg)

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
        t_hazard = _clamp(max(t_hazard or 0.0, 8.0))

    t_phys_seg = tail_agg([s["relative_physical"]["abs_score"] for s in seg_results]) or 0.0
    tot_gain = track["summary"]["gain_smooth_m"]
    max_ele = track["summary"]["ele_max_m"]
    global_phys = _clamp(
        min(4.5, total_km / 12.0)
        + min(3.5, tot_gain / 750.0)
        + (min(2.0, (max_ele - 2800.0) / 600.0) if max_ele > 2800.0 else 0.0)
    )
    t_physical_abs = _clamp(0.5 * t_phys_seg + 0.5 * global_phys)

    hard_alerts = []
    for _, wn in web_seg_notes.items():
        if wn.get("corroboration") == "negative":
            hard_alerts.append(
                f"🚨 封山/管控 Warning（{wn.get('start_km')}–{wn.get('end_km')}km，仅作提醒，不计入地形分）：{wn.get('note')}"
            )
    if track["provenance"].get("has_trackpoint_timestamps") and track["provenance"].get("start_time_utc"):
        rec_month = int(track["provenance"]["start_time_utc"][5:7])
        if rec_month in (5, 6, 7, 8, 9) and max_ele >= 2800.0:
            hard_alerts.append(
                f"❄️ 季节路况差异 Warning（不计入地形分）：原轨迹录制于 {track['provenance']['start_time_utc'][:7]}（夏秋窗口）且最高海拔 {max_ele:.0f}m，若在冬春/降雪期前往，积雪、暗冰与失温风险将与原轨迹截然不同"
            )
    if osm.get("valid") and (osm.get("summary", {}).get("max_bailout_drivable_km") or 0) >= 8.0:
        hard_alerts.append(
            f"🚨 深山孤立 Warning：最远段距最近可通车公路 {osm['summary']['max_bailout_drivable_km']} km，无快速机动下撤条件"
        )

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
        prov_flags.append(
            f"{'✅' if mae <= 25 else '⚠️'} GPX海拔 vs Copernicus DEM 平均绝对误差 {mae}m（偏差 {dem['summary']['gpx_dem_ele_bias_m']}m）"
        )
    if prov["waypoint_count"] >= 5 and track.get("waypoints"):
        w_kms = [w["km"] for w in track["waypoints"]]
        prov_flags.append(
            f"🔍 原轨迹含 {prov['waypoint_count']} 个路标，密集分布在 {min(w_kms):.1f}–{max(w_kms):.1f}km（高概率为复杂路段/岔路提示）"
        )

    # View A (PRIMARY): Hazard-driven automatic risk-zone segmentation with flicker denoising
    _BADGE_RANK = {"🟢": 0, "🟡": 1, "🟠": 2, "🔴": 3, "🔴🔴": 4}
    zone_groups: List[Tuple[str, List[Dict[str, Any]]]] = []
    for s in seg_results:
        badge = s["primary_badge"]
        if zone_groups and zone_groups[-1][0] == badge:
            zone_groups[-1][1].append(s)
        else:
            zone_groups.append((badge, [s]))

    def _group_len_km(segs: List[Dict[str, Any]]) -> float:
        return round(segs[-1]["end_km"] - segs[0]["start_km"], 2)

    # 1. Absorb tiny head/tail slivers (< 0.6 km) unless they carry elevated/high risk
    if (
        len(zone_groups) > 1
        and _group_len_km(zone_groups[-1][1]) < 0.6
        and zone_groups[-1][0] not in ("🟠", "🔴", "🔴🔴")
        and not any(s["coupled_danger"] for s in zone_groups[-1][1])
    ):
        zone_groups[-2][1].extend(zone_groups[-1][1])
        zone_groups.pop()
    if (
        len(zone_groups) > 1
        and _group_len_km(zone_groups[0][1]) < 0.6
        and zone_groups[0][0] not in ("🟠", "🔴", "🔴🔴")
        and not any(s["coupled_danger"] for s in zone_groups[0][1])
    ):
        zone_groups[1] = (zone_groups[1][0], zone_groups[0][1] + zone_groups[1][1])
        zone_groups.pop(0)

    # 2. Iterative 1-unit sandwich flicker absorption (never swallows 🟠/🔴/🔴🔴 into lower risk)
    changed = True
    while changed and len(zone_groups) >= 3:
        changed = False
        for i in range(1, len(zone_groups) - 1):
            prev_badge, prev_segs = zone_groups[i - 1]
            cur_badge, cur_segs = zone_groups[i]
            next_badge, next_segs = zone_groups[i + 1]
            if prev_badge != next_badge or len(cur_segs) > 1:
                continue
            r_cur = _BADGE_RANK.get(cur_badge, 1)
            r_nb = _BADGE_RANK.get(prev_badge, 1)
            s0 = cur_segs[0]
            absorb_dip = r_cur < r_nb
            absorb_mild_bump = (
                prev_badge == "🟢"
                and cur_badge == "🟡"
                and s0["route_hazard"]["score"] < 4.1
                and (s0["trail"].get("osm_match_ratio") is None or s0["trail"]["osm_match_ratio"] >= 0.70)
                and not s0["terrain"]["forward_cliff_events"]
            )
            if absorb_dip or absorb_mild_bump:
                zone_groups[i - 1 : i + 2] = [(prev_badge, prev_segs + cur_segs + next_segs)]
                changed = True
                break

    risk_zone_cards: List[Dict[str, Any]] = []
    for zone_id, (badge, segs_slice) in enumerate(zone_groups, start=1):
        first_s = segs_slice[0]
        last_s = segs_slice[-1]
        start_km = first_s["start_km"]
        end_km = last_s["end_km"]
        length_km = round(end_km - start_km, 2)
        coupled_flag = any(s["coupled_danger"] for s in segs_slice)
        max_hz = max(s["route_hazard"]["score"] for s in segs_slice)

        osm_vals = [
            (s["osm"] or {}).get("osm_match_ratio")
            for s in segs_slice
            if (s["osm"] or {}).get("osm_match_ratio") is not None
        ]
        bail_vals = [
            (s["osm"] or {}).get("bailout_drivable_max_km")
            for s in segs_slice
            if (s["osm"] or {}).get("bailout_drivable_max_km") is not None
        ]
        trace_yrs = [
            (s.get("osm_trace") or {}).get("latest_year")
            for s in segs_slice
            if (s.get("osm_trace") or {}).get("latest_year") is not None
        ]

        cliff_events: List[Dict[str, Any]] = []
        osm_cliffs: List[Dict[str, Any]] = []
        waypoints: List[str] = []
        quadrants: List[str] = []
        seasonal_warnings: List[str] = []
        web_notes: List[str] = []
        web_record_facts: List[str] = []
        web_condition_facts: List[str] = []
        web_strengths: List[str] = []

        for s in segs_slice:
            cliff_events.extend(s["terrain"]["forward_cliff_events"])
            osm_cliffs.extend(s["terrain"]["osm_cliffs"])
            waypoints.extend(s["waypoints"])
            if s["route_hazard"]["quadrant"] not in quadrants:
                quadrants.append(s["route_hazard"]["quadrant"])
            if s["trail"].get("seasonal_warning") and s["trail"]["seasonal_warning"] not in seasonal_warnings:
                seasonal_warnings.append(s["trail"]["seasonal_warning"])
            if (
                s["trail"].get("web_note")
                and s["trail"].get("web_strength") != "negative"
                and s["trail"]["web_note"] not in web_notes
            ):
                web_notes.append(s["trail"]["web_note"])
            if s["trail"].get("web_record_fact") and s["trail"]["web_record_fact"] not in web_record_facts:
                web_record_facts.append(s["trail"]["web_record_fact"])
            if s["trail"].get("web_condition_fact") and s["trail"]["web_condition_fact"] not in web_condition_facts:
                web_condition_facts.append(s["trail"]["web_condition_fact"])
            if s["trail"].get("web_strength") and s["trail"]["web_strength"] not in web_strengths:
                web_strengths.append(s["trail"]["web_strength"])

        osm_len = sum(s["length_km"] for s in segs_slice if s.get("osm") is not None)
        drivable_ratio = (
            round(
                sum(float((s["osm"] or {}).get("drivable_ratio") or 0.0) * s["length_km"] for s in segs_slice if s.get("osm") is not None)
                / max(0.1, osm_len),
                3,
            )
            if osm_len > 0
            else 0.0
        )
        dirt_track_ratio = (
            round(
                sum(float((s["osm"] or {}).get("dirt_track_ratio") or 0.0) * s["length_km"] for s in segs_slice if s.get("osm") is not None)
                / max(0.1, osm_len),
                3,
            )
            if osm_len > 0
            else 0.0
        )
        foot_trail_ratio = (
            round(
                sum(float((s["osm"] or {}).get("foot_trail_ratio") or 0.0) * s["length_km"] for s in segs_slice if s.get("osm") is not None)
                / max(0.1, osm_len),
                3,
            )
            if osm_len > 0
            else 0.0
        )
        waterway_near_count = sum(
            int((s.get("osm") or {}).get("waterway_near_count") or 0) for s in segs_slice
        )

        risk_zone_cards.append({
            "zone_id": zone_id,
            "start_km": start_km,
            "end_km": end_km,
            "length_km": length_km,
            "badge": badge,
            "risk_level": risk_level_name(max_hz, coupled=coupled_flag),
            "coupled_danger": coupled_flag,
            "gain_m": sum(s["gain_smooth_m"] for s in segs_slice),
            "loss_m": sum(s["loss_smooth_m"] for s in segs_slice),
            "effort_km": sum(s["relative_physical"]["effort_km"] for s in segs_slice),
            "max_seg_rel_ratio": max(s["relative_physical"]["ratio"] for s in segs_slice),
            "max_hazard": max_hz,
            "max_fwd_grade": max(s["terrain"]["forward_50m_max_pct"] for s in segs_slice),
            "max_cross": max((s["dem"] or {}).get("dem_cross_max_pct", 0.0) for s in segs_slice),
            "min_osm_match": min(osm_vals) if osm_vals else None,
            "drivable_ratio": drivable_ratio,
            "dirt_track_ratio": dirt_track_ratio,
            "foot_trail_ratio": foot_trail_ratio,
            "waterway_near_count": waterway_near_count,
            "trace_cov_weighted": sum(
                (s.get("osm_trace") or {}).get("trace_coverage_ratio", 0.0) * s["length_km"]
                for s in segs_slice
            ),
            "recent_3y_cov_weighted": sum(
                (s.get("osm_trace") or {}).get("recent_3y_coverage_ratio", 0.0) * s["length_km"]
                for s in segs_slice
            ),
            "max_trace_distinct": max((s.get("osm_trace") or {}).get("distinct_trace_count", 0) for s in segs_slice),
            "max_recent_3y_distinct": max((s.get("osm_trace") or {}).get("recent_3y_trace_count", 0) for s in segs_slice),
            "max_user_distinct": max((s.get("osm_trace") or {}).get("user_distinct_trace_count", 0) for s in segs_slice),
            "max_user_recent_3y_distinct": max((s.get("osm_trace") or {}).get("user_recent_3y_trace_count", 0) for s in segs_slice),
            "user_latest_date": max(
                (
                    (s.get("osm_trace") or {}).get("user_latest_date")
                    for s in segs_slice
                    if (s.get("osm_trace") or {}).get("user_latest_date")
                ),
                default=None,
            ),
            "max_recent_3y_cont": max((s.get("osm_trace") or {}).get("recent_3y_continuous_count", 0) for s in segs_slice),
            "max_trace_discount": max(s["route_hazard"].get("recent_trace_discount", 0.0) for s in segs_slice),
            "max_l1_discount": max(s["route_hazard"].get("l1_corroboration_discount", 0.0) for s in segs_slice),
            "max_trace_cont": max((s.get("osm_trace") or {}).get("continuous_pass_count", 0) for s in segs_slice),
            "trace_latest_year": max(trace_yrs) if trace_yrs else None,
            "has_anon_cloud": any(bool((s.get("osm_trace") or {}).get("has_anonymous_point_cloud")) for s in segs_slice),
            "max_bailout_km": max(bail_vals) if bail_vals else None,
            "cliff_events": cliff_events,
            "osm_cliffs": osm_cliffs,
            "has_hard_cliff": any(bool(s["terrain"].get("has_hard_cliff")) for s in segs_slice),
            "waypoints": waypoints,
            "quadrants": quadrants,
            "seasonal_warnings": seasonal_warnings,
            "web_notes": web_notes,
            "web_record_facts": web_record_facts,
            "web_condition_facts": web_condition_facts,
            "web_strengths": web_strengths,
            "segment_indices": [s["seg_idx"] for s in segs_slice],
        })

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
        z["osm_traces_valid"] = bool(osm_traces.get("valid"))
        z["osm_traces_service_unavailable"] = bool(
            (osm_traces.get("summary") or {}).get("osm_service_unavailable")
            or (osm_traces.get("summary") or {}).get("service_unavailable")
        )
        z["trace_summary_text"] = (
            _format_trace_brief(
                {
                    "trace_coverage_pct": z_cov_pct,
                    "distinct_trace_count": z["max_trace_distinct"],
                    "recent_3y_trace_count": z["max_recent_3y_distinct"],
                    "recent_3y_coverage_pct": z_rec_cov_pct,
                    "recent_3y_continuous_count": z["max_recent_3y_cont"],
                    "user_recent_3y_trace_count": z.get("max_user_recent_3y_distinct", 0),
                    "continuous_pass_count": z["max_trace_cont"],
                    "latest_year": z["trace_latest_year"],
                    "has_anonymous_point_cloud": z.get("has_anon_cloud", False),
                },
                discount_info=z_disc_info,
            )
            if osm_traces.get("valid")
            else (
                "公开轨迹服务暂不可用（未核验）"
                if z["osm_traces_service_unavailable"]
                else "未查询"
            )
        )
        z_intensity = z["effort_km"] / max(0.2, z["length_km"])
        z_rel_ratio = round(z_intensity / max(1e-6, track_mean_intensity), 2)
        z_share_pct = round(100.0 * z["effort_km"] / total_effort, 1)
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
            "advisory_text": f"{rp_z['emoji']} {rp_z['tier']}（强度 {z_rel_ratio}× 全程均值，占全程体能 {z_share_pct}%{peak_note}）：{rp_z['short_tip']}",
        }

        deep_wild = z["max_bailout_km"] is not None and z["max_bailout_km"] >= 8.0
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
            z["headline"] = "低中通险进阶段（路网清晰，但前方有局部陡坎/崖壁）" + (
                " · 深山远离公路" if deep_wild else ""
            )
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

    km5_cards = []
    for s in seg_results:
        km5_cards.append({
            "card_id": s["seg_idx"] + 1,
            "label": s["label"],
            "start_km": s["start_km"],
            "end_km": s["end_km"],
            "anchor_title": s["anchor_title"],
            "badge": s["primary_badge"],
            "risk_level": s["risk_level"],
            "coupled_danger": s["coupled_danger"],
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
            "web_note": s["trail"].get("web_note"),
            "web_strength": s["trail"].get("web_strength"),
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
            "overall_risk": t_hazard,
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
        "osm_traces_valid": bool(osm_traces.get("valid")),
        "osm_traces_summary": (
            osm_traces.get("summary", {})
            if osm_traces.get("valid")
            else dict(osm_traces.get("summary") or {})
        ),
        "nominatim_anchors": nom_anchors,
        "web_evidence": web_ev if web_ev.get("valid") else {},
    }


def render_report_md(
    track: Dict[str, Any],
    eval_res: Dict[str, Any],
    baseline_res: Optional[Dict[str, Any]] = None,
) -> str:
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

    lines.append("## 二、首要交付｜视图 A：按通险风险切割（哪里放心走 · 哪里要命 · 体能预警）")
    lines.append("")
    lines.append(f"严格按**通险度**将整条路线切割为 **{len(eval_res['risk_zone_cards'])} 个独立区段**：")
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
        osm_match_str = (
            f"{int(z['min_osm_match']*100)}%"
            if z.get("min_osm_match") is not None
            else "暂不可用"
        )
        lines.append(
            f"- **空间硬数据**：爬升 `↑{z['gain_m']}m` 下降 `↓{z['loss_m']}m` | 前进50m最大坡 `{z['max_fwd_grade']}%` | 最低OSM贴合 `{osm_match_str}` | 最远下撤公路 `{bail_str}`"
        )
        if z["cliff_events"] or z["osm_cliffs"]:
            ev_strs = [
                f"`{e['km']}km` {e['direction']} `{e['forward_50m_grade_pct']}%`（50m高差 {e['vert_change_50m_m']:+.1f}m，{e['severity']}）"
                for e in sorted(z["cliff_events"], key=lambda x: -x["forward_50m_grade_pct"])[:4]
            ]
            if z["osm_cliffs"]:
                ev_strs.append(
                    "OSM临近崖壁："
                    + "、".join(f"{c['name']}({c['km']}km,距{c['dist_m']}m)" for c in z["osm_cliffs"][:3])
                )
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

    if baseline_res is not None:
        bsc = baseline_res["scores"]
        lines.append("## 五、Baseline (纯GPX) vs Candidate (通险主轴v7) 对比")
        lines.append("")
        lines.append("| 指标 | Baseline (纯GPX) | Candidate (通险主轴v7) |")
        lines.append("|---|---:|---:|")
        lines.append(f"| 主风险：通险度 | {bsc['primary_hazard_risk']} | {sc['primary_hazard_risk']} {sc['primary_hazard_badge']} |")
        lines.append(f"| 体能参考（单列） | {bsc['physical_reference_score']} | {sc['physical_reference_score']} |")
        lines.append("")

    return "\n".join(lines)
