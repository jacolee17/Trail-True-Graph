"""Tests for Live Risk Map overlay generation, spatial geo index, and HTTP nearby endpoints."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))

import app  # noqa: E402
from geo_risk import CANDIDATE_CONFIG, ReportGeoIndex, build_map_overlay  # noqa: E402
from geo_risk.gpx_parser import parse_and_analyze_gpx  # noqa: E402
from geo_risk.map_overlay import compute_overlay_distances_km  # noqa: E402
from geo_risk.scorer import evaluate_track  # noqa: E402


class TestLiveRiskMap(unittest.TestCase):
    def test_build_map_overlay_continuity_and_bounds_on_real_tracks(self):
        for fname in (
            "北京香山sn线.gpx",
            "鹏越野-麻田岭-东甸子梁越野B队.gpx",
            "伊犁哈萨克自治州徒步20260610094727.gpx",
        ):
            track = parse_and_analyze_gpx(str(ROOT / "tests" / fname), CANDIDATE_CONFIG)
            eval_res = evaluate_track(
                track,
                dem={"valid": False},
                osm={"valid": False},
                nominatim={"valid": False},
                web_ev={"valid": False},
                cfg=CANDIDATE_CONFIG,
            )
            overlay = build_map_overlay(track, eval_res, max_total_points=360)
            self.assertEqual(overlay["schema"], "map-overlay/1.0")
            self.assertEqual(overlay["coordSystem"], "wgs84")
            self.assertGreaterEqual(len(overlay["zones"]), 1)
            self.assertLessEqual(overlay["pointCount"], 420)

            # Every zone has >= 2 points and shares exact boundary coordinate with adjacent zone
            for idx, zone in enumerate(overlay["zones"]):
                self.assertGreaterEqual(len(zone["points"]), 2)
                self.assertIn(zone["tone"], ("safe", "caution", "uncertain", "critical", "unknown"))
                if idx > 0:
                    prev_end = overlay["zones"][idx - 1]["points"][-1]
                    cur_start = zone["points"][0]
                    self.assertEqual(prev_end, cur_start, f"Gap between zone {idx - 1} and {idx} in {fname}")

            # Start & end markers always present
            kinds = [m["kind"] for m in overlay["markers"]]
            self.assertIn("start", kinds)
            self.assertIn("end", kinds)

    def test_report_geo_index_nearby_midpoint_bbox_and_fallback(self):
        seed_path = ROOT / "server" / "public_reports_seed.json"
        self.assertTrue(seed_path.is_file())

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            index = ReportGeoIndex(tmp / "reports", tmp / "reports_geo_index.json", seed_path)

            # 1. Near Beijing Xiangshan (39.98, 116.17) -> Xiangshan first within 30 km
            res_bj = index.query_nearby(lat=39.98, lon=116.17, radius_km=30.0)
            self.assertGreaterEqual(res_bj["matchedCount"], 1)
            self.assertIsNone(res_bj["fallback"])
            self.assertEqual(res_bj["items"][0]["reportId"], "pub_xiangshan_sn")
            self.assertLess(res_bj["items"][0]["distanceToTrackKm"], 1.5)

            # 2. Near midpoint of 55 km Ili traverse (~20 km from start): track distance must be tiny
            ili_ov = index.get_map_overlay("pub_yili_5day")
            self.assertIsNotNone(ili_ov)
            mid_zone = ili_ov["zones"][len(ili_ov["zones"]) // 2]
            mid_pt = mid_zone["points"][len(mid_zone["points"]) // 2]
            dist_track, dist_start = compute_overlay_distances_km(mid_pt[0], mid_pt[1], ili_ov)
            self.assertLess(dist_track, 0.2)
            self.assertGreater(dist_start, 5.0)

            res_ili = index.query_nearby(lat=mid_pt[0], lon=mid_pt[1], radius_km=10.0)
            self.assertEqual(res_ili["matchedCount"], 1)
            self.assertEqual(res_ili["items"][0]["reportId"], "pub_yili_5day")
            self.assertLess(res_ili["items"][0]["distanceToTrackKm"], 1.0)

            # 3. Viewport bbox around Zhangjiakou Matianling
            res_bbox = index.query_nearby(bbox=[114.70, 39.60, 114.98, 39.78])
            self.assertEqual(res_bbox["matchedCount"], 1)
            self.assertEqual(res_bbox["items"][0]["reportId"], "pub_matianling_b")

            # 4. Far-away location (Shenzhen) strictly excludes reports > 50 km away
            res_far = index.query_nearby(lat=22.54, lon=114.06, radius_km=50.0)
            self.assertEqual(res_far["matchedCount"], 0)
            self.assertIsNone(res_far["fallback"])
            self.assertEqual(res_far["items"], [])

            # 4b. Unlocated browse mode (no lat/lon/bbox) still returns catalog reports
            res_catalog = index.query_nearby()
            self.assertEqual(res_catalog["fallback"], "catalog")
            self.assertEqual(len(res_catalog["items"]), 3)

            # 5. Upsert deduplication replaces same-route older record cleanly
            seed_data = json.loads(seed_path.read_text(encoding="utf-8"))
            cloned = json.loads(json.dumps(seed_data[0]))
            cloned["report_id"] = "rpt_newer_xiangshan"
            cloned["miniapp_report"]["id"] = "rpt_newer_xiangshan"
            cloned["miniapp_report"]["generatedAt"] = int(cloned["miniapp_report"]["generatedAt"]) + 99999
            index.upsert_report(cloned, source="public")
            res_after = index.query_nearby(lat=39.98, lon=116.17, radius_km=30.0)
            ids = [i["reportId"] for i in res_after["items"]]
            self.assertIn("rpt_newer_xiangshan", ids)
            self.assertNotIn("pub_xiangshan_sn", ids)

    def test_http_api_nearby_map_overlay_and_seed_report(self):
        seed_path = ROOT / "server" / "public_reports_seed.json"
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            test_index = ReportGeoIndex(tmp / "reports", tmp / "reports_geo_index.json", seed_path)

            with (
                patch.object(app, "REPORTS", tmp / "reports"),
                patch.object(app, "REPORT_GEO_INDEX", test_index),
            ):
                server = ThreadingHTTPServer(("127.0.0.1", 0), app.TrailRequestHandler)
                port = server.server_address[1]
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    # 1. GET /api/reports/nearby
                    with urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/api/reports/nearby?lat=39.98&lon=116.17&radius_km=30",
                        timeout=10,
                    ) as resp:
                        self.assertEqual(resp.status, 200)
                        data = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(data["matchedCount"], 1)
                    self.assertEqual(data["items"][0]["reportId"], "pub_xiangshan_sn")
                    self.assertNotIn("mapOverlay", data["items"][0])

                    # 2. GET /api/reports/{id}/map-overlay
                    with urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/api/reports/pub_matianling_b/map-overlay",
                        timeout=10,
                    ) as resp:
                        self.assertEqual(resp.status, 200)
                        ov = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(ov["schema"], "map-overlay/1.0")
                    self.assertGreaterEqual(len(ov["zones"]), 2)
                    self.assertGreaterEqual(len(ov["markers"]), 2)

                    # 3. GET /api/reports/{seed_id}?format=miniapp
                    with urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/api/reports/pub_xiangshan_sn?format=miniapp",
                        timeout=10,
                    ) as resp:
                        self.assertEqual(resp.status, 200)
                        mini = json.loads(resp.read().decode("utf-8"))
                    self.assertIn("routeName", mini)
                    self.assertIn("mapOverlay", mini)

                    # 4. Missing overlay returns 404
                    with self.assertRaises(urllib.error.HTTPError) as ctx:
                        urllib.request.urlopen(
                            f"http://127.0.0.1:{port}/api/reports/no_such_route/map-overlay",
                            timeout=10,
                        )
                    self.assertEqual(ctx.exception.code, 404)
                finally:
                    server.shutdown()
                    server.server_close()

    def test_failed_job_preserves_failing_stage_progress(self):
        job_id = "job_test_fail_stage"
        with app.JOBS_LOCK:
            app.JOBS[job_id] = {
                "job_id": job_id,
                "status": "queued",
                "progress": {"stage": 1, "total_stages": 8, "percent": 5, "message": "等待分析任务"},
                "updated_at": app._now(),
            }
        try:
            app._set_job(job_id, "evidence_searching")
            with app.JOBS_LOCK:
                app.JOBS[job_id]["progress"]["percent"] = 48
            app._set_job(
                job_id,
                "failed",
                error={"code": "ANALYSIS_FAILED", "message": "OSM 服务超时", "retryable": True},
            )
            with app.JOBS_LOCK:
                pub = app._public_job(app.JOBS[job_id])
            self.assertEqual(pub["status"], "failed")
            self.assertEqual(pub["progress"]["percent"], 48)
            self.assertEqual(pub["progress"]["failed_stage"], "evidence_searching")
            self.assertEqual(pub["error"]["message"], "OSM 服务超时")
        finally:
            with app.JOBS_LOCK:
                app.JOBS.pop(job_id, None)

    def test_canonical_track_md5_and_geo_index_dedup_keeps_latest(self):
        from geo_risk.gpx_parser import (
            compute_canonical_track_md5,
            parse_and_analyze_compact_route,
            parse_and_analyze_route_content,
        )

        gpx_a = """<?xml version="1.0" encoding="UTF-8"?>
        <gpx version="1.1"><trk><name>Route A</name><trkseg>
          <trkpt lat="39.9851234" lon="116.1734567"><ele>120.25</ele></trkpt>
          <trkpt lat="39.9851234" lon="116.1734567"><ele>120.25</ele></trkpt>
          <trkpt lat="39.9860000" lon="116.1740000"><ele>135.5</ele></trkpt>
          <trkpt lat="39.9870000" lon="116.1750000"><ele>150.0</ele></trkpt>
        </trkseg></trk></gpx>"""
        compact_a = {
            "schema": "compact-route/1.0",
            "file_name": "renamed_copy.gpx",
            "track_name": "Renamed Copy",
            "track_type": "gpx",
            "creator": "test",
            "pts": [
                [39.9851234, 116.1734567, 120.25],
                [39.986, 116.174, 135.5],
                [39.987, 116.175, 150.0],
            ],
        }
        compact_diff = {
            **compact_a,
            "pts": [
                [39.9851234, 116.1734567, 120.25],
                [39.986, 116.174, 136.0],
                [39.987, 116.175, 150.0],
            ],
        }

        trk_xml = parse_and_analyze_route_content(gpx_a, "orig.gpx", CANDIDATE_CONFIG)
        trk_compact = parse_and_analyze_compact_route(compact_a, CANDIDATE_CONFIG)
        trk_diff = parse_and_analyze_compact_route(compact_diff, CANDIDATE_CONFIG)

        self.assertEqual(len(trk_xml["track_md5"]), 32)
        self.assertEqual(trk_xml["track_md5"], trk_compact["track_md5"])
        self.assertEqual(
            trk_xml["track_md5"],
            compute_canonical_track_md5(compact_a["pts"]),
        )
        self.assertNotEqual(trk_xml["track_md5"], trk_diff["track_md5"])

        # ReportGeoIndex merges identical trackMd5 even across different filenames and keeps only latest
        seed_path = ROOT / "server" / "public_reports_seed.json"
        seed_data = json.loads(seed_path.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            reports_dir = tmp / "reports"
            reports_dir.mkdir(parents=True, exist_ok=True)
            index = ReportGeoIndex(reports_dir, tmp / "reports_geo_index.json")

            older = json.loads(json.dumps(seed_data[0]))
            older["report_id"] = "rpt_old_md5"
            older["track_md5"] = trk_xml["track_md5"]
            older["miniapp_report"]["id"] = "rpt_old_md5"
            older["miniapp_report"]["trackMd5"] = trk_xml["track_md5"]
            older["miniapp_report"]["fileName"] = "first_name.gpx"
            older["miniapp_report"]["routeName"] = "老版本名称"
            older["miniapp_report"]["generatedAt"] = 1700000001000
            older["integrity"] = {"status": "passed"}
            (reports_dir / "rpt_old_md5.json").write_text(json.dumps(older), encoding="utf-8")
            index.upsert_report(older, source="public", evict_superseded_files=True)

            newer = json.loads(json.dumps(seed_data[0]))
            newer["report_id"] = "rpt_new_md5"
            newer["track_md5"] = trk_xml["track_md5"]
            newer["miniapp_report"]["id"] = "rpt_new_md5"
            newer["miniapp_report"]["trackMd5"] = trk_xml["track_md5"]
            newer["miniapp_report"]["fileName"] = "completely_different_name.gpx"
            newer["miniapp_report"]["routeName"] = "新版本名称"
            newer["miniapp_report"]["generatedAt"] = 1700000099000
            newer["integrity"] = {"status": "passed"}
            (reports_dir / "rpt_new_md5.json").write_text(json.dumps(newer), encoding="utf-8")
            index.upsert_report(newer, source="public", evict_superseded_files=True)

            res = index.query_nearby()
            self.assertEqual(len(res["items"]), 1)
            self.assertEqual(res["items"][0]["reportId"], "rpt_new_md5")
            self.assertEqual(res["items"][0]["trackMd5"], trk_xml["track_md5"])
            self.assertFalse((reports_dir / "rpt_old_md5.json").exists())
            self.assertTrue((reports_dir / "rpt_new_md5.json").exists())


if __name__ == "__main__":
    unittest.main()
