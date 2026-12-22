"""Local API and static server for the first end-to-end Trail True Graph build."""

from __future__ import annotations

import gzip
import io
import json
import mimetypes
import os
import re
import secrets
import threading
import time
import traceback
import uuid
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
import urllib.error
import urllib.request
from urllib.parse import parse_qs, unquote, urlparse

from deepseek_client import (
    AgyOpenAIClient,
    ArkDeepSeekClient,
    ArkFlashClient,
    DeepSeekClient,
    DoubaoClient,
    GeminiClient,
    extract_public_page,
    merge_ai_result,
    retrieve_route_file_content,
)
from report_semantics import (
    apply_editorial_risk,
    apply_report_presentation,
    apply_web_text_segment_inference,
    refresh_report_semantics,
)
from report_integrity import validate_report_integrity
from editorial_scoring import CALIBRATION_VERSION, calibrate_editorial_risk
from place_node_mapper import (
    empty_place_node_mapping,
    normalize_place_node_mapping,
)
from route_engine import GEOMETRY_VERSION, analyze_route
from runtime_paths import resolve_runtime_root
from search_cache import (
    EvidenceSearchCache,
    canonical_source_url,
    merge_candidates,
)
from similarity_engine import apply_library_matches, match_library
from audit_store import AuditStore, render_admin_reports_html
from track_library import TrackLibrary
from geo_risk import (
    CANDIDATE_CONFIG as OPEN_GEO_CONFIG,
    FeedbackIndex,
    MAX_COMPACT_ROUTE_POINTS,
    ReportGeoIndex,
    UserTrackPool,
    build_backend_report as build_open_geo_backend_report,
    compact_route_to_gpx,
    get_geo_proxy_status,
    get_l1_flash_status,
    get_reverse_geocode_status,
    read_bytes_auto,
    read_json_auto,
    read_text_auto,
    resolve_any_path,
    run_open_geo_pipeline,
    strip_gz_suffix,
    write_json_gz,
    write_text_gz,
)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


class OpenGeoProvider:
    """Zero-API-key open geospatial multi-layer analyzer (Copernicus DEM + OSM + OSM Traces v0.6 + Nominatim)."""

    provider_name = "open_geo"
    model = OPEN_GEO_CONFIG.config_id
    configured = True
    api_key = ""


ROOT = Path(__file__).resolve().parents[1]
XHS_STUDIO_HTML = ROOT / "marketing" / "xhs-studio" / "index.html"


def _load_xhs_studio_html(auth_required: bool) -> Optional[bytes]:
    """Load bundled Xiaohongshu Studio HTML with same-origin API and admin auth flags."""
    if not XHS_STUDIO_HTML.is_file():
        return None
    html = XHS_STUDIO_HTML.read_text(encoding="utf-8")
    auth_flag = "true" if auth_required else "false"
    flag = (
        "<script>window.__YOULUME_SAME_ORIGIN_API__ = true; "
        f"window.__YOULUME_ADMIN_AUTH_REQUIRED__ = {auth_flag};</script>"
    )
    if "</head>" in html and "window.__YOULUME_SAME_ORIGIN_API__ = true" not in html:
        html = html.replace("</head>", f"  {flag}\n</head>", 1)
    return html.encode("utf-8")


_MAP_TILE_ALLOWLIST = ("opentopomap", "arcgis-topo", "carto-voyager", "osm")


def _detect_tile_mime(data: bytes) -> Optional[str]:
    if len(data) < 64:
        return None
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def _build_map_tile_upstream_url(provider: str, z: int, x: int, y: int) -> Optional[str]:
    hosts = ("a", "b", "c")
    host = hosts[(x + y) % 3]
    if provider == "opentopomap":
        return f"https://{host}.tile.opentopomap.org/{z}/{x}/{y}.png"
    if provider == "arcgis-topo":
        return f"https://server.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile/{z}/{y}/{x}"
    if provider == "carto-voyager":
        return f"https://{host}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}.png"
    if provider == "osm":
        return f"https://tile.openstreetmap.org/{z}/{x}/{y}.png"
    return None


def _fetch_cached_map_tile(provider: str, z: int, x: int, y: int) -> Optional[Tuple[bytes, str]]:
    """Fetch and disk-cache an allowlisted raster map tile for same-origin cover rendering."""
    if provider not in _MAP_TILE_ALLOWLIST:
        return None
    if z < 0 or z > 17:
        return None
    max_idx = (1 << z) - 1
    if x < 0 or x > max_idx or y < 0 or y > max_idx:
        return None

    tile_dir = GEO_CACHE_ROOT / "map-tiles"
    cache_file = tile_dir / f"{provider}_{z}_{x}_{y}.tile"
    if cache_file.is_file():
        try:
            raw = cache_file.read_bytes()
            mime = _detect_tile_mime(raw)
            if mime:
                return raw, mime
        except OSError:
            pass

    url = _build_map_tile_upstream_url(provider, z, x, y)
    if not url:
        return None

    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "TrailTrueGraph-XHS-Studio/1.0 (+https://github.com/jacolee17/Trail-True-Graph)",
            "Accept": "image/png,image/jpeg,image/webp,*/*",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = resp.read(2 * 1024 * 1024)
    except (urllib.error.URLError, TimeoutError, OSError):
        return None

    mime = _detect_tile_mime(data)
    if not mime:
        return None

    try:
        tile_dir.mkdir(parents=True, exist_ok=True)
        tmp_path = tile_dir / f".{provider}_{z}_{x}_{y}_{uuid.uuid4().hex[:8]}.tmp"
        tmp_path.write_bytes(data)
        os.replace(tmp_path, cache_file)
    except OSError:
        pass
    return data, mime


def _load_local_dotenv(env_path: Path) -> None:
    """Load key=value pairs from local .env files without overriding non-empty exported shell vars."""
    if not env_path.is_file():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if len(val) >= 2 and ((val[0] == val[-1] == '"') or (val[0] == val[-1] == "'")):
                val = val[1:-1]
            if key and not os.environ.get(key, "").strip():
                os.environ[key] = val
    except OSError:
        pass


for _candidate_env in (
    ROOT / ".env.local",
    ROOT / ".env",
    ROOT / "server" / ".env.local",
    ROOT / "server" / ".env",
):
    _load_local_dotenv(_candidate_env)

RUNTIME_LOCATION = resolve_runtime_root(ROOT)
RUNTIME = RUNTIME_LOCATION.path
UPLOADS = RUNTIME / "uploads"
REPORTS = RUNTIME / "reports"
REPORTS_ARCHIVE = RUNTIME / "reports-archive"
AUDIT = RUNTIME / "audit"
TRACK_LIBRARY_ROOT = RUNTIME / "track-library"
USER_TRACK_POOL_ROOT = RUNTIME / "user-track-pool"
SEARCH_CACHE_ROOT = RUNTIME / "search-cache"
GEO_CACHE_ROOT = RUNTIME / "geo-cache"
FEEDBACK_INDEX_PATH = RUNTIME / "feedback_index.sqlite"
WEB_EVIDENCE_ROOT = ROOT / "server" / "web_evidence"
PUBLIC_REPORTS_SEED = ROOT / "server" / "public_reports_seed.json"
EXAMPLES = ROOT / "server" / "examples"
HOST = os.environ.get("TRAIL_HOST", "127.0.0.1")
PORT = int(os.environ.get("TRAIL_PORT", "4180"))
AI_MODE = os.environ.get("TRAIL_AI_MODE", "deepseek").strip().lower()
ENABLE_USER_TRACES = _env_bool("TRAIL_ENABLE_USER_TRACES", True)
INGEST_USER_TRACES = _env_bool("TRAIL_INGEST_USER_TRACES", True)
MAX_BODY_BYTES = 64 * 1024 * 1024
UPLOAD_SESSION_TTL_SECONDS = int(os.environ.get("TRAIL_UPLOAD_SESSION_TTL", "900") or "900")
UPLOAD_SESSION_COMPLETED_GRACE_SECONDS = 30 * 60
MAX_UPLOAD_SESSIONS = 2000
UPLOAD_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
PUBLIC_BASE_URL = os.environ.get("TRAIL_PUBLIC_BASE_URL", "").strip().rstrip("/")
MAX_AI_LOG_EVENTS = 120
MAX_AI_LOG_STRING = 12000
MAX_AI_LOG_PAYLOAD_BYTES = 120000
DELIVERY_VERSION = "analysis-delivery/2.0"
REDACTED_AI_FIELDS = {
    "agy_api_key",
    "amap_web_key",
    "amap_web_secret",
    "ark_api_key",
    "api_key",
    "authorization",
    "deepseek_api_key",
    "gemini_api_key",
    "input",
    "instructions",
    "prompt",
    "raw_content",
    "tencent_map_key",
    "tencent_map_sk",
    "user",
}

JOBS: Dict[str, Dict] = {}
JOBS_LOCK = threading.Lock()
UPLOAD_SESSIONS: Dict[str, Dict] = {}
UPLOAD_SESSIONS_LOCK = threading.Lock()
MOCK_TRACKS: Dict[str, str] = {}
OPEN_GEO = OpenGeoProvider()
DEEPSEEK = (
    ArkDeepSeekClient()
    if os.environ.get("ARK_API_KEY", "").strip()
    else DeepSeekClient()
)
DOUBAO = DoubaoClient()
FLASH = ArkFlashClient()
AGY = AgyOpenAIClient()
GEMINI = GeminiClient()
TRACK_LIBRARY = TrackLibrary(TRACK_LIBRARY_ROOT)
USER_TRACK_POOL = UserTrackPool(USER_TRACK_POOL_ROOT)
SEARCH_CACHE = EvidenceSearchCache(SEARCH_CACHE_ROOT)
REPORT_GEO_INDEX = ReportGeoIndex(
    REPORTS,
    RUNTIME / "reports_geo_index.json",
    PUBLIC_REPORTS_SEED,
    archive_dir=REPORTS_ARCHIVE,
)
_DEFAULT_FEEDBACK_INDEX = FeedbackIndex(FEEDBACK_INDEX_PATH)
FEEDBACK_INDEX = _DEFAULT_FEEDBACK_INDEX
_FEEDBACK_INDEX_LOCK = threading.Lock()
_FEEDBACK_INDEX_CACHE: Dict[str, FeedbackIndex] = {}
_AUDIT_STORE_LOCK = threading.Lock()
_AUDIT_STORE_CACHE: Dict[Tuple[str, str, str, str], AuditStore] = {}


def _get_feedback_index() -> FeedbackIndex:
    if FEEDBACK_INDEX is not _DEFAULT_FEEDBACK_INDEX:
        return FEEDBACK_INDEX
    default_reports = RUNTIME / "reports"
    if REPORTS != default_reports:
        db_path = REPORTS.parent / "feedback_index.sqlite"
        key = str(db_path)
        with _FEEDBACK_INDEX_LOCK:
            idx = _FEEDBACK_INDEX_CACHE.get(key)
            if idx is None:
                idx = FeedbackIndex(db_path)
                _FEEDBACK_INDEX_CACHE[key] = idx
            return idx
    return FEEDBACK_INDEX


def _get_audit_store() -> AuditStore:
    default_reports = RUNTIME / "reports"
    default_archive = RUNTIME / "reports-archive"
    archive_dir = (
        REPORTS.parent / "reports-archive"
        if REPORTS != default_reports and REPORTS_ARCHIVE == default_archive
        else REPORTS_ARCHIVE
    )
    fb_path = _get_feedback_index().db_path
    key = (str(AUDIT), str(REPORTS), str(archive_dir), str(UPLOADS))
    with _AUDIT_STORE_LOCK:
        store = _AUDIT_STORE_CACHE.get(key)
        if store is None:
            store = AuditStore(
                AUDIT,
                REPORTS,
                archive_dir,
                UPLOADS,
                user_tracks_dir=USER_TRACK_POOL_ROOT / "tracks",
                geo_cache_dir=GEO_CACHE_ROOT,
                feedback_index_path=fb_path,
            )
            _AUDIT_STORE_CACHE[key] = store
        return store
MODEL_PROVIDERS = {
    "open-geo-v7": OPEN_GEO,
    "open-geo": OPEN_GEO,
    "deepseek-v4-pro": DEEPSEEK,
    "deepseek-v4.1-flash": FLASH,
    "deepseek-v4.1-flash-1214": FLASH,
    "deepseek-v4-1-flash-261214": FLASH,
    "deepseek-v4-1-flash-economy-261214": FLASH,
    "deepseek-v4-1-flash-1214-261214": FLASH,
    "deepseek-v4-1-flash-260910": FLASH,
    "doubao-seed-2.1-pro": DOUBAO,
    "doubao-seed-2-1-pro-260628": DOUBAO,
    "agy-custom": AGY,
    "agy": AGY,
    "gemini-2.5-flash": GEMINI,
    "gemini-2.5-pro": GEMINI,
    "gemini": GEMINI,
}
PUBLIC_MODEL_ALIASES = (
    "open-geo-v7",
    "deepseek-v4.1-flash",
    "deepseek-v4-pro",
    "doubao-seed-2.1-pro",
    "agy-custom",
    "gemini-2.5-flash",
)
DEFAULT_MODEL_ALIAS = (
    os.environ.get("TRAIL_DEFAULT_MODEL", "deepseek-v4.1-flash").strip()
    or "deepseek-v4.1-flash"
)
if DEFAULT_MODEL_ALIAS not in MODEL_PROVIDERS:
    DEFAULT_MODEL_ALIAS = "deepseek-v4.1-flash"

