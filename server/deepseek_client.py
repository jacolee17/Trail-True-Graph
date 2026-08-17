"""DeepSeek web-search adapter and evidence admission for the prototype API."""

from __future__ import annotations

import html
import ipaddress
import json
import math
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
    from route_engine import RoutePoint, parse_route_geometry
except ModuleNotFoundError:
    from .route_engine import RoutePoint, parse_route_geometry

DEFAULT_ENDPOINT = "https://api.deepseek.com/responses"
DEFAULT_MODEL = "deepseek-v4-pro"
MAX_EVIDENCE_ITEMS = 24
OVERLAP_TOLERANCE_M = 80.0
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


def _json_schema(segment_ids: Optional[List[str]] = None) -> Dict:
    segment_id_schema: Dict = {"type": "string"}
    if segment_ids:
        segment_id_schema["enum"] = segment_ids
    evidence = {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "segment_id",
            "type",
            "source_url",
            "source_title",
            "entity_id",
            "track_id",
            "route_file_url",
            "activity_date",
            "direction",
            "excerpt",
        ],
        "properties": {
            "segment_id": segment_id_schema,
            "type": {
                "type": "string",
                "enum": [
                    "direct_overlap",
                    "partial_overlap",
                    "node_support",
                    "explicit_closure",
                    "repeated_termination",
                    "connection_missing",
                ],
            },
            "source_url": {"type": "string"},
            "source_title": {"type": "string"},
            "entity_id": {"type": "string"},
            "track_id": {"type": ["string", "null"]},
            "route_file_url": {"type": ["string", "null"]},
            "activity_date": {"type": ["string", "null"]},
            "direction": {
                "type": "string",
                "enum": ["same", "reverse", "unknown"],
            },
            "excerpt": {"type": "string"},
        },
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["summary", "segments"],
        "properties": {
            "summary": {"type": "string"},
            "segments": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["segment_id", "search_summary", "evidence"],
                    "properties": {
                        "segment_id": segment_id_schema,
                        "search_summary": {"type": "string"},
                        "evidence": {"type": "array", "items": evidence},
                    },
                },
            },
        },
    }


