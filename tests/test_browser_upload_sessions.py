"""Tests for temporary browser upload sessions (/api/upload-sessions & /u/<token>)."""

from __future__ import annotations

import gzip
import json
import sys
import tempfile
import threading
import time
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


SAMPLE_GPX = """<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="test">
  <trk>
    <name>香山测试路线</name>
    <trkseg>
      <trkpt lat="39.9910" lon="116.1880"><ele>120</ele><time>2026-05-01T08:00:00Z</time></trkpt>
      <trkpt lat="39.9930" lon="116.1910"><ele>180</ele><time>2026-05-01T08:10:00Z</time></trkpt>
      <trkpt lat="39.9950" lon="116.1950"><ele>240</ele><time>2026-05-01T08:20:00Z</time></trkpt>
    </trkseg>
  </trk>
</gpx>
"""


class BrowserUploadSessionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_root = Path(self._tmpdir.name)
        self.uploads_dir = self.tmp_root / "uploads"
        self.reports_dir = self.tmp_root / "reports"
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        self.reports_dir.mkdir(parents=True, exist_ok=True)

        self._orig_uploads = server_app.UPLOADS
        self._orig_reports = server_app.REPORTS
        self._orig_public_base = server_app.PUBLIC_BASE_URL
        server_app.UPLOADS = self.uploads_dir
        server_app.REPORTS = self.reports_dir
        server_app.PUBLIC_BASE_URL = ""

        with server_app.UPLOAD_SESSIONS_LOCK:
            server_app.UPLOAD_SESSIONS.clear()
        with server_app.JOBS_LOCK:
            server_app.JOBS.clear()

        def fake_process_job(job_id: str) -> None:
            server_app._set_job(
                job_id,
                "succeeded",
                report_id="rpt_" + job_id,
            )

        self._process_patch = mock.patch.object(
            server_app, "_process_job", side_effect=fake_process_job
        )
        self._process_patch.start()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), server_app.TrailRequestHandler)
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self._process_patch.stop()
        server_app.UPLOADS = self._orig_uploads
        server_app.REPORTS = self._orig_reports
        server_app.PUBLIC_BASE_URL = self._orig_public_base
        with server_app.UPLOAD_SESSIONS_LOCK:
            server_app.UPLOAD_SESSIONS.clear()
        with server_app.JOBS_LOCK:
            server_app.JOBS.clear()
        self._tmpdir.cleanup()

    def _request(
        self,
        method: str,
        path: str,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        req = urlrequest.Request(
            self.base_url + path,
            data=body,
            headers=headers or {},
            method=method,
        )
        try:
            with urlrequest.urlopen(req, timeout=5) as resp:
                return resp.status, dict(resp.headers.items()), resp.read()
        except urlerror.HTTPError as err:
            return err.code, dict(err.headers.items()), err.read()

    def test_create_session_empty_body_and_forwarded_headers(self) -> None:
        status, _, raw = self._request(
            "POST",
            "/api/upload-sessions",
            body=b"",
            headers={
                "X-Forwarded-Proto": "https",
                "X-Forwarded-Host": "api.youlume.cn",
            },
        )
        self.assertEqual(status, 201)
        data = json.loads(raw.decode("utf-8"))
        token = data["token"]
        self.assertRegex(token, r"^[A-Za-z0-9_-]{8,64}$")
        self.assertEqual(data["status"], "waiting")
        self.assertEqual(data["upload_path"], f"/u/{token}")
        self.assertEqual(data["upload_url"], f"https://api.youlume.cn/u/{token}")
        self.assertGreater(data["expires_in"], 0)

    def test_browser_upload_page_headers_and_ios_safe_file_input(self) -> None:
        status, _, raw = self._request("POST", "/api/upload-sessions", body=b"{}")
        self.assertEqual(status, 201)
        token = json.loads(raw.decode("utf-8"))["token"]

        for route in (f"/u/{token}", f"/upload/{token}"):
            page_status, headers, html_bytes = self._request("GET", route)
            self.assertEqual(page_status, 200)
            html = html_bytes.decode("utf-8")
            self.assertIn(f'"token": "{token}"', html)
            self.assertIn('"status": "waiting"', html)
            # No restrictive accept attribute so iOS Safari Files picker never grays out .gpx/.kml
            self.assertIn('<input id="fileInput" type="file">', html)
            lower_headers = {k.lower(): v for k, v in headers.items()}
            self.assertEqual(lower_headers.get("cache-control"), "no-store")
            self.assertEqual(lower_headers.get("referrer-policy"), "no-referrer")
            self.assertIn("noindex", lower_headers.get("x-robots-tag", ""))

    def test_invalid_file_does_not_burn_session_then_gzip_upload_succeeds_once(self) -> None:
        _, _, raw = self._request("POST", "/api/upload-sessions", body=b"{}")
        token = json.loads(raw.decode("utf-8"))["token"]

        # Invalid extension should return 400 and leave session waiting
        bad_payload = json.dumps(
            {"file_name": "notes.pdf", "content": "not a route", "model": "open-geo-v7"}
        ).encode("utf-8")
        bad_status, _, bad_raw = self._request(
            "POST",
            f"/api/upload-sessions/{token}/upload",
            body=bad_payload,
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(bad_status, 400)
        self.assertEqual(json.loads(bad_raw.decode("utf-8"))["error"]["code"], "UNSUPPORTED_ROUTE_FORMAT")

        # Valid gzipped GPX upload succeeds
        good_payload = gzip.compress(
            json.dumps(
                {
                    "file_name": "香山测试.gpx",
                    "content": SAMPLE_GPX,
                    "model": "open-geo-v7",
                },
                ensure_ascii=False,
            ).encode("utf-8")
        )
        up_status, _, up_raw = self._request(
            "POST",
            f"/api/upload-sessions/{token}/upload",
            body=good_payload,
            headers={"Content-Type": "application/json", "Content-Encoding": "gzip"},
        )
        self.assertEqual(up_status, 202)
        up_data = json.loads(up_raw.decode("utf-8"))
        self.assertEqual(up_data["status"], "uploaded")
        self.assertEqual(up_data["file_name"], "香山测试.gpx")
        job_id = up_data["job_id"]
        self.assertTrue(job_id.startswith("job_"))

        # Wait briefly for worker thread to finish fake_process_job
        time.sleep(0.05)

        poll_status, _, poll_raw = self._request("GET", f"/api/upload-sessions/{token}")
        self.assertEqual(poll_status, 200)
        poll_data = json.loads(poll_raw.decode("utf-8"))
        self.assertEqual(poll_data["status"], "uploaded")
        self.assertEqual(poll_data["job_id"], job_id)
        self.assertEqual(poll_data["job_status"], "succeeded")
        self.assertEqual(poll_data["report_id"], "rpt_" + job_id)

        # Single-use: second upload must be rejected with 409 SESSION_ALREADY_USED
        dup_status, _, dup_raw = self._request(
            "POST",
            f"/api/upload-sessions/{token}/upload",
            body=good_payload,
            headers={"Content-Type": "application/json", "Content-Encoding": "gzip"},
        )
        self.assertEqual(dup_status, 409)
        self.assertEqual(json.loads(dup_raw.decode("utf-8"))["error"]["code"], "SESSION_ALREADY_USED")

        # Cancel after upload must NOT erase completed upload state
        cancel_status, _, cancel_raw = self._request(
            "POST", f"/api/upload-sessions/{token}/cancel", body=b""
        )
        self.assertEqual(cancel_status, 200)
        self.assertEqual(json.loads(cancel_raw.decode("utf-8"))["status"], "uploaded")

    def test_cancel_and_expiry_block_uploads(self) -> None:
        # 1. Cancel waiting session
        _, _, raw1 = self._request("POST", "/api/upload-sessions", body=b"")
        tok1 = json.loads(raw1.decode("utf-8"))["token"]
        c_status, _, c_raw = self._request("POST", f"/api/upload-sessions/{tok1}/cancel", body=b"")
        self.assertEqual(c_status, 200)
        self.assertEqual(json.loads(c_raw.decode("utf-8"))["status"], "cancelled")

        payload = json.dumps(
            {"file_name": "a.gpx", "content": SAMPLE_GPX, "model": "open-geo-v7"}
        ).encode("utf-8")
        u1_status, _, u1_raw = self._request(
            "POST",
            f"/api/upload-sessions/{tok1}/upload",
            body=payload,
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(u1_status, 410)
        self.assertEqual(json.loads(u1_raw.decode("utf-8"))["error"]["code"], "SESSION_CANCELLED")

        # 2. Expired waiting session
        _, _, raw2 = self._request("POST", "/api/upload-sessions", body=b"")
        tok2 = json.loads(raw2.decode("utf-8"))["token"]
        with server_app.UPLOAD_SESSIONS_LOCK:
            server_app.UPLOAD_SESSIONS[tok2]["expires_ts"] = time.time() - 5

        poll_status, _, poll_raw = self._request("GET", f"/api/upload-sessions/{tok2}")
        self.assertEqual(poll_status, 200)
        poll_data = json.loads(poll_raw.decode("utf-8"))
        self.assertEqual(poll_data["status"], "expired")
        self.assertEqual(poll_data["expires_in"], 0)

        u2_status, _, u2_raw = self._request(
            "POST",
            f"/api/upload-sessions/{tok2}/upload",
            body=payload,
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(u2_status, 410)
        self.assertEqual(json.loads(u2_raw.decode("utf-8"))["error"]["code"], "SESSION_EXPIRED")

        # 3. Unknown session
        missing_status, _, _ = self._request("GET", "/api/upload-sessions/unknown_token_1234")
        self.assertEqual(missing_status, 404)


if __name__ == "__main__":
    unittest.main()
