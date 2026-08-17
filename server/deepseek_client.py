"""DeepSeek web-search adapter and evidence admission for the prototype API."""

from __future__ import annotations

import html
import ipaddress
import json
import os
import re
import socket
import ssl
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import unquote, urljoin, urlparse

try:
    from report_semantics import refresh_report_semantics
    from route_engine import RoutePoint, parse_route_geometry
    from similarity_engine import match_segment
except ModuleNotFoundError:
    from .report_semantics import refresh_report_semantics
    from .route_engine import RoutePoint, parse_route_geometry
    from .similarity_engine import match_segment

DEFAULT_ENDPOINT = "https://api.deepseek.com/responses"
DEFAULT_MODEL = "deepseek-v4-pro"
MAX_EVIDENCE_ITEMS = 24
EventCallback = Optional[Callable[[str, str, Dict], None]]


# #region debug-point C:deepseek-response
def _debug_event(hypothesis_id: str, message: str, data: Dict) -> None:
    try:
        payload = json.dumps(
            {
                "sessionId": "gpx-result-missing",
                "runId": os.environ.get("TRAIL_DEBUG_RUN_ID", "pre-fix"),
                "hypothesisId": hypothesis_id,
                "location": "server/deepseek_client.py",
                "msg": "[DEBUG] " + message,
                "data": data,
            },
            ensure_ascii=False,
        ).encode("utf-8")
        urllib.request.urlopen(
            urllib.request.Request(
                "http://127.0.0.1:7777/event",
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            ),
            timeout=0.5,
        ).read()
    except Exception:
        pass
# #endregion


def _json_schema(_segment_ids: Optional[List[str]] = None) -> Dict:
    candidate = {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "source_url",
            "source_title",
            "entity_id",
            "track_id",
            "route_file_url",
            "activity_date",
            "excerpt",
            "matched_anchors",
        ],
        "properties": {
            "source_url": {"type": "string"},
            "source_title": {"type": "string"},
            "entity_id": {"type": "string"},
            "track_id": {"type": ["string", "null"]},
            "route_file_url": {"type": ["string", "null"]},
            "activity_date": {"type": ["string", "null"]},
            "excerpt": {"type": "string"},
            "matched_anchors": {
                "type": "array",
                "items": {"type": "string"},
            },
        },
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["summary", "candidates"],
        "properties": {
            "summary": {"type": "string"},
            "candidates": {
                "type": "array",
                "items": candidate,
            },
        },
    }


def _prompt(report: Dict, search_packages: List[Dict]) -> str:
    route = report["route"]
    search_context = report.get("search_context", {})
    boxes = [
        package["bbox"]
        for package in search_packages
        if isinstance(package.get("bbox"), list) and len(package["bbox"]) == 4
    ]
    route_area = {
        "start": search_packages[0].get("start") if search_packages else None,
        "end": search_packages[-1].get("end") if search_packages else None,
        "bbox": [
            min(box[0] for box in boxes),
            min(box[1] for box in boxes),
            max(box[2] for box in boxes),
            max(box[3] for box in boxes),
        ]
        if boxes
        else None,
    }
    return f"""
你是越野路线公开证据检索器。请使用联网搜索，自主搜索两步路及其他公开轨迹网页。

目标路线：
{json.dumps(route, ensure_ascii=False)}

后台提取的地理锚点与检索词：
{json.dumps(search_context, ensure_ascii=False)}

路线级空间范围（仅用于消歧，不用于判断重合）：
{json.dumps(route_area, ensure_ascii=False)}

必须遵守：
1. 只返回 JSON，不返回 Markdown。
2. 每条 candidate 必须有可访问 source_url、source_title、稳定 entity_id 和网页原文 excerpt。
3. 找不到轨迹 ID 时 track_id 为 null，不得编造。
4. 找不到日期时 activity_date 为 null，不得用“近期”“多年”等模糊词代替。
5. 附近路线不证明目标连接段存在；到达两个节点不证明两点间有路。
6. 不输出评分、置信度、行动建议。
7. 不计算或修改里程、坡度、爬升、下降，不判断几何重合、方向、连续性或路线难度。
8. 搜索不到只写 summary，不得据此断言没路。
9. route_file_url 只填写可直接下载的 GPX/KML 文件地址；普通网页地址不得冒充轨迹文件。
10. 不得返回或推断 segment_id、重合里程区间或具体5km分段。
11. matched_anchors 只填写网页明确出现的输入地理锚点。
12. 原始 GPX 不会提供给你；只有后台可以把候选轨迹匹配到具体分段。
""".strip()


