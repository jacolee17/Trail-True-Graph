"""Local API and static server for the first end-to-end Trail True Graph build."""

from __future__ import annotations

import json
import mimetypes
import os
import threading
import traceback
import uuid
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict
from urllib.parse import unquote, urlparse

from deepseek_client import DeepSeekClient, merge_ai_result
from route_engine import analyze_route

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / ".runtime"
UPLOADS = RUNTIME / "uploads"
REPORTS = RUNTIME / "reports"
AUDIT = RUNTIME / "audit"
HOST = os.environ.get("TRAIL_HOST", "127.0.0.1")
PORT = int(os.environ.get("TRAIL_PORT", "4180"))
AI_MODE = os.environ.get("TRAIL_AI_MODE", "deepseek").strip().lower()
MAX_BODY_BYTES = 9 * 1024 * 1024

JOBS: Dict[str, Dict] = {}
JOBS_LOCK = threading.Lock()
DEEPSEEK = DeepSeekClient()

STAGES = {
    "queued": (1, 8, 5, "等待分析任务"),
    "parsing": (2, 8, 16, "解析 GPX / KML"),
    "geometry_analyzing": (3, 8, 32, "计算距离、高程与分段"),
    "evidence_searching": (4, 8, 52, "DeepSeek 正在检索公开轨迹证据"),
    "evidence_validating": (5, 8, 72, "重新访问来源并核对引用"),
    "report_building": (6, 8, 88, "按事实规则生成报告"),
    "succeeded": (8, 8, 100, "分析完成"),
    "failed": (8, 8, 100, "分析失败"),
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write_json(path: Path, value: Dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    temporary.replace(path)


def _public_job(job: Dict) -> Dict:
    return {
        "job_id": job["job_id"],
        "status": job["status"],
        "progress": job["progress"],
        "report_id": job.get("report_id"),
        "error": job.get("error"),
        "warning": job.get("warning"),
        "updated_at": job["updated_at"],
    }


def _set_job(job_id: str, status: str, **changes) -> None:
    stage, total, percent, message = STAGES[status]
    with JOBS_LOCK:
        job = JOBS[job_id]
        job.update(changes)
        job["status"] = status
        job["progress"] = {
            "stage": stage,
            "total_stages": total,
            "percent": percent,
            "message": message,
        }
        job["updated_at"] = _now()


def _mock_ai_result(report: Dict) -> Dict:
    segments = []
    for index, segment in enumerate(report["segments"]):
        evidence = []
        if index in {0, 1}:
            for number in range(2):
                source_url = (
                    "http://{}:{}/api/mock-source/{}/{}".format(
                        HOST, PORT, segment["id"], number + 1
                    )
                )
                evidence.append(
                    {
                        "segment_id": segment["id"],
                        "type": "partial_overlap",
                        "source_url": source_url,
                        "source_title": "本地端到端验证轨迹 {}".format(number + 1),
                        "entity_id": "mock:{}:{}".format(segment["id"], number + 1),
                        "track_id": "mock-{}-{}".format(segment["id"], number + 1),
                        "activity_date": "2026-08-01",
                        "direction": "same",
                        "overlap_start_km": segment["start_km"],
                        "overlap_end_km": segment["end_km"],
                        "excerpt": "这条公开测试轨迹完整覆盖目标路段。",
                    }
                )
        segments.append(
            {
                "segment_id": segment["id"],
                "search_summary": (
                    "本地测试来源用于验证引用准入流程。"
                    if evidence
                    else "没有生成模拟证据，保持证据不足。"
                ),
                "evidence": evidence,
            }
        )
    return {"summary": "本地 Mock 仅用于端到端验证。", "segments": segments}


def _process_job(job_id: str) -> None:
    try:
        with JOBS_LOCK:
            job = dict(JOBS[job_id])
        upload_path = Path(job["upload_path"])
        content = upload_path.read_text(encoding="utf-8")

        _set_job(job_id, "parsing")
        report, search_packages = analyze_route(content, job["file_name"])
        report_id = "rpt_" + uuid.uuid4().hex[:16]
        report["report_id"] = report_id
        report["job_id"] = job_id
        for package in search_packages:
            package["route_id"] = report_id

        _set_job(job_id, "geometry_analyzing")
        if AI_MODE == "mock":
            _set_job(job_id, "evidence_searching")
            ai_result = _mock_ai_result(report)
            _set_job(job_id, "evidence_validating")
            report = merge_ai_result(report, ai_result, "deepseek-v4-pro:mock")
        elif DEEPSEEK.configured:
            _set_job(job_id, "evidence_searching")
            ai_result = DEEPSEEK.search(report, search_packages, content)
            _write_json(
                AUDIT / (job_id + ".json"),
                {
                    "job_id": job_id,
                    "requested_model": DEEPSEEK.model,
                    "actual_model": DEEPSEEK.last_model,
                    "search_packages": search_packages,
                    "normalized_result": ai_result,
                    "raw_response": DEEPSEEK.last_response,
                    "created_at": _now(),
                },
            )
            _set_job(job_id, "evidence_validating")
            report = merge_ai_result(report, ai_result, DEEPSEEK.last_model)
        else:
            report["provenance"]["ai_status"] = "not_configured"
            report["overall"] = {
                "conclusion": "路线几何已完成，公开轨迹证据未检索",
                "summary": "后台未读取到 DEEPSEEK_API_KEY，本报告不包含 AI 轨迹证据。",
                "priority_segment_id": report["segments"][0]["id"],
            }

        _set_job(job_id, "report_building")
        report["provenance"]["generated_at"] = _now()
        _write_json(REPORTS / (report_id + ".json"), report)
        warning = None
        if report["provenance"]["ai_status"] == "not_configured":
            warning = "DeepSeek 未配置，当前只展示确定性几何结果"
        _set_job(
            job_id,
            "succeeded",
            report_id=report_id,
            report=report,
            warning=warning,
        )
    except Exception as error:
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
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status, code: str, message: str) -> None:
        self._json({"error": {"code": code, "message": message}}, status)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path != "/api/analyze":
            self._error(HTTPStatus.NOT_FOUND, "NOT_FOUND", "接口不存在")
            return
        content_length = int(self.headers.get("Content-Length", "0"))
        if content_length <= 0 or content_length > MAX_BODY_BYTES:
            self._error(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                "INVALID_SIZE",
                "请求为空或超过 9 MB",
            )
            return
        try:
            payload = json.loads(self.rfile.read(content_length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._error(HTTPStatus.BAD_REQUEST, "INVALID_JSON", "请求 JSON 无法解析")
            return
        file_name = str(payload.get("file_name") or "").strip()
        content = payload.get("content")
        if (
            not file_name.lower().endswith((".gpx", ".kml"))
            or not isinstance(content, str)
        ):
            self._error(
                HTTPStatus.BAD_REQUEST,
                "UNSUPPORTED_ROUTE_FORMAT",
                "请选择 GPX 或 KML 路线文件",
            )
            return

        job_id = "job_" + uuid.uuid4().hex[:16]
        upload_path = UPLOADS / (job_id + Path(file_name).suffix.lower())
        upload_path.parent.mkdir(parents=True, exist_ok=True)
        upload_path.write_text(content, encoding="utf-8")
        job = {
            "job_id": job_id,
            "file_name": Path(file_name).name,
            "upload_path": str(upload_path),
            "status": "queued",
            "progress": {},
            "report_id": None,
            "error": None,
            "warning": None,
            "updated_at": _now(),
        }
        with JOBS_LOCK:
            JOBS[job_id] = job
        _set_job(job_id, "queued")
        threading.Thread(target=_process_job, args=(job_id,), daemon=True).start()
        self._json(_public_job(JOBS[job_id]), HTTPStatus.ACCEPTED)

    def do_HEAD(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        if path == "/api/health":
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json")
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
        if path == "/api/health":
            self._json(
                {
                    "status": "ok",
                    "ai_mode": AI_MODE,
                    "ai_configured": AI_MODE == "mock" or DEEPSEEK.configured,
                    "model": DEEPSEEK.model,
                }
            )
            return
        if path.startswith("/api/jobs/"):
            job_id = path.rsplit("/", 1)[-1]
            with JOBS_LOCK:
                job = JOBS.get(job_id)
                response = _public_job(job) if job else None
            if response is None:
                self._error(HTTPStatus.NOT_FOUND, "JOB_NOT_FOUND", "任务不存在")
            else:
                self._json(response)
            return
        if path.startswith("/api/reports/"):
            report_id = path.rsplit("/", 1)[-1]
            report_path = REPORTS / (report_id + ".json")
            if not report_path.exists():
                self._error(HTTPStatus.NOT_FOUND, "REPORT_NOT_FOUND", "报告不存在")
            else:
                self._json(json.loads(report_path.read_text(encoding="utf-8")))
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
    AUDIT.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer((HOST, PORT), TrailRequestHandler)
    print("Trail True Graph running at http://{}:{}/".format(HOST, PORT))
    print(
        "AI mode: {} | configured: {} | model: {}".format(
            AI_MODE,
            AI_MODE == "mock" or DEEPSEEK.configured,
            DEEPSEEK.model,
        )
    )
    server.serve_forever()


if __name__ == "__main__":
    main()
