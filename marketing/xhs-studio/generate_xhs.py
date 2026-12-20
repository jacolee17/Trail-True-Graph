#!/usr/bin/env python3
"""Generate self-contained 3:5 (1536x2560) Xiaohongshu card packages for 「有路么」.

Usage:
  # Generate a full Xiaohongshu post package from any GPX or KML file:
  python3 marketing/xhs-studio/generate_xhs.py --track tests/狐狸峪大环-徒步强国.kml

  # Optionally supply an analyzed Trail-True-Graph report JSON for verified evidence:
  python3 marketing/xhs-studio/generate_xhs.py --track route.gpx --report-json report.json \
      --title "麻田岭—东甸子梁" --region "河北 · 蔚县" --issue "EP.01"

  # Rebuild the default multi-route studio HTML as a 100% single-file self-contained page:
  python3 marketing/xhs-studio/generate_xhs.py --bundle-default
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import math
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageEnhance

STUDIO_DIR = Path(__file__).resolve().parent
REPO_ROOT = STUDIO_DIR.parent.parent
SERVER_DIR = REPO_ROOT / "server"
TEMPLATE_PATH = STUDIO_DIR / "template.html"
ICON_PATH = STUDIO_DIR / "assets" / "youlume-icon-light.png"
DEFAULT_DATA_JS = STUDIO_DIR / "data.js"
DEFAULT_INDEX_HTML = STUDIO_DIR / "index.html"
DEFAULT_TILE_CACHE = STUDIO_DIR / ".tile_cache"

if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from route_engine import analyze_route, parse_route_geometry  # noqa: E402

TILE_SIZE = 256
CANVAS_W = 384
CANVAS_H = 640
MAP_EXPORT_W = 1152  # 3x logical width for crisp 1536x2560 cover base
MAP_EXPORT_H = 1920
MAX_SLIDES = 18
MAX_REPORT_SLIDES = MAX_SLIDES - 2
EVIDENCE_ORDER = ["记录", "地形", "路况"]
TONE_SEVERITY = {"extreme": 4, "critical": 3, "uncertain": 2, "caution": 1, "safe": 0, "unknown": 1}
TONE_LEVEL = {
    "extreme": "最高风险",
    "critical": "高风险",
    "uncertain": "高风险",
    "caution": "中风险",
    "safe": "低风险",
}


# ---------------------------------------------------------------------------
# Web Mercator helpers
# ---------------------------------------------------------------------------

def lon_to_world_px(lon: float, zoom: int) -> float:
    return (lon + 180.0) / 360.0 * (TILE_SIZE * (2 ** zoom))


def lat_to_world_px(lat: float, zoom: int) -> float:
    lat_rad = math.radians(max(-85.0511, min(85.0511, lat)))
    return (1.0 - math.log(math.tan(lat_rad) + 1.0 / math.cos(lat_rad)) / math.pi) / 2.0 * (TILE_SIZE * (2 ** zoom))


def meters_per_px(lat: float, zoom: int) -> float:
    return 156543.03392 * math.cos(math.radians(lat)) / (2 ** zoom)


def pick_zoom_and_crop(
    points: Sequence[Tuple[float, float, float]],
    fit_w: float = 282.0,
    fit_h: float = 182.0,
    center_y: float = 288.0,
) -> Tuple[int, float, float, float, float]:
    """Select the highest OpenTopoMap zoom that fits the track cleanly in [197..379] Y."""
    lats = [p[0] for p in points]
    lons = [p[1] for p in points]
    min_lat, max_lat = min(lats), max(lats)
    min_lon, max_lon = min(lons), max(lons)

    chosen_z = 11
    for z in range(15, 7, -1):
        span_x = abs(lon_to_world_px(max_lon, z) - lon_to_world_px(min_lon, z))
        span_y = abs(lat_to_world_px(min_lat, z) - lat_to_world_px(max_lat, z))
        # Map is scaled to logical 384x640, so check projected px in tile space
        scale = MAP_EXPORT_W / CANVAS_W  # 3.0
        if span_x <= fit_w * scale * 1.05 and span_y <= fit_h * scale * 1.05:
            chosen_z = z
            break

    wx0, wx1 = lon_to_world_px(min_lon, chosen_z), lon_to_world_px(max_lon, chosen_z)
    wy0, wy1 = lat_to_world_px(max_lat, chosen_z), lat_to_world_px(min_lat, chosen_z)
    span_x = max(1.0, wx1 - wx0)
    span_y = max(1.0, wy1 - wy0)

    # Compute exact logical-to-world-px scale factor so track fills fit_w x fit_h comfortably
    logical_scale = min(fit_w / span_x, fit_h / span_y)
    # Clamp slight zoom distortion so map stays sharp (0.3..1.4 of native 3x tile px)
    export_scale = max(1.0, min(3.2, logical_scale * (MAP_EXPORT_W / CANVAS_W)))
    logical_scale = export_scale / (MAP_EXPORT_W / CANVAS_W)

    cx_world = (wx0 + wx1) / 2.0
    cy_world = (wy0 + wy1) / 2.0
    # Crop box in world px (matches 384x640 aspect ratio)
    crop_w = CANVAS_W / logical_scale
    crop_h = CANVAS_H / logical_scale
    crop_left = cx_world - crop_w / 2.0
    crop_top = cy_world - (center_y / CANVAS_H) * crop_h
    return chosen_z, crop_left, crop_top, crop_w, crop_h


def fetch_tile(zoom: int, tx: int, ty: int, cache_dir: Path) -> Optional[Image.Image]:
    cache_dir.mkdir(parents=True, exist_ok=True)
    hosts = ["a", "b", "c"]
    candidates = [
        ("otm", f"https://{hosts[(tx + ty) % 3]}.tile.opentopomap.org/{zoom}/{tx}/{ty}.png"),
        ("arcgis", f"https://server.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile/{zoom}/{ty}/{tx}"),
    ]
    for prefix, url in candidates:
        cached = cache_dir / f"{prefix}_{zoom}_{tx}_{ty}.tile"
        legacy = cache_dir / f"otm_{zoom}_{tx}_{ty}.png" if prefix == "otm" else None
        if legacy and legacy.exists() and legacy.stat().st_size > 200:
            return Image.open(legacy).convert("RGB")
        if cached.exists() and cached.stat().st_size > 200:
            return Image.open(cached).convert("RGB")
        req = urllib.request.Request(url, headers={"User-Agent": "TrailTrueGraph-XHS-Studio/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = resp.read()
            if len(data) < 200:
                continue
            cached.write_bytes(data)
            return Image.open(io.BytesIO(data)).convert("RGB")
        except (urllib.error.URLError, TimeoutError, OSError):
            continue
    return None


def build_offline_base() -> Image.Image:
    """Fallback clean mineral topo-grid background when tile server is unreachable."""
    img = Image.new("RGB", (MAP_EXPORT_W, MAP_EXPORT_H), (239, 243, 237))
    draw = ImageDraw.Draw(img)
    for x in range(0, MAP_EXPORT_W, 96):
        draw.line([(x, 0), (x, MAP_EXPORT_H)], fill=(224, 231, 224), width=1)
    for y in range(0, MAP_EXPORT_H, 96):
        draw.line([(0, y), (MAP_EXPORT_W, y)], fill=(224, 231, 224), width=1)
    for i in range(1, 7):
        pad = i * 85
        draw.ellipse(
            [180 - pad // 2, 420 + i * 28, MAP_EXPORT_W - 180 + pad // 2, 1280 + i * 18],
            outline=(215, 225, 216),
            width=2,
        )
    return img


def build_faded_map_and_track(
    points: Sequence[Tuple[float, float, float]],
    cache_dir: Path,
    offline_map: bool = False,
    veil_alpha: float = 0.48,
) -> Tuple[str, List[List[float]], Dict]:
    """Fetch/stitch faded light OpenTopoMap base and project track into 384x640 logical space."""
    zoom, crop_left, crop_top, crop_w, crop_h = pick_zoom_and_crop(points)
    max_tile = (2 ** zoom) - 1
    tx0 = max(0, int(math.floor(crop_left / TILE_SIZE)))
    tx1 = min(max_tile, int(math.floor((crop_left + crop_w) / TILE_SIZE)))
    ty0 = max(0, int(math.floor(crop_top / TILE_SIZE)))
    ty1 = min(max_tile, int(math.floor((crop_top + crop_h) / TILE_SIZE)))

    if offline_map:
        base_img = build_offline_base()
    else:
        mosaic = Image.new("RGB", ((tx1 - tx0 + 1) * TILE_SIZE, (ty1 - ty0 + 1) * TILE_SIZE), (243, 245, 241))
        ok_tiles = 0
        for tx in range(tx0, tx1 + 1):
            for ty in range(ty0, ty1 + 1):
                tile = fetch_tile(zoom, tx, ty, cache_dir)
                if tile is not None:
                    mosaic.paste(tile, ((tx - tx0) * TILE_SIZE, (ty - ty0) * TILE_SIZE))
                    ok_tiles += 1
        if ok_tiles == 0:
            base_img = build_offline_base()
        else:
            local_box = (
                int(round(crop_left - tx0 * TILE_SIZE)),
                int(round(crop_top - ty0 * TILE_SIZE)),
                int(round(crop_left + crop_w - tx0 * TILE_SIZE)),
                int(round(crop_top + crop_h - ty0 * TILE_SIZE)),
            )
            cropped = mosaic.crop(local_box).resize((MAP_EXPORT_W, MAP_EXPORT_H), Image.Resampling.LANCZOS)
            # Desaturate + brighten + soft #f3f5f1 mineral veil to match mini-program aesthetic
            soft = ImageEnhance.Color(cropped).enhance(0.42)
            soft = ImageEnhance.Contrast(soft).enhance(0.88)
            soft = ImageEnhance.Brightness(soft).enhance(1.03)
            veil = Image.new("RGB", (MAP_EXPORT_W, MAP_EXPORT_H), (243, 245, 241))
            base_img = Image.blend(soft, veil, veil_alpha)

    # Encode faded map as JPEG data URI for compact offline single-file HTML
    buf = io.BytesIO()
    base_img.save(buf, format="JPEG", quality=86, optimize=True)
    map_uri = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

    # Downsample real track cleanly (≤ 180 points) preserving exact shape & distance
    step = max(1, len(points) // 160)
    sampled = list(points[::step])
    if sampled[-1] != points[-1]:
        sampled.append(points[-1])

    real_track: List[List[float]] = []
    for lat, lon, km in sampled:
        lx = (lon_to_world_px(lon, zoom) - crop_left) / crop_w * CANVAS_W
        ly = (lat_to_world_px(lat, zoom) - crop_top) / crop_h * CANVAS_H
        real_track.append([round(lx, 1), round(ly, 1), round(km, 2)])

    center_lat = sum(p[0] for p in points) / len(points)
    center_lon = sum(p[1] for p in points) / len(points)
    logical_m_per_px = meters_per_px(center_lat, zoom) * (crop_w / CANVAS_W)
    for nice_km in [0.5, 1, 2, 5, 10, 20]:
        px = (nice_km * 1000.0) / logical_m_per_px
        if 28 <= px <= 88:
            scale_label = f"{nice_km:g} km"
            scale_px = round(px, 1)
            break
    else:
        scale_label = "2 km"
        scale_px = 42.0

    map_meta = {
        "scalePx": scale_px,
        "scaleLabel": scale_label,
        "centerLat": round(center_lat, 4),
        "centerLon": round(center_lon, 4),
        "gpxKm": round(points[-1][2], 1),
    }
    return map_uri, real_track, map_meta


def choose_danger_callout(
    real_track: Sequence[Sequence[float]],
    danger_pin_km: float,
    range_label: str,
    desc_label: str,
) -> Dict:
    """Auto-pick a zero-overlap 2-line callout box closest to the hotspot segment."""
    dp = min(real_track, key=lambda p: abs(p[2] - danger_pin_km))
    dx, dy = float(dp[0]), float(dp[1])
    w, h = 104, 40

    # Fast 12px-step 2D grid scan inside safe map zone (x∈[21,363], y∈[178,398], avoiding header & brand pill)
    best_score = -1e9
    best_box = {"x": 21, "y": 182, "w": w, "h": h}
    for by in range(178, 399 - h, 12):
        for bx in range(21, 364 - w, 12):
            # Avoid bottom-right brand pill (x>=186, y>=402) and keep small clearance from start/end
            if bx + w > 186 and by + h > 394:
                continue
            min_d = 1e9
            for p in real_track:
                qx = max(bx, min(bx + w, p[0]))
                qy = max(by, min(by + h, p[1]))
                d = math.hypot(p[0] - qx, p[1] - qy)
                if d < min_d:
                    min_d = d
            if min_d < 12.0:
                continue
            dist_hot = math.hypot((bx + w / 2) - dx, (by + h / 2) - dy)
            score = min(min_d, 18.0) * 3.0 - dist_hot
            if score > best_score:
                best_score = score
                best_box = {"x": bx, "y": by, "w": w, "h": h}

    # Connect nearest point on box edge to hotspot halo edge (r=14)
    bx, by, bw, bh = best_box["x"], best_box["y"], best_box["w"], best_box["h"]
    lx2 = max(bx, min(bx + bw, dx))
    ly2 = max(by, min(by + bh, dy))
    vx, vy = lx2 - dx, ly2 - dy
    vlen = max(1.0, math.hypot(vx, vy))
    lx1 = dx + (vx / vlen) * 14.0
    ly1 = dy + (vy / vlen) * 14.0
    return {
        "dx": round(dx, 1),
        "dy": round(dy, 1),
        "box": best_box,
        "range": range_label,
        "desc": desc_label,
        "lx1": round(lx1, 1),
        "ly1": round(ly1, 1),
        "lx2": round(lx2, 1),
        "ly2": round(ly2, 1),
    }


# ---------------------------------------------------------------------------
# Report conversion (deterministic GPX/KML or optional Trail-True-Graph JSON)
# ---------------------------------------------------------------------------

def grade_pct_to_deg(pct: float) -> int:
    return round(math.degrees(math.atan(max(0.0, float(pct)) / 100.0)))


def classify_terrain_tone(max_slope_pct: float, ascent_m: int, descent_m: int, cont30_m: int) -> str:
    if max_slope_pct >= 58 or cont30_m >= 250:
        return "extreme"
    if max_slope_pct >= 42 or ascent_m >= 450 or descent_m >= 450:
        return "critical"
    if max_slope_pct >= 28 or ascent_m >= 280 or descent_m >= 280:
        return "caution"
    return "safe"


def normalize_evidence_rows(rows: List[Dict]) -> List[Dict]:
    """Enforce strictly ['记录', '地形', '路况'] order & labels."""
    by_cat: Dict[str, Dict] = {}
    for ev in rows:
        cat = ev.get("cat") or "记录"
        if cat in {"路网", "体能"}:
            cat = "路况"
        if cat not in EVIDENCE_ORDER:
            cat = "记录"
        if cat not in by_cat:
            by_cat[cat] = {
                "type": ev.get("type", "indirect"),
                "cat": cat,
                "summary": str(ev.get("summary", "")).strip(),
            }
    return [by_cat[c] for c in EVIDENCE_ORDER if c in by_cat]


def build_route_from_inputs(
    track_path: Path,
    report_json_path: Optional[Path] = None,
    title_override: Optional[str] = None,
    region_override: Optional[str] = None,
    issue_override: Optional[str] = None,
    verdict_override: Optional[str] = None,
    cache_dir: Path = DEFAULT_TILE_CACHE,
    offline_map: bool = False,
) -> Dict:
    content = track_path.read_text(encoding="utf-8", errors="replace")
    raw_geom = parse_route_geometry(content, track_path.name)
    if len(raw_geom) < 2:
        raise ValueError(f"轨迹有效坐标点不足：{track_path}")

    # Build cumulative distance (lat, lon, km) list from repo's normalized geometry
    track_latlon_km: List[Tuple[float, float, float]] = [
        (pt.latitude, pt.longitude, pt.cumulative_distance_m / 1000.0) for pt in raw_geom
    ]

    if report_json_path and report_json_path.exists():
        report = json.loads(report_json_path.read_text(encoding="utf-8"))
        has_verified_report = True
    else:
        report, _ = analyze_route(content, track_path.name)
        has_verified_report = False

    mr = report.get("miniapp_report") if isinstance(report.get("miniapp_report"), dict) else None
    r_info = report.get("route", {})
    t_sum = report.get("terrain_summary", {})
    distance_km = float((mr or {}).get("distanceKm") or r_info.get("distance_km") or track_latlon_km[-1][2])
    ascent_m = int(round((mr or {}).get("ascentM") or r_info.get("ascent_m") or t_sum.get("ascent_m") or 0))
    descent_m = int(round((mr or {}).get("descentM") or r_info.get("descent_m") or t_sum.get("descent_m") or 0))
    max_slope_pct = float(
        t_sum.get("forward_50m_max_percent")
        or t_sum.get("grade_max_percent")
        or t_sum.get("max_slope_percent")
        or 0.0
    )
    max_slope_deg = grade_pct_to_deg(max_slope_pct)

    raw_name = ((mr or {}).get("routeName") or r_info.get("name") or track_path.stem).strip()
    clean_title = (title_override or re.sub(r"\.(gpx|kml)$", "", raw_name, flags=re.I)).strip()
    # Keep cover title compact if derived from filename
    if not title_override and len(clean_title) > 14:
        clean_title = re.sub(r"[-_]?20\d{6,}", "", clean_title).strip(" -_")[:14]

    # Build profile [[km, elev_m], ...]
    profile_pts = []
    for p in (report.get("profile", {}).get("points") or []):
        d_m = p.get("distance_m")
        elev = p.get("elevation_m")
        if d_m is not None and elev is not None:
            profile_pts.append([round(float(d_m) / 1000.0, 2), round(float(elev), 1)])
    if not profile_pts and mr and isinstance(mr.get("profilePoints"), list):
        for p in mr["profilePoints"]:
            if p.get("distanceKm") is not None and p.get("elevationM") is not None:
                profile_pts.append([round(float(p["distanceKm"]), 2), round(float(p["elevationM"]), 1)])
    if not profile_pts:
        profile_pts = [[round(km, 2), 0.0] for _, _, km in track_latlon_km[:: max(1, len(track_latlon_km) // 80)]]

    def visual_len_cn(txt: str) -> float:
        units = 0.0
        for ch in str(txt or ""):
            code = ord(ch)
            if (0x3000 <= code <= 0x9FFF) or (0xF900 <= code <= 0xFAFF) or (0xFF00 <= code <= 0xFFEF):
                units += 1.0
            elif ch.isspace():
                units += 0.32
            else:
                units += 0.56
        return units

    def clip_cn(txt: str, max_units: float) -> str:
        s = re.sub(r"\s+", " ", str(txt or "")).strip()
        if visual_len_cn(s) <= max_units:
            return s
        acc = 0.0
        cut_idx = len(s)
        for i, ch in enumerate(s):
            code = ord(ch)
            w = 1.0 if ((0x3000 <= code <= 0x9FFF) or (0xF900 <= code <= 0xFAFF) or (0xFF00 <= code <= 0xFFEF)) else (0.32 if ch.isspace() else 0.56)
            if acc + w > max_units:
                cut_idx = i
                break
            acc += w
        cut = s[:cut_idx]
        for op, cl in (("（", "）"), ("(", ")")):
            if cut.count(op) > cut.count(cl):
                pos = cut.rfind(op)
                if pos > 0 and visual_len_cn(cut[:pos]) >= max_units * 0.72:
                    cut = cut[:pos].rstrip("，,；;、 ")
        idx = max(cut.rfind("；"), cut.rfind("。"), cut.rfind("，"))
        if idx > 0 and visual_len_cn(cut[:idx]) >= max_units * 0.75:
            return cut[:idx] + "。"
        cleaned = cut.rstrip("，,；;、 ")
        return cleaned + ("…" if len(cleaned) < len(s) else "")

    def clean_ev(txt: str) -> str:
        s = re.sub(r"^[🟢🟡🟠🔴⚠️🔺🔼🔽]+\s*", "", str(txt or ""))
        s = re.sub(r"^(?:真人历史\s*GPS（L3）：|L1\s*公开旁证：|前进方向陡坎/崖壁：)\s*", "", s)
        return re.sub(r"\s+", " ", s).strip()

    segments_out: List[Dict] = []
    mr_segs = (mr or {}).get("riskSegments") if isinstance((mr or {}).get("riskSegments"), list) else []
    if has_verified_report and mr_segs:
        for seg in mr_segs:
            s_km = float(seg.get("startKm", 0.0))
            e_km = float(seg.get("endKm", min(distance_km, s_km + 5.0)))
            seg_asc = int(round(seg.get("ascentM") or 0))
            seg_desc = int(round(seg.get("descentM") or 0))
            seg_slope = float(seg.get("maxSlopePercent") or seg.get("forward50mMaxPct") or 0.0)
            seg_deg = grade_pct_to_deg(seg_slope)
            road_info = seg.get("road") or {}
            tone = str(road_info.get("tone") or "caution").lower()
            if tone not in TONE_SEVERITY:
                tone = classify_terrain_tone(seg_slope, seg_asc, seg_desc, 0)
            raw_lv = str(road_info.get("level") or "").split("·")[0].strip()
            level = raw_lv if 2 <= len(raw_lv) <= 5 else TONE_LEVEL.get(tone, "中风险")
            label = seg.get("label") or f"{s_km:g}–{e_km:g} km"
            action = "急升" if seg_asc >= seg_desc else "急降"
            conclusion = clip_cn(
                str(seg.get("conclusion") or seg.get("advice") or f"最大坡度约{seg_deg}°（{seg_slope:.1f}%），{action}累计{max(seg_asc, seg_desc)}m。"),
                72,
            )
            ev_list = seg.get("evidence") or []
            rec_ev = next((e for e in ev_list if isinstance(e, dict) and e.get("category") == "记录"), None)
            road_ev = next((e for e in ev_list if isinstance(e, dict) and e.get("category") == "路况"), None) or next(
                (e for e in ev_list if isinstance(e, dict) and e.get("category") == "路网"), None
            )
            rec_type = (rec_ev or {}).get("type") or ("direct" if tone == "safe" else "indirect")
            rec_txt = clean_ev((rec_ev or {}).get("summary") or seg.get("traceSummary") or "暂无公开实走轨迹，需现场核验")
            road_type = (road_ev or {}).get("type") or ("negative" if tone in {"extreme", "critical"} else ("direct" if tone == "safe" else "partial"))
            road_raw = (road_ev or {}).get("summary") or ((road_info.get("reasons") or [""])[0]) or "出发前核验封路公告与天气"
            road_txt = clean_ev(road_raw)
            terrain_detail = f"{action}约{seg_deg}°（{seg_slope:.1f}%），爬升{seg_asc}m"
            ev_rows = normalize_evidence_rows([
                {"type": rec_type, "cat": "记录", "summary": rec_txt},
                {"type": "negative" if tone in {"extreme", "critical"} else ("partial" if tone in {"caution", "uncertain"} else "direct"), "cat": "地形", "summary": terrain_detail},
                {"type": road_type, "cat": "路况", "summary": road_txt},
            ])
            segments_out.append({
                "id": seg.get("id", f"zone_{len(segments_out)+1:02d}"),
                "label": label,
                "startKm": round(s_km, 1),
                "endKm": round(e_km, 1),
                "tone": tone,
                "level": level,
                "coupledDanger": bool(seg.get("coupledDanger")),
                "ascentM": seg_asc,
                "descentM": seg_desc,
                "maxSlopePercent": round(seg_slope, 1),
                "conclusion": conclusion,
                "evidence": ev_rows,
            })
    else:
        ev_by_id = {e["id"]: e for e in (report.get("evidence") or []) if "id" in e}
        ev_by_seg = {}
        for e in (report.get("evidence") or []):
            if e.get("segment_id") and e["segment_id"] not in ev_by_seg:
                ev_by_seg[e["segment_id"]] = e

        for seg in report.get("segments") or []:
            s_km = float(seg.get("start_km", 0.0))
            e_km = float(seg.get("end_km", min(distance_km, s_km + 5.0)))
            t = seg.get("terrain") or {}
            seg_asc = int(round(t.get("ascent_m") or 0))
            seg_desc = int(round(t.get("descent_m") or 0))
            seg_slope = float(t.get("forward_50m_max_percent") or t.get("grade_max_percent") or t.get("max_slope_percent") or 0.0)
            seg_deg = grade_pct_to_deg(seg_slope)
            cont = t.get("continuous_steep_m") or {}
            cont15 = int(round(cont.get("15") or 0))
            cont30 = int(round(cont.get("30") or 0))

            pres = str((seg.get("presentation") or {}).get("level") or "")
            badge = str((seg.get("geo_risk") or {}).get("badge") or "")
            ed_score = ((seg.get("editorial_risk") or {}).get("scores") or {}).get("overall")
            if pres in {"extreme", "highest"} or "极高" in pres or (isinstance(ed_score, (int, float)) and ed_score >= 8.5):
                tone = "extreme"
            elif pres in {"critical", "high"} or "高险" in pres or "高风险" in pres or "🔴" in badge or (isinstance(ed_score, (int, float)) and ed_score >= 7.0):
                tone = "critical"
            elif "谨慎" in pres or "🟠" in badge:
                tone = "uncertain"
            elif pres in {"caution", "medium", "moderate"} or "进阶" in pres or "较陡" in pres or "🟡" in badge or (isinstance(ed_score, (int, float)) and ed_score >= 5.0):
                tone = "caution"
            elif "安全" in pres or "顺行" in pres or "🟢" in badge:
                tone = "safe"
            else:
                tone = classify_terrain_tone(seg_slope, seg_asc, seg_desc, cont30)

            level = TONE_LEVEL.get(tone, "中风险")
            label = f"{s_km:g}–{e_km:g} km"

            if has_verified_report and seg.get("conclusion") and "暂无逐段" not in str(seg.get("conclusion")):
                conclusion = clip_cn(str(seg.get("conclusion")), 72)
            else:
                steep_note = f"30%+极陡坡{cont30}m" if cont30 >= 50 else (
                    f"15%+陡坡{cont15}m" if cont15 >= 100 else f"爬升{seg_asc}m、下降{seg_desc}m"
                )
                action = "急升" if seg_asc >= seg_desc else "急降"
                conclusion = f"最大坡度约{seg_deg}°（{seg_slope:.1f}%），{action}伴随{steep_note}。"

            if has_verified_report:
                re_info = seg.get("route_existence") or {}
                admitted = int(re_info.get("admitted_track_count") or 0)
                has_3y = re_info.get("recent_3y_track_count") is not None
                recent = int(re_info.get("recent_3y_track_count") if has_3y else (re_info.get("recent_track_count") or 0))
                if admitted > 0:
                    rec_type = "direct" if recent > 0 else "partial"
                    rec_txt = f"命中{admitted}条轨迹（{'近3年' if has_3y else '近一年'}{recent}条）"
                else:
                    ev_hits = [ev_by_id[eid] for eid in (seg.get("evidence_ids") or []) if eid in ev_by_id]
                    if not ev_hits and seg.get("id") in ev_by_seg:
                        ev_hits = [ev_by_seg[seg["id"]]]
                    rec_type = "indirect" if ev_hits else "negative"
                    rec_txt = clean_ev(ev_hits[0].get("summary") or ev_hits[0].get("excerpt") or "暂无已核验的连续实走轨迹") if ev_hits else "无已采信轨迹，连续性待核验"
                road_txt = clean_ev(str(seg.get("summary") or "出发前核验封路公告与天气"))
                road_type = "partial" if tone in {"caution", "uncertain"} else ("negative" if tone in {"extreme", "critical"} else "direct")
            else:
                rec_type = "indirect"
                rec_txt = "本地直出，尚未比对历史实走轨迹"
                road_type = "partial"
                road_txt = "出发前请在「有路么」核验路况岔口"

            terrain_action = "急升" if seg_asc >= seg_desc else "急降"
            terrain_detail = f"{terrain_action}约{seg_deg}°（{seg_slope:.1f}%）"
            if cont30 >= 50:
                terrain_detail += f"，极陡坡{cont30}m"
            elif cont15 >= 100:
                terrain_detail += f"，陡坡{cont15}m"
            else:
                terrain_detail += f"，爬升{seg_asc}m"

            ev_rows = normalize_evidence_rows([
                {"type": rec_type, "cat": "记录", "summary": rec_txt},
                {"type": "negative" if tone in {"extreme", "critical"} else ("partial" if tone in {"caution", "uncertain"} else "direct"), "cat": "地形", "summary": terrain_detail},
                {"type": road_type, "cat": "路况", "summary": road_txt},
            ])

            segments_out.append({
                "id": seg.get("id", f"seg_{len(segments_out)+1:02d}"),
                "label": label,
                "startKm": round(s_km, 1),
                "endKm": round(e_km, 1),
                "tone": tone,
                "level": level,
                "ascentM": seg_asc,
                "descentM": seg_desc,
                "maxSlopePercent": round(seg_slope, 1),
                "conclusion": conclusion,
                "evidence": ev_rows,
            })

    # Choose up to MAX_REPORT_SLIDES (16 -> max 18 slides total) mid+ risk featured segments
    mid_plus = [s for s in segments_out if TONE_SEVERITY.get(s["tone"], 0) >= 1]
    pool = mid_plus if mid_plus else segments_out
    top_pick = sorted(
        pool,
        key=lambda s: (TONE_SEVERITY.get(s["tone"], 0), s["maxSlopePercent"], s["ascentM"] + s["descentM"]),
        reverse=True,
    )[:MAX_REPORT_SLIDES]
    featured = sorted(top_pick, key=lambda s: s["startKm"])
    featured_ids = [s["id"] for s in featured]

    hotspot_seg = max(
        segments_out,
        key=lambda s: (TONE_SEVERITY.get(s["tone"], 0), s["maxSlopePercent"]),
    )
    danger_pin_km = round((hotspot_seg["startKm"] + hotspot_seg["endKm"]) / 2.0, 2)

    high_cnt = sum(1 for s in segments_out if s["tone"] in {"extreme", "critical", "uncertain"})
    mid_cnt = sum(1 for s in segments_out if s["tone"] == "caution")
    if mr and mr.get("overallTone") in TONE_SEVERITY:
        overall_tone = str(mr["overallTone"])
        overall_level = str(mr.get("overallLevel") or TONE_LEVEL.get(overall_tone, "中风险"))
    elif high_cnt > 0:
        overall_tone = "critical"
        overall_level = "高风险"
    elif mid_cnt > 0:
        overall_tone = "caution"
        overall_level = "中风险"
    else:
        overall_tone = "safe"
        overall_level = "低风险"

    stats_parts = []
    if high_cnt:
        stats_parts.append(f"{high_cnt} 段高风险")
    if mid_cnt:
        stats_parts.append(f"{mid_cnt} 段中风险")
    risk_stats_text = " · ".join(stats_parts) if stats_parts else "全程安全可通"

    raw_overall_sum = str((mr or {}).get("conclusion") or (report.get("overall", {}) or {}).get("summary") or "").strip()
    if "确定性地形指标最突出" in raw_overall_sum:
        raw_overall_sum = ""
    overall_summary = (
        verdict_override
        or (raw_overall_sum if has_verified_report else "")
        or (
            f"全程 {distance_km:.1f} km，爬升 {ascent_m:,} m，最高坡约 {max_slope_deg}°；"
            f"重点留意 {hotspot_seg['label']}（{hotspot_seg['level']}）。"
        )
    )
    # Trim overly long backend summaries so cover card & report header stay on crisp 2 lines
    if not verdict_override and visual_len_cn(overall_summary) > 52:
        overall_summary = clip_cn(overall_summary, 52)

    map_uri, real_track, map_meta = build_faded_map_and_track(
        track_latlon_km, cache_dir=cache_dir, offline_map=offline_map
    )
    hs_action = "急升" if hotspot_seg["ascentM"] >= hotspot_seg["descentM"] else "急降"
    hs_deg = grade_pct_to_deg(hotspot_seg["maxSlopePercent"])
    callout_desc = f"约{hs_deg}° {hotspot_seg['level'] if hotspot_seg['tone'] == 'extreme' else hs_action + '陡坡'}"
    danger_callout = choose_danger_callout(real_track, danger_pin_km, hotspot_seg["label"], callout_desc)

    region = region_override or "轨迹实测"
    slug = re.sub(r"[^\w\u4e00-\u9fa5-]+", "-", track_path.stem).strip("-") or "trail"
    xhs_titles = [
        f"别盲走{clean_title}！这{len(featured)}段坡度直逼{max_slope_deg}°⚠️",
        f"{clean_title} {distance_km:.1f}km 风险报告｜最陡在 {hotspot_seg['label']}",
        f"出发前先看！{clean_title} 爬升+{ascent_m:,}m 逐段拆解",
    ]
    xhs_body = (
        f"用「有路么」按真实轨迹和高程拆解了【{clean_title}】。\n\n"
        f"📏 总里程：{distance_km:.1f} km\n"
        f"⛰️ 累计爬升：+{ascent_m:,} m（下降 {descent_m:,} m）\n"
        f"⚠️ 最大陡坡：约 {max_slope_deg}°（{max_slope_pct:.1f}%）\n"
        f"🚨 重点留意：{hotspot_seg['label']}（{hotspot_seg['level']}）\n\n"
        f"{overall_summary}\n\n"
        f"👇 你还想看哪条热门轨迹的拆解？评论区报路线名！\n"
        f"微信搜索小程序「有路么」，导入 .gpx / .kml 就能查你的轨迹。"
    )
    xhs_tags = f"#徒步 #{clean_title} #户外安全 #轨迹分析 #有路么"

    return {
        "id": slug,
        "issue": issue_override or "NEW",
        "region": region,
        "title": clean_title,
        "reportName": clean_title if title_override else raw_name,
        "distanceKm": round(distance_km, 1),
        "ascentM": ascent_m,
        "descentM": descent_m,
        "maxSlopePercent": round(max_slope_pct, 1),
        "maxSlopeDeg": max_slope_deg,
        "overallLevel": overall_level,
        "overallTone": overall_tone,
        "riskStatsText": risk_stats_text,
        "coverVerdict": overall_summary,
        "reportConclusion": overall_summary,
        "dangerPinKm": danger_pin_km,
        "dangerCallout": danger_callout,
        "profile": profile_pts,
        "segments": segments_out,
        "featuredSegmentIds": featured_ids,
        "xhsTitles": xhs_titles,
        "xhsBody": xhs_body,
        "xhsTags": xhs_tags,
        "realMapImg": map_uri,
        "realTrack": real_track,
        "mapMeta": map_meta,
    }


def load_icon_data_uri() -> Optional[str]:
    if ICON_PATH.exists():
        b64 = base64.b64encode(ICON_PATH.read_bytes()).decode("ascii")
        return "data:image/png;base64," + b64
    return None


def write_self_contained_html(payload: Dict, out_html: Path) -> None:
    tpl = TEMPLATE_PATH.read_text(encoding="utf-8")
    # Escape </script> inside JSON to keep inline script tag valid
    json_str = json.dumps(payload, ensure_ascii=False).replace("</script>", "<\\/script>")
    inject = f"window.XHS_STUDIO_DATA = {json_str};"
    if "/*__XHS_DATA_INJECT__*/" not in tpl:
        raise RuntimeError("template.html 缺少 /*__XHS_DATA_INJECT__*/ 占位符")
    html = tpl.replace("/*__XHS_DATA_INJECT__*/", inject, 1)
    out_html.parent.mkdir(parents=True, exist_ok=True)
    out_html.write_text(html, encoding="utf-8")


def export_slides_with_playwright(html_path: Path, slides_dir: Path, expected_count: int) -> List[Path]:
    from playwright.sync_api import sync_playwright

    slides_dir.mkdir(parents=True, exist_ok=True)
    saved: List[Path] = []
    errors: List[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 960}, device_scale_factor=2)
        page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        page.goto(html_path.resolve().as_uri(), wait_until="load")
        page.wait_for_timeout(700)

        checks = page.evaluate(
            """() => Array.from(document.querySelectorAll('.sr-detail-card')).map((el, i) => ({
              i,
              cats: Array.from(el.querySelectorAll('.sr-ev-pill')).map(x => x.innerText.trim()),
              overflow: Math.max(0, el.scrollHeight - el.clientHeight)
            }))"""
        )
        for c in checks:
            if c["cats"] != EVIDENCE_ORDER:
                raise AssertionError(f"证据行顺序异常: {c}")
            if c["overflow"] > 0:
                print(f"[WARN] 报告卡 {c['i']} 存在 {c['overflow']}px 溢出，请适当缩短结论文字", file=sys.stderr)

        for idx in range(expected_count):
            with page.expect_download() as dl_info:
                page.locator(f'.slide-slot button[data-export-idx="{idx}"]').click()
            dl = dl_info.value
            out_png = slides_dir / f"P{idx + 1:02d}.png"
            dl.save_as(str(out_png))
            im = Image.open(out_png)
            if im.size != (1536, 2560):
                raise AssertionError(f"{out_png.name} 尺寸异常: {im.size}")
            saved.append(out_png)
        browser.close()

    if errors:
        raise RuntimeError(f"页面 JS 报错: {errors}")
    return saved


def bundle_default_studio() -> None:
    """Rebuild marketing/xhs-studio/index.html as a 100% single-file self-contained HTML."""
    import subprocess

    raw_js = subprocess.check_output(
        [
            "node",
            "-e",
            (
                f"const fs=require('fs'),vm=require('vm');const ctx={{window:{{}}}};"
                f"vm.runInNewContext(fs.readFileSync({json.dumps(str(DEFAULT_DATA_JS))},'utf8'),ctx);"
                f"process.stdout.write(JSON.stringify(ctx.window.XHS_STUDIO_DATA));"
            ),
        ]
    )
    payload = json.loads(raw_js.decode("utf-8"))
    write_self_contained_html(payload, DEFAULT_INDEX_HTML)
    print(f"Bundled single-file studio: {DEFAULT_INDEX_HTML} ({DEFAULT_INDEX_HTML.stat().st_size:,} bytes)")


def main() -> None:
    parser = argparse.ArgumentParser(description="为任意 GPX/KML 轨迹生成「有路么」小红书 3:5 全屏图文包")
    parser.add_argument("--track", help="输入轨迹文件路径（.gpx 或 .kml）")
    parser.add_argument("--report-json", help="可选：有路么后端产出的分析报告 JSON")
    parser.add_argument("--title", help="可选：封面主标题覆盖")
    parser.add_argument("--region", help="可选：地区标签，例如 '北京 · 房山'")
    parser.add_argument("--issue", help="可选：期数标签，例如 'EP.03'")
    parser.add_argument("--verdict", help="可选：总结论文案覆盖")
    parser.add_argument("--out", help="输出目录（默认 marketing/xhs-studio/output/<slug>/）")
    parser.add_argument("--tile-cache", default=str(DEFAULT_TILE_CACHE), help="OpenTopoMap 瓦片缓存目录")
    parser.add_argument("--offline-map", action="store_true", help="离线模式：不联网抓取瓦片，使用浅色等高线网格底图")
    parser.add_argument("--no-export", action="store_true", help="仅生成单文件 HTML 和文案，跳过 Playwright 导出 PNG")
    parser.add_argument("--bundle-default", action="store_true", help="将 data.js 内联进 marketing/xhs-studio/index.html（修复单独打开空白）")
    args = parser.parse_args()

    if args.bundle_default:
        bundle_default_studio()
        return

    if not args.track:
        parser.error("请提供 --track <path.gpx|.kml>，或使用 --bundle-default")

    track_path = Path(args.track).expanduser().resolve()
    if not track_path.exists():
        raise FileNotFoundError(f"找不到轨迹文件: {track_path}")

    report_path = Path(args.report_json).expanduser().resolve() if args.report_json else None
    route = build_route_from_inputs(
        track_path=track_path,
        report_json_path=report_path,
        title_override=args.title,
        region_override=args.region,
        issue_override=args.issue,
        verdict_override=args.verdict,
        cache_dir=Path(args.tile_cache),
        offline_map=args.offline_map,
    )
    out_dir = Path(args.out).resolve() if args.out else (STUDIO_DIR / "output" / route["id"])
    out_dir.mkdir(parents=True, exist_ok=True)

    payload = {"routes": [route], "officialIcon": load_icon_data_uri()}
    html_path = out_dir / "index.html"
    write_self_contained_html(payload, html_path)

    copy_path = out_dir / "xhs_copy.md"
    copy_md = (
        f"# {route['title']} · 小红书发布文案\n\n"
        f"## 备选标题\n"
        + "\n".join(f"- {t}" for t in route["xhsTitles"])
        + f"\n\n## 正文\n\n{route['xhsBody']}\n\n## 标签\n\n{route['xhsTags']}\n"
    )
    copy_path.write_text(copy_md, encoding="utf-8")

    slide_count = len(route["featuredSegmentIds"]) + 2
    print(f"Generated self-contained HTML: {html_path} ({html_path.stat().st_size:,} bytes)")
    print(f"Generated copy: {copy_path}")
    print(f"Route: {route['title']} | {route['distanceKm']} km | +{route['ascentM']} m | max {route['maxSlopeDeg']}° | {slide_count} slides")

    if not args.no_export:
        slides_dir = out_dir / "slides"
        pngs = export_slides_with_playwright(html_path, slides_dir, slide_count)
        print(f"Exported {len(pngs)} slides (1536×2560 PNG) -> {slides_dir}")


if __name__ == "__main__":
    main()
