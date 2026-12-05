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
DEFAULT_FLASH_MODEL = "deepseek-v4-1-flash-260910"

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
INVALID_ROUTE_NAMES = {"未知", "未知路线", "无", "暂无", "null", "none", "route", "track"}

SYSTEM_PROMPT_EXTRACT = """你是户外路线通行证据结构化抽取器。你只能基于输入 JSON 中 `sources` 给出的文本做事实抽取，严格输出一个 JSON 对象，不输出任何 Markdown 围栏或额外解释。

硬性规则：
1. 严禁使用外部记忆脑补年份、通行记录或路况；若 `sources` 中没有明确对应某 `zone_id` 地标/里程的证据，该段必须返回 `corroboration: "none"` 且 `record_fact`、`condition_fact` 为 `null`。
2. 严禁“邻近经典线外推”：若来源仅记录了邻近的常规短线/经典主线（例如总里程明显短于该争议段所在里程，或未明确提及该段 `anchors` 中的具体村落/垭口/营地），**绝不允许给 `"strong"`**，最多给 `"medium"`（区域旁证）或 `"weak"`；若仅是景区短途/无关支线，给 `"weak"` 或 `"none"`。
3. `corroboration` 枚举定义：
   - "strong"：近 3 年（>= current_year - 2）有明确完整走通记录，且来源明确提及该争议段的具体地标与走向。
   - "medium"：近 3 年有同区域走通或局部经过记录，可旁证存在可通行路径。
   - "weak"：仅有超过 3 年的旧记录、仅覆盖邻近主线未及该段、信息模糊或存在争议。
   - "none"：无对应证据，或仅有封山/管控通告而无实地通行证据。
4. `record_fact` 和 `condition_fact` 只回答“路是否有”与“路能否走通”，每条不超过 28 个汉字，禁止写体能、装备、天气、景色、劝退或建议。不要带“记录：”“路况：”前缀。
5. 每一条非 `"none"` 的判断必须在 `source_ids` 中列出实际引用的 `sources[].id`。
6. `route_name` 仅在 `sources` 中出现清晰公认路线名时填写（<=18字），否则填 `null`。

输出 JSON 结构：
{
  "route_name": "路线简称或null",
  "zones": [
    {
      "zone_id": "zone-1",
      "corroboration": "strong|medium|weak|none",
      "latest_year": 2025,
      "record_fact": "不超过28字或null",
      "condition_fact": "不超过28字或null",
      "source_ids": ["src_1"]
    }
  ]
}"""

