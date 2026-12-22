"""On-demand single-call Flash L1 public-text extractor and 5-step defensive validator.

Implements Sections 4 and 5 of docs/report-detail-script-vs-llm-architecture.md.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from datetime import datetime
from typing import Any, Dict, List, Optional, Set, Tuple

DEFAULT_ARK_ENDPOINT = "https://ark.cn-beijing.volces.com/api/v3/responses"
DEFAULT_ARK_FLASH_MODEL = "deepseek-v4-1-flash-economy-261214"
DEFAULT_FLASH_MODEL = DEFAULT_ARK_FLASH_MODEL

DEFAULT_DEEPSEEK_ENDPOINT = "https://api.deepseek.com/responses"
DEFAULT_DEEPSEEK_FLASH_MODEL = "deepseek-flash"

VALID_CORROBORATIONS = {"strong", "medium", "weak", "none"}

FORBIDDEN_ADVICE_RE = re.compile(
    r"(建议|推荐|携带|登山杖|护膝|补水|配速|冲锋衣|防滑鞋|注意安全|量力而行|做好准备|天气|风景|绝美)"
)
PREFIX_STRIP_RE = re.compile(r"^(记录|路况|路网|通行记录|路径情况)\s*[：:]\s*")
HTML_TAG_RE = re.compile(r"<[^>]+>")
URL_RE = re.compile(r"https?://\S+")
DATE_YM_RE = re.compile(r"(20[12]\d)\s*[-/.年]\s*(0?[1-9]|1[0-2])")
DATE_Y_RE = re.compile(r"(20[12]\d)\s*年?")
KEYWORD_HINT_RE = re.compile(
    r"(断崖|塌方|路迹|牧道|走通|封山|断路|管控|穿越|碎石|陡坡|营地|垭口|防火道|机耕道|轨迹)"
)
ROUTE_WIDE_CONDITION_RE = re.compile(
    r"(全程|全线|整条|整线|末段接|起终点|\d+\s*天(?:横穿|穿越|重装|徒步)|(?:共|翻越)?\s*[2-9两三四五六七八九十]\s*个垭口)"
)
CLOSURE_OVERRIDE_RE = re.compile(r"(封山|管控|禁行|封闭|关闭|塌方断路)")
INVALID_ROUTE_NAMES = {"未知", "未知路线", "无", "暂无", "null", "none", "route", "track"}

SYSTEM_PROMPT_EXTRACT = """你是户外路线通行证据结构化抽取器。你只能基于输入 JSON 中 `sources` 给出的文本做事实抽取，严格输出一个 JSON 对象，不输出任何 Markdown 围栏或额外解释。

硬性规则：
1. 严禁使用外部记忆脑补年份、通行记录或路况；若 `sources` 中没有明确对应某 `zone_id` 地标/里程的证据，该段必须返回 `corroboration: "none"` 且 `record_fact`、`condition_fact` 为 `null`。
2. 严禁“邻近经典线外推”：若来源仅记录了邻近的常规短线/经典主线（例如总里程明显短于目标路线或争议段所在里程，或未明确提及该段 `anchors` 中的具体村落/垭口/营地），**绝不允许给 `"strong"`**，最多给 `"medium"`（区域旁证）或 `"weak"`；若仅是景区短途/无关支线，给 `"weak"` 或 `"none"`。
3. 整线通穿记录（`route_traversal`）：当两步路、六只脚或公开穿越记录明确对应**同一条完整路线**（路线名吻合，或 `start_anchor`/`end_anchor` 起终点吻合，且记录里程与 `route_skeleton.distance_km` 接近，约 0.7×–1.65×）时，可填写 `route_traversal`（`corroboration` 最高填 `"medium"`，并如实填写 `matched_distance_km` 与 `source_ids`）；若来源仅覆盖明显更短的支线/常规短线，不得外推为整线 `"medium"`，应填 `"weak"` 或 `null`。
4. `corroboration` 枚举定义：
   - "strong"：近 3 年（>= current_year - 2）有明确完整走通记录，且来源明确提及该争议段的具体地标与走向（仅用于分段 `zones`）。
   - "medium"：近 3 年有同路线全程走通、同区域走通或局部经过记录，可旁证存在可通行路径。
   - "weak"：仅有超过 3 年的旧记录、仅覆盖邻近短线未及该段、信息模糊或存在争议。
   - "none"：无对应证据，或仅有封山/管控通告而无实地通行证据。
5. `record_fact` 和 `condition_fact` 只回答“路是否有”与“路能否走通”，每条不超过 30 个汉字，禁止写体能、装备、天气、景色、劝退或建议。不要带“记录：”“路况：”前缀；若来源明确来自两步路或六只脚，可在 `record_fact` 中自然写明平台与年份。**分段 `zones[].condition_fact` 只能写该分段自身对应地标/里程的具体路况（如碎石坡、河谷、林道、塌方、涉水），严禁把整条路线的概况（如“全程56公里/4个垭口/末段接公路”）照搬进单个分段；若来源未细化到该段具体路况，必须填 `null`。**
6. 每一条非 `"none"` 的判断必须在 `source_ids` 中列出实际引用的 `sources[].id`。
7. `route_name` 仅在 `sources` 中出现清晰公认路线名时填写（<=18字），否则填 `null`。

输出 JSON 结构：
{
  "route_name": "路线简称或null",
  "route_traversal": {
    "corroboration": "medium|weak|none",
    "latest_year": 2025,
    "matched_distance_km": 130,
    "record_fact": "不超过30字或null",
    "condition_fact": "不超过30字或null",
    "source_ids": ["src_1"]
  },
  "zones": [
    {
      "zone_id": "zone-1",
      "corroboration": "strong|medium|weak|none",
      "latest_year": 2025,
      "record_fact": "不超过30字或null",
      "condition_fact": "仅写该分段具体路况，不超过30字或null",
      "source_ids": ["src_1"]
    }
  ]
}"""

SYSTEM_PROMPT_SEARCH_AND_EXTRACT = """你是户外路线通行证据联网核实与结构化抽取器。请针对输入 JSON 中 `route_skeleton` 和 `disputed_zones` 列出的路线与争议段进行精准联网核实，严格输出一个 JSON 对象，不输出任何 Markdown 围栏或额外解释。