def _extract_output_text(response: Dict) -> str:
    if isinstance(response.get("output_text"), str):
        return response["output_text"]
    chunks: List[str] = []
    for item in response.get("output", []):
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        for content in item.get("content", []):
            if not isinstance(content, dict):
                continue
            text = content.get("text")
            if isinstance(text, str):
                chunks.append(text)
    return "\n".join(chunks)


def _parse_json_text(text: str) -> Dict:
    cleaned = text.strip()
    # #region debug-point C:parse-shape
    _debug_event(
        "C",
        "DeepSeek output text received",
        {
            "textLength": len(text),
            "cleanedLength": len(cleaned),
            "prefix": cleaned[:300],
            "suffix": cleaned[-300:],
        },
    )
    # #endregion
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        value = json.loads(cleaned)
    except json.JSONDecodeError:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start < 0 or end <= start:
            raise ValueError("DeepSeek 未返回可解析的 JSON")
        value = json.loads(cleaned[start : end + 1])
    if not isinstance(value, dict) or not (
        isinstance(value.get("candidates"), list)
        or isinstance(value.get("segments"), list)
    ):
        raise ValueError("DeepSeek JSON 缺少 candidates")
    return value


class DeepSeekClient:
    def __init__(self) -> None:
        self.api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
        self.endpoint = os.environ.get("DEEPSEEK_API_URL", DEFAULT_ENDPOINT)
        self.model = os.environ.get("DEEPSEEK_MODEL", DEFAULT_MODEL)
        self.last_model = self.model
        self.last_response: Dict = {}

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def search(
        self,
        report: Dict,
        search_packages: List[Dict],
        event_callback: EventCallback = None,
    ) -> Dict:
        if not self.configured:
            raise RuntimeError("未配置 DEEPSEEK_API_KEY")
        payload = {
            "model": self.model,
            "tools": [{"type": "web_search"}],
            "tool_choice": {"type": "web_search"},
            "input": _prompt(report, search_packages),
            "max_output_tokens": 12000,
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": "trail_evidence_result",
                    "strict": True,
                    "schema": _json_schema(),
                }
            },
        }
        try:
            response = self._request(payload)
            self.last_model = self.model
        except RuntimeError as error:
            message = str(error).lower()
            unsupported_pro = (
                self.model == "deepseek-v4-pro"
                and "deepseek-v4-pro" in message
                and ("not support" in message or "unsupported" in message)
            )
            if not unsupported_pro:
                raise
            payload["model"] = "deepseek-v4-flash"
            response = self._request(payload)
            self.last_model = "deepseek-v4-flash"
        search_response = response
        if event_callback:
            event_callback(
                "raw_response",
                "联网搜索返回",
                {
                    "model": self.last_model,
                    "response": search_response,
                },
            )
        # #region debug-point C:response-shape
        _debug_event(
            "C",
            "DeepSeek response structure",
            {
                "actualModel": self.last_model,
                "status": response.get("status"),
                "topLevelKeys": sorted(response.keys()),
                "outputTypes": [
                    item.get("type")
                    for item in response.get("output", [])
                    if isinstance(item, dict)
                ],
                "outputCount": len(response.get("output", [])),
                "hasOutputText": isinstance(response.get("output_text"), str),
                "incompleteDetails": response.get("incomplete_details"),
                "error": response.get("error"),
                "usage": response.get("usage"),
            },
        )
        # #endregion
        output_text = _extract_output_text(response)
        if not output_text.strip():
            synthesis_payload = {
                "model": self.last_model,
                "input": response.get("output", [])
                + [
                    {
                        "role": "user",
                        "content": (
                            "Use the completed web-search results above. "
                            "Do not search again. Return the final route-level "
                            "JSON now. Do not assign candidates to segments."
                        ),
                    }
                ],
                "tool_choice": "none",
                "max_output_tokens": 12000,
                "text": payload["text"],
            }
            # #region debug-point C:synthesis-retry
            _debug_event(
                "C",
                "Empty search output; starting synthesis retry",
                {
                    "actualModel": self.last_model,
                    "searchOutputCount": len(response.get("output", [])),
                },
            )
            # #endregion
            if event_callback:
                event_callback(
                    "synthesis",
                    "搜索完成，整理最终 JSON",
                    {
                        "model": self.last_model,
                        "search_output_count": len(response.get("output", [])),
                    },
                )
            response = self._request(synthesis_payload)
            output_text = _extract_output_text(response)
            if event_callback:
                event_callback(
                    "raw_response",
                    "结构化汇总返回",
                    {
                        "model": self.last_model,
                        "response": response,
                    },
                )
        self.last_response = {
            "search_response": search_response,
            "final_response": response,
        }
        result = _parse_json_text(output_text)
        if event_callback:
            event_callback("normalized", "最终 JSON", result)
        return result

    def _request(self, payload: Dict) -> Dict:
        request = urllib.request.Request(
            self.endpoint,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Authorization": "Bearer {}".format(self.api_key),
                "Content-Type": "application/json",
                "User-Agent": "TrailTrueGraph/1.0",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=180) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            body = error.read().decode("utf-8", errors="replace")[:1200]
            raise RuntimeError(
                "DeepSeek API 返回 HTTP {}: {}".format(error.code, body)
            ) from error
        except urllib.error.URLError as error:
            raise RuntimeError("无法连接 DeepSeek API: {}".format(error.reason)) from error