def _prompt(report: Dict, search_packages: List[Dict]) -> str:
    route = report["route"]
    search_context = report.get("search_context", {})
    allowed_fields = {
        "schema_version",
        "route_id",
        "segment_id",
        "start_km",
        "end_km",
        "start",
        "end",
        "bbox",
        "sampled_points",
        "place_names",
        "terrain",
    }
    model_packages = [
        {
            key: value
            for key, value in package.items()
            if key in allowed_fields
        }
        for package in search_packages
    ]
    compact_packages = json.dumps(
        model_packages, ensure_ascii=False, separators=(",", ":")
    )
    return f"""
你是越野路线公开证据检索器。请使用联网搜索，自主搜索两步路及其他公开轨迹网页。

目标路线：
{json.dumps(route, ensure_ascii=False)}

后台提取的地理锚点与检索词：
{json.dumps(search_context, ensure_ascii=False)}

后台生成的每 5km 搜索包：
{compact_packages}

必须遵守：
1. 只返回 JSON，不返回 Markdown。
2. 每条 evidence 必须有可访问 source_url、source_title、稳定 entity_id 和网页原文 excerpt。
3. 找不到轨迹 ID 时 track_id 为 null，不得编造。
4. 找不到日期时 activity_date 为 null，不得用“近期”“多年”等模糊词代替。
5. 附近路线不证明目标连接段存在；到达两个节点不证明两点间有路。
6. 不输出评分、置信度、行动建议。
7. 不计算或修改里程、坡度、爬升、下降，也不判断几何重合。
8. 搜索不到只写 search_summary，不得据此断言没路。
9. route_file_url 只填写可直接下载的 GPX/KML 文件地址；普通网页地址不得冒充轨迹文件。
10. 每个 segment_id 必须来自输入搜索包。
11. 原始 GPX 不会提供给你；后台坐标与地形计算结果是唯一空间事实。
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
    if not isinstance(value, dict) or not isinstance(value.get("segments"), list):
        raise ValueError("DeepSeek JSON 缺少 segments")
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
        segment_ids = [package["segment_id"] for package in search_packages]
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
                    "schema": _json_schema(segment_ids),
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
                            "Do not search again. Return the final JSON now. "
                            "Use only these segment_id values: "
                            + ", ".join(segment_ids)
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


def _point_to_segment_m(
    latitude: float,
    longitude: float,
    start: RoutePoint,
    end: RoutePoint,
) -> float:
    reference_latitude = math.radians(latitude)
    scale_x = 111_320 * math.cos(reference_latitude)
    scale_y = 110_540
    start_x = (start.longitude - longitude) * scale_x
    start_y = (start.latitude - latitude) * scale_y
    end_x = (end.longitude - longitude) * scale_x
    end_y = (end.latitude - latitude) * scale_y
    delta_x = end_x - start_x
    delta_y = end_y - start_y
    length_squared = delta_x * delta_x + delta_y * delta_y
    if length_squared <= 0:
        return math.hypot(start_x, start_y)
    ratio = max(
        0.0,
        min(1.0, -(start_x * delta_x + start_y * delta_y) / length_squared),
    )
    return math.hypot(
        start_x + ratio * delta_x,
        start_y + ratio * delta_y,
    )


def _distance_to_route_m(
    coordinate: Dict[str, float],
    candidate_points: List[RoutePoint],
) -> float:
    latitude = coordinate["latitude"]
    longitude = coordinate["longitude"]
    nearest = float("inf")
    for start, end in zip(candidate_points, candidate_points[1:]):
        if end.break_before:
            continue
        if (
            abs(start.latitude - latitude) > 0.02
            and abs(end.latitude - latitude) > 0.02
        ) or (
            abs(start.longitude - longitude) > 0.02
            and abs(end.longitude - longitude) > 0.02
        ):
            continue
        nearest = min(
            nearest,
            _point_to_segment_m(latitude, longitude, start, end),
        )
        if nearest <= OVERLAP_TOLERANCE_M:
            return nearest
    return nearest


def _geometry_overlap(
    search_package: Dict,
    candidate_points: List[RoutePoint],
) -> Optional[Dict[str, float]]:
    covered = []
    for unit in search_package.get("micro_segments", []):
        distance = _distance_to_route_m(unit["center"], candidate_points)
        if distance <= OVERLAP_TOLERANCE_M:
            covered.append(unit)
    if not covered:
        return None
    runs: List[List[Dict]] = []
    for unit in sorted(covered, key=lambda item: item["start_m"]):
        if not runs or unit["start_m"] > runs[-1][-1]["end_m"] + 1:
            runs.append([unit])
        else:
            runs[-1].append(unit)
    longest = max(
        runs,
        key=lambda run: sum(unit["length_m"] for unit in run),
    )
    start_m = longest[0]["start_m"]
    end_m = longest[-1]["end_m"]
    covered_m = sum(unit["length_m"] for unit in longest)
    segment_length_m = max(
        1,
        (search_package["end_km"] - search_package["start_km"]) * 1000,
    )
    return {
        "start_km": round(start_m / 1000, 2),
        "end_km": round(end_m / 1000, 2),
        "length_km": round(covered_m / 1000, 2),
        "coverage_ratio": round(min(1.0, covered_m / segment_length_m), 3),
    }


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


def _priority(segment: Dict) -> Tuple[int, str, str, str]:
    status = segment["route_status"]
    terrain = segment["terrain"]
    slope = terrain.get("max_slope_percent") or 0
    descent = terrain.get("descent_m") or 0
    difficult = slope >= 35 or descent >= 600
    if status == "possible_no_route" and difficult:
        return 4, "highest", "可能没路", "路线证据不足与陡峭地形叠加。"
    if status == "possible_no_route":
        return 3, "high", "可能没路", "存在可核验的负面连接证据。"
    if status == "insufficient_evidence":
        return 2, "unknown", "暂时没找到对应轨迹", "这一段暂时没有找到能对上的公开轨迹。"
    if status == "partially_supported":
        return 1, "elevated", "找到部分对应轨迹", "公开轨迹只覆盖了这一段的一部分。"
    if difficult:
        return 1, "elevated", "有重复通过记录", "路线存在重复通过证据，同时包含较大地形负荷。"
    return 0, "normal", "有重复通过记录", "存在可核验的重复通过记录。"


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
    search_package_map = {
        package["segment_id"]: package for package in (search_packages or [])
    }
    evidence: List[Dict] = []
    clues: List[Dict] = []
    rejected = 0
    seen_entities = set()
    candidate_identities = set()
    candidate_observation_count = 0
    clue_by_identity: Dict[Tuple[str, str], Dict] = {}

    def register_candidate(candidate: Dict) -> None:
        source_url = str(candidate.get("source_url") or "").strip().rstrip("/")
        identity = str(
            candidate.get("entity_id")
            or candidate.get("track_id")
            or candidate.get("source_title")
            or ""
        ).strip()
        candidate_identities.add((source_url, identity))

    def add_clue(candidate: Dict, segment_id: Optional[str], reason: str) -> None:
        source_url = str(candidate.get("source_url") or "").strip()
        source_title = str(candidate.get("source_title") or "").strip()
        entity_id = str(candidate.get("entity_id") or "").strip()
        clue_identity = (
            source_url.rstrip("/"),
            entity_id or source_title,
        )
        existing = clue_by_identity.get(clue_identity)
        if existing:
            if segment_id and segment_id not in existing["segment_ids"]:
                existing["segment_ids"].append(segment_id)
            if reason not in existing["reasons"]:
                existing["reasons"].append(reason)
            return
        clue = {
            "id": "clue_{:03d}".format(len(clues) + 1),
            "segment_id": segment_id,
            "segment_ids": [segment_id] if segment_id else [],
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
                "direction": candidate.get("direction", "unknown"),
            },
            "excerpt": str(candidate.get("excerpt") or "").strip()[:500],
        }
        clues.append(clue)
        clue_by_identity[clue_identity] = clue

    for ai_segment in ai_result.get("segments", []):
        if not isinstance(ai_segment, dict):
            continue
        segment_id = ai_segment.get("segment_id")
        segment = segment_map.get(segment_id)
        if not segment:
            rejected += 1
            for candidate in ai_segment.get("evidence", [])[:MAX_EVIDENCE_ITEMS]:
                if candidate_observation_count >= MAX_EVIDENCE_ITEMS:
                    break
                candidate_observation_count += 1
                if isinstance(candidate, dict):
                    register_candidate(candidate)
                    add_clue(candidate, None, "segment_unmatched")
            continue
        segment["summary"] = str(ai_segment.get("search_summary") or segment["summary"])[:180]
        for candidate in ai_segment.get("evidence", [])[:MAX_EVIDENCE_ITEMS]:
            if candidate_observation_count >= MAX_EVIDENCE_ITEMS:
                break
            candidate_observation_count += 1
            if not isinstance(candidate, dict):
                rejected += 1
                continue
            register_candidate(candidate)
            url = str(candidate.get("source_url") or "").strip()
            title = str(candidate.get("source_title") or "").strip()
            entity_id = str(candidate.get("entity_id") or "").strip()
            excerpt = str(candidate.get("excerpt") or "").strip()
            if not url or not title or not entity_id or not excerpt:
                add_clue(candidate, segment_id, "source_incomplete")
                continue
            identity = (url.rstrip("/"), entity_id, segment_id)
            if identity in seen_entities:
                continue
            retrieved, excerpt_matched = _retrieve_and_match(url, excerpt)
            if not retrieved or not excerpt_matched:
                add_clue(candidate, segment_id, "source_unverified")
                continue

            activity_date = _valid_date(candidate.get("activity_date"))
            if activity_date is None:
                add_clue(candidate, segment_id, "missing_date")
                continue
            route_file_url = str(candidate.get("route_file_url") or "").strip()
            if not route_file_url:
                route_file_url = route_file_discoverer(url) or ""
                if route_file_url:
                    candidate = {**candidate, "route_file_url": route_file_url}
                else:
                    add_clue(candidate, segment_id, "missing_route_file")
                    continue
            search_package = search_package_map.get(segment_id)
            if not search_package:
                add_clue(candidate, segment_id, "missing_search_geometry")
                continue
            try:
                candidate_points = route_file_loader(route_file_url, candidate)
            except Exception:
                add_clue(candidate, segment_id, "route_file_unavailable")
                continue
            overlap = _geometry_overlap(search_package, candidate_points)
            if overlap is None:
                add_clue(candidate, segment_id, "geometry_no_overlap")
                continue

            seen_entities.add(identity)
            evidence_id = "ev_{:03d}".format(len(evidence) + 1)
            evidence_type = (
                "direct_overlap"
                if overlap["coverage_ratio"] >= 0.8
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
                    "direction": candidate.get("direction", "unknown"),
                },
                "overlap": {
                    "start_km": overlap["start_km"],
                    "end_km": overlap["end_km"],
                    "length_km": overlap["length_km"],
                    "coverage_ratio": overlap["coverage_ratio"],
                    "method": "backend_geometry_v1",
                },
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
            segment["evidence_ids"].append(evidence_id)

    today = datetime.now(timezone.utc).date()
    recent_cutoff = today - timedelta(days=365)
    negative_types = {"explicit_closure", "repeated_termination", "connection_missing"}
    for segment in report["segments"]:
        items = [item for item in evidence if item["segment_id"] == segment["id"]]
        overlap_items = [
            item for item in items if item["overlap"]["method"] != "textual_only"
        ]
        recent_items = [
            item
            for item in overlap_items
            if item["activity"]["date"]
            and date.fromisoformat(item["activity"]["date"]) >= recent_cutoff
        ]
        negative_count = sum(item["type"] in negative_types for item in items)
        if negative_count and not overlap_items:
            status = "possible_no_route"
        elif len(overlap_items) >= 2 and recent_items:
            status = "confirmed_traversed"
        elif overlap_items:
            status = "partially_supported"
        else:
            status = "insufficient_evidence"
        segment["route_status"] = status
        segment["route_existence"] = {
            "admitted_track_count": len(overlap_items),
            "recent_track_count": len(recent_items),
            "latest_activity_date": max(
                (item["activity"]["date"] for item in overlap_items if item["activity"]["date"]),
                default=None,
            ),
            "continuous_traversal_status": status,
        }
        _, priority, conclusion, summary = _priority(segment)
        segment["priority"] = priority
        segment["conclusion"] = conclusion
        segment["summary"] = summary

    ranked = sorted(
        report["segments"],
        key=lambda item: (
            _priority(item)[0],
            item["terrain"].get("max_slope_percent") or 0,
            item["terrain"].get("descent_m") or 0,
        ),
        reverse=True,
    )
    priority_segment = ranked[0]
    if all(
        segment["route_status"] == "insufficient_evidence"
        for segment in report["segments"]
    ):
        overall_conclusion = "网上暂时没找到能和这条路线完整对上的轨迹"
    else:
        overall_conclusion = priority_segment["summary"].rstrip("。")
    report["overall"] = {
        "conclusion": overall_conclusion,
        "summary": "{} km–{} km：{}".format(
            priority_segment["start_km"],
            priority_segment["end_km"],
            priority_segment["summary"],
        ),
        "priority_segment_id": priority_segment["id"],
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
        "priority_segment_admitted_count": len(priority_segment["evidence_ids"]),
        "clue_count": len(clues),
        "rejected_count": rejected,
    }
    report["provenance"]["ai_status"] = "completed"
    report["provenance"]["model"] = model
    report["provenance"]["ai_summary"] = str(ai_result.get("summary") or "")[:500]
    return report