联网检索策略（最多 3 次短词检索，每条 3–5 个核心词，**严禁把超过 2 个冷门村名堆在同一条检索词里**，**严禁使用 `site:` 限定符**）：
- 检索1（两步路整线轨迹/游记）：提取 `route_skeleton.raw_file_hint` 中的核心路线名（忽略纯日期数字、公里数、爬升和作者后缀，如“念青东曲通C”“狐狸峪大环”“软化路”），组合 `两步路 轨迹`（例：`念青东 曲通C 两步路 轨迹`）；若 `raw_file_hint` 无有效路线名，改用 `<region县名> <start_anchor> <end_anchor> 两步路`。
- 检索2（六只脚及近3年穿越实录）：用 `<核心路线名> 六只脚 穿越` 或 `<核心路线名> 2025 2024 徒步 路况`，重点核实两步路/六只脚/户外游记中的近期走通年份、起终点（对照 `start_anchor`/`end_anchor`）与全程总里程。
- 检索3（争议段/核心垭口或封山管控）：针对 `disputed_zones` 中的核心垭口/地标（如 `<路线名> <垭口/地标> 路况`）核实具体路段路况、塌方或封山管控通告。

硬性规则：
1. 只能基于本次联网搜索实际查到的公开网页内容做事实抽取，严禁凭记忆脑补年份、通行记录或路况。
2. 整线通穿记录（`route_traversal`）：当两步路、六只脚或公开游记明确记录了**同一条完整路线**（路线名吻合，或起终点 `start_anchor`/`end_anchor` 吻合，且总里程与 `route_skeleton.distance_km` 接近，约 0.7×–1.65×）时，必须如实填写 `route_traversal`（`corroboration` 最高填 `"medium"`，填入 `latest_year`、`matched_distance_km`、`record_fact`、`condition_fact`、`source_ids`）；若查到的仅是明显更短的邻近经典线/景区短途，**严禁外推**，`route_traversal.corroboration` 只能填 `"weak"` 或 `"none"`。
3. 分段抽取（`zones`）：若来源明确提及某 `zone_id` 的具体村落/垭口/营地/里程段路况，必须填入该分段专属的 `condition_fact`（只描述该段自身路况，如碎石坡/河谷牧道/输水管道步道/塌方）与对应 `corroboration`；若来源只有整线通行记录而未细化到该段小地名，该段 `corroboration` 填 `"none"` 且 `condition_fact` 必须填 `null`（**严禁把整条路线的概况照搬进单个分段**）。
4. `sources` 数组最多保留 8 条最相关且真实检索到的网页来源（优先保留两步路、六只脚、近 3 年真实穿越游记及官方封山通告），每条包含 `id`（如 `src_1`）、`date`（`YYYY-MM` 或 `YYYY`，未知填 `null`）、`title`、`url`、`snippet`（<=120字关键事实摘录，尽量保留里程、起终点、年份与路况）。
5. `corroboration` 枚举定义：
   - "strong"：近 3 年（>= current_year - 2）有明确完整走通记录，且来源明确提及该争议段的具体地标与走向（仅用于 `zones`）。
   - "medium"：近 3 年有同路线全程走通、同区域走通或局部经过记录，可旁证存在可通行路径。
   - "weak"：仅有超过 3 年的旧记录、仅覆盖邻近短线未及该段、信息模糊或存在争议。
   - "none"：无对应证据，或仅有封山/管控通告而无实地通行证据。
6. `record_fact` 和 `condition_fact` 只回答“路是否有”与“路能否走通”，每条不超过 30 个汉字，禁止写体能、装备、天气、景色、劝退或建议。不要带“记录：”“路况：”前缀；若来源明确为两步路或六只脚，请在 `record_fact` 中自然体现平台与年份（如“2025年两步路有多条全程穿越轨迹与游记”）。
7. 每一条非 `"none"` 的判断必须在 `source_ids` 中列出 `sources` 里真实存在的 `id`；若某段仅有封山/管控提示而无通行实证，`corroboration` 填 `"none"`，可在 `condition_fact` 简短写明管控/封山事实并列出 `source_ids`。
8. `route_name` 仅在检索结果中出现清晰公认路线名时填写（<=18字），否则填 `null`。