def _plain_text(content: bytes, content_type: str) -> str:
    decoded = content.decode("utf-8", errors="ignore")
    if "html" not in content_type.lower() and "<html" not in decoded[:500].lower():
        return re.sub(r"\s+", " ", decoded).strip()
    decoded = re.sub(
        r"<(script|style)\b[^>]*>.*?</\1>",
        " ",
        decoded,
        flags=re.I | re.S,
    )
    decoded = re.sub(r"<[^>]+>", " ", decoded)
    return re.sub(r"\s+", " ", html.unescape(decoded)).strip()


def _normalize_for_match(value: str) -> str:
    return re.sub(r"[\W_]+", "", value, flags=re.UNICODE).lower()


def _public_source_url(url: str) -> bool:
    parsed = urlparse(url)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
    ):
        return False
    if (
        os.environ.get("TRAIL_AI_MODE", "").lower() == "mock"
        and parsed.hostname in {"127.0.0.1", "localhost"}
    ):
        return True
    try:
        addresses = {
            item[4][0]
            for item in socket.getaddrinfo(
                parsed.hostname,
                parsed.port or (443 if parsed.scheme == "https" else 80),
                type=socket.SOCK_STREAM,
            )
        }
    except socket.gaierror:
        return False
    if not addresses:
        return False
    for address in addresses:
        ip = ipaddress.ip_address(address)
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            return False
    return True


class _PublicRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        if not _public_source_url(new_url):
            raise urllib.error.URLError("redirect target is not public")
        return super().redirect_request(
            request, file_pointer, code, message, headers, new_url
        )


