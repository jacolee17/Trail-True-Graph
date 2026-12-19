"""Persistent post-mortem audit store and admin review console for Trail-True-Graph."""

from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    from geo_risk.storage_codec import (
        count_compressed_json_files,
        dir_storage_stats,
        iter_json_files,
        json_stem,
        read_json_auto,
        resolve_any_path,
        resolve_json_path,
        strip_gz_suffix,
        write_json_gz,
    )
except ImportError:
    from .geo_risk.storage_codec import (
        count_compressed_json_files,
        dir_storage_stats,
        iter_json_files,
        json_stem,
        read_json_auto,
        resolve_any_path,
        resolve_json_path,
        strip_gz_suffix,
        write_json_gz,
    )

SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{3,96}$")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _extract_summary_from_report_file(
    report_path: Path,
    archive_state: str,
) -> Optional[Dict[str, Any]]:
    try:
        data = read_json_auto(report_path)
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    route = data.get("route") or {}
    mini = data.get("miniapp_report") or {}
    geo = data.get("geo_risk") or {}
    prov = data.get("provenance") or {}
    scores = geo.get("scores") or {}
    tr_sm = geo.get("osm_traces_summary") or {}
    report_id = str(data.get("report_id") or json_stem(report_path))
    job_id = str(data.get("job_id") or f"legacy_{report_id}")
    finished_at = str(prov.get("generated_at") or "")
    if not finished_at:
        try:
            finished_at = datetime.fromtimestamp(
                report_path.stat().st_mtime, tz=timezone.utc
            ).isoformat()
        except OSError:
            finished_at = ""

    return {
        "job_id": job_id,
        "status": "succeeded",
        "model": str(prov.get("requested_model") or prov.get("model") or "open-geo-v7"),
        "file_name": str(route.get("file_name") or mini.get("fileName") or ""),
        "input_format": str(route.get("source_format") or ""),
        "upload_file": None,
        "created_at": finished_at,
        "finished_at": finished_at,
        "elapsed_s": None,
        "report_id": report_id,
        "track_md5": data.get("track_md5") or mini.get("trackMd5") or route.get("track_md5"),
        "route_name": str(mini.get("routeName") or route.get("name") or ""),
        "identified_name": str(mini.get("identifiedName") or ""),
        "name_resolution": geo.get("name_resolution"),
        "distance_km": route.get("distance_km") if route.get("distance_km") is not None else mini.get("distanceKm"),
        "ascent_m": route.get("ascent_m") if route.get("ascent_m") is not None else mini.get("ascentM"),
        "overall_level": str(mini.get("overallLevel") or (data.get("overall") or {}).get("conclusion") or ""),
        "overall_score": scores.get("primary_hazard_risk"),
        "warning": None,
        "error": None,
        "validity": {
            "dem_valid": bool(geo.get("dem_summary")),
            "osm_valid": bool(geo.get("osm_summary")),
            "osm_traces_valid": bool(tr_sm) and not bool(tr_sm.get("osm_service_unavailable") or tr_sm.get("service_unavailable")),
            "nominatim_valid": bool(geo.get("nominatim_anchors")),
            "web_evidence_valid": bool(geo.get("web_evidence")),
        },
        "layer_timings": {},
        "event_count": 0,
        "archive_state": archive_state,
        "has_audit_detail": False,
        "report_size_kb": round(report_path.stat().st_size / 1024.0, 1) if report_path.is_file() else None,
    }