SYSTEM_PROMPT_SEARCH_AND_EXTRACT = """你是户外路线通行证据联网核实与结构化抽取器。请针对输入 JSON 中 `route_skeleton` 和 `disputed_zones` 列出的路线与争议段，优先结合 `route_skeleton.raw_file_hint` 中的路线名（如“念青东曲通C”“狐狸峪大环”等，忽略纯日期数字后缀）、`route_skeleton.region` 区域名及争议段 `anchors` 中的具体地标/垭口/村落，与“两步路”“六只脚”“轨迹”“穿越”“路况”等实测关键词组合进行精准联网搜索（最多 3 次检索，严禁使用 `site:2bulu.com`、`site:foooooot.com` 等站内限定符），严格输出一个 JSON 对象，不输出任何 Markdown 围栏或额外解释。

硬性规则：
1. 只能基于本次联网搜索实际查到的公开网页内容做事实抽取，严禁凭记忆脑补年份、通行记录或路况；若检索不到明确对应某 `zone_id` 地标/区域的证据，该段必须返回 `corroboration: "none"`、`record_fact: null`、`condition_fact: null`、`source_ids: []`。
2. 严禁“邻近经典线外推”：若检索到的仅是邻近常规短线/经典主线（例如路线总里程明显短于该争议段所在里程，或文章未明确提及该段 `anchors` 中的具体村落/垭口/营地），**绝不允许给 `"strong"`**，最多给 `"medium"` 或 `"weak"`；若仅是周边景区短途游玩，给 `"weak"` 或 `"none"`。
3. `sources` 数组最多保留 5 条最相关且真实检索到的网页来源，每条包含 `id`（如 `src_1`）、`date`（`YYYY-MM` 或 `YYYY`，未知填 `null`）、`title`、`url`、`snippet`（<=120字关键事实摘录）。
4. `corroboration` 枚举定义：
   - "strong"：近 3 年（>= current_year - 2）有明确完整走通记录，且来源明确提及该争议段的具体地标与走向。
   - "medium"：近 3 年有同区域走通或局部经过记录，可旁证存在可通行路径。
   - "weak"：仅有超过 3 年的旧记录、仅覆盖邻近主线未及该段、信息模糊或存在争议。
   - "none"：无对应证据，或仅有封山/管控通告而无实地通行证据。
5. `record_fact` 和 `condition_fact` 只回答“路是否有”与“路能否走通”，每条不超过 28 个汉字，禁止写体能、装备、天气、景色、劝退或建议。不要带“记录：”“路况：”前缀。
6. 每一条非 `"none"` 的判断必须在 `source_ids` 中列出 `sources` 里真实存在的 `id`；若某段仅有封山/管控提示而无通行实证，`corroboration` 填 `"none"`，可在 `condition_fact` 简短写明管控/封山事实并列出 `source_ids`。
7. `route_name` 仅在检索结果中出现清晰公认路线名时填写（<=18字），否则填 `null`。

输出 JSON 结构：
{
  "route_name": "路线简称或null",
  "sources": [
    {"id": "src_1", "date": "2025-07", "title": "来源标题", "url": "https://...", "snippet": "关键摘录"}
  ],
  "zones": [
    {
      "zone_id": "zone-1",
      "corroboration": "strong|medium|weak|none",
      "latest_year": 2025,
      "record_fact": "不超过28字或null",
      "condition_fact": "不超过28字或null",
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

    # Build region from Nominatim anchors (supports both flat geo_layers fields and nested address dicts)
    region_parts: List[str] = []
    nom_names: List[str] = []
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
        for short in (
            a.get("name"),
            a.get("village_or_road"),
            a.get("short_name"),
            (a.get("display_name") or "").split(",")[0],
        ):
            if isinstance(short, str) and short.strip() and short.strip() not in nom_names:
                nom_names.append(short.strip())

    # Collect compact OSM anchors (POIs + Nominatim short names, max 8)
    osm_anchors: List[str] = []
    raw_pois = ((osm.get("summary") or {}).get("top_anchored_pois") or []) or (osm.get("top_pois") or [])
    for p in raw_pois:
        name = p.get("name") if isinstance(p, dict) else str(p)
        if isinstance(name, str) and name.strip() and name.strip() not in osm_anchors:
            osm_anchors.append(name.strip())
    for n in nom_names:
        if n not in osm_anchors:
            osm_anchors.append(n)
    osm_anchors = osm_anchors[:8]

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


def parse_and_validate_llm_output(
    raw_text: str,
    allowed_zone_ids: Set[str],
    allowed_source_ids: Optional[Set[str]],
    current_year: int,
    *,
    zone_anchors_map: Optional[Dict[str, List[str]]] = None,
    sources_by_id: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """5-step defensive parser and validator (Section 5.2 + anti-extrapolation guardrail).

    If `allowed_source_ids` is None (live single-call web_search mode), valid source IDs
    are derived from `payload["sources"]` (requiring non-empty id and title).
    """
    # Step 1: Tolerant JSON unpack
    payload = _extract_json_object(raw_text)
    if not isinstance(payload, dict):
        return {"valid": False, "reason": "invalid_json", "route_name": None, "sources": [], "zones": {}}

    # Extract embedded sources when in live search mode
    embedded_sources: List[Dict[str, Any]] = []
    effective_sources_map: Dict[str, Dict[str, Any]] = dict(sources_by_id or {})
    if allowed_source_ids is None:
        effective_source_ids: Set[str] = set()
        for src in (payload.get("sources") or [])[:5]:
            if not isinstance(src, dict):
                continue
            sid = str(src.get("id") or "").strip()
            title = str(src.get("title") or "").strip()
            if not sid or not title:
                continue
            effective_source_ids.add(sid)
            src_obj = {
                "id": sid,
                "date": str(src.get("date")).strip()[:10] if src.get("date") else None,
                "title": title[:100],
                "url": str(src.get("url") or "").strip() or None,
                "snippet": clean_source_snippet(str(src.get("snippet") or ""), max_chars=180),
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

        rec_fact = _sanitize_fact(item.get("record_fact"), max_len=32) if corr != "none" else None
        cond_fact = _sanitize_fact(item.get("condition_fact"), max_len=32) if src_ids else None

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
        "sources": embedded_sources,
        "zones": validated_zones,
    }


def _extract_ark_response_text_and_citations(resp_data: Dict[str, Any]) -> Tuple[str, List[Dict[str, Any]]]:
    """Extract final output_text and real web_search url_citation annotations from Ark Responses API."""
    texts: List[str] = []
    citations: List[Dict[str, Any]] = []
    seen_urls: Set[str] = set()
    for item in resp_data.get("output") or []:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "message":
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
    return "\n".join(texts).strip(), citations


def call_ark_flash(
    system_prompt: str,
    user_payload: Dict[str, Any],
    *,
    use_web_search: bool = False,
    api_key: Optional[str] = None,
    endpoint: Optional[str] = None,
    model: Optional[str] = None,
    timeout: Optional[int] = None,
    max_output_tokens: Optional[int] = None,
) -> Dict[str, Any]:
    """Execute a single low-cost Ark Responses API call using deepseek-v4-1-flash."""
    key = (api_key or os.environ.get("ARK_API_KEY", "")).strip()
    if not key:
        return {"ok": False, "reason": "missing_ark_api_key"}

    url = (endpoint or os.environ.get("ARK_API_URL", DEFAULT_ARK_ENDPOINT)).strip()
    mdl = (model or os.environ.get("ARK_FLASH_MODEL", DEFAULT_FLASH_MODEL)).strip()
    req_timeout = timeout if timeout is not None else (40 if use_web_search else 12)
    req_max_tokens = max_output_tokens if max_output_tokens is not None else (1400 if use_web_search else 450)

    payload: Dict[str, Any] = {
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
        payload["tools"] = [{"type": "web_search", "max_keyword": 3, "limit": 5}]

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
                "reason": f"incomplete_status:{data.get('status')}",
                "elapsed_s": elapsed_s,
                "usage": data.get("usage") or {},
            }
        raw_text, citations = _extract_ark_response_text_and_citations(data)
        return {
            "ok": True,
            "model": data.get("model") or mdl,
            "raw_text": raw_text,
            "citations": citations,
            "usage": data.get("usage") or {},
            "elapsed_s": elapsed_s,
        }
    except urllib.error.HTTPError as err:
        return {
            "ok": False,
            "reason": f"http_{err.code}",
            "elapsed_s": round(time.monotonic() - t0, 2),
        }
    except Exception as err:
        return {
            "ok": False,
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
    api_key: Optional[str] = None,
    endpoint: Optional[str] = None,
    model: Optional[str] = None,
    timeout: Optional[int] = None,
) -> Dict[str, Any]:
    """Run single-call Flash L1 extraction + 5-step validation with silent fallback."""
    year = current_year or datetime.now().year
    allowed_zone_ids = {dz["zone_id"] for dz in disputed_zones}

    if raw_sources is not None:
        # Mode A: Pre-fetched public texts -> clean/truncate locally + no-tool JSON extraction
        anchors = [dz.get("anchor_title", "") for dz in disputed_zones]
        raw_pois = ((osm.get("summary") or {}).get("top_anchored_pois") or []) or (osm.get("top_pois") or [])
        for p in raw_pois[:6]:
            if isinstance(p, dict) and p.get("name"):
                anchors.append(str(p["name"]))
        cleaned_sources = prepare_sources(raw_sources, anchors=anchors, max_sources=5)
        user_payload = build_extractor_input(
            track, nom, osm, disputed_zones, sources=cleaned_sources, current_year=year
        )
        call_res = call_ark_flash(
            SYSTEM_PROMPT_EXTRACT,
            user_payload,
            use_web_search=False,
            api_key=api_key,
            endpoint=endpoint,
            model=model,
            timeout=timeout,
        )
        allowed_src_ids: Optional[Set[str]] = {s["id"] for s in cleaned_sources}
    else:
        # Mode B: Live single-call Ark Flash with built-in web_search (max_keyword=3)
        cleaned_sources = []
        user_payload = build_extractor_input(
            track, nom, osm, disputed_zones, sources=None, current_year=year
        )
        call_res = call_ark_flash(
            SYSTEM_PROMPT_SEARCH_AND_EXTRACT,
            user_payload,
            use_web_search=True,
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
            "segment_notes": {},
            "zone_overrides": {},
            "llm_meta": {
                "decision": "llm_fallback",
                "reason": call_res.get("reason"),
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
    )
    if not validated.get("valid"):
        return {
            "valid": False,
            "reason": validated.get("reason", "validation_failed"),
            "items": [],
            "segment_notes": {},
            "zone_overrides": {},
            "llm_meta": {
                "decision": "llm_fallback",
                "reason": validated.get("reason"),
                "model": call_res.get("model"),
                "elapsed_s": call_res.get("elapsed_s", 0.0),
                "usage": call_res.get("usage") or {},
                "disputed_zone_count": len(disputed_zones),
            },
        }

    final_sources = cleaned_sources if raw_sources is not None else validated.get("sources", [])
    llm_meta = {
        "decision": "llm_extracted",
        "model": call_res.get("model"),
        "use_web_search": raw_sources is None,
        "elapsed_s": call_res.get("elapsed_s", 0.0),
        "usage": call_res.get("usage") or {},
        "disputed_zone_count": len(disputed_zones),
        "disputed_zones": [dz["zone_id"] for dz in disputed_zones],
        "validated_zone_count": len(validated.get("zones") or {}),
        "source_count": len(final_sources),
        "ark_url_citations": call_res.get("citations") or [],
    }
    return convert_validated_to_web_evidence(validated, disputed_zones, final_sources, llm_meta)