def _fetch_public_url(
    url: str, max_bytes: int = 2_000_000
) -> Tuple[bytes, str, str]:
    if not _public_source_url(url):
        raise ValueError("source URL is not public")
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 TrailTrueGraph/1.0"},
        method="GET",
    )
    context = ssl.create_default_context()
    opener = urllib.request.build_opener(
        _PublicRedirectHandler(),
        urllib.request.HTTPSHandler(context=context),
    )
    with opener.open(request, timeout=8) as response:
        if not _public_source_url(response.geturl()):
            raise ValueError("redirect target is not public")
        body = response.read(max_bytes + 1)
        if len(body) > max_bytes:
            raise ValueError("source response is too large")
        return body, response.headers.get("Content-Type", ""), response.geturl()


def _retrieve_and_match(url: str, excerpt: str) -> Tuple[bool, bool]:
    try:
        body, content_type, _ = _fetch_public_url(url)
        text = _plain_text(body, content_type)
    except Exception:
        return False, False
    normalized_excerpt = _normalize_for_match(excerpt)
    if len(normalized_excerpt) < 8:
        return True, False
    return True, normalized_excerpt in _normalize_for_match(text)


def discover_route_file_url(page_url: str) -> Optional[str]:
    try:
        body, content_type, final_url = _fetch_public_url(page_url)
    except Exception:
        return None
    text = body.decode("utf-8", errors="ignore")
    if "html" not in content_type.lower() and "<html" not in text[:500].lower():
        return None
    candidates = re.findall(
        r"""(?i)(?:href|src|url|download_url|downloadUrl)\s*[:=]\s*
        ["']([^"']+\.(?:gpx|kml)(?:\?[^"']*)?)["']""",
        text,
        flags=re.X,
    )
    candidates += re.findall(
        r"""(?i)["'](https?://[^"']+\.(?:gpx|kml)(?:\?[^"']*)?)["']""",
        text,
    )
    for candidate in candidates:
        normalized = unquote(candidate.replace("\\/", "/").replace("&amp;", "&"))
        absolute = urljoin(final_url, normalized)
        if _public_source_url(absolute):
            return absolute
    return None


def retrieve_route_file_content(url: str) -> Tuple[str, str]:
    body, content_type, final_url = _fetch_public_url(url, 8 * 1024 * 1024)
    lowered = (content_type + " " + final_url).lower()
    text = body.decode("utf-8", errors="strict")
    stripped = text.lstrip().lower()
    if (
        "gpx" not in lowered
        and "kml" not in lowered
        and not stripped.startswith("<?xml")
        and not stripped.startswith("<gpx")
        and not stripped.startswith("<kml")
    ):
        raise ValueError("candidate URL is not a GPX/KML file")
    file_name = "candidate.kml" if "<kml" in stripped[:500] else "candidate.gpx"
    return text, file_name


def _retrieve_route_file(url: str) -> List[RoutePoint]:
    text, file_name = retrieve_route_file_content(url)
    return parse_route_geometry(text, file_name)


def _valid_date(value: object) -> Optional[str]:
    if not isinstance(value, str):
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    if parsed > datetime.now(timezone.utc).date():
        return None
    return parsed.isoformat()