输出 JSON 结构：
{
  "route_name": "路线简称或null",
  "sources": [
    {"id": "src_1", "date": "2025-11", "title": "来源标题", "url": "https://...", "snippet": "关键摘录"}
  ],
  "route_traversal": {
    "corroboration": "medium|weak|none",
    "latest_year": 2025,
    "matched_distance_km": 130,
    "record_fact": "不超过30字或null",
    "condition_fact": "不超过30字或null",
    "source_ids": ["src_1"]
  },
  "zones": [
    {
      "zone_id": "zone-1",
      "corroboration": "strong|medium|weak|none",
      "latest_year": 2025,
      "record_fact": "不超过30字或null",
      "condition_fact": "不超过30字或null",
      "source_ids": ["src_1"]
    }
  ]
}"""


def extract_date_from_text(text: str) -> Optional[str]:
    """Extract YYYY-MM or YYYY date string from text without guessing."""
    if not text:
        return None
    m = DATE_YM_RE.search(text)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}"
    m2 = DATE_Y_RE.search(text)
    if m2:
        return m2.group(1)
    return None


def clean_source_snippet(
    text: str,
    anchors: Optional[List[str]] = None,
    max_chars: int = 180,
) -> str:
    """Denoise raw webpage text and window-slice around anchor/trail keywords (<=180 chars)."""
    if not text:
        return ""
    cleaned = HTML_TAG_RE.sub(" ", text)
    cleaned = URL_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) <= max_chars:
        return cleaned

    half = max_chars // 2
    hit_pos: Optional[int] = None
    for anchor in anchors or []:
        tok = anchor.strip()
        if len(tok) >= 2:
            idx = cleaned.find(tok)
            if idx != -1:
                hit_pos = idx
                break
    if hit_pos is None:
        m = KEYWORD_HINT_RE.search(cleaned)
        if m:
            hit_pos = m.start()

    if hit_pos is None:
        return cleaned[:max_chars]

    start = max(0, hit_pos - half)
    end = min(len(cleaned), start + max_chars)
    start = max(0, end - max_chars)
    return cleaned[start:end].strip()


def prepare_sources(
    raw_sources: List[Dict[str, Any]],
    anchors: Optional[List[str]] = None,
    max_sources: int = 5,
) -> List[Dict[str, Any]]:
    """Pre-clean and rank raw sources, keeping at most 5 compact snippets."""
    anchor_tokens = [a.strip() for a in (anchors or []) if isinstance(a, str) and len(a.strip()) >= 2]
    scored: List[Tuple[int, str, Dict[str, Any]]] = []
    for raw in raw_sources or []:
        if not isinstance(raw, dict):
            continue
        title = str(raw.get("title") or "").strip()[:80]
        body = str(raw.get("snippet") or raw.get("content") or raw.get("text") or "").strip()
        if not title and not body:
            continue
        snippet = clean_source_snippet(body, anchor_tokens, max_chars=180)
        date_val = raw.get("date")
        if not isinstance(date_val, str) or not date_val.strip():
            date_val = extract_date_from_text(f"{title} {snippet}")
        else:
            date_val = date_val.strip()[:10]
        hay = f"{title} {snippet}"
        overlap = sum(1 for tok in anchor_tokens if tok in hay)
        sort_date = date_val or "0000"
        scored.append((overlap, sort_date, {
            "date": date_val,
            "title": title,
            "url": str(raw.get("url") or "").strip() or None,
            "snippet": snippet,
        }))

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    prepared: List[Dict[str, Any]] = []
    for idx, (_, _, src) in enumerate(scored[:max_sources], start=1):
        entry: Dict[str, Any] = {
            "id": f"src_{idx}",
            "date": src["date"],
            "title": src["title"],
            "snippet": src["snippet"],
        }
        if src.get("url"):
            entry["url"] = src["url"]
        prepared.append(entry)
    return prepared


def build_extractor_input(
    track: Dict[str, Any],
    nom: Dict[str, Any],
    osm: Dict[str, Any],
    disputed_zones: List[Dict[str, Any]],
    sources: Optional[List[Dict[str, Any]]] = None,
    current_year: Optional[int] = None,
) -> Dict[str, Any]:
    """Build the compact structured JSON context (Section 4.2) for Flash extraction."""
    year = current_year or datetime.now().year
    summary = track.get("summary") or {}
    raw_file_hint = os.path.splitext(os.path.basename(track.get("file_name") or ""))[0]

    # Build region and start/end anchors from Nominatim (supports both flat geo_layers fields and nested address dicts)
    region_parts: List[str] = []
    nom_names: List[str] = []
    start_anchor = ""
    end_anchor = ""
    for a in (nom.get("anchors") or []):
        addr = a.get("address") or {}
        for v in (
            a.get("province"),
            a.get("city"),
            a.get("county"),
            addr.get("state"),
            addr.get("province"),
            addr.get("city"),
            addr.get("county"),
            addr.get("district"),
        ):
            if isinstance(v, str) and v.strip() and v.strip() not in region_parts:
                region_parts.append(v.strip())
        primary_short = ""
        for short in (
            a.get("name"),
            a.get("village_or_road"),
            a.get("short_name"),
            (a.get("display_name") or "").split(",")[0],
        ):
            if isinstance(short, str) and short.strip():
                tok = short.strip()
                if not primary_short:
                    primary_short = tok
                if tok not in nom_names:
                    nom_names.append(tok)
        label = str(a.get("label") or "").strip()
        if label == "起点" and primary_short and not start_anchor:
            start_anchor = primary_short
        elif label == "终点" and primary_short and not end_anchor:
            end_anchor = primary_short

    if not start_anchor and nom_names:
        start_anchor = nom_names[0]
    if not end_anchor and len(nom_names) >= 2:
        end_anchor = nom_names[-1]

    # Collect compact OSM anchors (prioritize start/end + saddles/peaks + top POIs, max 8)
    osm_anchors: List[str] = []
    raw_pois = ((osm.get("summary") or {}).get("top_anchored_pois") or []) or (osm.get("top_pois") or [])
    key_poi_names: List[str] = []
    other_poi_names: List[str] = []
    for p in raw_pois:
        if isinstance(p, dict):
            name = str(p.get("name") or "").strip()
            kind = str(p.get("kind") or "").lower()
            is_key = kind in ("saddle", "peak", "pass", "camp_site") or any(
                kw in name for kw in ("垭口", "梁", "峰", "顶", "营地", "措", "湖")
            )
        else:
            name = str(p).strip()
            is_key = False
        if not name:
            continue
        bucket = key_poi_names if is_key else other_poi_names
        if name not in key_poi_names and name not in other_poi_names:
            bucket.append(name)

    for cand in ([start_anchor, end_anchor] + key_poi_names + other_poi_names + nom_names):
        if cand and cand not in osm_anchors:
            osm_anchors.append(cand)
        if len(osm_anchors) >= 8:
            break

    compact_zones: List[Dict[str, Any]] = []
    for dz in disputed_zones:
        s_km = dz["start_km"]
        e_km = dz["end_km"]
        s_str = f"{int(s_km)}" if float(s_km).is_integer() else f"{s_km:.1f}"
        e_str = f"{int(e_km)}" if float(e_km).is_integer() else f"{e_km:.1f}"
        compact_zones.append({
            "zone_id": dz["zone_id"],
            "range_km": f"{s_str}–{e_str} km",
            "anchors": dz.get("anchor_title") or "",
            "gap_reason": dz["gap_reason"],
            "facts": {
                "osm_match_pct": dz["min_osm_pct"],
                "l3_recent_3y": dz["recent_3y"],
                "max_fwd_slope_pct": round(float(dz.get("max_fwd_grade", 0.0) or 0.0), 1),
                "coupled_danger": bool(dz.get("coupled")),
            },
        })

    payload: Dict[str, Any] = {
        "current_year": year,
        "route_skeleton": {
            "raw_file_hint": raw_file_hint,
            "distance_km": round(float(summary.get("total_km", 0.0) or 0.0), 1),
            "ascent_m": int(round(float(summary.get("gain_smooth_m", 0.0) or 0.0))),
            "region": " ".join(region_parts[:4]),
            "start_anchor": start_anchor,
            "end_anchor": end_anchor,
            "osm_anchors": osm_anchors,
        },
        "disputed_zones": compact_zones,
    }
    if sources is not None:
        payload["sources"] = sources
    return payload


def _extract_json_object(raw_text: str) -> Optional[Dict[str, Any]]:
    """Step 1: Tolerant JSON unpacking (strip think tags, markdown fences, outer braces)."""
    if not isinstance(raw_text, str) or not raw_text.strip():
        return None
    text = raw_text.strip()
    if "</think>" in text:
        text = text.rsplit("</think>", 1)[1].strip()
    elif "<think>" in text:
        return None

    # Strip ```json ... ``` fences
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if fence_match:
        text = fence_match.group(1).strip()

    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass

    # Fallback: outermost { ... }
    first = text.find("{")
    last = text.rfind("}")
    if first != -1 and last != -1 and last > first:
        try:
            parsed = json.loads(text[first : last + 1])
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            return None
    return None


def _sanitize_fact(text: object, max_len: int = 32) -> Optional[str]:
    """Step 4: Strip redundant prefixes, block advice/gear/fitness drift, hard-cap length."""
    if not isinstance(text, str):
        return None
    s = PREFIX_STRIP_RE.sub("", text.strip())
    s = re.sub(r"\s+", " ", s).strip()
    if not s or FORBIDDEN_ADVICE_RE.search(s):
        return None
    return s[:max_len]


def _extract_anchor_tokens(anchor_title: str) -> List[str]:
    """Split a zone anchor title like '大台子村 → 曹庄子村' into meaningful >=2-char tokens."""
    if not isinstance(anchor_title, str) or not anchor_title.strip():
        return []
    parts = re.split(r"[→—\-/、，,\s()（）·]+", anchor_title.strip())
    tokens: List[str] = []
    for p in parts:
        tok = p.strip()
        if len(tok) >= 2 and not tok.isdigit() and tok != "山野区段" and tok not in tokens:
            tokens.append(tok)
    return tokens


ROUTE_TOTAL_DIST_RE = re.compile(
    r"(?:全程|全长|总长|线路长度|总里程|约|穿越|环线|徒步)[^0-9]{0,6}(\d+(?:\.\d+)?)\s*(?:公里|千米|km|KM)"
    r"|(\d+(?:\.\d+)?)\s*(?:公里|千米|km|KM)\s*(?:穿越|环线|徒步|长线|大环|小环|主线|轨迹)"
)


def _infer_latest_year_from_sources(
    src_ids: List[str],
    sources_map: Dict[str, Dict[str, Any]],
    current_year: int,
) -> Optional[int]:
    years: List[int] = []
    for sid in src_ids:
        src = sources_map.get(sid) or {}
        d_str = str(src.get("date") or "")
        m = DATE_Y_RE.search(d_str)
        if m:
            y = int(m.group(1))
            if 2015 <= y <= current_year:
                years.append(y)
    return max(years) if years else None


def _extract_route_distances_from_sources(
    src_ids: List[str],
    sources_map: Dict[str, Dict[str, Any]],
) -> List[float]:
    dists: List[float] = []
    for sid in src_ids:
        src = sources_map.get(sid) or {}
        hay = f"{src.get('title', '')} {src.get('snippet', '')}"
        for m in ROUTE_TOTAL_DIST_RE.finditer(hay):
            val_s = m.group(1) or m.group(2)
            if val_s:
                try:
                    v = float(val_s)
                    if 1.0 <= v <= 1000.0:
                        dists.append(v)
                except ValueError:
                    pass
    return dists


def parse_and_validate_llm_output(
    raw_text: str,
    allowed_zone_ids: Set[str],
    allowed_source_ids: Optional[Set[str]],
    current_year: int,
    *,
    zone_anchors_map: Optional[Dict[str, List[str]]] = None,
    sources_by_id: Optional[Dict[str, Dict[str, Any]]] = None,
    route_distance_km: Optional[float] = None,
) -> Dict[str, Any]:
    """5-step defensive parser and validator (Section 5.2 + anti-extrapolation guardrail).

    If `allowed_source_ids` is None (live single-call web_search mode), valid source IDs
    are derived from `payload["sources"]` (requiring non-empty id and title).
    """
    # Step 1: Tolerant JSON unpack
    payload = _extract_json_object(raw_text)
    if not isinstance(payload, dict):
        return {
            "valid": False,
            "reason": "invalid_json",
            "route_name": None,
            "route_traversal": None,
            "sources": [],
            "zones": {},
        }

    # Extract embedded sources when in live search mode (up to 8 compact sources)
    embedded_sources: List[Dict[str, Any]] = []
    effective_sources_map: Dict[str, Dict[str, Any]] = dict(sources_by_id or {})
    if allowed_source_ids is None:
        effective_source_ids: Set[str] = set()
        for src in (payload.get("sources") or [])[:8]:
            if not isinstance(src, dict):
                continue
            sid = str(src.get("id") or "").strip()
            title = str(src.get("title") or "").strip()
            if not sid or not title:
                continue
            effective_source_ids.add(sid)
            snippet = clean_source_snippet(str(src.get("snippet") or ""), max_chars=180)
            date_val = str(src.get("date")).strip()[:10] if src.get("date") else extract_date_from_text(f"{title} {snippet}")
            src_obj = {
                "id": sid,
                "date": date_val,
                "title": title[:100],
                "url": str(src.get("url") or "").strip() or None,
                "snippet": snippet,
            }
            embedded_sources.append(src_obj)
            effective_sources_map[sid] = src_obj
    else:
        effective_source_ids = set(allowed_source_ids)

    # Step 2: Validate route_name
    route_name_raw = payload.get("route_name")
    route_name: Optional[str] = None
    if isinstance(route_name_raw, str):
        cand = route_name_raw.strip()
        if 2 <= len(cand) <= 24 and cand.lower() not in INVALID_ROUTE_NAMES:
            route_name = cand

    # Step 2.5: Validate optional full-route traversal evidence (with mileage anti-extrapolation guardrail)
    validated_route_traversal: Optional[Dict[str, Any]] = None
    rt_raw = payload.get("route_traversal")
    if isinstance(rt_raw, dict):
        rt_corr = str(rt_raw.get("corroboration") or "none").lower().strip()
        if rt_corr not in VALID_CORROBORATIONS:
            rt_corr = "none"
        # Full-route traversal is capped at "medium" (never zone-specific "strong")
        if rt_corr == "strong":
            rt_corr = "medium"

        rt_src_ids = [
            s for s in (rt_raw.get("source_ids") or [])
            if isinstance(s, str) and s in effective_source_ids
        ]
        if not rt_src_ids:
            rt_corr = "none"

        rt_yr = rt_raw.get("latest_year")
        if isinstance(rt_yr, str) and rt_yr.strip().isdigit():
            rt_yr = int(rt_yr.strip())
        if not (isinstance(rt_yr, int) and not isinstance(rt_yr, bool) and 2015 <= rt_yr <= current_year):
            rt_yr = _infer_latest_year_from_sources(rt_src_ids, effective_sources_map, current_year)
        if rt_yr is not None and rt_yr < current_year - 2 and rt_corr == "medium":
            rt_corr = "weak"

        matched_dist_val: Optional[float] = None
        raw_dist = rt_raw.get("matched_distance_km")
        if isinstance(raw_dist, (int, float)) and not isinstance(raw_dist, bool) and raw_dist > 0:
            matched_dist_val = round(float(raw_dist), 1)
        elif isinstance(raw_dist, str):
            m_dist = re.search(r"(\d+(?:\.\d+)?)", raw_dist)
            if m_dist:
                v = float(m_dist.group(1))
                if v > 0:
                    matched_dist_val = round(v, 1)

        if matched_dist_val is None and rt_src_ids and effective_sources_map:
            inferred_dists = _extract_route_distances_from_sources(rt_src_ids, effective_sources_map)
            if inferred_dists:
                matched_dist_val = round(max(inferred_dists), 1)

        # Anti-extrapolation guardrail: reject much shorter nearby classic loops vouching for long routes
        if (
            rt_corr == "medium"
            and route_distance_km is not None
            and route_distance_km >= 5.0
            and matched_dist_val is not None
            and (matched_dist_val < route_distance_km * 0.70 or matched_dist_val > route_distance_km * 1.65)
        ):
            rt_corr = "weak"

        rt_rec_fact = _sanitize_fact(rt_raw.get("record_fact"), max_len=34) if rt_corr != "none" else None
        rt_cond_fact = _sanitize_fact(rt_raw.get("condition_fact"), max_len=34) if rt_src_ids else None
        if rt_corr != "none" or rt_cond_fact:
            validated_route_traversal = {
                "corroboration": rt_corr,
                "latest_year": rt_yr,
                "matched_distance_km": matched_dist_val,
                "record_fact": rt_rec_fact,
                "condition_fact": rt_cond_fact,
                "source_ids": rt_src_ids,
            }

    # Step 3 & Step 4: Zone whitelist + enum + source_ids binding + year freshness + anti-extrapolation
    validated_zones: Dict[str, Dict[str, Any]] = {}
    for item in payload.get("zones") or []:
        if not isinstance(item, dict):
            continue
        zid = item.get("zone_id")
        if not isinstance(zid, str) or zid not in allowed_zone_ids:
            continue

        corr = str(item.get("corroboration") or "none").lower().strip()
        if corr not in VALID_CORROBORATIONS:
            corr = "none"

        # Hard source_ids binding
        src_ids = [
            s for s in (item.get("source_ids") or [])
            if isinstance(s, str) and s in effective_source_ids
        ]
        if not src_ids:
            corr = "none"

        # Year validity & 3-year freshness cap
        yr = item.get("latest_year")
        if isinstance(yr, str) and yr.strip().isdigit():
            yr = int(yr.strip())
        if isinstance(yr, int) and not isinstance(yr, bool) and 2015 <= yr <= current_year:
            if yr < current_year - 2 and corr in ("strong", "medium"):
                corr = "weak"
        else:
            inferred_yr = _infer_latest_year_from_sources(src_ids, effective_sources_map, current_year)
            if inferred_yr is not None:
                yr = inferred_yr
                if yr < current_year - 2 and corr in ("strong", "medium"):
                    corr = "weak"
            else:
                yr = None
                if corr == "strong":
                    corr = "medium"

        # Anti-extrapolation guardrail: "strong" requires at least one cited source to mention
        # a specific anchor of this disputed zone; otherwise cap to "medium".
        if corr == "strong" and zone_anchors_map and zid in zone_anchors_map:
            anchors = [a for a in zone_anchors_map[zid] if len(a) >= 2]
            if anchors and effective_sources_map:
                cited_text = " ".join(
                    f"{(effective_sources_map.get(sid) or {}).get('title', '')} "
                    f"{(effective_sources_map.get(sid) or {}).get('snippet', '')}"
                    for sid in src_ids
                )
                if cited_text.strip() and not any(tok in cited_text for tok in anchors):
                    corr = "medium"

        rec_fact = _sanitize_fact(item.get("record_fact"), max_len=34) if corr != "none" else None
        cond_fact = _sanitize_fact(item.get("condition_fact"), max_len=34) if src_ids else None
        if cond_fact and not CLOSURE_OVERRIDE_RE.search(cond_fact):
            rt_cond_val = (
                validated_route_traversal.get("condition_fact")
                if isinstance(validated_route_traversal, dict)
                else None
            )
            if (rt_cond_val and cond_fact == rt_cond_val) or ROUTE_WIDE_CONDITION_RE.search(cond_fact):
                cond_fact = None

        validated_zones[zid] = {
            "corroboration": corr,
            "latest_year": yr,
            "record_fact": rec_fact,
            "condition_fact": cond_fact,
            "source_ids": src_ids,
        }

    return {
        "valid": True,
        "route_name": route_name,
        "route_traversal": validated_route_traversal,
        "sources": embedded_sources,
        "zones": validated_zones,
    }


def _extract_ark_response_text_and_citations(resp_data: Dict[str, Any]) -> Tuple[str, List[Dict[str, Any]]]:
    """Extract final output_text and real web_search citations from Ark or DeepSeek Responses API."""
    texts: List[str] = []
    citations: List[Dict[str, Any]] = []
    seen_urls: Set[str] = set()
    for item in resp_data.get("output") or []:
        if not isinstance(item, dict):
            continue
        item_type = item.get("type")
        if item_type == "message":
            for part in item.get("content") or []:
                if not isinstance(part, dict):
                    continue
                if part.get("type") == "output_text" and isinstance(part.get("text"), str):
                    texts.append(part["text"])
                for ann in part.get("annotations") or []:
                    if isinstance(ann, dict) and ann.get("type") == "url_citation":
                        url = str(ann.get("url") or "").strip()
                        if url and url not in seen_urls:
                            seen_urls.add(url)
                            citations.append({
                                "title": str(ann.get("title") or "").strip(),
                                "url": url,
                            })
        elif item_type == "web_search_call":
            # DeepSeek Official Responses API embeds structured search sources under action.sources
            action = item.get("action") or {}
            for src in action.get("sources") or []:
                if isinstance(src, dict):
                    url = str(src.get("url") or "").strip()
                    if url and url not in seen_urls:
                        seen_urls.add(url)
                        citations.append({
                            "title": str(src.get("title") or "").strip(),
                            "url": url,
                        })
    return "\n".join(texts).strip(), citations


def _resolve_l1_provider_config(
    *,
    provider: Optional[str] = None,
    api_key: Optional[str] = None,
    endpoint: Optional[str] = None,
    model: Optional[str] = None,
) -> Dict[str, str]:
    """Resolve provider ('ark' or 'deepseek'), API key, endpoint, and model ID.

    Priority in 'auto' mode:
      1. Volcengine Ark Economy (`deepseek-v4-1-flash-economy-261214`, 20% off + 20k/mo free web_search)
         when ARK_API_KEY is configured.
      2. DeepSeek Official API (`deepseek-flash` -> V4.1-Flash-1214, free server-side `deepseek_web_search`)
         when DEEPSEEK_API_KEY is configured (or explicitly selected via L1_FLASH_PROVIDER=deepseek).
    """
    chosen = (provider or os.environ.get("L1_FLASH_PROVIDER") or "auto").strip().lower()
    ark_key = os.environ.get("ARK_API_KEY", "").strip()
    ds_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()

    if chosen == "auto":
        if endpoint and "api.deepseek.com" in endpoint:
            chosen = "deepseek"
        elif api_key:
            chosen = "ark"
        elif ark_key:
            chosen = "ark"
        elif ds_key:
            chosen = "deepseek"
        else:
            chosen = "ark"

    if chosen == "deepseek":
        return {
            "provider": "deepseek",
            "api_key": (api_key or ds_key).strip(),
            "endpoint": (
                endpoint
                or os.environ.get("DEEPSEEK_RESPONSES_URL")
                or DEFAULT_DEEPSEEK_ENDPOINT
            ).strip(),
            "model": (
                model
                or os.environ.get("DEEPSEEK_L1_FLASH_MODEL")
                or os.environ.get("DEEPSEEK_FLASH_MODEL")
                or DEFAULT_DEEPSEEK_FLASH_MODEL
            ).strip(),
        }

    return {
        "provider": "ark",
        "api_key": (api_key or ark_key).strip(),
        "endpoint": (
            endpoint
            or os.environ.get("ARK_API_URL")
            or DEFAULT_ARK_ENDPOINT
        ).strip(),
        "model": (
            model
            or os.environ.get("ARK_L1_FLASH_MODEL")
            or os.environ.get("ARK_FLASH_MODEL")
            or DEFAULT_ARK_FLASH_MODEL
        ).strip(),
    }


def get_l1_flash_status() -> Dict[str, Any]:
    """Return non-secret runtime status for L1 Flash routing (health check & startup log)."""
    cfg = _resolve_l1_provider_config()
    return {
        "configured": bool(cfg["api_key"]),
        "provider": cfg["provider"],
        "model": cfg["model"],
        "mode": (os.environ.get("L1_FLASH_PROVIDER") or "auto").strip().lower() or "auto",
        "ark_configured": bool(os.environ.get("ARK_API_KEY", "").strip()),
        "deepseek_configured": bool(os.environ.get("DEEPSEEK_API_KEY", "").strip()),
    }


def call_ark_flash(
    system_prompt: str,
    user_payload: Dict[str, Any],
    *,
    use_web_search: bool = False,
    provider: Optional[str] = None,
    api_key: Optional[str] = None,
    endpoint: Optional[str] = None,
    model: Optional[str] = None,
    timeout: Optional[int] = None,
    max_output_tokens: Optional[int] = None,
) -> Dict[str, Any]:
    """Execute a single low-cost Responses API call via Volcengine Ark Economy or DeepSeek Official API."""
    cfg = _resolve_l1_provider_config(
        provider=provider,
        api_key=api_key,
        endpoint=endpoint,
        model=model,
    )
    active_provider = cfg["provider"]
    key = cfg["api_key"]
    if not key:
        return {
            "ok": False,
            "provider": active_provider,
            "reason": "missing_deepseek_api_key" if active_provider == "deepseek" else "missing_ark_api_key",
        }

    url = cfg["endpoint"]
    mdl = cfg["model"]
    req_timeout = timeout if timeout is not None else (45 if use_web_search else 12)
    req_max_tokens = max_output_tokens if max_output_tokens is not None else (1800 if use_web_search else 550)

    if active_provider == "deepseek":
        # DeepSeek Official Responses API:
        # - Non-thinking mode: reasoning.effort = "none"
        # - Free server-side web search for deepseek-flash: tools = [{"type": "deepseek_web_search"}]
        payload: Dict[str, Any] = {
            "model": mdl,
            "instructions": system_prompt,
            "input": json.dumps(user_payload, ensure_ascii=False),
            "temperature": 0.0,
            "max_output_tokens": req_max_tokens,
            "reasoning": {"effort": "none"},
            "stream": False,
        }
        if use_web_search:
            payload["tools"] = [{"type": "deepseek_web_search"}]
    else:
        # Volcengine Ark Responses API (default: deepseek-v4-1-flash-economy-261214)
        payload = {
            "model": mdl,
            "input": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
            ],
            "temperature": 0.0,
            "max_output_tokens": req_max_tokens,
            "thinking": {"type": "disabled"},
            "stream": False,
        }
        if use_web_search:
            payload["tools"] = [{"type": "web_search", "max_keyword": 3, "limit": 8}]

    t0 = time.monotonic()
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=req_timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        elapsed_s = round(time.monotonic() - t0, 2)
        if data.get("status") not in ("completed", None):
            return {
                "ok": False,
                "provider": active_provider,
                "model": data.get("model") or mdl,
                "reason": f"incomplete_status:{data.get('status')}",
                "elapsed_s": elapsed_s,
                "usage": data.get("usage") or {},
            }
        raw_text, citations = _extract_ark_response_text_and_citations(data)
        return {
            "ok": True,
            "provider": active_provider,
            "model": data.get("model") or mdl,
            "raw_text": raw_text,
            "citations": citations,
            "usage": data.get("usage") or {},
            "elapsed_s": elapsed_s,
        }
    except urllib.error.HTTPError as err:
        err_suffix = ""
        try:
            body = err.read(512).decode("utf-8", errors="ignore").strip()
            if body:
                parsed = json.loads(body)
                err_obj = parsed.get("error") if isinstance(parsed, dict) else None
                if isinstance(err_obj, dict):
                    code = str(err_obj.get("code") or "").strip()
                    msg = str(err_obj.get("message") or "").strip()
                    if code:
                        err_suffix = f":{code}"
                    elif msg:
                        err_suffix = f":{msg[:80]}"
        except Exception:
            pass
        return {
            "ok": False,
            "provider": active_provider,
            "model": mdl,
            "reason": f"http_{err.code}{err_suffix}",
            "elapsed_s": round(time.monotonic() - t0, 2),
        }
    except Exception as err:
        return {
            "ok": False,
            "provider": active_provider,
            "model": mdl,
            "reason": f"request_error:{type(err).__name__}",
            "elapsed_s": round(time.monotonic() - t0, 2),
        }


def convert_validated_to_web_evidence(
    validated: Dict[str, Any],
    disputed_zones: List[Dict[str, Any]],
    sources: List[Dict[str, Any]],
    llm_meta: Dict[str, Any],
) -> Dict[str, Any]:
    """Convert validated LLM extraction output into the web_ev structure for scorer & report_adapter."""
    zone_lookup = {dz["zone_id"]: dz for dz in disputed_zones}
    segment_notes: Dict[str, Dict[str, Any]] = {}
    zone_overrides: Dict[str, Dict[str, Any]] = {}

    for zid, zdata in (validated.get("zones") or {}).items():
        dz = zone_lookup.get(zid)
        if not dz:
            continue
        corr = zdata["corroboration"]
        rec_fact = zdata.get("record_fact")
        cond_fact = zdata.get("condition_fact")
        combined_note = "；".join(p for p in [rec_fact, cond_fact] if p) or None
        segment_notes[zid] = {
            "start_km": dz["start_km"],
            "end_km": dz["end_km"],
            "corroboration": corr,
            "latest_year": str(zdata["latest_year"]) if zdata.get("latest_year") else None,
            "note": combined_note,
            "record_fact": rec_fact,
            "condition_fact": cond_fact,
            "source_ids": zdata.get("source_ids") or [],
        }
        zone_overrides[zid] = {
            "corroboration": corr,
            "latest_year": zdata.get("latest_year"),
            "record_fact": rec_fact,
            "condition_fact": cond_fact,
            "source_ids": zdata.get("source_ids") or [],
        }

    rt_out: Optional[Dict[str, Any]] = None
    rt = validated.get("route_traversal")
    if isinstance(rt, dict):
        rt_rec = rt.get("record_fact")
        rt_cond = rt.get("condition_fact")
        rt_note = "；".join(p for p in [rt_rec, rt_cond] if p) or None
        rt_out = {
            "corroboration": rt.get("corroboration", "none"),
            "latest_year": str(rt["latest_year"]) if rt.get("latest_year") else None,
            "matched_distance_km": rt.get("matched_distance_km"),
            "note": rt_note,
            "record_fact": rt_rec,
            "condition_fact": rt_cond,
            "source_ids": rt.get("source_ids") or [],
            "scope": "route_traversal",
        }

    items = [
        {
            "id": s.get("id"),
            "title": s.get("title") or "",
            "date": s.get("date") or "",
            "url": s.get("url"),
            "fact": s.get("snippet") or "",
        }
        for s in (sources or [])
    ]

    return {
        "valid": True,
        "source_mode": "llm_flash_l1",
        "track_identified_name": validated.get("route_name"),
        "discovery_method": "gatekeeper_single_flash_l1",
        "items": items,
        "route_traversal": rt_out,
        "segment_notes": segment_notes,
        "zone_overrides": zone_overrides,
        "llm_meta": llm_meta,
    }


def extract_l1_evidence_with_flash(
    track: Dict[str, Any],
    nom: Dict[str, Any],
    osm: Dict[str, Any],
    disputed_zones: List[Dict[str, Any]],
    *,
    raw_sources: Optional[List[Dict[str, Any]]] = None,
    current_year: Optional[int] = None,
    provider: Optional[str] = None,
    api_key: Optional[str] = None,
    endpoint: Optional[str] = None,
    model: Optional[str] = None,
    timeout: Optional[int] = None,
) -> Dict[str, Any]:
    """Run single-call Flash L1 extraction + 5-step validation with silent fallback."""
    year = current_year or datetime.now().year
    allowed_zone_ids = {dz["zone_id"] for dz in disputed_zones}
    route_distance_km = float((track.get("summary") or {}).get("total_km", 0.0) or 0.0)

    if raw_sources is not None:
        # Mode A: Pre-fetched public texts -> clean/truncate locally + no-tool JSON extraction
        anchors = [dz.get("anchor_title", "") for dz in disputed_zones]
        raw_pois = ((osm.get("summary") or {}).get("top_anchored_pois") or []) or (osm.get("top_pois") or [])
        for p in raw_pois[:6]:
            if isinstance(p, dict) and p.get("name"):
                anchors.append(str(p["name"]))
        cleaned_sources = prepare_sources(raw_sources, anchors=anchors, max_sources=8)
        user_payload = build_extractor_input(
            track, nom, osm, disputed_zones, sources=cleaned_sources, current_year=year
        )
        call_res = call_ark_flash(
            SYSTEM_PROMPT_EXTRACT,
            user_payload,
            use_web_search=False,
            provider=provider,
            api_key=api_key,
            endpoint=endpoint,
            model=model,
            timeout=timeout,
        )
        allowed_src_ids: Optional[Set[str]] = {s["id"] for s in cleaned_sources}
    else:
        # Mode B: Live single-call Flash with built-in web search
        cleaned_sources = []
        user_payload = build_extractor_input(
            track, nom, osm, disputed_zones, sources=None, current_year=year
        )
        call_res = call_ark_flash(
            SYSTEM_PROMPT_SEARCH_AND_EXTRACT,
            user_payload,
            use_web_search=True,
            provider=provider,
            api_key=api_key,
            endpoint=endpoint,
            model=model,
            timeout=timeout,
        )
        allowed_src_ids = None

    if not call_res.get("ok"):
        return {
            "valid": False,
            "reason": call_res.get("reason", "llm_call_failed"),
            "items": [],
            "route_traversal": None,
            "segment_notes": {},
            "zone_overrides": {},
            "llm_meta": {
                "decision": "llm_fallback",
                "provider": call_res.get("provider"),
                "reason": call_res.get("reason"),
                "model": call_res.get("model"),
                "elapsed_s": call_res.get("elapsed_s", 0.0),
                "usage": call_res.get("usage") or {},
                "disputed_zone_count": len(disputed_zones),
            },
        }

    zone_anchors_map = {
        dz["zone_id"]: _extract_anchor_tokens(dz.get("anchor_title", ""))
        for dz in disputed_zones
    }
    sources_map = {s["id"]: s for s in cleaned_sources} if cleaned_sources else None
    validated = parse_and_validate_llm_output(
        call_res["raw_text"],
        allowed_zone_ids=allowed_zone_ids,
        allowed_source_ids=allowed_src_ids,
        current_year=year,
        zone_anchors_map=zone_anchors_map,
        sources_by_id=sources_map,
        route_distance_km=route_distance_km,
    )
    if not validated.get("valid"):
        return {
            "valid": False,
            "reason": validated.get("reason", "validation_failed"),
            "items": [],
            "route_traversal": None,
            "segment_notes": {},
            "zone_overrides": {},
            "llm_meta": {
                "decision": "llm_fallback",
                "provider": call_res.get("provider"),
                "reason": validated.get("reason"),
                "model": call_res.get("model"),
                "elapsed_s": call_res.get("elapsed_s", 0.0),
                "usage": call_res.get("usage") or {},
                "disputed_zone_count": len(disputed_zones),
            },
        }

    final_sources = cleaned_sources if raw_sources is not None else validated.get("sources", [])
    rt = validated.get("route_traversal") or {}
    llm_meta = {
        "decision": "llm_extracted",
        "provider": call_res.get("provider"),
        "model": call_res.get("model"),
        "use_web_search": raw_sources is None,
        "elapsed_s": call_res.get("elapsed_s", 0.0),
        "usage": call_res.get("usage") or {},
        "disputed_zone_count": len(disputed_zones),
        "disputed_zones": [dz["zone_id"] for dz in disputed_zones],
        "validated_zone_count": len(validated.get("zones") or {}),
        "route_traversal_strength": rt.get("corroboration", "none"),
        "route_traversal_distance_km": rt.get("matched_distance_km"),
        "source_count": len(final_sources),
        "source_titles": [
            str(s.get("title") or "")[:40]
            for s in final_sources[:4]
            if isinstance(s, dict) and s.get("title")
        ],
        "ark_url_citations": call_res.get("citations") or [],
    }
    return convert_validated_to_web_evidence(validated, disputed_zones, final_sources, llm_meta)