class AuditStore:
    """Thread-safe persistent storage for job logs, outcomes, and archived reports."""

    def __init__(
        self,
        audit_dir: Path,
        reports_dir: Path,
        archive_dir: Path,
        uploads_dir: Path,
        *,
        user_tracks_dir: Optional[Path] = None,
        geo_cache_dir: Optional[Path] = None,
        feedback_index_path: Optional[Path] = None,
    ) -> None:
        self.audit_dir = Path(audit_dir)
        self.jobs_dir = self.audit_dir / "jobs"
        self.index_path = self.audit_dir / "jobs.jsonl"
        self.reports_dir = Path(reports_dir)
        self.archive_dir = Path(archive_dir)
        self.uploads_dir = Path(uploads_dir)
        self.user_tracks_dir = Path(user_tracks_dir) if user_tracks_dir else None
        self.geo_cache_dir = Path(geo_cache_dir) if geo_cache_dir else None
        self.feedback_index_path = Path(feedback_index_path) if feedback_index_path else None
        self._lock = threading.Lock()

    def ensure_dirs(self) -> None:
        self.audit_dir.mkdir(parents=True, exist_ok=True)
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self.archive_dir.mkdir(parents=True, exist_ok=True)

    def resolve_report_path(self, report_id: str) -> Tuple[Optional[Path], str]:
        rid = str(report_id or "").strip()
        if not SAFE_ID_RE.fullmatch(rid):
            return None, ""
        active = resolve_json_path(self.reports_dir, rid)
        if active is not None:
            return active, "active"
        archived = resolve_json_path(self.archive_dir, rid)
        if archived is not None:
            return archived, "archived"
        return None, ""

    def resolve_upload_path(self, file_name: str) -> Optional[Path]:
        return resolve_any_path(self.uploads_dir, file_name)

    def get_job_record(self, job_id: str) -> Optional[Dict[str, Any]]:
        jid = str(job_id or "").strip()
        if not SAFE_ID_RE.fullmatch(jid):
            return None
        detail_path = resolve_json_path(self.jobs_dir, jid)
        if detail_path is None:
            return None
        try:
            data = read_json_auto(detail_path)
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict):
            return None
        rid = data.get("report_id")
        if rid:
            rpath, state = self.resolve_report_path(str(rid))
            data["archive_state"] = state or "missing"
            if rpath is not None:
                try:
                    data["report_size_kb"] = round(rpath.stat().st_size / 1024.0, 1)
                except OSError:
                    pass
        return data

    def record_job_outcome(
        self,
        job: Dict[str, Any],
        *,
        report: Optional[Dict[str, Any]] = None,
        validity: Optional[Dict[str, Any]] = None,
        layer_timings: Optional[Dict[str, float]] = None,
        name_resolution: Optional[Dict[str, Any]] = None,
        error_traceback: Optional[str] = None,
        elapsed_s: Optional[float] = None,
    ) -> Optional[Dict[str, Any]]:
        job_id = str(job.get("job_id") or "").strip()
        if not SAFE_ID_RE.fullmatch(job_id):
            return None

        finished_at = _now_iso()
        created_at = str(job.get("created_at") or job.get("updated_at") or finished_at)
        events = list(job.get("ai_logs") or [])

        route = (report or {}).get("route") or {}
        mini = (report or {}).get("miniapp_report") or {}
        geo = (report or {}).get("geo_risk") or {}
        scores = geo.get("scores") or {}

        upload_file: Optional[str] = None
        raw_upload = job.get("upload_path")
        if raw_upload:
            try:
                upload_file = strip_gz_suffix(Path(str(raw_upload)).name)
            except Exception:
                upload_file = None

        err_obj = job.get("error")
        err_summary: Optional[Dict[str, Any]] = None
        if isinstance(err_obj, dict):
            err_summary = {
                "code": err_obj.get("code"),
                "message": str(err_obj.get("message") or "")[:600],
            }

        resolved_name_meta = name_resolution or geo.get("name_resolution")
        resolved_report_id = job.get("report_id") or (report or {}).get("report_id")
        resolved_elapsed = (
            round(float(elapsed_s), 2)
            if isinstance(elapsed_s, (int, float))
            else None
        )

        summary_row: Dict[str, Any] = {
            "job_id": job_id,
            "status": str(job.get("status") or "unknown"),
            "model": str(job.get("model") or ""),
            "file_name": str(job.get("file_name") or route.get("file_name") or ""),
            "input_format": str(job.get("input_format") or route.get("source_format") or ""),
            "upload_file": upload_file,
            "created_at": created_at,
            "finished_at": finished_at,
            "elapsed_s": resolved_elapsed,
            "report_id": resolved_report_id,
            "track_md5": (
                (report or {}).get("track_md5")
                or mini.get("trackMd5")
                or route.get("track_md5")
            ),
            "route_name": str(mini.get("routeName") or route.get("name") or ""),
            "identified_name": str(mini.get("identifiedName") or ""),
            "name_resolution": resolved_name_meta,
            "distance_km": route.get("distance_km") if route.get("distance_km") is not None else mini.get("distanceKm"),
            "ascent_m": route.get("ascent_m") if route.get("ascent_m") is not None else mini.get("ascentM"),
            "overall_level": str(mini.get("overallLevel") or ((report or {}).get("overall") or {}).get("conclusion") or ""),
            "overall_score": scores.get("primary_hazard_risk"),
            "warning": job.get("warning"),
            "error": err_summary,
            "validity": dict(validity) if isinstance(validity, dict) else None,
            "layer_timings": dict(layer_timings) if isinstance(layer_timings, dict) else {},
            "event_count": len(events),
        }

        detail_record: Dict[str, Any] = {
            **summary_row,
            "scores": scores if scores else None,
            "progress": job.get("progress"),
            "error_traceback": str(error_traceback)[-8000:] if error_traceback else None,
            "events": events,
        }

        with self._lock:
            self.ensure_dirs()
            write_json_gz(self.jobs_dir / f"{job_id}.json.gz", detail_record)

            line = json.dumps(summary_row, ensure_ascii=False, separators=(",", ":"))
            with self.index_path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")

        return summary_row

    def get_storage_stats(self) -> Dict[str, Any]:
        active_cnt, active_bytes = dir_storage_stats(self.reports_dir, json_only=True)
        arch_cnt, arch_bytes = dir_storage_stats(self.archive_dir, json_only=True)
        audit_cnt, audit_bytes = dir_storage_stats(self.jobs_dir, json_only=True)
        index_bytes = self.index_path.stat().st_size if self.index_path.is_file() else 0
        upload_cnt, upload_bytes = dir_storage_stats(self.uploads_dir, json_only=False)

        active_gz, active_plain = count_compressed_json_files(self.reports_dir)
        arch_gz, arch_plain = count_compressed_json_files(self.archive_dir)

        total_reports_cnt = active_cnt + arch_cnt
        total_reports_bytes = active_bytes + arch_bytes
        total_audit_bytes = audit_bytes + index_bytes
        total_bytes = total_reports_bytes + total_audit_bytes + upload_bytes

        stats: Dict[str, Any] = {
            "active_reports_count": active_cnt,
            "archived_reports_count": arch_cnt,
            "audit_jobs_count": audit_cnt,
            "uploads_count": upload_cnt,
            "compressed_reports_count": active_gz + arch_gz,
            "plain_reports_count": active_plain + arch_plain,
            "active_reports_mb": round(active_bytes / (1024 * 1024), 2),
            "archived_reports_mb": round(arch_bytes / (1024 * 1024), 2),
            "audit_logs_mb": round(total_audit_bytes / (1024 * 1024), 2),
            "uploads_mb": round(upload_bytes / (1024 * 1024), 2),
            "total_mb": round(total_bytes / (1024 * 1024), 2),
            "avg_report_kb": (
                round((total_reports_bytes / total_reports_cnt) / 1024.0, 1)
                if total_reports_cnt > 0
                else 0.0
            ),
            "avg_audit_log_kb": (
                round((audit_bytes / audit_cnt) / 1024.0, 1)
                if audit_cnt > 0
                else 0.0
            ),
        }

        if self.user_tracks_dir is not None:
            ut_cnt, ut_bytes = dir_storage_stats(self.user_tracks_dir, json_only=True)
            stats["user_tracks_count"] = ut_cnt
            stats["user_tracks_mb"] = round(ut_bytes / (1024 * 1024), 2)
        if self.geo_cache_dir is not None:
            gc_cnt, gc_bytes = dir_storage_stats(self.geo_cache_dir, json_only=True)
            stats["geo_cache_count"] = gc_cnt
            stats["geo_cache_mb"] = round(gc_bytes / (1024 * 1024), 2)
        if self.feedback_index_path is not None:
            fb_bytes = 0
            for p in (
                self.feedback_index_path,
                self.feedback_index_path.with_name(self.feedback_index_path.name + "-wal"),
                self.feedback_index_path.with_name(self.feedback_index_path.name + "-shm"),
            ):
                if p.is_file():
                    try:
                        fb_bytes += p.stat().st_size
                    except OSError:
                        pass
            stats["feedback_index_kb"] = round(fb_bytes / 1024.0, 1)

        return stats

    def list_records(
        self,
        *,
        limit: int = 100,
        status: str = "all",
        query: str = "",
        track_md5: str = "",
        active_jobs: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        limit = max(1, min(500, int(limit)))
        status_filter = (status or "all").strip().lower()
        q = (query or "").strip().lower()
        md5_filter = (track_md5 or "").strip().lower()

        by_job_id: Dict[str, Dict[str, Any]] = {}
        seen_report_ids: set = set()

        with self._lock:
            if self.index_path.is_file():
                try:
                    for raw_line in self.index_path.read_text(encoding="utf-8").splitlines():
                        line = raw_line.strip()
                        if not line:
                            continue
                        try:
                            row = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if isinstance(row, dict) and row.get("job_id"):
                            row["has_audit_detail"] = (
                                resolve_json_path(self.jobs_dir, str(row["job_id"])) is not None
                            )
                            by_job_id[str(row["job_id"])] = row
                except OSError:
                    pass

        for row in by_job_id.values():
            rid = row.get("report_id")
            if rid:
                seen_report_ids.add(str(rid))
                rpath, state = self.resolve_report_path(str(rid))
                row["archive_state"] = state or "missing"
                if rpath is not None:
                    try:
                        row["report_size_kb"] = round(rpath.stat().st_size / 1024.0, 1)
                    except OSError:
                        pass
            else:
                row["archive_state"] = "none"

        # Merge currently running in-memory jobs not yet finished
        for job in active_jobs or []:
            jid = str(job.get("job_id") or "")
            if not jid or jid in by_job_id:
                continue
            st = str(job.get("status") or "")
            if st in {"succeeded", "failed"}:
                continue
            by_job_id[jid] = {
                "job_id": jid,
                "status": "running",
                "model": str(job.get("model") or ""),
                "file_name": str(job.get("file_name") or ""),
                "input_format": str(job.get("input_format") or ""),
                "upload_file": strip_gz_suffix(Path(str(job["upload_path"])).name) if job.get("upload_path") else None,
                "created_at": str(job.get("created_at") or job.get("updated_at") or ""),
                "finished_at": str(job.get("updated_at") or ""),
                "elapsed_s": None,
                "report_id": job.get("report_id"),
                "track_md5": None,
                "route_name": "",
                "identified_name": "",
                "name_resolution": None,
                "distance_km": None,
                "ascent_m": None,
                "overall_level": str((job.get("progress") or {}).get("message") or "分析中"),
                "overall_score": None,
                "warning": job.get("warning"),
                "error": job.get("error"),
                "validity": None,
                "layer_timings": {},
                "event_count": len(job.get("ai_logs") or []),
                "archive_state": "running",
                "has_audit_detail": False,
                "report_size_kb": None,
            }

        # Backfill pre-existing report files (.json.gz or legacy .json) not yet represented in jobs.jsonl
        for directory, state in ((self.reports_dir, "active"), (self.archive_dir, "archived")):
            for rid, rpt_file in iter_json_files(directory, reverse=True):
                if rid in seen_report_ids:
                    continue
                row = _extract_summary_from_report_file(rpt_file, state)
                if row is None:
                    continue
                seen_report_ids.add(rid)
                jid = str(row["job_id"])
                if jid not in by_job_id:
                    by_job_id[jid] = row

        all_rows = list(by_job_id.values())
        all_rows.sort(
            key=lambda item: str(item.get("finished_at") or item.get("created_at") or ""),
            reverse=True,
        )

        # Count how many versions exist per track_md5 for quick version-compare UI
        md5_counts: Dict[str, int] = {}
        for row in all_rows:
            m = str(row.get("track_md5") or "").strip().lower()
            if m:
                md5_counts[m] = md5_counts.get(m, 0) + 1
        for row in all_rows:
            m = str(row.get("track_md5") or "").strip().lower()
            row["version_count"] = md5_counts.get(m, 1) if m else 1

        counts = {
            "all": len(all_rows),
            "succeeded": sum(1 for r in all_rows if r.get("status") == "succeeded"),
            "failed": sum(1 for r in all_rows if r.get("status") == "failed"),
            "archived": sum(1 for r in all_rows if r.get("archive_state") == "archived"),
        }

        filtered: List[Dict[str, Any]] = []
        for row in all_rows:
            if status_filter == "succeeded" and row.get("status") != "succeeded":
                continue
            if status_filter == "failed" and row.get("status") != "failed":
                continue
            if status_filter == "archived" and row.get("archive_state") != "archived":
                continue
            if md5_filter and str(row.get("track_md5") or "").strip().lower() != md5_filter:
                continue
            if q:
                hay = " ".join(
                    str(v or "")
                    for v in (
                        row.get("route_name"),
                        row.get("identified_name"),
                        row.get("file_name"),
                        row.get("report_id"),
                        row.get("job_id"),
                        row.get("track_md5"),
                        (row.get("error") or {}).get("message") if isinstance(row.get("error"), dict) else "",
                    )
                ).lower()
                if q not in hay:
                    continue
            filtered.append(row)

        return {
            "items": filtered[:limit],
            "total": len(filtered),
            "counts": counts,
            "storage": self.get_storage_stats(),
        }


def render_admin_reports_html(auth_required: bool) -> str:
    """Render a self-contained zero-dependency HTML post-mortem console."""
    auth_flag = "true" if auth_required else "false"
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>Trail-True-Graph · 分析报告归档与复盘台</title>
<style>
  :root {{
    --bg: #f3f5f1;
    --card: #ffffff;
    --ink: #1d2924;
    --muted: #617068;
    --border: #dde5de;
    --accent: #28483d;
    --accent-soft: #e6efe9;
    --ok: #1f7a53;
    --ok-bg: #e8f5ee;
    --warn: #a66208;
    --warn-bg: #fdf3e3;
    --err: #b8322a;
    --err-bg: #fdeceb;
    --arch: #4b5563;
    --arch-bg: #eef0f2;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Helvetica Neue", sans-serif;
    background: var(--bg);
    color: var(--ink);
    line-height: 1.5;
  }}
  .wrap {{ max-width: 1180px; margin: 0 auto; padding: 20px 16px 48px; }}
  .topbar {{
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
    gap: 12px; margin-bottom: 16px;
  }}
  h1 {{ font-size: 20px; margin: 0; color: var(--accent); font-weight: 700; }}
  .sub {{ font-size: 12px; color: var(--muted); margin-top: 2px; }}
  .stats {{
    display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
    gap: 10px; margin-bottom: 16px;
  }}
  .stat {{
    background: var(--card); border: 1px solid var(--border); border-radius: 12px;
    padding: 12px 14px;
  }}
  .stat-k {{ font-size: 12px; color: var(--muted); }}
  .stat-v {{ font-size: 20px; font-weight: 700; margin-top: 2px; color: var(--ink); }}
  .stat-s {{ font-size: 11px; color: var(--muted); margin-top: 2px; }}
  .toolbar {{
    display: flex; flex-wrap: wrap; align-items: center; gap: 8px;
    margin-bottom: 14px; background: var(--card); border: 1px solid var(--border);
    border-radius: 12px; padding: 10px 12px;
  }}
  .tabs {{ display: flex; flex-wrap: wrap; gap: 6px; }}
  .tab {{
    border: 1px solid var(--border); background: #fff; color: var(--ink);
    border-radius: 999px; padding: 5px 12px; font-size: 13px; cursor: pointer;
  }}
  .tab.active {{ background: var(--accent); color: #fff; border-color: var(--accent); }}
  .search {{
    flex: 1; min-width: 190px; border: 1px solid var(--border); border-radius: 8px;
    padding: 7px 10px; font-size: 13px; outline: none;
  }}
  .search:focus {{ border-color: var(--accent); }}
  .btn {{
    border: 1px solid var(--border); background: #fff; color: var(--ink);
    border-radius: 8px; padding: 6px 11px; font-size: 12px; cursor: pointer;
    text-decoration: none; display: inline-flex; align-items: center; gap: 4px;
  }}
  .btn:hover {{ background: var(--accent-soft); border-color: var(--accent); }}
  .btn-primary {{ background: var(--accent); color: #fff; border-color: var(--accent); }}
  .btn-primary:hover {{ opacity: 0.92; background: var(--accent); }}
  .chip {{
    display: inline-flex; align-items: center; gap: 6px; font-size: 12px;
    background: var(--accent-soft); color: var(--accent); padding: 4px 10px;
    border-radius: 999px;
  }}
  .list {{ display: flex; flex-direction: column; gap: 10px; }}
  .item {{
    background: var(--card); border: 1px solid var(--border); border-radius: 14px;
    padding: 14px 16px;
  }}
  .item-head {{
    display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between;
    gap: 8px;
  }}
  .title-row {{ display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }}
  .rname {{ font-size: 16px; font-weight: 700; color: var(--ink); }}
  .fname {{ font-size: 12px; color: var(--muted); margin-top: 2px; word-break: break-all; }}
  .badge {{
    display: inline-block; font-size: 11px; font-weight: 600;
    padding: 2px 8px; border-radius: 999px;
  }}
  .b-ok {{ background: var(--ok-bg); color: var(--ok); }}
  .b-err {{ background: var(--err-bg); color: var(--err); }}
  .b-run {{ background: var(--warn-bg); color: var(--warn); }}
  .b-arch {{ background: var(--arch-bg); color: var(--arch); }}
  .b-meta {{ background: var(--accent-soft); color: var(--accent); }}
  .meta-row {{
    display: flex; flex-wrap: wrap; gap: 10px 14px; margin-top: 8px;
    font-size: 12px; color: var(--muted);
  }}
  .layers {{ display: flex; flex-wrap: wrap; gap: 5px; margin-top: 8px; }}
  .layer {{
    font-size: 11px; padding: 2px 7px; border-radius: 6px;
    border: 1px solid var(--border); background: #fafcfa; color: var(--muted);
  }}
  .layer.ok {{ background: var(--ok-bg); border-color: #bfe3cf; color: var(--ok); }}
  .layer.off {{ background: var(--err-bg); border-color: #f3c4bf; color: var(--err); }}
  .err-box {{
    margin-top: 8px; padding: 8px 10px; border-radius: 8px;
    background: var(--err-bg); color: var(--err); font-size: 12px;
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace; word-break: break-all;
  }}
  .actions {{ display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }}
  .md5-btn {{
    border: 1px dashed var(--border); background: transparent; color: var(--muted);
    font-size: 11px; padding: 2px 7px; border-radius: 6px; cursor: pointer;
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  }}
  .md5-btn:hover {{ border-color: var(--accent); color: var(--accent); }}
  .auth-card {{
    max-width: 440px; margin: 56px auto; background: var(--card);
    border: 1px solid var(--border); border-radius: 14px; padding: 22px;
  }}
  .auth-card input {{
    width: 100%; padding: 9px 11px; border: 1px solid var(--border);
    border-radius: 8px; font-size: 14px; margin: 10px 0 12px;
  }}
  .modal-bg {{
    position: fixed; inset: 0; background: rgba(16, 26, 21, 0.48);
    display: none; align-items: center; justify-content: center; padding: 16px; z-index: 50;
  }}
  .modal-bg.open {{ display: flex; }}
  .modal {{
    width: 100%; max-width: 900px; max-height: 88vh; background: #fff;
    border-radius: 14px; display: flex; flex-direction: column; overflow: hidden;
    box-shadow: 0 20px 50px rgba(0,0,0,0.25);
  }}
  .modal-h {{
    display: flex; align-items: center; justify-content: space-between; gap: 10px;
    padding: 12px 16px; border-bottom: 1px solid var(--border);
  }}
  .modal-b {{
    padding: 14px 16px; overflow: auto; flex: 1; background: #fbfcfb;
  }}
  pre {{
    margin: 0; white-space: pre-wrap; word-break: break-word;
    font-size: 12px; line-height: 1.55;
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  }}
  .empty {{
    text-align: center; padding: 40px 16px; color: var(--muted);
    background: var(--card); border: 1px solid var(--border); border-radius: 12px;
  }}
</style>
</head>
<body>
<div class="wrap">
  <div class="topbar">
    <div>
      <h1>Trail-True-Graph · 分析报告归档与复盘台</h1>
      <div class="sub">留存全量分析报告（含同轨迹历史归档版）、每轮任务阶段日志与失败堆栈</div>
    </div>
    <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
      <a class="btn" href="/admin/xhs" style="text-decoration:none;">小红书 Studio</a>
      <button class="btn" id="btnRefresh" type="button">刷新</button>
      <button class="btn" id="btnLogout" type="button" style="display:none;">清除口令</button>
    </div>
  </div>

  <div id="authBox" class="auth-card" style="display:none;">
    <h2 style="margin:0 0 6px;font-size:17px;">输入管理口令</h2>
    <div class="sub" id="authHint">请输入服务器 <code>server.env</code> 中配置的 <code>TRAIL_ADMIN_TOKEN</code>。</div>
    <input id="tokenInput" type="password" placeholder="TRAIL_ADMIN_TOKEN" autocomplete="off" />
    <div style="display:flex;gap:8px;justify-content:flex-end;">
      <button class="btn btn-primary" id="btnLogin" type="button">进入复盘台</button>
    </div>
  </div>

  <div id="mainApp" style="display:none;">
    <div class="stats" id="statsBar"></div>
    <div class="toolbar">
      <div class="tabs" id="statusTabs">
        <button class="tab active" data-status="all" type="button">全部</button>
        <button class="tab" data-status="succeeded" type="button">成功</button>
        <button class="tab" data-status="failed" type="button">失败</button>
        <button class="tab" data-status="archived" type="button">归档旧版</button>
      </div>
      <input class="search" id="searchInput" type="search" placeholder="搜索路线名 / 文件名 / report_id / md5 / 报错..." />
      <span class="chip" id="md5Chip" style="display:none;">
        <span id="md5ChipText"></span>
        <button type="button" id="md5Clear" style="border:0;background:transparent;cursor:pointer;color:inherit;font-weight:700;">×</button>
      </span>
    </div>
    <div class="list" id="recordList"></div>
  </div>
</div>

<div class="modal-bg" id="modalBg">
  <div class="modal">
    <div class="modal-h">
      <strong id="modalTitle" style="font-size:14px;">详情</strong>
      <div style="display:flex;gap:6px;">
        <button class="btn" id="modalCopy" type="button">复制文本</button>
        <button class="btn" id="modalClose" type="button">关闭</button>
      </div>
    </div>
    <div class="modal-b"><pre id="modalPre"></pre></div>
  </div>
</div>

<script>
(function () {{
  const AUTH_REQUIRED = {auth_flag};
  const STORAGE_KEY = 'ttg_admin_token';
  const qs = new URLSearchParams(window.location.search);
  if (qs.get('token')) {{
    sessionStorage.setItem(STORAGE_KEY, qs.get('token'));
    qs.delete('token');
    const nextUrl = window.location.pathname + (qs.toString() ? '?' + qs.toString() : '');
    window.history.replaceState({{}}, '', nextUrl);
  }}

  let currentStatus = 'all';
  let currentMd5 = '';
  let searchTimer = null;

  const $ = (id) => document.getElementById(id);
  const getToken = () => sessionStorage.getItem(STORAGE_KEY) || '';

  function authHeaders() {{
    const tok = getToken();
    return tok ? {{ 'X-Admin-Token': tok }} : {{}};
  }}

  function withTokenUrl(url) {{
    const tok = getToken();
    if (!tok) return url;
    return url + (url.includes('?') ? '&' : '?') + 'token=' + encodeURIComponent(tok);
  }}

  function esc(s) {{
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }}

  function fmtTime(iso) {{
    if (!iso) return '-';
    const d = new Date(iso);
    if (isNaN(d.getTime())) return iso;
    const p = (n) => String(n).padStart(2, '0');
    return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' +
      p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
  }}

  function showAuth(msg) {{
    $('mainApp').style.display = 'none';
    $('authBox').style.display = 'block';
    $('btnLogout').style.display = 'none';
    if (msg) $('authHint').textContent = msg;
  }}

  function showApp() {{
    $('authBox').style.display = 'none';
    $('mainApp').style.display = 'block';
    $('btnLogout').style.display = getToken() ? 'inline-flex' : 'none';
  }}

  function openModal(title, text) {{
    $('modalTitle').textContent = title;
    $('modalPre').textContent = text;
    $('modalBg').classList.add('open');
  }}

  function closeModal() {{
    $('modalBg').classList.remove('open');
  }}

  function renderStats(storage, counts) {{
    const gzHint = storage.compressed_reports_count != null
      ? ' · gzip ' + storage.compressed_reports_count + ' 份'
      : '';
    const fbHint = storage.feedback_index_kb != null
      ? ' · 反哺索引 ' + storage.feedback_index_kb + ' KB'
      : '';
    const cards = [
      ['当前有效报告', storage.active_reports_count + ' 份', storage.active_reports_mb + ' MB · 均值 ' + storage.avg_report_kb + ' KB/份' + gzHint],
      ['历史归档旧版', storage.archived_reports_count + ' 份', storage.archived_reports_mb + ' MB（MD5重跑不删）'],
      ['留存任务日志', storage.audit_jobs_count + ' 条', storage.audit_logs_mb + ' MB · 均值 ' + storage.avg_audit_log_kb + ' KB/条'],
      ['原始上传轨迹', storage.uploads_count + ' 份', storage.uploads_mb + ' MB'],
      ['累计占用空间', storage.total_mb + ' MB', '成功 ' + counts.succeeded + ' · 失败 ' + counts.failed + fbHint]
    ];
    $('statsBar').innerHTML = cards.map(([k, v, s]) =>
      '<div class="stat"><div class="stat-k">' + esc(k) + '</div><div class="stat-v">' + esc(v) + '</div><div class="stat-s">' + esc(s) + '</div></div>'
    ).join('');
  }}

  function layerPill(label, valid, timing) {{
    const cls = valid === true ? 'ok' : (valid === false ? 'off' : '');
    const tStr = typeof timing === 'number' ? ' ' + timing.toFixed(1) + 's' : '';
    return '<span class="layer ' + cls + '">' + esc(label) + (valid === true ? ' ✓' : (valid === false ? ' ✕' : '')) + esc(tStr) + '</span>';
  }}

  function nameSourceBadge(nr) {{
    if (!nr || !nr.chosen_source) return '';
    const map = {{
      track_name: '轨迹名优先',
      file_name: '文件名优先',
      l1_identified: 'L1识别',
      geo_anchors: '地标回退',
      fallback_raw: '离线回退'
    }};
    const label = map[nr.chosen_source] || nr.chosen_source;
    const score = typeof nr.alignment_score === 'number' ? ' (' + nr.alignment_score.toFixed(2) + ')' : '';
    return '<span class="badge b-meta">' + esc(label + score) + '</span>';
  }}

  function renderItems(items) {{
    if (!items.length) {{
      $('recordList').innerHTML = '<div class="empty">暂无符合条件的分析记录</div>';
      return;
    }}
    $('recordList').innerHTML = items.map((it) => {{
      const stBadge = it.status === 'succeeded'
        ? '<span class="badge b-ok">成功</span>'
        : it.status === 'failed'
          ? '<span class="badge b-err">失败</span>'
          : '<span class="badge b-run">运行中</span>';
      const archBadge = it.archive_state === 'archived'
        ? '<span class="badge b-arch">归档旧版</span>'
        : '';
      const v = it.validity || {{}};
      const lt = it.layer_timings || {{}};
      const layersHtml = it.validity
        ? '<div class="layers">'
          + layerPill('DEM', v.dem_valid, lt.dem)
          + layerPill('OSM路网', v.osm_valid, lt.osm)
          + layerPill('真人轨迹L3', v.osm_traces_valid, lt.osm_traces)
          + layerPill('逆地理', v.nominatim_valid, lt.nominatim)
          + layerPill('L1联网', v.web_evidence_valid, lt.llm_gate)
          + '</div>'
        : '';
      const errHtml = it.error && it.error.message
        ? '<div class="err-box">[' + esc(it.error.code || 'ERROR') + '] ' + esc(it.error.message) + '</div>'
        : '';
      const md5Btn = it.track_md5
        ? '<button class="md5-btn" data-md5="' + esc(it.track_md5) + '" type="button" title="按同轨迹 MD5 筛选历史版本">md5:' + esc(it.track_md5.slice(0, 8)) + (it.version_count > 1 ? ' (' + it.version_count + '版)' : '') + '</button>'
        : '';

      const actions = [];
      if (it.report_id && it.archive_state !== 'missing') {{
        actions.push('<button class="btn btn-primary" data-md="' + esc(it.report_id) + '" type="button">看 Markdown 报告</button>');
        actions.push('<a class="btn" href="' + esc(withTokenUrl('/api/admin/reports/' + encodeURIComponent(it.report_id) + '?format=json&download=1')) + '" target="_blank">下载完整 JSON' + (it.report_size_kb ? ' (' + it.report_size_kb + 'KB)' : '') + '</a>');
      }}
      if (it.has_audit_detail) {{
        actions.push('<button class="btn" data-job="' + esc(it.job_id) + '" type="button">看阶段日志 / 堆栈 (' + (it.event_count || 0) + ')</button>');
      }}
      if (it.upload_file) {{
        actions.push('<a class="btn" href="' + esc(withTokenUrl('/api/admin/uploads/' + encodeURIComponent(it.upload_file))) + '" target="_blank">下载原始轨迹</a>');
      }}
      if (it.report_id && it.archive_state !== 'missing') {{
        const xhsHref = '/admin/xhs?report_id=' + encodeURIComponent(it.report_id)
          + (it.upload_file ? '&upload=' + encodeURIComponent(it.upload_file) : '');
        actions.push('<a class="btn" href="' + esc(xhsHref) + '">做小红书图</a>');
      }}

      return '<div class="item">'
        + '<div class="item-head">'
          + '<div>'
            + '<div class="title-row">'
              + stBadge + archBadge + nameSourceBadge(it.name_resolution)
              + '<span class="rname">' + esc(it.route_name || it.file_name || it.job_id) + '</span>'
            + '</div>'
            + '<div class="fname">文件：' + esc(it.file_name || '-') + ' · Job：' + esc(it.job_id) + (it.report_id ? ' · Report：' + esc(it.report_id) : '') + '</div>'
          + '</div>'
          + '<div style="text-align:right;font-size:12px;color:var(--muted);">'
            + '<div>' + esc(fmtTime(it.finished_at || it.created_at)) + '</div>'
            + '<div style="margin-top:4px;">' + md5Btn + '</div>'
          + '</div>'
        + '</div>'
        + '<div class="meta-row">'
          + (it.distance_km != null ? '<span>里程 ' + esc(it.distance_km) + ' km</span>' : '')
          + (it.ascent_m != null ? '<span>爬升 ' + esc(it.ascent_m) + ' m</span>' : '')
          + (it.overall_level ? '<span>评级 ' + esc(it.overall_level) + (it.overall_score != null ? ' (' + it.overall_score + '/10)' : '') + '</span>' : '')
          + (it.elapsed_s != null ? '<span>总耗时 ' + esc(it.elapsed_s) + 's</span>' : '')
          + (it.warning ? '<span style="color:var(--warn);">提示：' + esc(it.warning) + '</span>' : '')
        + '</div>'
        + layersHtml
        + errHtml
        + '<div class="actions">' + actions.join('') + '</div>'
      + '</div>';
    }}).join('');
  }}

  async function loadData() {{
    const params = new URLSearchParams({{
      limit: '150',
      status: currentStatus,
      q: $('searchInput').value.trim(),
      track_md5: currentMd5
    }});
    try {{
      const res = await fetch('/api/admin/audit?' + params.toString(), {{ headers: authHeaders() }});
      if (res.status === 401 || res.status === 403) {{
        const err = await res.json().catch(() => ({{}}));
        showAuth((err.error && err.error.message) || '口令无效，请重新输入 TRAIL_ADMIN_TOKEN');
        return;
      }}
      const data = await res.json();
      showApp();
      renderStats(data.storage || {{}}, data.counts || {{}});
      document.querySelectorAll('#statusTabs .tab').forEach((btn) => {{
        const st = btn.dataset.status;
        const labelMap = {{ all: '全部', succeeded: '成功', failed: '失败', archived: '归档旧版' }};
        btn.textContent = labelMap[st] + ' (' + ((data.counts && data.counts[st]) || 0) + ')';
        btn.classList.toggle('active', st === currentStatus);
      }});
      if (currentMd5) {{
        $('md5Chip').style.display = 'inline-flex';
        $('md5ChipText').textContent = '同轨迹对比 md5:' + currentMd5.slice(0, 8);
      }} else {{
        $('md5Chip').style.display = 'none';
      }}
      renderItems(data.items || []);
    }} catch (e) {{
      $('recordList').innerHTML = '<div class="empty">加载失败：' + esc(e.message || e) + '</div>';
    }}
  }}

  $('recordList').addEventListener('click', async (ev) => {{
    const mdBtn = ev.target.closest('[data-md]');
    if (mdBtn) {{
      const rid = mdBtn.dataset.md;
      openModal('Markdown 报告 · ' + rid, '加载中...');
      const r = await fetch('/api/admin/reports/' + encodeURIComponent(rid) + '?format=markdown', {{ headers: authHeaders() }});
      openModal('Markdown 报告 · ' + rid, await r.text());
      return;
    }}
    const jobBtn = ev.target.closest('[data-job]');
    if (jobBtn) {{
      const jid = jobBtn.dataset.job;
      openModal('阶段日志与诊断 · ' + jid, '加载中...');
      const r = await fetch('/api/admin/jobs/' + encodeURIComponent(jid), {{ headers: authHeaders() }});
      const obj = await r.json();
      openModal('阶段日志与诊断 · ' + jid, JSON.stringify(obj, null, 2));
      return;
    }}
    const md5Btn = ev.target.closest('[data-md5]');
    if (md5Btn) {{
      currentMd5 = md5Btn.dataset.md5;
      loadData();
    }}
  }});

  $('statusTabs').addEventListener('click', (ev) => {{
    const btn = ev.target.closest('.tab');
    if (!btn) return;
    currentStatus = btn.dataset.status;
    loadData();
  }});

  $('searchInput').addEventListener('input', () => {{
    clearTimeout(searchTimer);
    searchTimer = setTimeout(loadData, 220);
  }});
  $('md5Clear').addEventListener('click', () => {{ currentMd5 = ''; loadData(); }});
  $('btnRefresh').addEventListener('click', loadData);
  $('btnLogout').addEventListener('click', () => {{
    sessionStorage.removeItem(STORAGE_KEY);
    showAuth('已清除本地保存的管理口令');
  }});
  $('btnLogin').addEventListener('click', () => {{
    const tok = $('tokenInput').value.trim();
    if (!tok) return;
    sessionStorage.setItem(STORAGE_KEY, tok);
    $('tokenInput').value = '';
    loadData();
  }});
  $('tokenInput').addEventListener('keydown', (e) => {{
    if (e.key === 'Enter') $('btnLogin').click();
  }});
  $('modalClose').addEventListener('click', closeModal);
  $('modalBg').addEventListener('click', (e) => {{ if (e.target === $('modalBg')) closeModal(); }});
  $('modalCopy').addEventListener('click', async () => {{
    const txt = $('modalPre').textContent;
    let ok = false;
    try {{
      if (navigator.clipboard && navigator.clipboard.writeText) {{
        await navigator.clipboard.writeText(txt);
        ok = true;
      }}
    }} catch (_e) {{}}
    if (!ok) {{
      try {{
        const ta = document.createElement('textarea');
        ta.value = txt;
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        ok = document.execCommand('copy');
        document.body.removeChild(ta);
      }} catch (_e) {{}}
    }}
    if (ok) {{
      $('modalCopy').textContent = '已复制';
      setTimeout(() => {{ $('modalCopy').textContent = '复制文本'; }}, 1200);
    }}
  }});

  if (AUTH_REQUIRED && !getToken()) {{
    showAuth();
  }} else {{
    loadData();
  }}
}})();
</script>
</body>
</html>
"""
