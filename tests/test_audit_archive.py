"""Tests for non-destructive MD5 report archival, persistent audit logs, and admin review API."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib import error as urlerror
from urllib import request as urlrequest

ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = ROOT / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

import app as server_app  # noqa: E402
from audit_store import AuditStore  # noqa: E402
from geo_risk.map_overlay import ReportGeoIndex  # noqa: E402


def _make_sample_report(
    report_id: str,
    job_id: str,
    *,
    track_md5: str = "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4",
    route_name: str = "柴古唐斯50K测试",
    markdown_text: str = "# 测试体检报告\n\n- 综合等级：中风险",
    generated_at: str = "2026-12-13T10:00:00+00:00",
    generated_at_ms: int = 1797156000000,
) -> dict:
    return {
        "report_id": report_id,
        "job_id": job_id,
        "delivery_version": server_app.DELIVERY_VERSION,
        "track_md5": track_md5,
        "segments": [],
        "route": {
            "name": route_name,
            "file_name": f"{route_name}.gpx",
            "source_format": "gpx",
            "distance_km": 48.2,
            "ascent_m": 2650,
            "track_md5": track_md5,
            "points": [
                {"lat": 28.85, "lon": 121.12, "ele": 200},
                {"lat": 28.88, "lon": 121.15, "ele": 850},
                {"lat": 28.90, "lon": 121.18, "ele": 1100},
            ],
        },
        "overall": {"conclusion": "中风险"},
        "provenance": {
            "requested_model": "open-geo-v7",
            "model": "candidate-recent3y-discount-v7",
            "generated_at": generated_at,
        },
        "geo_risk": {
            "scores": {"primary_hazard_risk": 5.4},
            "dem_summary": {"min_ele": 200, "max_ele": 1100},
            "osm_summary": {"covered_ratio": 0.86},
            "osm_traces_summary": {"points_in_corridor": 42, "osm_service_unavailable": False},
            "nominatim_anchors": [{"label": "临海"}],
            "web_evidence": [{"title": "2026柴古50K赛记"}],
            "name_resolution": {
                "chosen_source": "track_name",
                "alignment_score": 0.88,
            },
            "markdown_report": markdown_text,
        },
        "miniapp_report": {
            "id": report_id,
            "reportId": report_id,
            "trackMd5": track_md5,
            "routeName": route_name,
            "identifiedName": "临海柴古唐斯括苍山50K",
            "fileName": f"{route_name}.gpx",
            "distanceKm": 48.2,
            "ascentM": 2650,
            "overallLevel": "中风险",
            "generatedAt": generated_at_ms,
            "mapOverlay": {
                "center": [28.875, 121.15],
                "startPoint": [28.85, 121.12],
                "endPoint": [28.90, 121.18],
                "bbox": [28.85, 121.12, 28.90, 121.18],
                "zones": [
                    {
                        "id": "z1",
                        "startKm": 0.0,
                        "endKm": 48.2,
                        "tone": "warn",
                        "points": [
                            [28.85, 121.12],
                            [28.88, 121.15],
                            [28.90, 121.18],
                        ],
                    }
                ],
            },
        },
        "integrity": {"status": "passed", "checks": []},
    }


class ReportArchiveAndAuditStoreUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self._tmpdir.name)
        self.reports_dir = self.root / "reports"
        self.archive_dir = self.root / "reports-archive"
        self.audit_dir = self.root / "audit"
        self.uploads_dir = self.root / "uploads"
        for d in (self.reports_dir, self.archive_dir, self.audit_dir, self.uploads_dir):
            d.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_geo_index_archives_superseded_md5_instead_of_deleting(self) -> None:
        idx = ReportGeoIndex(
            self.reports_dir,
            self.root / "geo_index.json",
            self.root / "empty_seed.json",
            archive_dir=self.archive_dir,
        )
        rpt1 = _make_sample_report(
            "rpt_v1_old",
            "job_v1_old",
            generated_at="2026-12-12T08:00:00+00:00",
            generated_at_ms=1797062400000,
        )
        rpt2 = _make_sample_report(
            "rpt_v2_new",
            "job_v2_new",
            generated_at="2026-12-13T08:00:00+00:00",
            generated_at_ms=1797148800000,
        )
        (self.reports_dir / "rpt_v1_old.json").write_text(
            json.dumps(rpt1, ensure_ascii=False), encoding="utf-8"
        )
        idx.upsert_report(rpt1, evict_superseded_files=True)
        (self.reports_dir / "rpt_v2_new.json").write_text(
            json.dumps(rpt2, ensure_ascii=False), encoding="utf-8"
        )
        idx.upsert_report(rpt2, evict_superseded_files=True)

        # Active dir only holds latest; older version is moved intact into archive_dir
        self.assertFalse((self.reports_dir / "rpt_v1_old.json").exists())
        self.assertTrue((self.archive_dir / "rpt_v1_old.json").is_file())
        self.assertTrue((self.reports_dir / "rpt_v2_new.json").is_file())
        self.assertIsNotNone(idx.get_map_overlay("rpt_v1_old"))

        nearby = idx.query_nearby(lat=28.88, lon=121.15, radius_km=30)
        ids = [item["reportId"] for item in nearby["items"]]
        self.assertEqual(ids, ["rpt_v2_new"])

    def test_audit_store_records_success_failure_backfill_and_blocks_traversal(self) -> None:
        store = AuditStore(self.audit_dir, self.reports_dir, self.archive_dir, self.uploads_dir)

        # Pre-existing archived report (not in jobs.jsonl yet)
        legacy_arch = _make_sample_report(
            "rpt_legacy_arch",
            "job_legacy_arch",
            generated_at="2026-12-10T06:00:00+00:00",
        )
        (self.archive_dir / "rpt_legacy_arch.json").write_text(
            json.dumps(legacy_arch, ensure_ascii=False), encoding="utf-8"
        )

        # Active report recorded via AuditStore
        active_rpt = _make_sample_report(
            "rpt_latest_ok",
            "job_latest_ok",
            generated_at="2026-12-13T10:00:00+00:00",
        )
        (self.reports_dir / "rpt_latest_ok.json").write_text(
            json.dumps(active_rpt, ensure_ascii=False), encoding="utf-8"
        )
        upload_file = self.uploads_dir / "job_latest_ok.gpx"
        upload_file.write_text("<gpx/>", encoding="utf-8")

        store.record_job_outcome(
            {
                "job_id": "job_latest_ok",
                "status": "succeeded",
                "model": "open-geo-v7",
                "file_name": "柴古唐斯50K测试.gpx",
                "input_format": "xml",
                "upload_path": str(upload_file),
                "report_id": "rpt_latest_ok",
                "created_at": "2026-12-13T09:59:00+00:00",
                "ai_logs": [
                    {"id": 1, "stage": "dem", "message": "DEM 完成", "details": {"layer_elapsed_s": 2.1}},
                    {"id": 2, "stage": "complete", "message": "完成", "details": {}},
                ],
            },
            report=active_rpt,
            validity={"dem_valid": True, "osm_valid": True, "osm_traces_valid": True},
            layer_timings={"dem": 2.1, "osm": 4.3},
            elapsed_s=12.34,
        )

        # Failed job with traceback
        store.record_job_outcome(
            {
                "job_id": "job_failed_01",
                "status": "failed",
                "model": "open-geo-v7",
                "file_name": "broken.kml",
                "input_format": "xml",
                "error": {"code": "ANALYSIS_FAILED", "message": "XML syntax error"},
                "created_at": "2026-12-13T10:05:00+00:00",
                "ai_logs": [
                    {"id": 1, "stage": "error", "message": "任务失败", "details": {"error_type": "ValueError"}}
                ],
            },
            error_traceback="Traceback (most recent call last):\nValueError: XML syntax error\n",
            elapsed_s=0.45,
        )

        # Listing merges audited + backfilled archived reports and counts MD5 versions
        listing = store.list_records(limit=50, status="all")
        self.assertEqual(listing["counts"]["all"], 3)
        self.assertEqual(listing["counts"]["succeeded"], 2)
        self.assertEqual(listing["counts"]["failed"], 1)
        self.assertEqual(listing["counts"]["archived"], 1)
        by_jid = {it["job_id"]: it for it in listing["items"]}
        self.assertEqual(by_jid["job_latest_ok"]["version_count"], 2)
        self.assertEqual(by_jid["job_legacy_arch"]["version_count"], 2)
        self.assertEqual(by_jid["job_legacy_arch"]["archive_state"], "archived")
        self.assertEqual(by_jid["job_latest_ok"]["archive_state"], "active")
        self.assertEqual(listing["storage"]["active_reports_count"], 1)
        self.assertEqual(listing["storage"]["archived_reports_count"], 1)
        self.assertEqual(listing["storage"]["audit_jobs_count"], 2)

        # Filter by status=failed & track_md5
        failed_only = store.list_records(status="failed")
        self.assertEqual([it["job_id"] for it in failed_only["items"]], ["job_failed_01"])
        md5_only = store.list_records(track_md5=active_rpt["track_md5"])
        self.assertEqual(len(md5_only["items"]), 2)

        # Failed detail preserves traceback
        fail_detail = store.get_job_record("job_failed_01")
        self.assertIsNotNone(fail_detail)
        assert fail_detail is not None
        self.assertIn("ValueError: XML syntax error", fail_detail["error_traceback"])

        # Path traversal & invalid IDs are rejected
        self.assertEqual(store.resolve_report_path("../etc/passwd"), (None, ""))
        self.assertIsNone(store.resolve_upload_path("../../etc/passwd"))
        self.assertIsNone(store.get_job_record("../secret"))


class AdminReviewHttpTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_root = Path(self._tmpdir.name)
        self.uploads_dir = self.tmp_root / "uploads"
        self.reports_dir = self.tmp_root / "reports"
        self.archive_dir = self.tmp_root / "reports-archive"
        self.audit_dir = self.tmp_root / "audit"
        for d in (self.uploads_dir, self.reports_dir, self.archive_dir, self.audit_dir):
            d.mkdir(parents=True, exist_ok=True)

        self._orig_uploads = server_app.UPLOADS
        self._orig_reports = server_app.REPORTS
        self._orig_archive = server_app.REPORTS_ARCHIVE
        self._orig_audit = server_app.AUDIT
        self._orig_token = os.environ.get("TRAIL_ADMIN_TOKEN")

        server_app.UPLOADS = self.uploads_dir
        server_app.REPORTS = self.reports_dir
        server_app.REPORTS_ARCHIVE = self.archive_dir
        server_app.AUDIT = self.audit_dir
        os.environ.pop("TRAIL_ADMIN_TOKEN", None)

        with server_app.JOBS_LOCK:
            server_app.JOBS.clear()

        # Seed one active report, one archived report, one upload, and one persisted job audit
        self.active_rpt = _make_sample_report(
            "rpt_http_active",
            "job_http_active",
            markdown_text="# 活跃版报告\n内容A",
        )
        self.arch_rpt = _make_sample_report(
            "rpt_http_archived",
            "job_http_archived",
            markdown_text="# 归档旧版报告\n内容B",
            generated_at="2026-12-11T08:00:00+00:00",
        )
        (self.reports_dir / "rpt_http_active.json").write_text(
            json.dumps(self.active_rpt, ensure_ascii=False), encoding="utf-8"
        )
        (self.archive_dir / "rpt_http_archived.json").write_text(
            json.dumps(self.arch_rpt, ensure_ascii=False), encoding="utf-8"
        )
        self.upload_path = self.uploads_dir / "job_http_active.gpx"
        self.upload_path.write_text("<gpx><trk/></gpx>", encoding="utf-8")

        server_app._get_audit_store().record_job_outcome(
            {
                "job_id": "job_http_active",
                "status": "succeeded",
                "model": "open-geo-v7",
                "file_name": "柴古唐斯50K测试.gpx",
                "input_format": "xml",
                "upload_path": str(self.upload_path),
                "report_id": "rpt_http_active",
                "progress": {"stage": "complete", "percent": 100},
                "ai_logs": [
                    {"id": 1, "stage": "geometry", "message": "几何解析完成"},
                    {"id": 2, "stage": "complete", "message": "体检报告生成完成"},
                ],
            },
            report=self.active_rpt,
            validity={"dem_valid": True, "osm_valid": True, "osm_traces_valid": True},
            layer_timings={"dem": 1.2, "osm": 3.4},
            elapsed_s=8.8,
        )

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), server_app.TrailRequestHandler)
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        server_app.UPLOADS = self._orig_uploads
        server_app.REPORTS = self._orig_reports
        server_app.REPORTS_ARCHIVE = self._orig_archive
        server_app.AUDIT = self._orig_audit
        if self._orig_token is None:
            os.environ.pop("TRAIL_ADMIN_TOKEN", None)
        else:
            os.environ["TRAIL_ADMIN_TOKEN"] = self._orig_token
        with server_app.JOBS_LOCK:
            server_app.JOBS.clear()
        self._tmpdir.cleanup()

    def _request(
        self,
        method: str,
        path: str,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        req = urlrequest.Request(
            self.base_url + path,
            headers=headers or {},
            method=method,
        )
        try:
            with urlrequest.urlopen(req, timeout=5) as resp:
                return resp.status, dict(resp.headers.items()), resp.read()
        except urlerror.HTTPError as err:
            return err.code, dict(err.headers.items()), err.read()

    def test_admin_console_html_and_auth_guards(self) -> None:
        # Console HTML loads with noindex/no-store
        st, hdrs, body = self._request("GET", "/admin/reports")
        self.assertEqual(st, 200)
        self.assertIn("Trail-True-Graph · 分析报告归档与复盘台", body.decode("utf-8"))
        self.assertEqual(hdrs.get("X-Robots-Tag"), "noindex, nofollow")

        # Without token: direct loopback allowed, proxied external IP blocked with 403
        st_local, _, _ = self._request("GET", "/api/admin/audit")
        self.assertEqual(st_local, 200)
        st_proxied, _, raw_proxied = self._request(
            "GET",
            "/api/admin/audit",
            headers={"X-Forwarded-For": "203.0.113.42"},
        )
        self.assertEqual(st_proxied, 403)
        self.assertEqual(
            json.loads(raw_proxied.decode("utf-8"))["error"]["code"],
            "ADMIN_TOKEN_NOT_CONFIGURED",
        )

        # With TRAIL_ADMIN_TOKEN configured: enforce token via header, Bearer, or query param
        os.environ["TRAIL_ADMIN_TOKEN"] = "super-secret-review-token"
        st_no_tok, _, _ = self._request("GET", "/api/admin/audit")
        self.assertEqual(st_no_tok, 401)
        st_bad_tok, _, _ = self._request(
            "GET", "/api/admin/audit", headers={"X-Admin-Token": "wrong"}
        )
        self.assertEqual(st_bad_tok, 401)

        st_hdr, _, raw_audit = self._request(
            "GET",
            "/api/admin/audit",
            headers={"X-Admin-Token": "super-secret-review-token"},
        )
        self.assertEqual(st_hdr, 200)
        audit_data = json.loads(raw_audit.decode("utf-8"))
        self.assertEqual(audit_data["counts"]["all"], 2)
        self.assertEqual(audit_data["counts"]["archived"], 1)

        st_bearer, _, raw_job = self._request(
            "GET",
            "/api/admin/jobs/job_http_active",
            headers={"Authorization": "Bearer super-secret-review-token"},
        )
        self.assertEqual(st_bearer, 200)
        self.assertEqual(json.loads(raw_job.decode("utf-8"))["report_id"], "rpt_http_active")

        # Download archived report Markdown + JSON + original upload via ?token=
        st_md, hdr_md, raw_md = self._request(
            "GET",
            "/api/admin/reports/rpt_http_archived?format=markdown&download=1&token=super-secret-review-token",
        )
        self.assertEqual(st_md, 200)
        self.assertIn("归档旧版报告", raw_md.decode("utf-8"))
        self.assertIn("attachment", hdr_md.get("Content-Disposition", ""))

        st_up, _, raw_up = self._request(
            "GET",
            "/api/admin/uploads/job_http_active.gpx?token=super-secret-review-token",
        )
        self.assertEqual(st_up, 200)
        self.assertEqual(raw_up, b"<gpx><trk/></gpx>")

        # Health endpoint exposes boolean admin_token_configured without leaking value
        st_h, _, raw_h = self._request("GET", "/api/health")
        self.assertEqual(st_h, 200)
        health = json.loads(raw_h.decode("utf-8"))
        self.assertTrue(health["admin_token_configured"])
        self.assertNotIn("super-secret-review-token", raw_h.decode("utf-8"))

    def test_post_restart_job_logs_and_archived_report_fallback(self) -> None:
        # In-memory JOBS is empty (simulating container restart)
        with server_app.JOBS_LOCK:
            self.assertEqual(len(server_app.JOBS), 0)

        st_job, _, raw_job = self._request("GET", "/api/jobs/job_http_active")
        self.assertEqual(st_job, 200)
        job_data = json.loads(raw_job.decode("utf-8"))
        self.assertEqual(job_data["status"], "succeeded")
        self.assertEqual(job_data["report_id"], "rpt_http_active")

        st_logs, _, raw_logs = self._request("GET", "/api/jobs/job_http_active/logs?after=1")
        self.assertEqual(st_logs, 200)
        logs_data = json.loads(raw_logs.decode("utf-8"))
        self.assertEqual(len(logs_data["events"]), 1)
        self.assertEqual(logs_data["events"][0]["stage"], "complete")

        # Archived report remains directly readable by report_id
        st_arch, _, raw_arch = self._request("GET", "/api/reports/rpt_http_archived")
        self.assertEqual(st_arch, 200)
        self.assertEqual(json.loads(raw_arch.decode("utf-8"))["report_id"], "rpt_http_archived")

    def test_failed_process_job_persists_traceback_to_audit(self) -> None:
        bad_upload = self.uploads_dir / "job_boom_01.gpx"
        bad_upload.write_text("not valid xml at all", encoding="utf-8")
        with server_app.JOBS_LOCK:
            server_app.JOBS["job_boom_01"] = {
                "job_id": "job_boom_01",
                "file_name": "corrupt.gpx",
                "upload_path": str(bad_upload),
                "input_format": "xml",
                "model": "open-geo-v7",
                "status": "queued",
                "progress": {},
                "report_id": None,
                "error": None,
                "warning": None,
                "ai_logs": [],
                "created_at": "2026-12-13T11:00:00+00:00",
                "updated_at": "2026-12-13T11:00:00+00:00",
            }

        with mock.patch("traceback.print_exc"):
            server_app._process_job("job_boom_01")

        persisted = server_app._get_audit_store().get_job_record("job_boom_01")
        self.assertIsNotNone(persisted)
        assert persisted is not None
        self.assertEqual(persisted["status"], "failed")
        self.assertTrue(persisted["error_traceback"])
        self.assertEqual(persisted["error"]["code"], "ANALYSIS_FAILED")
        self.assertTrue(any(ev.get("kind") == "error" for ev in persisted["events"]))


if __name__ == "__main__":
    unittest.main()