STAGES = {
    "queued": (1, 8, 5, "等待分析任务"),
    "parsing": (2, 8, 16, "解析 GPX / KML"),
    "geometry_analyzing": (3, 8, 32, "计算距离、高程与分段"),
    "evidence_searching": (4, 8, 52, "AI 正在检索公开轨迹证据"),
    "evidence_validating": (5, 8, 72, "重新访问来源并核对引用"),
    "report_building": (6, 8, 88, "按事实规则生成报告"),
    "succeeded": (8, 8, 100, "分析完成"),
    "failed": (8, 8, 100, "分析失败"),
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write_json(path: Path, value: Dict) -> Path:
    return write_json_gz(path, value)


def _prepare_report_for_delivery(report: Dict) -> Dict:
    current = (
        report.get("delivery_version") == DELIVERY_VERSION
        and all("grade_abs_mean_percent" in s.get("terrain", {}) for s in report.get("segments", []))
        and (
            (report.get("editorial_risk") or {}).get("status") != "completed"
            or (report.get("editorial_risk", {}).get("score_calibration") or {}).get("method") == CALIBRATION_VERSION
        )
    )
    if current:
        prepared = deepcopy(report)
        prepared["integrity"] = validate_report_integrity(prepared)
        return prepared
    prepared = deepcopy(report)
    prepared["legacy_analysis"] = {
        "editorial_risk": deepcopy(report.get("editorial_risk", {})),
        "provenance": deepcopy(report.get("provenance", {})),
        "integrity": deepcopy(report.get("integrity", {})),
        "route": deepcopy(report.get("route", {})),
        "evidence": deepcopy(report.get("evidence", [])),
    }
    job_id = str(report.get("job_id") or "")
    source_format = report.get("route", {}).get("source_format")
    if re.fullmatch(r"job_[a-f0-9]+", job_id) and source_format in {"gpx", "kml"}:
        upload = UPLOADS / (job_id + "." + source_format)
        if not upload.is_file():
            gz_upload = UPLOADS / (job_id + "." + source_format + ".gz")
            if gz_upload.is_file():
                upload = gz_upload
        if upload.is_file():
            try:
                fresh, packages = analyze_route(
                    read_text_auto(upload),
                    strip_gz_suffix(upload.name),
                )
                for key in ("route", "segments", "terrain_summary", "profile",
                            "normalization", "analysis_grid", "search_context"):
                    prepared[key] = fresh[key]
                prepared["evidence"] = []
                prepared = apply_library_matches(prepared, _match_private_library(packages))
                prepared["provenance"].update({
                    key: fresh["provenance"][key]
                    for key in ("geometry_engine_version", "elevation_method", "slope_method")
                })
                prepared["geometry_migration"] = "recomputed_from_upload"
            except (OSError, ValueError):
                prepared["geometry_migration"] = "source_unavailable"
    if prepared.get("geometry_migration") != "recomputed_from_upload":
        prepared["geometry_migration"] = (
            "current" if report.get("provenance", {}).get("geometry_engine_version") == GEOMETRY_VERSION
            else "legacy_unverified"
        )
    for segment in prepared.get("segments", []):
        terrain = segment.setdefault("terrain", {})
        terrain.setdefault("grade_abs_mean_percent", None)
        segment.pop("editorial_risk", None)
        segment.pop("text_inference", None)
    prepared.setdefault("terrain_summary", {}).setdefault("grade_abs_mean_percent", None)
    original_clues = prepared.get("clues", [])
    unique_clues = {}
    order = []
    for clue in original_clues:
        identity = canonical_source_url(
            (clue.get("source") or {}).get("url", "")
        )
        if not identity:
            continue
        normalized = deepcopy(clue)
        normalized["status"] = {
            "verified_web_clue": "verified", "blocked_web_clue": "blocked",
        }.get(normalized.get("status"), normalized.get("status", "search_result_only"))
        normalized.setdefault("source", {})["url"] = identity
        if identity not in unique_clues:
            order.append(identity)
            unique_clues[identity] = normalized
        elif normalized.get("status") == "verified":
            unique_clues[identity] = normalized
    prepared["clues"] = [unique_clues[item] for item in order]
    summary = prepared.setdefault("evidence_summary", {})
    summary["candidate_observation_count"] = max(
        int(summary.get("candidate_observation_count") or 0),
        int(summary.get("candidate_count") or 0),
        len(original_clues),
    )
    summary["candidate_count"] = len(prepared["clues"])
    summary["clue_count"] = len(prepared["clues"])
    summary["verified_web_clue_count"] = sum(
        item.get("status") == "verified"
        for item in prepared["clues"]
    )
    summary["search_result_only_count"] = sum(
        item.get("status") == "search_result_only"
        for item in prepared["clues"]
    )
    summary["blocked_web_clue_count"] = sum(
        item.get("status") == "blocked"
        for item in prepared["clues"]
    )

    mapping = prepared.get("place_node_mapping") or {}
    if mapping.get("source_routes"):
        sources = [
            {
                "source_url": (item.get("source") or {}).get("url"),
                "source_title": (item.get("source") or {}).get("title"),
                "activity_date": (item.get("activity") or {}).get("date"),
                "verification_status": (
                    "verified_page_body" if item.get("status") == "verified" else "search_excerpt"
                ),
                "content_hash": (item.get("web_validation") or {}).get("content_hash"),
            }
            for item in prepared["clues"]
        ]
        prepared["place_node_mapping"] = normalize_place_node_mapping(
            prepared,
            mapping,
            sources,
            provider=str(mapping.get("provider") or "legacy"),
            model=str(mapping.get("model") or "legacy"),
        )
    if not mapping.get("segment_ledger"):
        prepared["place_node_mapping"] = empty_place_node_mapping(
            prepared, status="needs_reanalysis",
        )
    # Old calibrated scores are not model originals. Do not recalibrate them.
    prepared["editorial_risk"] = {
        "status": "needs_reanalysis", "scores": {}, "segments": [],
        "conclusion": "分析规则已更新，综合风险待重新分析",
        "summary": "轨迹数据仍可查看；缺失的平均坡度待原始轨迹重算。",
        "limitations": ["历史评分与解释保存在 legacy_analysis，未按新规则重新推理。"],
    }
    prepared = apply_library_matches(prepared, {
        "matches": [], "library_track_count": 0, "matched_track_count": 0, "skipped": [],
    })
    prepared = apply_editorial_risk(prepared)
    prepared = apply_report_presentation(prepared)
    prepared.setdefault("provenance", {})["analysis_status"] = "partial"
    prepared["delivery_version"] = DELIVERY_VERSION
    prepared["integrity"] = validate_report_integrity(prepared)
    return prepared


def _public_job(job: Dict) -> Dict:
    return {
        "job_id": job["job_id"],
        "model": job.get("model"),
        "status": job["status"],
        "progress": job["progress"],
        "report_id": job.get("report_id"),
        "error": job.get("error"),
        "warning": job.get("warning"),
        "updated_at": job["updated_at"],
    }


def _safe_ai_payload(value, depth: int = 0):
    if depth > 8:
        return "[depth limit]"
    if isinstance(value, dict):
        return {
            str(key): (
                "[redacted]"
                if str(key).lower() in REDACTED_AI_FIELDS
                else _safe_ai_payload(item, depth + 1)
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_safe_ai_payload(item, depth + 1) for item in value[:100]]
    if isinstance(value, str):
        if value in {provider.api_key for provider in MODEL_PROVIDERS.values()} and value:
            return "[redacted]"
        if len(value) > MAX_AI_LOG_STRING:
            return value[:MAX_AI_LOG_STRING] + "\n...[truncated]"
        return value
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return str(value)[:MAX_AI_LOG_STRING]


def _append_ai_log(job_id: str, kind: str, title: str, data: Dict) -> None:
    safe_data = _safe_ai_payload(data)
    rendered = json.dumps(safe_data, ensure_ascii=False)
    if len(rendered.encode("utf-8")) > MAX_AI_LOG_PAYLOAD_BYTES:
        safe_data = {
            "truncated": True,
            "preview": rendered[:MAX_AI_LOG_PAYLOAD_BYTES],
        }
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return
        events = job.setdefault("ai_logs", [])
        next_id = events[-1]["id"] + 1 if events else 1
        events.append(
            {
                "id": next_id,
                "time": _now(),
                "kind": kind,
                "title": title,
                "data": safe_data,
            }
        )
        if len(events) > MAX_AI_LOG_EVENTS:
            del events[:-MAX_AI_LOG_EVENTS]


def _set_job(job_id: str, status: str, **changes) -> None:
    stage, total, percent, message = STAGES[status]
    with JOBS_LOCK:
        job = JOBS[job_id]
        prev_progress = dict(job.get("progress") or {})
        prev_status = job.get("status")
        job.update(changes)
        job["status"] = status
        if status == "failed":
            failed_percent = prev_progress.get("percent", 0)
            if not isinstance(failed_percent, (int, float)) or failed_percent >= 100:
                failed_percent = 12
            job["progress"] = {
                "stage": prev_progress.get("stage", stage),
                "total_stages": total,
                "percent": failed_percent,
                "failed_stage": prev_status or "parsing",
                "message": message,
            }
        else:
            job["progress"] = {
                "stage": stage,
                "total_stages": total,
                "percent": percent,
                "message": message,
            }
        job["updated_at"] = _now()


def _mock_gpx(name: str, sampled_points: list) -> str:
    points = "".join(
        '<trkpt lat="{latitude}" lon="{longitude}"></trkpt>'.format(**point)
        for point in sampled_points
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<gpx version="1.1"><trk><name>{}</name><trkseg>{}</trkseg></trk></gpx>'
    ).format(name, points)


def _mock_ai_result(report: Dict, search_packages: list) -> Dict:
    package_map = {package["segment_id"]: package for package in search_packages}
    candidates = []
    for index, segment in enumerate(report["segments"]):
        if index in {0, 1}:
            for number in range(2):
                source_url = (
                    "http://{}:{}/api/mock-source/{}/{}".format(
                        HOST, PORT, segment["id"], number + 1
                    )
                )
                route_file_url = (
                    "http://{}:{}/api/mock-track/{}/{}".format(
                        HOST, PORT, segment["id"], number + 1
                    )
                )
                micro_segments = package_map[segment["id"]]["micro_segments"]
                mock_points = [micro_segments[0]["start"]] + [
                    unit["end"] for unit in micro_segments
                ]
                MOCK_TRACKS["{}/{}".format(segment["id"], number + 1)] = _mock_gpx(
                    "本地端到端验证轨迹 {}".format(number + 1),
                    mock_points,
                )
                candidates.append(
                    {
                        "source_url": source_url,
                        "source_title": "本地端到端验证轨迹 {}".format(number + 1),
                        "entity_id": "mock:{}:{}".format(segment["id"], number + 1),
                        "track_id": "mock-{}-{}".format(segment["id"], number + 1),
                        "route_file_url": route_file_url,
                        "activity_date": "2026-08-01",
                        "excerpt": "这条公开测试轨迹完整覆盖目标路段。",
                        "matched_anchors": [],
                    }
                )
    return {"summary": "本地 Mock 仅用于端到端验证。", "candidates": candidates}


def _download_and_store_candidate(url: str, candidate: Dict):
    content, file_name = retrieve_route_file_content(url)
    record = TRACK_LIBRARY.import_track(
        content,
        file_name,
        activity_date=candidate.get("activity_date"),
        source_url=candidate.get("source_url"),
        source_entity_id=candidate.get("entity_id"),
        source_provider="public_web",
    )
    candidate["track_id"] = record["track_id"]
    return TRACK_LIBRARY.load_points(record)


def _match_private_library(search_packages: list) -> Dict:
    records = TRACK_LIBRARY.list_tracks()
    return match_library(search_packages, records, TRACK_LIBRARY.load_points)


def _process_open_geo_job(
    job_id: str,
    job: Dict,
    content: Optional[str] = None,
    compact_route: Optional[Dict[str, Any]] = None,
) -> None:
    report_id = "rpt_" + uuid.uuid4().hex[:16]
    _set_job(job_id, "parsing")
    _append_ai_log(
        job_id,
        "stage",
        "解析路线文件（Open-Geo v7 零爬虫引擎）",
        {
            "file_name": job["file_name"],
            "input_format": "compact_route" if compact_route is not None else "xml",
            "size_chars": len(content) if content is not None else len(compact_route.get("pts", [])),
            "model": OPEN_GEO.model,
        },
    )

    t_start = time.monotonic()
    t_prev = [t_start]
    geo_layers_done = [0]
    layer_timings: Dict[str, float] = {}
    event_lock = threading.Lock()
    parallel_geo_kinds = {"dem", "osm", "osm_traces", "nominatim"}
    parallel_progress_steps = (
        ("evidence_searching", 36, "并发核验地形、路网与真人轨迹"),
        ("evidence_searching", 52, "并发核验地形、路网与真人轨迹"),
        ("evidence_validating", 68, "并发核验地形、路网与真人轨迹"),
        ("evidence_validating", 82, "门控决策与 L1 路况核验"),
    )

    def on_geo_event(kind: str, title: str, data: Dict) -> None:
        with event_lock:
            now_t = time.monotonic()
            delta = now_t - t_prev[0]
            t_prev[0] = now_t
            wall_s = now_t - t_start
            layer_elapsed = data.get("elapsed_s")
            layer_timings[kind] = round(
                float(layer_elapsed) if isinstance(layer_elapsed, (int, float)) else delta,
                2,
            )

            if kind in parallel_geo_kinds:
                idx = min(len(parallel_progress_steps) - 1, geo_layers_done[0])
                geo_layers_done[0] += 1
                status_key, pct, msg = parallel_progress_steps[idx]
            else:
                stage_map = {
                    "geometry": ("geometry_analyzing", 20, "并发核验地形、路网与真人轨迹"),
                    "llm_gate": ("report_building", 90, "三层正交解耦评分"),
                    "scoring": ("report_building", 95, "生成体检报告"),
                }
                status_key, pct, msg = stage_map.get(kind, (None, None, None))

            if status_key is not None and pct is not None:
                _set_job(job_id, status_key)
                with JOBS_LOCK:
                    cur_pct = int(JOBS[job_id]["progress"].get("percent") or 0)
                    JOBS[job_id]["progress"]["percent"] = max(cur_pct, pct)
                    JOBS[job_id]["progress"]["message"] = msg
            valid_flag = data.get("valid")
            extra = ""
            if valid_flag is not None:
                extra += f" valid={valid_flag}"
            if data.get("mirror_used"):
                extra += f" mirror={data['mirror_used']}"
            if data.get("provider") and kind == "nominatim":
                extra += f" provider={data['provider']}"
                if data.get("fallback_reason"):
                    extra += f" fallback=({str(data['fallback_reason'])[:180]})"
            if data.get("decision"):
                extra += f" decision={data['decision']}"
            if kind == "llm_gate":
                if data.get("model"):
                    extra += f" model={data['model']}"
                extra += f" sources={data.get('item_count', 0)}"
                if data.get("route_traversal_strength"):
                    extra += f" route_traversal={data['route_traversal_strength']}"
                fp_meta = data.get("feedback_prior")
                if isinstance(fp_meta, dict) and fp_meta.get("source_report_id"):
                    extra += (
                        f" prior={fp_meta['source_report_id']}"
                        f"({fp_meta.get('match_kind', '?')},{fp_meta.get('latency_ms', 0)}ms)"
                    )
                titles = [t for t in (data.get("source_titles") or []) if t]
                if titles:
                    extra += " hits=[" + " | ".join(titles[:3]) + "]"
            if data.get("reason") and not valid_flag:
                extra += f" reason={str(data['reason'])[:360]}"
            timing_str = (
                f"(layer={float(layer_elapsed):.1f}s, wall={wall_s:.1f}s)"
                if isinstance(layer_elapsed, (int, float))
                else f"(+{delta:.1f}s, wall={wall_s:.1f}s)"
            )
            print(
                "[{}] [open-geo] {} | {}{} {}".format(
                    datetime.now().strftime("%H:%M:%S"), job_id, kind, extra, timing_str
                ),
                flush=True,
            )
            _append_ai_log(job_id, kind, title, data)

    use_user_traces = (
        ENABLE_USER_TRACES
        if job.get("use_user_traces") is None
        else bool(job.get("use_user_traces"))
    )
    ingest_user_track = (
        INGEST_USER_TRACES
        if job.get("ingest_user_track") is None
        else bool(job.get("ingest_user_track"))
    )
    feedback_index = _get_feedback_index()

    pipeline = run_open_geo_pipeline(
        content=content,
        file_name=job["file_name"],
        compact_route=compact_route,
        cache_dir=str(GEO_CACHE_ROOT),
        web_evidence_dir=str(WEB_EVIDENCE_ROOT),
        cfg=OPEN_GEO_CONFIG,
        event_callback=on_geo_event,
        user_track_pool=USER_TRACK_POOL,
        use_user_traces=use_user_traces,
        compute_user_track_ab=True,
        feedback_index=feedback_index,
    )
    report = build_open_geo_backend_report(
        track=pipeline["track"],
        eval_res=pipeline["candidate"],
        baseline_res=pipeline["baseline"],
        report_id=report_id,
        job_id=job_id,
        delivery_version=DELIVERY_VERSION,
        calibration_version=CALIBRATION_VERSION,
        user_track_ab=pipeline.get("user_track_ab"),
    )
    report["integrity"] = validate_report_integrity(report)
    if report["integrity"]["status"] != "passed":
        _append_ai_log(job_id, "error", "报告完整性校验失败", report["integrity"])
        raise ValueError(
            "报告完整性校验失败：{}".format(
                ", ".join(item["code"] for item in report["integrity"]["violations"])
            )
        )
    _set_job(job_id, "report_building")
    report["provenance"]["generated_at"] = _now()
    _write_json(REPORTS / (report_id + ".json"), report)
    REPORT_GEO_INDEX.upsert_report(report, source="public", evict_superseded_files=True)

    feedback_indexed = False
    try:
        feedback_indexed = feedback_index.upsert_from_report(
            report,
            track=pipeline["track"],
            route_fingerprint=(pipeline.get("llm_gate") or {}).get("fingerprint"),
        )
    except Exception:
        traceback.print_exc()

    user_track_ingest_result: Optional[Dict[str, Any]] = None
    if ingest_user_track:
        try:
            user_track_ingest_result = USER_TRACK_POOL.ingest_track(
                pipeline["track"],
                report_id=report_id,
            )
            _append_ai_log(
                job_id,
                "user_track_ingest",
                "用户实测轨迹入池核验",
                user_track_ingest_result,
            )
        except Exception as ingest_err:
            _append_ai_log(
                job_id,
                "user_track_ingest",
                "用户实测轨迹入池跳过",
                {"admitted": False, "error": str(ingest_err)[:180]},
            )

    warning = None
    if not pipeline["validity"]["osm_valid"] or not pipeline["validity"]["dem_valid"]:
        warning = "部分外部地理图层不可用，已使用可用图层完成评估"
    _set_job(
        job_id,
        "succeeded",
        report_id=report_id,
        report=report,
        warning=warning,
    )
    _append_ai_log(
        job_id,
        "complete",
        "Open-Geo v7 体检报告生成完成",
        {
            "report_id": report_id,
            "track_md5": pipeline["track"].get("track_md5"),
            "scores": pipeline["candidate"]["scores"],
            "validity": pipeline["validity"],
            "user_traces_enabled": use_user_traces,
            "user_track_ab": pipeline.get("user_track_ab"),
            "user_track_ingest": user_track_ingest_result,
            "feedback_prior": pipeline.get("feedback_prior"),
            "feedback_indexed": feedback_indexed,
            "warning": warning,
        },
    )
    try:
        with JOBS_LOCK:
            job_snap = deepcopy(JOBS.get(job_id) or job)
        _get_audit_store().record_job_outcome(
            job_snap,
            report=report,
            validity=pipeline.get("validity"),
            layer_timings=layer_timings,
            name_resolution=(report.get("geo_risk") or {}).get("name_resolution"),
            elapsed_s=time.monotonic() - t_start,
        )
    except Exception:
        traceback.print_exc()


def _process_job(job_id: str) -> None:
    job_t0 = time.monotonic()
    try:
        with JOBS_LOCK:
            job = dict(JOBS[job_id])
        requested_model = job.get("model", "deepseek-v4-pro")
        ai_provider = MODEL_PROVIDERS.get(requested_model, DEEPSEEK)
        upload_path = Path(job["upload_path"])
        raw_text = read_text_auto(upload_path)

        if job.get("input_format") == "compact_route":
            compact_route = json.loads(raw_text)
            if ai_provider is OPEN_GEO:
                _process_open_geo_job(job_id, job, compact_route=compact_route)
                return
            content = compact_route_to_gpx(compact_route)
        else:
            content = raw_text
            if ai_provider is OPEN_GEO:
                _process_open_geo_job(job_id, job, content=content)
                return

        _set_job(job_id, "parsing")
        _append_ai_log(
            job_id,
            "stage",
            "解析路线文件",
            {"file_name": job["file_name"], "size_chars": len(content)},
        )
        report, search_packages = analyze_route(content, job["file_name"])
        report["provenance"]["requested_model"] = requested_model
        report["provenance"]["provider"] = ai_provider.provider_name
        _append_ai_log(
            job_id,
            "anchors",
            "地理锚点与检索词",
            report["search_context"],
        )
        _append_ai_log(
            job_id,
            "geometry",
            "路线解析完成",
            {
                "route_name": report["route"]["name"],
                "point_count": report["route"]["point_count"],
                "distance_km": report["route"]["distance_km"],
                "ascent_m": report["route"]["ascent_m"],
                "descent_m": report["route"]["descent_m"],
                "raw_ascent_m": report["route"]["raw_ascent_m"],
                "raw_descent_m": report["route"]["raw_descent_m"],
                "elevation_balance_residual_m": report["route"][
                    "elevation_balance_residual_m"
                ],
                "terrain_summary": report["terrain_summary"],
                "geometry_methods": {
                    "elevation": report["provenance"]["elevation_method"],
                    "slope": report["provenance"]["slope_method"],
                },
                "segment_count": len(report["segments"]),
                "micro_segment_count": report["analysis_grid"]["micro_segment_count"],
                "normalization": report["normalization"],
            },
        )
        report_id = "rpt_" + uuid.uuid4().hex[:16]
        report["report_id"] = report_id
        report["job_id"] = job_id
        for package in search_packages:
            package["route_id"] = report_id

        _set_job(job_id, "geometry_analyzing")
        initial_library_result = _match_private_library(search_packages)
        _append_ai_log(
            job_id,
            "library",
            "私有轨迹库预匹配",
            {
                "track_count": initial_library_result["library_track_count"],
                "matched_track_count": initial_library_result["matched_track_count"],
                "skipped": initial_library_result["skipped"],
            },
        )
        warning = None
        page_results = []
        candidate_by_url = {}

        def extract_and_collect_page(url: str, excerpt: str, callback):
            result = extract_public_page(
                url,
                excerpt,
                callback,
                AUDIT / "page-snapshots",
            )
            candidate = candidate_by_url.get(url, {})
            result["source_title"] = (
                result.get("title")
                or candidate.get("source_title")
                or "相关公开页面"
            )
            result["activity_date"] = candidate.get("activity_date")
            if (
                result.get("status") == "verified"
                and result.get("excerpt_matched")
                and result.get("text")
            ):
                result["text_source"] = "page_body"
            else:
                result["text"] = excerpt
                result["text_source"] = "search_excerpt"
            page_results.append(result)
            return result

        if AI_MODE == "mock":
            _set_job(job_id, "evidence_searching")
            _append_ai_log(
                job_id,
                "request",
                "Mock AI 开始",
                {"model": "deepseek-v4-pro:mock"},
            )
            ai_result = _mock_ai_result(report, search_packages)
            _append_ai_log(job_id, "normalized", "Mock AI 返回", ai_result)
            _set_job(job_id, "evidence_validating")
            report = merge_ai_result(
                report,
                ai_result,
                "deepseek-v4-pro:mock",
                search_packages,
            )
            _append_ai_log(
                job_id,
                "admission",
                "证据规则处理完成",
                report["evidence_summary"],
            )
            report["place_node_mapping"] = empty_place_node_mapping(
                report,
                provider="mock",
                model="deepseek-v4-pro:mock",
                limitation="Mock 模式不执行地名节点与目标里程映射。",
            )
            report["web_text_risk"] = {
                "status": "not_available",
                "model": "deepseek-v4-pro:mock",
                "input_source_count": 0,
                "input_verified_source_count": 0,
                "input_search_excerpt_count": 0,
                "scope": "web_text_to_cumulative_segments",
                "overall_level": "unknown",
                "overall_summary": "Mock 模式不执行网页文本风险推理。",
                "segments": [],
                "conflicts": [],
                "limitations": [
                    "未使用原始 GPX、坐标、高程或坡度；只使用累计里程段。"
                ],
            }
            report["editorial_risk"] = {
                "status": "not_available",
                "model": "mock",
                "provider": "mock",
                "scope": "editorial_risk",
                "conclusion": "Mock 模式未执行综合风险推理",
                "summary": "",
                "scores": {},
                "segments": [],
                "limitations": [],
            }
        elif ai_provider.configured:
            _set_job(job_id, "evidence_searching")
            _append_ai_log(
                job_id,
                "request",
                "{} 开始联网搜索".format(ai_provider.provider_name),
                {
                    "provider": ai_provider.provider_name,
                    "model": ai_provider.model,
                    "segments": [item["segment_id"] for item in search_packages],
                    "search_package_schema": "trail-search-package/2.0",
                    "raw_gpx_sent": False,
                },
            )
            try:
                cached_result = SEARCH_CACHE.load(
                    ai_provider.provider_name,
                    ai_provider.model,
                    report,
                )
                used_cache_fallback = False
                try:
                    ai_result = ai_provider.search(
                        report,
                        search_packages,
                        event_callback=lambda kind, title, data: _append_ai_log(
                            job_id, kind, title, data
                        ),
                        retry_empty_candidates=True,
                    )
                except Exception:
                    if not cached_result:
                        raise
                    ai_result = cached_result
                    used_cache_fallback = True
                    _append_ai_log(
                        job_id,
                        "cache",
                        "联网检索失败，使用历史候选",
                        {
                            "cached_count": len(
                                cached_result.get("candidates", [])
                            )
                        },
                    )
                if cached_result and not used_cache_fallback:
                    ai_result = {
                        "summary": ai_result.get("summary")
                        or cached_result.get("summary")
                        or "",
                        "candidates": merge_candidates(
                            cached_result.get("candidates", []),
                            ai_result.get("candidates", []),
                        ),
                    }
                    _append_ai_log(
                        job_id,
                        "cache",
                        "合并历史检索候选",
                        {
                            "cached_count": len(
                                cached_result.get("candidates", [])
                            ),
                            "merged_count": len(
                                ai_result.get("candidates", [])
                            ),
                        },
                    )
                SEARCH_CACHE.save(
                    ai_provider.provider_name,
                    ai_provider.model,
                    report,
                    ai_result,
                )
                candidate_by_url.update(
                    {
                        str(item.get("source_url") or ""): item
                        for item in ai_result.get("candidates", [])
                        if isinstance(item, dict)
                    }
                )
                _write_json(
                    AUDIT / (job_id + ".json"),
                    {
                        "job_id": job_id,
                        "provider": ai_provider.provider_name,
                        "requested_model": ai_provider.model,
                        "actual_model": ai_provider.last_model,
                        "search_packages": search_packages,
                        "normalized_result": ai_result,
                        "raw_response": ai_provider.last_response,
                        "created_at": _now(),
                    },
                )
                _set_job(job_id, "evidence_validating")
                report = merge_ai_result(
                    report,
                    ai_result,
                    ai_provider.last_model,
                    search_packages,
                    route_file_loader=_download_and_store_candidate,
                    page_extractor=extract_and_collect_page,
                    event_callback=lambda kind, title, data: _append_ai_log(
                        job_id,
                        kind,
                        title,
                        data,
                    ),
                )
                report = apply_library_matches(report, initial_library_result)
                _append_ai_log(
                    job_id,
                    "admission",
                    "证据规则处理完成",
                    report["evidence_summary"],
                )
                try:
                    report["place_node_mapping"] = (
                        ai_provider.infer_place_node_mapping(
                            report,
                            page_results,
                            event_callback=lambda kind, title, data: (
                                _append_ai_log(
                                    job_id,
                                    kind,
                                    title,
                                    data,
                                )
                            ),
                        )
                    )
                except Exception as mapping_error:
                    report["place_node_mapping"] = empty_place_node_mapping(
                        report,
                        status="failed",
                        provider=ai_provider.provider_name,
                        model=ai_provider.text_risk_model,
                        limitation=(
                            "地名节点映射失败；分段账本按无映射旁证处理。"
                        ),
                    )
                    _append_ai_log(
                        job_id,
                        "error",
                        "地名节点与目标里程映射失败",
                        {
                            "error_type": type(mapping_error).__name__,
                            "message": str(mapping_error),
                        },
                    )
                try:
                    report["editorial_risk"] = ai_provider.infer_editorial_risk(
                        report,
                        page_results,
                        event_callback=lambda kind, title, data: _append_ai_log(
                            job_id,
                            kind,
                            title,
                            data,
                        ),
                    )
                except Exception as text_risk_error:
                    report["editorial_risk"] = {
                        "status": "failed",
                        "model": ai_provider.last_model,
                        "provider": ai_provider.provider_name,
                        "input_source_count": len(
                            [
                                item
                                for item in page_results
                                if item.get("status") == "verified"
                            ]
                        ),
                        "input_verified_source_count": 0,
                        "input_search_excerpt_count": 0,
                        "scope": "editorial_risk",
                        "conclusion": "AI 综合风险推理失败",
                        "summary": "网页证据与几何报告仍可查看。",
                        "scores": {},
                        "segments": [],
                        "conflicts": [],
                        "limitations": [
                            "文本推理失败不影响几何报告和轨迹证据。"
                        ],
                    }
                    _append_ai_log(
                        job_id,
                        "error",
                        "网页文本分段失败",
                        {
                            "error_type": type(text_risk_error).__name__,
                            "message": str(text_risk_error),
                        },
                    )
            except Exception as ai_error:
                report["provenance"]["ai_status"] = "failed"
                report["provenance"]["ai_error"] = str(ai_error)
                report["overall"] = {
                    "conclusion": "路线几何已完成，公开轨迹证据检索失败",
                    "summary": "距离、高程与分段数据可用；AI 证据未写入本报告。",
                    "priority_segment_id": report["segments"][0]["id"],
                }
                warning = "AI 检索失败，当前展示确定性几何结果"
                report["place_node_mapping"] = empty_place_node_mapping(
                    report,
                    status="failed",
                    provider=ai_provider.provider_name,
                    model=ai_provider.last_model,
                    limitation="公开网页检索失败，无法建立地名节点映射。",
                )
                report["web_text_risk"] = {
                    "status": "not_available",
                    "model": None,
                    "input_source_count": 0,
                    "input_verified_source_count": 0,
                    "input_search_excerpt_count": 0,
                    "scope": "web_text_to_cumulative_segments",
                    "overall_level": "unknown",
                    "overall_summary": "公开网页检索失败，没有正文可供文本分段。",
                    "segments": [],
                    "conflicts": [],
                    "limitations": [
                        "未使用原始 GPX、坐标、高程或坡度；只使用累计里程段。"
                    ],
                }
                report["editorial_risk"] = {
                    "status": "failed",
                    "model": ai_provider.last_model,
                    "provider": ai_provider.provider_name,
                    "scope": "editorial_risk",
                    "conclusion": "AI 综合风险推理失败",
                    "summary": "当前仅展示确定性几何结果。",
                    "scores": {},
                    "segments": [],
                    "limitations": ["公开网页检索失败。"],
                }
                _append_ai_log(
                    job_id,
                    "error",
                    "AI 检索失败",
                    {
                        "error_type": type(ai_error).__name__,
                        "message": str(ai_error),
                    },
                )
        else:
            report["provenance"]["ai_status"] = "not_configured"
            report["overall"] = {
                "conclusion": "路线几何已完成，公开轨迹证据未检索",
                "summary": "所选模型未配置 API Key，本报告不包含 AI 轨迹证据。",
                "priority_segment_id": report["segments"][0]["id"],
            }
            _append_ai_log(
                job_id,
                "error",
                "所选模型未配置",
                {
                    "model": requested_model,
                    "message": "当前只生成路线几何结果",
                },
            )
            report["place_node_mapping"] = empty_place_node_mapping(
                report,
                provider=ai_provider.provider_name,
                model=ai_provider.model,
                limitation="所选模型未配置，未执行地名节点映射。",
            )
            report["web_text_risk"] = {
                "status": "not_available",
                "model": None,
                "input_source_count": 0,
                "input_verified_source_count": 0,
                "input_search_excerpt_count": 0,
                "scope": "web_text_to_cumulative_segments",
                "overall_level": "unknown",
                "overall_summary": "DeepSeek 未配置，未执行网页文本分段。",
                "segments": [],
                "conflicts": [],
                "limitations": [
                    "未使用原始 GPX、坐标、高程或坡度；只使用累计里程段。"
                ],
            }
            report["editorial_risk"] = {
                "status": "not_available",
                "model": None,
                "provider": ai_provider.provider_name,
                "scope": "editorial_risk",
                "conclusion": "所选模型未配置",
                "summary": "当前仅展示确定性几何结果。",
                "scores": {},
                "segments": [],
                "limitations": ["未调用外部模型。"],
            }

        library_result = _match_private_library(search_packages)
        report = apply_library_matches(report, library_result)
        if (report.get("editorial_risk") or {}).get("status") == "completed":
            report["editorial_risk"] = calibrate_editorial_risk(report, report["editorial_risk"])
        report = refresh_report_semantics(report)
        report = apply_web_text_segment_inference(report)
        report = apply_editorial_risk(report)
        report = apply_report_presentation(report)
        report["provenance"]["analysis_status"] = (
            "completed" if (report.get("editorial_risk") or {}).get("status") == "completed"
            else "partial"
        )
        if (report.get("place_node_mapping") or {}).get("status") == "failed":
            warning = "地名归段失败，综合风险待定；轨迹与地形事实已保留"
        report["delivery_version"] = DELIVERY_VERSION
        report["integrity"] = validate_report_integrity(report)
        if report["integrity"]["status"] != "passed":
            _append_ai_log(
                job_id,
                "error",
                "报告完整性校验失败",
                report["integrity"],
            )
            raise ValueError(
                "报告完整性校验失败：{}".format(
                    ", ".join(
                        item["code"]
                        for item in report["integrity"]["violations"]
                    )
                )
            )
        _append_ai_log(
            job_id,
            "library",
            "私有轨迹库比对完成",
            {
                "track_count": library_result["library_track_count"],
                "matched_track_count": library_result["matched_track_count"],
                "skipped": library_result["skipped"],
                "matches": [
                    {
                        "track_id": item["track"]["track_id"],
                        "name": item["track"]["name"],
                        "matched_segments": len(item["segments"]),
                    }
                    for item in library_result["matches"]
                ],
            },
        )

        _set_job(job_id, "report_building")
        report["provenance"]["generated_at"] = _now()
        _write_json(REPORTS / (report_id + ".json"), report)
        if report["provenance"]["ai_status"] == "not_configured":
            warning = (
                "所选模型未配置，已展示私有轨迹库与确定性几何结果"
                if report["route_library"]["matched_track_count"]
                else "所选模型未配置，当前只展示确定性几何结果"
            )
        _set_job(
            job_id,
            "succeeded",
            report_id=report_id,
            report=report,
            warning=warning,
        )
        _append_ai_log(
            job_id,
            "complete",
            "报告生成完成",
            {"report_id": report_id, "warning": warning},
        )
        try:
            with JOBS_LOCK:
                job_snap = deepcopy(JOBS.get(job_id) or job)
            _get_audit_store().record_job_outcome(
                job_snap,
                report=report,
                elapsed_s=time.monotonic() - job_t0,
            )
        except Exception:
            traceback.print_exc()
    except Exception as error:
        tb_text = traceback.format_exc()
        traceback.print_exc()
        _set_job(
            job_id,
            "failed",
            error={
                "code": "ANALYSIS_FAILED",
                "message": str(error),
                "retryable": True,
            },
        )
        _append_ai_log(
            job_id,
            "error",
            "任务失败",
            {"error_type": type(error).__name__, "message": str(error)},
        )
        try:
            with JOBS_LOCK:
                job_snap = deepcopy(JOBS.get(job_id) or {"job_id": job_id, "status": "failed"})
            _get_audit_store().record_job_outcome(
                job_snap,
                error_traceback=tb_text,
                elapsed_s=time.monotonic() - job_t0,
            )
        except Exception:
            traceback.print_exc()


def _prune_upload_sessions_locked(now_ts: float) -> None:
    stale_tokens = []
    for tok, sess in UPLOAD_SESSIONS.items():
        if sess.get("status") == "waiting" and now_ts >= float(sess.get("expires_ts", 0)):
            sess["status"] = "expired"
        if now_ts >= float(sess.get("retain_until_ts", 0)):
            stale_tokens.append(tok)
    for tok in stale_tokens:
        UPLOAD_SESSIONS.pop(tok, None)
    if len(UPLOAD_SESSIONS) > MAX_UPLOAD_SESSIONS:
        ordered = sorted(
            UPLOAD_SESSIONS.items(),
            key=lambda item: float(item[1].get("created_ts", 0)),
        )
        for tok, _ in ordered[: len(UPLOAD_SESSIONS) - MAX_UPLOAD_SESSIONS]:
            UPLOAD_SESSIONS.pop(tok, None)


def _create_upload_session(public_base_url: str) -> Dict[str, Any]:
    now_dt = datetime.now(timezone.utc)
    now_ts = now_dt.timestamp()
    ttl = max(60, UPLOAD_SESSION_TTL_SECONDS)
    expires_dt = now_dt + timedelta(seconds=ttl)
    expires_ts = expires_dt.timestamp()
    with UPLOAD_SESSIONS_LOCK:
        _prune_upload_sessions_locked(now_ts)
        token = secrets.token_urlsafe(12)
        while token in UPLOAD_SESSIONS:
            token = secrets.token_urlsafe(12)
        upload_path = "/u/" + token
        upload_url = (public_base_url.rstrip("/") + upload_path) if public_base_url else upload_path
        session = {
            "token": token,
            "status": "waiting",
            "upload_path": upload_path,
            "upload_url": upload_url,
            "created_at": now_dt.isoformat(),
            "created_ts": now_ts,
            "expires_at": expires_dt.isoformat(),
            "expires_ts": expires_ts,
            "retain_until_ts": expires_ts + 300,
            "file_name": None,
            "job_id": None,
            "uploaded_at": None,
        }
        UPLOAD_SESSIONS[token] = session
        return {
            "token": token,
            "status": "waiting",
            "upload_path": upload_path,
            "upload_url": upload_url,
            "expires_in": ttl,
            "expires_at": session["expires_at"],
            "created_at": session["created_at"],
            "file_name": None,
            "job_id": None,
            "job_status": None,
            "report_id": None,
            "progress": None,
            "error": None,
        }


def _get_upload_session_snapshot(token: str) -> Optional[Dict[str, Any]]:
    if not UPLOAD_TOKEN_RE.fullmatch(token):
        return None
    now_ts = time.time()
    with UPLOAD_SESSIONS_LOCK:
        _prune_upload_sessions_locked(now_ts)
        sess = UPLOAD_SESSIONS.get(token)
        if not sess:
            return None
        if sess["status"] == "waiting" and now_ts >= sess["expires_ts"]:
            sess["status"] = "expired"
        snapshot: Dict[str, Any] = {
            "token": sess["token"],
            "status": sess["status"],
            "upload_path": sess["upload_path"],
            "upload_url": sess["upload_url"],
            "expires_in": (
                max(0, int(round(sess["expires_ts"] - now_ts)))
                if sess["status"] == "waiting"
                else 0
            ),
            "expires_at": sess["expires_at"],
            "created_at": sess["created_at"],
            "uploaded_at": sess.get("uploaded_at"),
            "file_name": sess.get("file_name"),
            "job_id": sess.get("job_id"),
            "job_status": None,
            "report_id": None,
            "progress": None,
            "error": None,
        }
    job_id = snapshot.get("job_id")
    if job_id:
        with JOBS_LOCK:
            job = JOBS.get(job_id)
            if job:
                snapshot["job_status"] = job.get("status")
                snapshot["report_id"] = job.get("report_id")
                snapshot["progress"] = deepcopy(job.get("progress"))
                snapshot["error"] = deepcopy(job.get("error"))
    return snapshot


def _cancel_upload_session(token: str) -> Dict[str, Any]:
    if not UPLOAD_TOKEN_RE.fullmatch(token):
        return {"token": token, "status": "cancelled"}
    now_ts = time.time()
    with UPLOAD_SESSIONS_LOCK:
        _prune_upload_sessions_locked(now_ts)
        sess = UPLOAD_SESSIONS.get(token)
        if not sess:
            return {"token": token, "status": "cancelled"}
        if sess["status"] == "waiting":
            sess["status"] = "cancelled"
            sess["retain_until_ts"] = now_ts + 300
        return {"token": token, "status": sess["status"]}


def _build_miniapp_upload_html() -> str:
    return """<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
  <title>从手机文件上传</title>
  <script src="https://res.wx.qq.com/open/js/jweixin-1.6.0.js"></script>
  <style>
    :root { --bg: #f3f5f1; --card: #ffffff; --primary: #28483d; --ink: #1d2924; --muted: #6d7872; --border: #dde3dd; }
    * { box-sizing: border-box; }
    body { margin: 0; min-height: 100vh; background: var(--bg); color: var(--ink); font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif; display: flex; flex-direction: column; justify-content: flex-end; padding: 24px 20px 36px; }
    .card { background: var(--card); border: 1px solid var(--border); border-radius: 18px; padding: 22px 18px; }
    .title { font-size: 20px; font-weight: 600; margin: 0 0 8px; }
    .desc { font-size: 13px; color: var(--muted); line-height: 1.5; margin: 0 0 18px; }
    .btn { display: flex; align-items: center; justify-content: center; width: 100%; height: 48px; border-radius: 12px; border: 0; background: var(--primary); color: #fff; font-size: 15px; font-weight: 600; cursor: pointer; }
    .btn.disabled { opacity: 0.6; pointer-events: none; }
    .status { margin-top: 14px; font-size: 13px; color: var(--muted); min-height: 18px; line-height: 1.5; }
    .status.err { color: #a64b42; }
    input[type="file"] { display: none; }
  </style>
</head>
<body>
  <div class="card">
    <h1 class="title">选取手机本地轨迹文件</h1>
    <p class="desc">支持 GPX / KML 格式（最大 50 MB）。选择后将直接提交至 Open-Geo v7 引擎分析并返回小程序报告页。</p>
    <input id="fileInput" type="file">
    <label id="pickBtn" for="fileInput" class="btn">选择手机文件</label>
    <div id="status" class="status"></div>
  </div>
  <script>
    const input = document.getElementById('fileInput');
    const btn = document.getElementById('pickBtn');
    const statusEl = document.getElementById('status');

    function setStatus(msg, isErr) {
      statusEl.textContent = msg || '';
      statusEl.className = isErr ? 'status err' : 'status';
    }

    input.addEventListener('change', async () => {
      const file = input.files && input.files[0];
      if (!file) return;
      const lower = (file.name || '').toLowerCase();
      if (!lower.endsWith('.gpx') && !lower.endsWith('.kml')) {
        input.value = '';
        setStatus('请选择 .gpx 或 .kml 轨迹文件', true);
        return;
      }
      btn.classList.add('disabled');
      setStatus('正在读取 ' + file.name + ' ...', false);
      try {
        const content = await file.text();
        setStatus('正在提交至 Open-Geo v7 分析引擎...', false);
        const payloadStr = JSON.stringify({ file_name: file.name, content: content, model: 'open-geo-v7' });
        let res = null;
        if (typeof CompressionStream === 'function' && payloadStr.length >= 32768) {
          try {
            const gzBlob = await new Response(
              new Blob([payloadStr]).stream().pipeThrough(new CompressionStream('gzip'))
            ).blob();
            res = await fetch('/api/analyze', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json', 'Content-Encoding': 'gzip' },
              body: gzBlob
            });
            if (res.status === 415 || res.status === 501) res = null;
          } catch (_) {
            res = null;
          }
        }
        if (!res) {
          res = await fetch('/api/analyze', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: payloadStr
          });
        }
        const data = await res.json();
        if (!res.ok || !data.job_id) {
          throw new Error((data.error && data.error.message) || '提交分析任务失败');
        }
        setStatus('已提交，正在返回小程序...', false);
        const targetUrl = '/pages/index/index?jobId=' + encodeURIComponent(data.job_id) + '&fileName=' + encodeURIComponent(file.name);
        if (window.wx && wx.miniProgram && typeof wx.miniProgram.reLaunch === 'function') {
          wx.miniProgram.reLaunch({ url: targetUrl });
        } else {
          setStatus('任务已创建（jobId: ' + data.job_id + '），请在微信小程序内打开此页自动跳转。', false);
        }
      } catch (err) {
        setStatus((err && err.message) || '上传失败，请重试', true);
        input.value = '';
        btn.classList.remove('disabled');
      }
    });
  </script>
</body>
</html>"""


def _build_browser_upload_html(token: str, snapshot: Optional[Dict[str, Any]]) -> str:
    initial_state = {
        "token": token,
        "found": snapshot is not None,
        "status": snapshot["status"] if snapshot else "not_found",
        "expires_in": snapshot["expires_in"] if snapshot else 0,
        "file_name": snapshot.get("file_name") if snapshot else None,
        "job_id": snapshot.get("job_id") if snapshot else None,
        "job_status": snapshot.get("job_status") if snapshot else None,
        "report_id": snapshot.get("report_id") if snapshot else None,
        "progress": snapshot.get("progress") if snapshot else None,
        "error": snapshot.get("error") if snapshot else None,
    }
    safe_json = json.dumps(initial_state, ensure_ascii=False).replace("</", "<\\/")
    template = """<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
  <meta name="robots" content="noindex,nofollow">
  <title>上传徒步轨迹 · Trail Intelligence</title>
  <style>
    :root {
      --bg: #f3f5f1;
      --card: #ffffff;
      --soft: #e6efe9;
      --primary: #28483d;
      --primary-press: #1f3930;
      --success: #4d7d66;
      --error: #a64b42;
      --ink: #1d2924;
      --secondary: #4e5c55;
      --muted: #6d7872;
      --border: #dde3dd;
      --divider: #edf1ed;
    }
    * { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
    body {
      margin: 0;
      min-height: 100vh;
      background: var(--bg);
      color: var(--ink);
      font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Helvetica Neue", sans-serif;
      display: flex;
      flex-direction: column;
      justify-content: center;
      padding: 24px 20px calc(28px + env(safe-area-inset-bottom, 0px));
    }
    .wrap { width: 100%; max-width: 440px; margin: 0 auto; }
    .brand {
      display: inline-flex;
      align-items: center;
      gap: 8px;
      margin-bottom: 14px;
      padding: 6px 12px;
      border-radius: 999px;
      background: var(--soft);
      color: var(--primary);
      font-size: 12px;
      font-weight: 600;
      letter-spacing: 0.2px;
    }
    .dot {
      width: 7px;
      height: 7px;
      border-radius: 50%;
      background: var(--success);
      flex-shrink: 0;
    }
    .dot.pulse { animation: pulse 1.8s ease-in-out infinite; }
    .dot.err { background: var(--error); animation: none; }
    @keyframes pulse {
      0%, 100% { opacity: 1; transform: scale(1); }
      50% { opacity: 0.4; transform: scale(0.82); }
    }
    .card {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 22px;
      padding: 24px 20px;
      box-shadow: 0 10px 30px rgba(29, 41, 36, 0.08);
    }
    .title { font-size: 22px; font-weight: 700; line-height: 1.3; margin: 0 0 8px; }
    .desc { font-size: 14px; color: var(--muted); line-height: 1.55; margin: 0 0 16px; }
    .chips { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; margin-bottom: 18px; }
    .chip {
      display: inline-flex;
      align-items: center;
      padding: 4px 10px;
      border-radius: 8px;
      background: var(--bg);
      color: var(--secondary);
      font-size: 12px;
      font-weight: 600;
    }
    .countdown {
      font-size: 12px;
      color: var(--muted);
      margin-left: auto;
      font-variant-numeric: tabular-nums;
    }
    .pick-btn {
      display: flex;
      align-items: center;
      justify-content: center;
      width: 100%;
      height: 52px;
      border-radius: 999px;
      border: 0;
      background: var(--primary);
      color: #fff;
      font-size: 15px;
      font-weight: 600;
      cursor: pointer;
      user-select: none;
      transition: transform 0.15s ease, opacity 0.15s ease, background-color 0.15s ease;
    }
    .pick-btn:active { background: var(--primary-press); transform: scale(0.985); }
    .pick-btn.disabled { opacity: 0.58; pointer-events: none; }
    .hint {
      margin-top: 14px;
      font-size: 12px;
      color: var(--muted);
      line-height: 1.6;
    }
    .progress-wrap {
      margin-top: 16px;
      display: none;
    }
    .progress-wrap.show { display: block; }
    .progress-meta {
      display: flex;
      justify-content: space-between;
      align-items: center;
      font-size: 13px;
      color: var(--secondary);
      margin-bottom: 8px;
      font-variant-numeric: tabular-nums;
    }
    .bar {
      width: 100%;
      height: 6px;
      border-radius: 999px;
      background: var(--divider);
      overflow: hidden;
    }
    .bar-fill {
      height: 100%;
      width: 0%;
      border-radius: 999px;
      background: var(--primary);
      transition: width 0.22s ease;
    }
    .status-msg {
      margin-top: 14px;
      font-size: 13px;
      color: var(--muted);
      line-height: 1.5;
      min-height: 20px;
    }
    .status-msg.err { color: var(--error); font-weight: 500; }
    .return-banner {
      margin-top: 14px;
      padding: 14px 16px;
      border-radius: 14px;
      background: var(--soft);
      border: 1px solid #d2dfd6;
      color: var(--primary);
      font-size: 14px;
      font-weight: 600;
      line-height: 1.5;
    }
    .file-pill {
      display: inline-block;
      max-width: 100%;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      margin-bottom: 12px;
      padding: 6px 12px;
      border-radius: 10px;
      background: var(--bg);
      color: var(--secondary);
      font-size: 13px;
      font-weight: 500;
    }
    .steps {
      margin: 16px 0 0;
      padding: 0;
      list-style: none;
      border-top: 1px solid var(--divider);
    }
    .step {
      display: flex;
      align-items: center;
      gap: 10px;
      padding: 10px 0;
      border-bottom: 1px solid var(--divider);
      font-size: 13px;
      color: var(--muted);
    }
    .step:last-child { border-bottom: 0; padding-bottom: 0; }
    .step-mark {
      width: 20px;
      text-align: center;
      font-weight: 700;
      flex-shrink: 0;
    }
    .step.done { color: var(--success); font-weight: 500; }
    .step.active { color: var(--ink); font-weight: 600; }
    .step.failed { color: var(--error); font-weight: 600; }
    .hidden { display: none !important; }
    input[type="file"] { display: none; }
  </style>
</head>
<body>
  <div class="wrap">
    <div id="badge" class="brand">
      <span id="badgeDot" class="dot pulse"></span>
      <span id="badgeText">临时安全上传通道 · 单次有效</span>
    </div>

    <div id="uploadCard" class="card">
      <h1 class="title">从手机选取轨迹文件</h1>
      <p class="desc">选择本地导出的徒步轨迹后将自动提交至 Open-Geo v7 引擎，切回微信小程序即可查看通险报告。</p>
      <div class="chips">
        <span class="chip">.gpx</span>
        <span class="chip">.kml</span>
        <span class="chip">≤ 50 MB</span>
        <span id="countdown" class="countdown"></span>
      </div>
      <input id="fileInput" type="file">
      <label id="pickBtn" for="fileInput" class="pick-btn">选择手机本地文件</label>
      <div id="uploadProgressWrap" class="progress-wrap">
        <div class="progress-meta">
          <span id="uploadProgressLabel">正在上传轨迹...</span>
          <span id="uploadProgressPct">0%</span>
        </div>
        <div class="bar"><div id="uploadBarFill" class="bar-fill"></div></div>
      </div>
      <div id="statusMsg" class="status-msg"></div>
      <div class="hint">支持两步路、六只脚、佳明等导出的 GPX / KML 文件。若 iPhone「文件」里看到较多文件，直接点选后缀为 .gpx 或 .kml 的轨迹即可。</div>
    </div>

    <div id="doneCard" class="card hidden">
      <h1 id="doneTitle" class="title">已收到轨迹，正在分析</h1>
      <div id="doneFilePill" class="file-pill hidden"></div>
      <div id="returnBanner" class="return-banner">现在可切回微信，小程序会自动同步并打开通险报告。</div>
      <ul id="stepList" class="steps"></ul>
      <div id="doneError" class="status-msg err hidden"></div>
    </div>

    <div id="invalidCard" class="card hidden">
      <h1 id="invalidTitle" class="title">临时上传链接已失效</h1>
      <p id="invalidDesc" class="desc">该链接已过期或已被取消，请返回微信小程序重新点击「从手机上传」生成新链接。</p>
    </div>
  </div>
  <script>
    const INITIAL = __INITIAL_STATE__;
    const STEPS = [
      '解析轨迹与断崖扫描',
      'Copernicus DEM 地形核验',
      'OSM 路网匹配',
      'OSM 真人历史近 3 年验证',
      '生成通险报告'
    ];
    const MAX_BYTES = 50 * 1024 * 1024;

    const badgeDot = document.getElementById('badgeDot');
    const badgeText = document.getElementById('badgeText');
    const uploadCard = document.getElementById('uploadCard');
    const doneCard = document.getElementById('doneCard');
    const invalidCard = document.getElementById('invalidCard');
    const invalidTitle = document.getElementById('invalidTitle');
    const invalidDesc = document.getElementById('invalidDesc');
    const countdownEl = document.getElementById('countdown');
    const fileInput = document.getElementById('fileInput');
    const pickBtn = document.getElementById('pickBtn');
    const uploadProgressWrap = document.getElementById('uploadProgressWrap');
    const uploadProgressLabel = document.getElementById('uploadProgressLabel');
    const uploadProgressPct = document.getElementById('uploadProgressPct');
    const uploadBarFill = document.getElementById('uploadBarFill');
    const statusMsg = document.getElementById('statusMsg');
    const doneTitle = document.getElementById('doneTitle');
    const doneFilePill = document.getElementById('doneFilePill');
    const returnBanner = document.getElementById('returnBanner');
    const stepList = document.getElementById('stepList');
    const doneError = document.getElementById('doneError');

    let remainingSec = Math.max(0, Number(INITIAL.expires_in || 0));
    let countdownTimer = null;
    let pollTimer = null;

    function formatMMSS(sec) {
      const s = Math.max(0, Math.floor(sec));
      const m = Math.floor(s / 60);
      const r = s % 60;
      return String(m).padStart(2, '0') + ':' + String(r).padStart(2, '0');
    }

    function mapPercentToStep(percent) {
      if (percent < 25) return 0;
      if (percent < 45) return 1;
      if (percent < 65) return 2;
      if (percent < 88) return 3;
      return 4;
    }

    function setUploadStatus(text, isErr) {
      statusMsg.textContent = text || '';
      statusMsg.className = isErr ? 'status-msg err' : 'status-msg';
    }

    function showInvalid(title, desc) {
      if (countdownTimer) clearInterval(countdownTimer);
      if (pollTimer) clearInterval(pollTimer);
      uploadCard.classList.add('hidden');
      doneCard.classList.add('hidden');
      invalidCard.classList.remove('hidden');
      badgeDot.className = 'dot err';
      badgeText.textContent = '链接已失效';
      invalidTitle.textContent = title;
      invalidDesc.textContent = desc;
    }

    function renderSteps(percent, jobStatus) {
      const activeIdx = jobStatus === 'succeeded' ? STEPS.length : mapPercentToStep(percent || 10);
      const isFailed = jobStatus === 'failed';
      stepList.textContent = '';
      STEPS.forEach((label, idx) => {
        const li = document.createElement('li');
        let cls = 'step';
        let mark = String(idx + 1);
        if (isFailed && idx === activeIdx) {
          cls += ' failed';
          mark = '✕';
        } else if (idx < activeIdx || jobStatus === 'succeeded') {
          cls += ' done';
          mark = '✓';
        } else if (idx === activeIdx) {
          cls += ' active';
          mark = '•';
        }
        li.className = cls;
        const mSpan = document.createElement('span');
        mSpan.className = 'step-mark';
        mSpan.textContent = mark;
        const tSpan = document.createElement('span');
        tSpan.textContent = label;
        li.appendChild(mSpan);
        li.appendChild(tSpan);
        stepList.appendChild(li);
      });
    }

    function showDone(snapshot) {
      if (countdownTimer) clearInterval(countdownTimer);
      uploadCard.classList.add('hidden');
      invalidCard.classList.add('hidden');
      doneCard.classList.remove('hidden');
      const fileName = snapshot.file_name || '';
      if (fileName) {
        doneFilePill.textContent = fileName;
        doneFilePill.classList.remove('hidden');
      }
      const jobStatus = snapshot.job_status || 'queued';
      const pct = (snapshot.progress && typeof snapshot.progress.percent === 'number')
        ? snapshot.progress.percent
        : (jobStatus === 'succeeded' ? 100 : 12);
      renderSteps(pct, jobStatus);

      if (jobStatus === 'succeeded') {
        badgeDot.className = 'dot';
        badgeText.textContent = '分析已完成';
        doneTitle.textContent = '通险报告已生成';
        returnBanner.textContent = '分析已完成！请直接切回微信，小程序会自动打开完整通险报告。';
        doneError.classList.add('hidden');
        if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
      } else if (jobStatus === 'failed') {
        badgeDot.className = 'dot err';
        badgeText.textContent = '分析未成功';
        doneTitle.textContent = '轨迹分析失败';
        returnBanner.textContent = '请返回微信小程序重试或更换其他 GPX / KML 文件。';
        doneError.textContent = (snapshot.error && snapshot.error.message) || '路线分析未能完成';
        doneError.classList.remove('hidden');
        if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
      } else {
        badgeDot.className = 'dot pulse';
        badgeText.textContent = '正在分析路线 · ' + Math.min(99, Math.max(5, Math.round(pct))) + '%';
        doneTitle.textContent = '已收到轨迹，正在分析';
        returnBanner.textContent = '现在可切回微信，小程序会自动同步进度并打开通险报告。';
        doneError.classList.add('hidden');
      }
    }

    function startSessionPolling() {
      if (pollTimer) clearInterval(pollTimer);
      const tick = async () => {
        try {
          const res = await fetch('/api/upload-sessions/' + encodeURIComponent(INITIAL.token), { cache: 'no-store' });
          if (!res.ok) return;
          const data = await res.json();
          if (data.status === 'uploaded') {
            showDone(data);
          } else if (data.status === 'expired') {
            showInvalid('临时上传链接已过期', '该链接已超过有效期，请返回微信小程序重新点击「从手机上传」生成新链接。');
          } else if (data.status === 'cancelled') {
            showInvalid('临时上传链接已取消', '小程序端已关闭本次上传会话，如需上传请返回小程序重新获取链接。');
          }
        } catch (_) {
          // ignore transient network errors
        }
      };
      pollTimer = setInterval(tick, 1600);
    }

    function readRouteText(file) {
      return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onerror = () => reject(new Error('读取本地文件失败'));
        reader.onload = () => {
          try {
            const bytes = new Uint8Array(reader.result);
            if (bytes.byteLength >= 2 && bytes[0] === 0xff && bytes[1] === 0xfe) {
              resolve(new TextDecoder('utf-16le').decode(bytes.subarray(2)));
              return;
            }
            if (bytes.byteLength >= 2 && bytes[0] === 0xfe && bytes[1] === 0xff) {
              resolve(new TextDecoder('utf-16be').decode(bytes.subarray(2)));
              return;
            }
            resolve(new TextDecoder('utf-8').decode(bytes));
          } catch (e) {
            reject(e);
          }
        };
        reader.readAsArrayBuffer(file);
      });
    }

    function sendUploadXhr(url, body, contentEncoding, onProgress) {
      return new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        xhr.open('POST', url, true);
        xhr.setRequestHeader('Content-Type', 'application/json');
        if (contentEncoding) {
          xhr.setRequestHeader('Content-Encoding', contentEncoding);
        }
        xhr.upload.onprogress = (evt) => {
          if (evt.lengthComputable && evt.total > 0 && onProgress) {
            onProgress(Math.min(100, Math.round((evt.loaded / evt.total) * 100)));
          }
        };
        xhr.onerror = () => reject(new Error('网络连接中断，请检查网络后重试'));
        xhr.ontimeout = () => reject(new Error('上传超时，请重试'));
        xhr.timeout = 120000;
        xhr.onload = () => {
          let data = {};
          try { data = JSON.parse(xhr.responseText || '{}'); } catch (_) {}
          resolve({ status: xhr.status, ok: xhr.status >= 200 && xhr.status < 300, data: data });
        };
        xhr.send(body);
      });
    }

    fileInput.addEventListener('change', async () => {
      const file = fileInput.files && fileInput.files[0];
      if (!file) return;
      const lower = (file.name || '').toLowerCase();
      if (!lower.endsWith('.gpx') && !lower.endsWith('.kml')) {
        fileInput.value = '';
        setUploadStatus('请选择后缀为 .gpx 或 .kml 的轨迹文件', true);
        return;
      }
      if (file.size <= 0) {
        fileInput.value = '';
        setUploadStatus('所选轨迹文件为空', true);
        return;
      }
      if (file.size > MAX_BYTES) {
        fileInput.value = '';
        setUploadStatus('文件超过 50 MB，请拆分单条路线后上传', true);
        return;
      }

      pickBtn.classList.add('disabled');
      pickBtn.textContent = '正在上传...';
      uploadProgressWrap.classList.add('show');
      uploadProgressLabel.textContent = '正在读取 ' + file.name;
      uploadProgressPct.textContent = '0%';
      uploadBarFill.style.width = '8%';
      setUploadStatus('', false);

      try {
        const content = await readRouteText(file);
        const payloadStr = JSON.stringify({ file_name: file.name, content: content, model: 'open-geo-v7' });
        const uploadEndpoint = '/api/upload-sessions/' + encodeURIComponent(INITIAL.token) + '/upload';
        let body = payloadStr;
        let encoding = '';
        if (typeof CompressionStream === 'function' && payloadStr.length >= 32768) {
          try {
            uploadProgressLabel.textContent = '正在压缩轨迹...';
            body = await new Response(
              new Blob([payloadStr]).stream().pipeThrough(new CompressionStream('gzip'))
            ).blob();
            encoding = 'gzip';
          } catch (_) {
            body = payloadStr;
            encoding = '';
          }
        }
        uploadProgressLabel.textContent = '正在上传至分析引擎...';
        let resp = await sendUploadXhr(uploadEndpoint, body, encoding, (pct) => {
          uploadProgressPct.textContent = pct + '%';
          uploadBarFill.style.width = Math.max(12, pct) + '%';
        });
        if (encoding && (resp.status === 415 || resp.status === 501)) {
          resp = await sendUploadXhr(uploadEndpoint, payloadStr, '', (pct) => {
            uploadProgressPct.textContent = pct + '%';
            uploadBarFill.style.width = Math.max(12, pct) + '%';
          });
        }
        if (!resp.ok) {
          const code = resp.data && resp.data.error && resp.data.error.code;
          const msg = (resp.data && resp.data.error && resp.data.error.message) || '上传失败，请重试';
          if (code === 'SESSION_EXPIRED' || code === 'SESSION_CANCELLED') {
            showInvalid('临时上传链接已失效', msg);
            return;
          }
          if (code === 'SESSION_ALREADY_USED') {
            startSessionPolling();
            const cur = await fetch('/api/upload-sessions/' + encodeURIComponent(INITIAL.token), { cache: 'no-store' });
            if (cur.ok) {
              showDone(await cur.json());
              return;
            }
          }
          throw new Error(msg);
        }

        uploadProgressPct.textContent = '100%';
        uploadBarFill.style.width = '100%';
        showDone({
          status: 'uploaded',
          file_name: resp.data.file_name || file.name,
          job_id: resp.data.job_id,
          job_status: (resp.data.job && resp.data.job.status) || 'queued',
          progress: (resp.data.job && resp.data.job.progress) || { percent: 12 }
        });
        startSessionPolling();
      } catch (err) {
        uploadProgressWrap.classList.remove('show');
        pickBtn.classList.remove('disabled');
        pickBtn.textContent = '重新选择手机本地文件';
        fileInput.value = '';
        setUploadStatus((err && err.message) || '上传失败，请重试', true);
      }
    });

    if (!INITIAL.found || INITIAL.status === 'not_found') {
      showInvalid('临时上传链接不存在', '请返回微信小程序点击「从手机上传」重新获取有效链接。');
    } else if (INITIAL.status === 'expired') {
      showInvalid('临时上传链接已过期', '该链接已超过有效期，请返回微信小程序重新点击「从手机上传」生成新链接。');
    } else if (INITIAL.status === 'cancelled') {
      showInvalid('临时上传链接已取消', '小程序端已关闭本次上传会话，如需上传请返回小程序重新获取链接。');
    } else if (INITIAL.status === 'uploaded' || INITIAL.status === 'uploading') {
      showDone(INITIAL);
      startSessionPolling();
    } else {
      countdownEl.textContent = '剩余 ' + formatMMSS(remainingSec);
      countdownTimer = setInterval(() => {
        remainingSec = Math.max(0, remainingSec - 1);
        countdownEl.textContent = '剩余 ' + formatMMSS(remainingSec);
        if (remainingSec <= 0) {
          showInvalid('临时上传链接已过期', '该链接已超过有效期，请返回微信小程序重新点击「从手机上传」生成新链接。');
        }
      }, 1000);
    }
  </script>
</body>
</html>"""
    return template.replace("__INITIAL_STATE__", safe_json)


class TrailRequestHandler(BaseHTTPRequestHandler):
    server_version = "TrailTrueGraph/1.0"

    def log_message(self, fmt: str, *args) -> None:
        print(
            "[{}] {}".format(
                datetime.now().strftime("%H:%M:%S"),
                fmt % args,
            )
        )

    def _headers(self, status=HTTPStatus.OK, content_type="application/json") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()

    def _json(self, value: Dict, status=HTTPStatus.OK) -> None:
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header(
            "Access-Control-Allow-Headers",
            "Content-Type, Content-Encoding, Authorization, X-Admin-Token",
        )
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status, code: str, message: str) -> None:
        self._json({"error": {"code": code, "message": message}}, status)

    def _resolve_public_base_url(self) -> str:
        if PUBLIC_BASE_URL:
            return PUBLIC_BASE_URL
        proto = (self.headers.get("X-Forwarded-Proto") or "http").split(",")[0].strip().lower()
        if proto not in {"http", "https"}:
            proto = "http"
        host = (self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "").split(",")[0].strip()
        if not host:
            return ""
        return f"{proto}://{host}"

    def _read_json_payload(self, allow_empty: bool = False) -> Optional[Dict[str, Any]]:
        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            content_length = 0
        if content_length == 0 and allow_empty:
            return {}
        if content_length <= 0 or content_length > MAX_BODY_BYTES:
            self._error(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                "INVALID_SIZE",
                "请求为空或超过 64 MB",
            )
            return None
        raw_body = self.rfile.read(content_length)
        content_encoding = (self.headers.get("Content-Encoding") or "").strip().lower()
        if content_encoding in {"gzip", "x-gzip"}:
            try:
                with gzip.GzipFile(fileobj=io.BytesIO(raw_body), mode="rb") as gz:
                    decompressed = gz.read(MAX_BODY_BYTES + 1)
                if len(decompressed) > MAX_BODY_BYTES:
                    self._error(
                        HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                        "INVALID_SIZE",
                        "解压后请求超过 64 MB",
                    )
                    return None
                raw_body = decompressed
            except OSError:
                self._error(HTTPStatus.BAD_REQUEST, "INVALID_GZIP", "Gzip 请求体无法解压")
                return None
        elif content_encoding and content_encoding != "identity":
            self._error(
                HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                "UNSUPPORTED_ENCODING",
                "不支持的请求压缩格式",
            )
            return None
        if allow_empty and not raw_body.strip():
            return {}
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._error(HTTPStatus.BAD_REQUEST, "INVALID_JSON", "请求 JSON 无法解析")
            return None
        if not isinstance(payload, dict):
            self._error(HTTPStatus.BAD_REQUEST, "INVALID_JSON", "请求 JSON 须为对象")
            return None
        return payload

    def _validate_route_payload(
        self, payload: Dict[str, Any], validate_model: bool = True
    ) -> Optional[Dict[str, Any]]:
        file_name = str(payload.get("file_name") or "").strip()
        content = payload.get("content")
        compact_route = payload.get("compact_route")
        requested_model = str(
            payload.get("model") or DEFAULT_MODEL_ALIAS
        ).strip()
        has_raw_content = isinstance(content, str)
        has_compact_route = isinstance(compact_route, dict)
        if (
            not file_name.lower().endswith((".gpx", ".kml"))
            or (not has_raw_content and not has_compact_route)
        ):
            self._error(
                HTTPStatus.BAD_REQUEST,
                "UNSUPPORTED_ROUTE_FORMAT",
                "请选择 GPX 或 KML 路线文件",
            )
            return None
        if has_compact_route:
            pts_field = compact_route.get("pts")
            if (
                str(compact_route.get("schema") or "") != "compact-route/1.0"
                or not isinstance(pts_field, list)
                or len(pts_field) < 2
                or len(pts_field) > MAX_COMPACT_ROUTE_POINTS
            ):
                self._error(
                    HTTPStatus.BAD_REQUEST,
                    "INVALID_COMPACT_ROUTE",
                    "清洗后的轨迹数据格式无效或点数超限",
                )
                return None
        if validate_model and requested_model not in MODEL_PROVIDERS:
            self._error(
                HTTPStatus.BAD_REQUEST,
                "UNSUPPORTED_MODEL",
                "不支持所选分析模型",
            )
            return None
        return {
            "file_name": file_name,
            "content": content,
            "compact_route": compact_route,
            "requested_model": requested_model,
            "has_raw_content": has_raw_content,
            "has_compact_route": has_compact_route,
        }

    def _enqueue_analyze_job(
        self, payload: Dict[str, Any], validated: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        file_name = validated["file_name"]
        content = validated["content"]
        compact_route = validated["compact_route"]
        requested_model = validated["requested_model"]
        use_compact = validated["has_compact_route"] and not validated["has_raw_content"]

        job_id = "job_" + uuid.uuid4().hex[:16]
        upload_path = UPLOADS / (
            job_id
            + (".compact.json.gz" if use_compact else Path(file_name).suffix.lower() + ".gz")
        )
        try:
            if use_compact:
                upload_path = write_text_gz(
                    upload_path,
                    json.dumps(compact_route, ensure_ascii=False, separators=(",", ":")),
                )
            else:
                upload_path = write_text_gz(upload_path, content)
        except OSError:
            self._error(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                "RUNTIME_WRITE_FAILED",
                "服务器暂时无法保存路线文件，请稍后重试。",
            )
            return None
        raw_use_user_traces = payload.get("use_user_traces")
        job_use_user_traces = (
            raw_use_user_traces if isinstance(raw_use_user_traces, bool) else None
        )
        raw_ingest_user_track = payload.get("ingest_user_track")
        job_ingest_user_track = (
            raw_ingest_user_track if isinstance(raw_ingest_user_track, bool) else None
        )
        now_iso = _now()
        job = {
            "job_id": job_id,
            "file_name": Path(file_name).name,
            "upload_path": str(upload_path),
            "input_format": "compact_route" if use_compact else "xml",
            "model": requested_model,
            "use_user_traces": job_use_user_traces,
            "ingest_user_track": job_ingest_user_track,
            "status": "queued",
            "progress": {},
            "report_id": None,
            "error": None,
            "warning": None,
            "ai_logs": [],
            "created_at": now_iso,
            "updated_at": now_iso,
        }
        with JOBS_LOCK:
            JOBS[job_id] = job
        _set_job(job_id, "queued")
        threading.Thread(target=_process_job, args=(job_id,), daemon=True).start()
        return job

    def _authorize_admin(self, query_params: Dict[str, List[str]]) -> bool:
        expected = os.environ.get("TRAIL_ADMIN_TOKEN", "").strip()
        if not expected:
            loopback = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}
            client_ip = str(self.client_address[0] if self.client_address else "")
            fwd_raw = (self.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
            real_ip = (self.headers.get("X-Real-IP") or "").strip()
            forwarded_ok = (not fwd_raw or fwd_raw in loopback) and (
                not real_ip or real_ip in loopback
            )
            if client_ip in loopback and forwarded_ok:
                return True
            self._error(
                HTTPStatus.FORBIDDEN,
                "ADMIN_TOKEN_NOT_CONFIGURED",
                "管理复盘接口未配置口令：请先在 server.env 设置 TRAIL_ADMIN_TOKEN 后重启服务",
            )
            return False

        provided = (self.headers.get("X-Admin-Token") or "").strip()
        if not provided:
            auth_hdr = (self.headers.get("Authorization") or "").strip()
            if auth_hdr.lower().startswith("bearer "):
                provided = auth_hdr[7:].strip()
        if not provided:
            provided = (query_params.get("token", [""])[0] or "").strip()

        if provided and secrets.compare_digest(provided, expected):
            return True

        self._error(
            HTTPStatus.UNAUTHORIZED,
            "ADMIN_UNAUTHORIZED",
            "管理口令无效或未提供，请输入 TRAIL_ADMIN_TOKEN",
        )
        return False

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header(
            "Access-Control-Allow-Headers",
            "Content-Type, Content-Encoding, Authorization, X-Admin-Token",
        )
        self.send_header("Access-Control-Max-Age", "86400")
        self.end_headers()

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        parts = path.strip("/").split("/")

        if path == "/api/upload-sessions":
            payload = self._read_json_payload(allow_empty=True)
            if payload is None:
                return
            session = _create_upload_session(self._resolve_public_base_url())
            self._json(session, HTTPStatus.CREATED)
            return

        if (
            len(parts) == 4
            and parts[:2] == ["api", "upload-sessions"]
            and parts[3] == "cancel"
        ):
            payload = self._read_json_payload(allow_empty=True)
            if payload is None:
                return
            self._json(_cancel_upload_session(parts[2]), HTTPStatus.OK)
            return

        if (
            len(parts) == 4
            and parts[:2] == ["api", "upload-sessions"]
            and parts[3] == "upload"
        ):
            token = parts[2]
            if not UPLOAD_TOKEN_RE.fullmatch(token):
                self._error(HTTPStatus.NOT_FOUND, "SESSION_NOT_FOUND", "上传链接不存在或已失效")
                return
            payload = self._read_json_payload(allow_empty=False)
            if payload is None:
                return
            validated = self._validate_route_payload(payload, validate_model=True)
            if validated is None:
                return

            now_ts = time.time()
            with UPLOAD_SESSIONS_LOCK:
                _prune_upload_sessions_locked(now_ts)
                sess = UPLOAD_SESSIONS.get(token)
                if not sess:
                    self._error(HTTPStatus.NOT_FOUND, "SESSION_NOT_FOUND", "上传链接不存在或已失效")
                    return
                if sess["status"] == "waiting" and now_ts >= sess["expires_ts"]:
                    sess["status"] = "expired"
                if sess["status"] == "expired":
                    self._error(
                        HTTPStatus.GONE,
                        "SESSION_EXPIRED",
                        "上传链接已过期，请返回小程序重新生成",
                    )
                    return
                if sess["status"] == "cancelled":
                    self._error(
                        HTTPStatus.GONE,
                        "SESSION_CANCELLED",
                        "上传链接已取消，请返回小程序重新生成",
                    )
                    return
                if sess["status"] in {"uploaded", "uploading"}:
                    self._error(
                        HTTPStatus.CONFLICT,
                        "SESSION_ALREADY_USED",
                        "该临时链接已完成上传，请直接返回小程序查看",
                    )
                    return
                sess["status"] = "uploading"

            job = self._enqueue_analyze_job(payload, validated)
            if job is None:
                with UPLOAD_SESSIONS_LOCK:
                    sess = UPLOAD_SESSIONS.get(token)
                    if sess and sess.get("status") == "uploading":
                        sess["status"] = "waiting"
                return

            done_ts = time.time()
            with UPLOAD_SESSIONS_LOCK:
                sess = UPLOAD_SESSIONS.get(token)
                if sess:
                    sess["status"] = "uploaded"
                    sess["job_id"] = job["job_id"]
                    sess["file_name"] = job["file_name"]
                    sess["uploaded_at"] = _now()
                    sess["retain_until_ts"] = done_ts + UPLOAD_SESSION_COMPLETED_GRACE_SECONDS

            self._json(
                {
                    "token": token,
                    "status": "uploaded",
                    "job_id": job["job_id"],
                    "file_name": job["file_name"],
                    "job": _public_job(job),
                },
                HTTPStatus.ACCEPTED,
            )
            return

        if path not in {"/api/analyze", "/api/library/tracks"}:
            self._error(HTTPStatus.NOT_FOUND, "NOT_FOUND", "接口不存在")
            return
        payload = self._read_json_payload(allow_empty=False)
        if payload is None:
            return
        validated = self._validate_route_payload(
            payload, validate_model=(path == "/api/analyze")
        )
        if validated is None:
            return

        if path == "/api/library/tracks":
            try:
                lib_content = (
                    validated["content"]
                    if validated["has_raw_content"]
                    else compact_route_to_gpx(validated["compact_route"])
                )
                record = TRACK_LIBRARY.import_track(
                    lib_content,
                    Path(validated["file_name"]).name,
                    activity_date=payload.get("activity_date"),
                    source_url=payload.get("source_url"),
                    source_entity_id=payload.get("source_entity_id"),
                )
            except ValueError as error:
                self._error(
                    HTTPStatus.BAD_REQUEST,
                    "INVALID_LIBRARY_TRACK",
                    str(error),
                )
                return
            self._json(record, HTTPStatus.OK if record["duplicate"] else HTTPStatus.CREATED)
            return

        job = self._enqueue_analyze_job(payload, validated)
        if job is None:
            return
        self._json(_public_job(job), HTTPStatus.ACCEPTED)

    def do_HEAD(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        if path == "/api/health":
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            return
        if path in {"/api/library/tracks", "/api/user-tracks"}:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            return
        parts = path.strip("/").split("/")
        if len(parts) == 2 and parts[0] in {"u", "upload"} and UPLOAD_TOKEN_RE.fullmatch(parts[1]):
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return
        if path in {"/admin/xhs", "/admin/xhs/"}:
            if not XHS_STUDIO_HTML.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Robots-Tag", "noindex, nofollow")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            return
        candidate = (ROOT / path.lstrip("/")).resolve()
        try:
            candidate.relative_to(ROOT)
        except ValueError:
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        if not candidate.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        self.send_response(HTTPStatus.OK)
        self.send_header(
            "Content-Type",
            mimetypes.guess_type(str(candidate))[0] or "application/octet-stream",
        )
        self.send_header("Content-Length", str(candidate.stat().st_size))
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        parts = path.strip("/").split("/")
        if len(parts) == 2 and parts[0] in {"u", "upload"}:
            token = parts[1]
            snapshot = _get_upload_session_snapshot(token)
            body = _build_browser_upload_html(token, snapshot).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Robots-Tag", "noindex, nofollow")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)
            return
        if len(parts) == 3 and parts[:2] == ["api", "upload-sessions"]:
            snapshot = _get_upload_session_snapshot(parts[2])
            if snapshot is None:
                self._error(HTTPStatus.NOT_FOUND, "SESSION_NOT_FOUND", "上传链接不存在或已失效")
            else:
                self._json(snapshot)
            return
        if path == "/miniapp-upload":
            body = _build_miniapp_upload_html().encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        if path in {"/admin/reports", "/admin/reports/"}:
            auth_required = bool(os.environ.get("TRAIL_ADMIN_TOKEN", "").strip())
            body = render_admin_reports_html(auth_required=auth_required).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Robots-Tag", "noindex, nofollow")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)
            return
        if path in {"/admin/xhs", "/admin/xhs/"}:
            auth_required = bool(os.environ.get("TRAIL_ADMIN_TOKEN", "").strip())
            body = _load_xhs_studio_html(auth_required=auth_required)
            if body is None:
                self._error(
                    HTTPStatus.NOT_FOUND,
                    "XHS_STUDIO_NOT_FOUND",
                    "未找到小红书 Studio 页面文件（marketing/xhs-studio/index.html）",
                )
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Robots-Tag", "noindex, nofollow")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)
            return
        if len(parts) == 6 and parts[:2] == ["api", "map-tile"]:
            provider = parts[2].strip().lower()
            raw_z = parts[3].strip()
            raw_x = parts[4].strip()
            raw_y = re.sub(r"\.(?:png|jpe?g|webp)$", "", parts[5].strip(), flags=re.IGNORECASE)
            if provider not in _MAP_TILE_ALLOWLIST or not (
                raw_z.isdigit() and raw_x.isdigit() and raw_y.isdigit()
            ):
                self._error(HTTPStatus.BAD_REQUEST, "INVALID_TILE_PARAMS", "地图瓦片参数无效")
                return
            tile_res = _fetch_cached_map_tile(provider, int(raw_z), int(raw_x), int(raw_y))
            if tile_res is None:
                self._error(HTTPStatus.BAD_GATEWAY, "TILE_UNAVAILABLE", "上游地形瓦片暂时不可达")
                return
            tile_bytes, tile_mime = tile_res
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", tile_mime)
            self.send_header("Content-Length", str(len(tile_bytes)))
            self.send_header("Cache-Control", "public, max-age=604800")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(tile_bytes)
            return
        if path == "/api/admin/audit":
            qs = parse_qs(parsed.query)
            if not self._authorize_admin(qs):
                return
            try:
                limit = int((qs.get("limit", ["100"])[0] or "100").strip())
            except ValueError:
                limit = 100
            status_filter = (qs.get("status", ["all"])[0] or "all").strip()
            q_text = (qs.get("q", [""])[0] or "").strip()
            md5_filter = (qs.get("track_md5", [""])[0] or "").strip()
            with JOBS_LOCK:
                active_snaps = [deepcopy(j) for j in JOBS.values()]
            payload = _get_audit_store().list_records(
                limit=limit,
                status=status_filter,
                query=q_text,
                track_md5=md5_filter,
                active_jobs=active_snaps,
            )
            self._json(payload)
            return
        if len(parts) == 4 and parts[:3] == ["api", "admin", "jobs"]:
            qs = parse_qs(parsed.query)
            if not self._authorize_admin(qs):
                return
            job_id = parts[3]
            record = _get_audit_store().get_job_record(job_id)
            if record is None:
                with JOBS_LOCK:
                    mem_job = JOBS.get(job_id)
                    record = deepcopy(mem_job) if mem_job else None
            if record is None:
                self._error(HTTPStatus.NOT_FOUND, "AUDIT_JOB_NOT_FOUND", "未找到该任务日志")
            else:
                record.pop("report", None)
                self._json(record)
            return
        if len(parts) == 4 and parts[:3] == ["api", "admin", "reports"]:
            qs = parse_qs(parsed.query)
            if not self._authorize_admin(qs):
                return
            report_id = parts[3]
            rpath, archive_state = _get_audit_store().resolve_report_path(report_id)
            seed_report = REPORT_GEO_INDEX.get_seed_report(report_id)
            if rpath is None and seed_report is None:
                self._error(HTTPStatus.NOT_FOUND, "REPORT_NOT_FOUND", "报告不存在")
                return
            report = (
                read_json_auto(rpath)
                if rpath is not None
                else deepcopy(seed_report)
            )
            fmt = (qs.get("format", ["json"])[0] or "json").strip().lower()
            want_download = (qs.get("download", [""])[0] or "").strip().lower() in {"1", "true", "yes"}
            if fmt == "markdown":
                md_text = str((report.get("geo_risk") or {}).get("markdown_report") or "")
                if not md_text:
                    md_text = json.dumps(report.get("overall") or report, ensure_ascii=False, indent=2)
                body = md_text.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/markdown; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                if want_download:
                    self.send_header(
                        "Content-Disposition",
                        f'attachment; filename="{report_id}.md"',
                    )
                self.end_headers()
                self.wfile.write(body)
                return
            if fmt == "miniapp" and isinstance(report.get("miniapp_report"), dict):
                out_obj: Any = report["miniapp_report"]
            else:
                out_obj = {**report, "_archive_state": archive_state or "seed"}
            if want_download:
                body = json.dumps(out_obj, ensure_ascii=False, indent=2).encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header(
                    "Content-Disposition",
                    f'attachment; filename="{report_id}.json"',
                )
                self.end_headers()
                self.wfile.write(body)
            else:
                self._json(out_obj)
            return
        if len(parts) == 4 and parts[:3] == ["api", "admin", "uploads"]:
            qs = parse_qs(parsed.query)
            if not self._authorize_admin(qs):
                return
            upload_name = parts[3]
            upath = _get_audit_store().resolve_upload_path(upload_name)
            if upath is None:
                self._error(HTTPStatus.NOT_FOUND, "UPLOAD_NOT_FOUND", "原始轨迹文件不存在")
                return
            want_raw = (qs.get("raw", [""])[0] or "").strip().lower() in {"1", "true", "yes"}
            body = read_bytes_auto(upath, decompress_gz=not want_raw)
            dl_base = upath.name if want_raw else strip_gz_suffix(upath.name)
            safe_dl_name = re.sub(r'[^A-Za-z0-9._-]+', '_', dl_base)
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Disposition", f'attachment; filename="{safe_dl_name}"')
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/api/health":
            l1_status = get_l1_flash_status()
            self._json(
                {
                    "status": "ok",
                    "pid": os.getpid(),
                    "ai_mode": AI_MODE,
                    "ai_configured": AI_MODE == "mock"
                    or any(item.configured for item in MODEL_PROVIDERS.values()),
                    "l1_web_search_enabled": l1_status["configured"],
                    "l1_flash": l1_status,
                    "admin_token_configured": bool(os.environ.get("TRAIL_ADMIN_TOKEN", "").strip()),
                    "geo_proxy": get_geo_proxy_status(),
                    "reverse_geocode": get_reverse_geocode_status(),
                    "model": MODEL_PROVIDERS[DEFAULT_MODEL_ALIAS].model,
                    "default_model": DEFAULT_MODEL_ALIAS,
                    "user_tracks": {
                        "enabled": ENABLE_USER_TRACES,
                        "ingest_enabled": INGEST_USER_TRACES,
                        "pool_count": USER_TRACK_POOL.count(),
                        "cache": USER_TRACK_POOL.get_cache_stats(),
                    },
                    "feedback_index": _get_feedback_index().get_stats(),
                    "runtime": {
                        "path": str(RUNTIME_LOCATION.path),
                        "source": RUNTIME_LOCATION.source,
                        "writable": RUNTIME_LOCATION.writable,
                    },
                    "models": {
                        alias: {
                            "provider": MODEL_PROVIDERS[alias].provider_name,
                            "configured": MODEL_PROVIDERS[alias].configured,
                            "model": MODEL_PROVIDERS[alias].model,
                        }
                        for alias in PUBLIC_MODEL_ALIASES
                    },
                }
            )
            return
        if path == "/api/library/tracks":
            tracks = TRACK_LIBRARY.list_tracks()
            self._json({"count": len(tracks), "tracks": tracks})
            return
        if path == "/api/user-tracks":
            tracks = USER_TRACK_POOL.list_tracks()
            self._json(
                {
                    "enabled": ENABLE_USER_TRACES,
                    "ingest_enabled": INGEST_USER_TRACES,
                    "count": len(tracks),
                    "tracks": tracks,
                }
            )
            return
        job_parts = path.strip("/").split("/")
        if (
            len(job_parts) == 4
            and job_parts[:2] == ["api", "jobs"]
            and job_parts[3] == "logs"
        ):
            job_id = job_parts[2]
            try:
                after = max(0, int(parse_qs(parsed.query).get("after", ["0"])[0]))
            except ValueError:
                after = 0
            with JOBS_LOCK:
                job = JOBS.get(job_id)
                events = (
                    [event for event in job.get("ai_logs", []) if event["id"] > after]
                    if job
                    else None
                )
                status = job.get("status") if job else None
            if events is None:
                persisted = _get_audit_store().get_job_record(job_id)
                if persisted is not None:
                    events = [
                        event
                        for event in (persisted.get("events") or [])
                        if isinstance(event, dict) and int(event.get("id") or 0) > after
                    ]
                    status = persisted.get("status")
            if events is None:
                self._error(HTTPStatus.NOT_FOUND, "JOB_NOT_FOUND", "任务不存在")
            else:
                self._json({"job_id": job_id, "status": status, "events": events})
            return
        if len(job_parts) == 3 and job_parts[:2] == ["api", "jobs"]:
            job_id = job_parts[2]
            with JOBS_LOCK:
                job = JOBS.get(job_id)
                response = _public_job(job) if job else None
            if response is None:
                persisted = _get_audit_store().get_job_record(job_id)
                if persisted is not None:
                    response = {
                        "job_id": persisted.get("job_id") or job_id,
                        "model": persisted.get("model"),
                        "status": persisted.get("status"),
                        "progress": persisted.get("progress"),
                        "report_id": persisted.get("report_id"),
                        "error": persisted.get("error"),
                        "warning": persisted.get("warning"),
                        "updated_at": persisted.get("finished_at") or persisted.get("created_at"),
                    }
            if response is None:
                self._error(HTTPStatus.NOT_FOUND, "JOB_NOT_FOUND", "任务不存在")
            else:
                self._json(response)
            return
        if path == "/api/reports/nearby":
            qs = parse_qs(parsed.query)

            def _opt_float(key: str) -> Optional[float]:
                raw = (qs.get(key, [""])[0] or "").strip()
                if not raw:
                    return None
                try:
                    val = float(raw)
                except ValueError:
                    return None
                return val

            lat = _opt_float("lat")
            lon = _opt_float("lon")
            radius_km = _opt_float("radius_km") or 50.0
            raw_limit = (qs.get("limit", ["15"])[0] or "15").strip()
            try:
                limit = int(raw_limit)
            except ValueError:
                limit = 15
            include_overlay = (qs.get("include_overlay", [""])[0] or "").strip().lower() in {
                "1",
                "true",
                "yes",
            }
            bbox_raw = (qs.get("bbox", [""])[0] or "").strip()
            bbox = None
            if bbox_raw:
                parts = bbox_raw.split(",")
                if len(parts) == 4:
                    try:
                        bbox = [float(p) for p in parts]
                    except ValueError:
                        bbox = None

            result = REPORT_GEO_INDEX.query_nearby(
                lat=lat,
                lon=lon,
                radius_km=radius_km,
                limit=limit,
                bbox=bbox,
                include_overlay=include_overlay,
            )
            self._json(result)
            return
        if path.startswith("/api/reports/") and path.endswith("/user-track-comparison"):
            report_id = (
                path.removeprefix("/api/reports/")
                .removesuffix("/user-track-comparison")
                .strip("/")
            )
            report_path, _ = _get_audit_store().resolve_report_path(report_id)
            seed_report = REPORT_GEO_INDEX.get_seed_report(report_id)
            if report_path is None and seed_report is None:
                self._error(HTTPStatus.NOT_FOUND, "REPORT_NOT_FOUND", "报告不存在")
                return
            report = (
                read_json_auto(report_path)
                if report_path is not None
                else deepcopy(seed_report)
            )
            comparison = (report.get("geo_risk") or {}).get("user_track_ab_comparison")
            self._json(
                {
                    "report_id": report_id,
                    "available": isinstance(comparison, dict),
                    "comparison": comparison,
                }
            )
            return
        if path.startswith("/api/reports/") and path.endswith("/map-overlay"):
            report_id = path.removeprefix("/api/reports/").removesuffix("/map-overlay").strip("/")
            overlay = REPORT_GEO_INDEX.get_map_overlay(report_id)
            if overlay is None:
                self._error(HTTPStatus.NOT_FOUND, "MAP_OVERLAY_NOT_FOUND", "路线地图叠加层不存在")
            else:
                self._json(overlay)
            return
        if path.startswith("/api/reports/"):
            report_id = path.rsplit("/", 1)[-1]
            if report_id == "example":
                report_path: Optional[Path] = EXAMPLES / "example.json"
            else:
                report_path, _ = _get_audit_store().resolve_report_path(report_id)
            seed_report = REPORT_GEO_INDEX.get_seed_report(report_id)
            if (report_path is None or not report_path.exists()) and seed_report is None:
                self._error(HTTPStatus.NOT_FOUND, "REPORT_NOT_FOUND", "报告不存在")
            else:
                report = (
                    read_json_auto(report_path)
                    if (report_path is not None and report_path.exists())
                    else deepcopy(seed_report)
                )
                prepared = _prepare_report_for_delivery(report)
                if prepared["integrity"]["status"] != "passed":
                    self._error(
                        HTTPStatus.INTERNAL_SERVER_ERROR,
                        "REPORT_INTEGRITY_FAILED",
                        "报告完整性校验失败，未向前端发布。",
                    )
                else:
                    fmt = parse_qs(parsed.query).get("format", [""])[0].strip().lower()
                    if fmt == "miniapp" and isinstance(prepared.get("miniapp_report"), dict):
                        self._json(prepared["miniapp_report"])
                    else:
                        self._json(prepared)
            return
        if path.startswith("/api/mock-source/") and AI_MODE == "mock":
            body = (
                "<!doctype html><meta charset='utf-8'>"
                "<title>公开测试轨迹</title>"
                "<p>这条公开测试轨迹完整覆盖目标路段。</p>"
            ).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path.startswith("/api/mock-track/") and AI_MODE == "mock":
            key = path.removeprefix("/api/mock-track/")
            body = MOCK_TRACKS.get(key, "").encode("utf-8")
            if not body:
                self._error(HTTPStatus.NOT_FOUND, "MOCK_TRACK_NOT_FOUND", "轨迹不存在")
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/gpx+xml; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self._serve_static(path)

    def _serve_static(self, path: str) -> None:
        if path in {"", "/"}:
            path = "/prototype/core-mobile-flow.html"
        candidate = (ROOT / path.lstrip("/")).resolve()
        try:
            candidate.relative_to(ROOT)
        except ValueError:
            self._error(HTTPStatus.FORBIDDEN, "FORBIDDEN", "路径不可访问")
            return
        if not candidate.is_file() or ".runtime" in candidate.parts or ".git" in candidate.parts:
            self._error(HTTPStatus.NOT_FOUND, "NOT_FOUND", "文件不存在")
            return
        body = candidate.read_bytes()
        content_type = mimetypes.guess_type(str(candidate))[0] or "application/octet-stream"
        if content_type.startswith("text/"):
            content_type += "; charset=utf-8"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


def main() -> None:
    UPLOADS.mkdir(parents=True, exist_ok=True)
    REPORTS.mkdir(parents=True, exist_ok=True)
    REPORTS_ARCHIVE.mkdir(parents=True, exist_ok=True)
    AUDIT.mkdir(parents=True, exist_ok=True)
    (AUDIT / "jobs").mkdir(parents=True, exist_ok=True)
    TRACK_LIBRARY_ROOT.mkdir(parents=True, exist_ok=True)
    USER_TRACK_POOL_ROOT.mkdir(parents=True, exist_ok=True)
    SEARCH_CACHE_ROOT.mkdir(parents=True, exist_ok=True)
    GEO_CACHE_ROOT.mkdir(parents=True, exist_ok=True)
    try:
        _get_feedback_index().backfill_from_reports(
            REPORTS,
            archive_dir=REPORTS_ARCHIVE,
            seed_reports_path=PUBLIC_REPORTS_SEED,
        )
    except Exception:
        traceback.print_exc()
    ThreadingHTTPServer.allow_reuse_address = True
    server = ThreadingHTTPServer((HOST, PORT), TrailRequestHandler)
    print(
        "Trail True Graph running at http://{}:{}/ (pid={})".format(HOST, PORT, os.getpid()),
        flush=True,
    )
    geo_status = get_reverse_geocode_status()
    proxy_status = get_geo_proxy_status()
    l1_status = get_l1_flash_status()
    fb_stats = _get_feedback_index().get_stats()
    print(
        "AI mode: {} | default: {} | configured: {} | L1_web_search(provider={}, model={}, enabled={}) | admin_token={} | geo_proxy={} | geocode(primary={}, amap={}, tencent={}) | user_tracks(use={}, ingest={}, pool={}) | feedback_index(reports={}, l1_priors={}, {}KB) | providers: {}".format(
            AI_MODE,
            DEFAULT_MODEL_ALIAS,
            AI_MODE == "mock"
            or any(item.configured for item in MODEL_PROVIDERS.values()),
            l1_status["provider"],
            l1_status["model"],
            l1_status["configured"],
            bool(os.environ.get("TRAIL_ADMIN_TOKEN", "").strip()),
            proxy_status["configured"],
            geo_status["active_china_primary"],
            geo_status["amap_configured"],
            geo_status["tencent_configured"],
            ENABLE_USER_TRACES,
            INGEST_USER_TRACES,
            USER_TRACK_POOL.count(),
            fb_stats["total_reports"],
            fb_stats["with_web_evidence"],
            fb_stats["db_size_kb"],
            ", ".join(
                "{}={}".format(alias, MODEL_PROVIDERS[alias].configured)
                for alias in PUBLIC_MODEL_ALIASES
            ),
        ),
        flush=True,
    )
    server.serve_forever()


if __name__ == "__main__":
    main()