def merge_ai_result(
    report: Dict,
    ai_result: Dict,
    model: str,
    search_packages: Optional[List[Dict]] = None,
    route_file_loader: Optional[Callable] = None,
    route_file_discoverer: Callable[[str], Optional[str]] = discover_route_file_url,
) -> Dict:
    if route_file_loader is None:
        route_file_loader = lambda url, _candidate: _retrieve_route_file(url)
    segment_map = {segment["id"]: segment for segment in report["segments"]}
    evidence: List[Dict] = []
    clues: List[Dict] = []
    rejected = 0
    candidate_identities = set()
    candidate_observation_count = 0
    clue_by_identity: Dict[Tuple[str, str], Dict] = {}
    allowed_anchors = {
        str(anchor)
        for anchor in report.get("search_context", {}).get(
            "geographic_anchors",
            [],
        )
    }

    def candidate_identity(candidate: Dict) -> Tuple[str, str]:
        source_url = str(candidate.get("source_url") or "").strip().rstrip("/")
        identity = str(
            candidate.get("entity_id")
            or candidate.get("track_id")
            or candidate.get("source_title")
            or ""
        ).strip()
        return source_url, identity

    def add_clue(candidate: Dict, reason: str) -> None:
        source_url = str(candidate.get("source_url") or "").strip()
        source_title = str(candidate.get("source_title") or "").strip()
        entity_id = str(candidate.get("entity_id") or "").strip()
        clue_identity = (
            source_url.rstrip("/"),
            entity_id or source_title,
        )
        existing = clue_by_identity.get(clue_identity)
        if existing:
            if reason not in existing["reasons"]:
                existing["reasons"].append(reason)
            return
        clue = {
            "id": "clue_{:03d}".format(len(clues) + 1),
            "segment_id": None,
            "segment_ids": [],
            "status": "clue",
            "reason": reason,
            "reasons": [reason],
            "source": {
                "provider": "public_web",
                "url": source_url,
                "title": source_title or "相关公开页面",
                "entity_id": entity_id or None,
                "track_id": candidate.get("track_id"),
                "route_file_url": candidate.get("route_file_url"),
            },
            "activity": {
                "date": _valid_date(candidate.get("activity_date")),
                "direction": "unknown",
            },
            "excerpt": str(candidate.get("excerpt") or "").strip()[:500],
            "matched_anchors": [
                str(anchor)
                for anchor in candidate.get("matched_anchors", [])
                if str(anchor).strip() in allowed_anchors
            ][:12],
        }
        clues.append(clue)
        clue_by_identity[clue_identity] = clue

    candidates = ai_result.get("candidates")
    if not isinstance(candidates, list):
        candidates = []
        for legacy_segment in ai_result.get("segments", []):
            if not isinstance(legacy_segment, dict):
                continue
            for candidate in legacy_segment.get("evidence", []):
                if isinstance(candidate, dict):
                    legacy = dict(candidate)
                    legacy.pop("segment_id", None)
                    legacy.pop("type", None)
                    legacy.pop("direction", None)
                    legacy.setdefault("matched_anchors", [])
                    candidates.append(legacy)

    seen_candidates = set()
    for candidate in candidates[:MAX_EVIDENCE_ITEMS]:
        candidate_observation_count += 1
        if not isinstance(candidate, dict):
            rejected += 1
            continue
        identity = candidate_identity(candidate)
        candidate_identities.add(identity)
        if identity in seen_candidates:
            continue
        seen_candidates.add(identity)
        url = str(candidate.get("source_url") or "").strip()
        title = str(candidate.get("source_title") or "").strip()
        entity_id = str(candidate.get("entity_id") or "").strip()
        excerpt = str(candidate.get("excerpt") or "").strip()
        if not url or not title or not entity_id or not excerpt:
            add_clue(candidate, "source_incomplete")
            continue
        retrieved, excerpt_matched = _retrieve_and_match(url, excerpt)
        if not retrieved or not excerpt_matched:
            add_clue(candidate, "source_unverified")
            continue
        activity_date = _valid_date(candidate.get("activity_date"))
        route_file_url = str(candidate.get("route_file_url") or "").strip()
        if not route_file_url:
            route_file_url = route_file_discoverer(url) or ""
            if route_file_url:
                candidate = {**candidate, "route_file_url": route_file_url}
            else:
                add_clue(candidate, "missing_route_file")
                if activity_date is None:
                    add_clue(candidate, "missing_date")
                continue
        try:
            candidate_points = route_file_loader(route_file_url, candidate)
        except Exception:
            add_clue(candidate, "route_file_unavailable")
            continue
        if activity_date is None:
            add_clue(candidate, "missing_date")
            continue
        matched_any = False
        for search_package in search_packages or []:
            overlap = match_segment(search_package, candidate_points)
            if overlap is None:
                continue
            matched_any = True
            segment_id = search_package["segment_id"]
            evidence_id = "ev_{:03d}".format(len(evidence) + 1)
            evidence_type = (
                "direct_overlap"
                if overlap["continuous"]
                else "partial_overlap"
            )
            item = {
                "id": evidence_id,
                "segment_id": segment_id,
                "type": evidence_type,
                "status": "admitted",
                "source": {
                    "provider": "public_web",
                    "url": url,
                    "title": title,
                    "entity_id": entity_id,
                    "track_id": candidate.get("track_id"),
                    "route_file_url": route_file_url,
                },
                "activity": {
                    "date": activity_date,
                    "direction": "unknown",
                },
                "overlap": overlap,
                "excerpt": excerpt[:500],
                "validation": {
                    "url_retrieved": True,
                    "excerpt_matched": True,
                    "identity_deduplicated": True,
                    "geometry_conflict": False,
                },
                "models": {
                    "primary": "deepseek",
                    "reviewer": None,
                    "agreement": "not_reviewed",
                },
            }
            evidence.append(item)
            segment_map[segment_id]["evidence_ids"].append(evidence_id)
        if not matched_any:
            add_clue(candidate, "geometry_no_overlap")

    recent_cutoff = datetime.now(timezone.utc).date() - timedelta(days=365)
    for segment in report["segments"]:
        items = [item for item in evidence if item["segment_id"] == segment["id"]]
        track_ids = {
            item["source"].get("track_id") or item["source"]["entity_id"]
            for item in items
        }
        recent_ids = {
            item["source"].get("track_id") or item["source"]["entity_id"]
            for item in items
            if item["activity"]["date"]
            and date.fromisoformat(item["activity"]["date"]) >= recent_cutoff
        }
        continuous_ids = {
            item["source"].get("track_id") or item["source"]["entity_id"]
            for item in items
            if item["overlap"].get("continuous")
        }
        if len(continuous_ids) >= 2 and recent_ids:
            status = "confirmed_traversed"
        elif track_ids:
            status = "partially_supported"
        else:
            status = "insufficient_evidence"
        segment["route_status"] = status
        segment["route_existence"] = {
            "admitted_track_count": len(track_ids),
            "recent_track_count": len(recent_ids),
            "latest_activity_date": max(
                (item["activity"]["date"] for item in items if item["activity"]["date"]),
                default=None,
            ),
            "coverage_ratio": max(
                (item["overlap"].get("coverage_ratio", 0) for item in items),
                default=0,
            ),
            "longest_continuous_km": max(
                (
                    item["overlap"].get("longest_continuous_km", 0)
                    for item in items
                ),
                default=0,
            ),
            "continuous_track_count": len(continuous_ids),
            "continuous_traversal_status": status,
        }
    recent_all = [
        item
        for item in evidence
        if item["activity"]["date"]
        and date.fromisoformat(item["activity"]["date"]) >= recent_cutoff
    ]
    admitted_identities = {
        (
            item["source"]["url"].rstrip("/"),
            item["source"]["entity_id"],
        )
        for item in evidence
    }
    recent_identities = {
        (
            item["source"]["url"].rstrip("/"),
            item["source"]["entity_id"],
        )
        for item in recent_all
    }
    report["evidence"] = evidence
    report["clues"] = clues
    report["evidence_summary"] = {
        "candidate_count": len(candidate_identities),
        "candidate_observation_count": candidate_observation_count,
        "admitted_count": len(admitted_identities),
        "recent_count": len(recent_identities),
        "priority_segment_admitted_count": 0,
        "clue_count": len(clues),
        "rejected_count": rejected,
    }
    report["provenance"]["ai_status"] = "completed"
    report["provenance"]["model"] = model
    report["provenance"]["ai_summary"] = str(ai_result.get("summary") or "")[:500]
    return refresh_report_semantics(report)
