"""Unit and HTTP integration tests for crowdsourced user-track L3 feedback, toggling, and A/B comparison."""

from __future__ import annotations

import json
import math
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))

import app  # noqa: E402
from geo_risk import (  # noqa: E402
    CANDIDATE_CONFIG,
    UserTrackPool,
    parse_and_analyze_route_content,
    run_open_geo_pipeline,
)
from geo_risk.map_overlay import ReportGeoIndex  # noqa: E402


def _make_corridor_gpx(
    name: str,
    *,
    start_iso: str | None = None,
    lat_offset_deg: float = 0.0,
    lon_offset_deg: float = 0.0,
    step_sec: int = 35,
    n_points: int = 80,
    step_lat_deg: float = 0.00045,
    ele_base: float = 1200.0,
) -> str:
    """Build a ~4 km synthetic mountain trail GPX along a north-south corridor."""
    start_dt = (
        datetime.fromisoformat(start_iso.replace("Z", "+00:00"))
        if start_iso
        else None
    )
    pts = []
    for i in range(n_points):
        lat = 40.0000 + i * step_lat_deg + lat_offset_deg + math.sin(i * 0.25) * 0.00004
        lon = 116.1800 + lon_offset_deg + math.cos(i * 0.2) * 0.00004
        ele = ele_base + i * 3.5 + math.sin(i * 0.3) * 6.0
        time_xml = ""
        if start_dt is not None:
            ts = (start_dt + timedelta(seconds=i * step_sec)).astimezone(timezone.utc)
            time_xml = f"<time>{ts.strftime('%Y-%m-%dT%H:%M:%SZ')}</time>"
        pts.append(
            f'<trkpt lat="{lat:.6f}" lon="{lon:.6f}"><ele>{ele:.1f}</ele>{time_xml}</trkpt>'
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<gpx version="1.1" creator="PrivateWatch-TestUser">'
        f"<trk><name>{name}</name><trkseg>{''.join(pts)}</trkseg></trk></gpx>"
    )


def _mock_sparse_osm_for_track(track):
    by_seg = {}
    for seg in track["segments"]:
        by_seg[seg["seg_idx"]] = {
            "osm_match_ratio": 0.15,
            "off_osm_ratio": 0.85,
            "bailout_drivable_max_km": 3.5,
            "waterway_near_count": 0,
            "nearby_cliffs": [],
            "anchored_pois": [],
        }
    return {
        "valid": True,
        "mirror_used": "mock",
        "summary": {
            "overall_osm_match_ratio": 0.15,
            "max_bailout_drivable_km": 3.5,
            "osm_is_sparse": False,
            "anchored_poi_count": 0,
            "top_anchored_pois": [],
        },
        "by_segment": by_seg,
    }


def _mock_dem_for_track(track):
    by_seg = {}
    for seg in track["segments"]:
        by_seg[seg["seg_idx"]] = {
            "dem_samples": 6,
            "dem_along_max_pct": 18.0,
            "dem_cross_p90_pct": 20.0,
            "dem_cross_max_pct": 25.0,
        }
    return {
        "valid": True,
        "summary": {
            "gpx_dem_ele_mae_m": 8.0,
            "gpx_dem_ele_bias_m": 1.0,
            "dem_cross_p90_pct": 20.0,
            "dem_cross_max_pct": 25.0,
        },
        "by_segment": by_seg,
    }


def _mock_empty_osm_traces():
    return {
        "valid": True,
        "provider": "OpenStreetMap Public GPS Traces API v0.6",
        "summary": {
            "overall_trace_coverage_ratio": 0.0,
            "overall_trace_coverage_pct": 0.0,
            "overall_recent_3y_coverage_pct": 0.0,
            "matched_distinct_traces": 0,
            "matched_recent_3y_traces": 0,
            "latest_verified_year": None,
            "has_anonymous_point_cloud": False,
        },
        "by_segment": {},
    }


class TestUserTrackPoolAndFeedback(unittest.TestCase):
    def test_admission_gate_dedup_and_self_exclusion(self):
        with tempfile.TemporaryDirectory() as tmp:
            pool = UserTrackPool(Path(tmp) / "pool")

            # 1. Planned route (no timestamps) -> rejected
            planned_gpx = _make_corridor_gpx("planned_route", start_iso=None)
            planned_track = parse_and_analyze_route_content(planned_gpx, "planned.gpx", CANDIDATE_CONFIG)
            r_planned = pool.ingest_track(planned_track)
            self.assertFalse(r_planned["admitted"])
            self.assertEqual(r_planned["reason"], "not_real_recorded_activity")
            self.assertEqual(pool.count(), 0)

            # 2. Vehicle / driving track (>25 km/h: 50m every 4s = 45 km/h) -> rejected
            drive_gpx = _make_corridor_gpx(
                "driving_track",
                start_iso="2026-05-01T08:00:00Z",
                step_sec=4,
            )
            drive_track = parse_and_analyze_route_content(drive_gpx, "drive.gpx", CANDIDATE_CONFIG)
            r_drive = pool.ingest_track(drive_track)
            self.assertFalse(r_drive["admitted"])
            self.assertEqual(r_drive["reason"], "high_speed_vehicle_suspected")
            self.assertEqual(pool.count(), 0)

            # 3. Valid real hiking recording -> admitted & anonymized
            hike1_gpx = _make_corridor_gpx(
                "SecretUserHomeName",
                start_iso="2025-10-03T07:30:00Z",
                lat_offset_deg=0.00005,
            )
            hike1 = parse_and_analyze_route_content(hike1_gpx, "secret_file_2025.gpx", CANDIDATE_CONFIG)
            r1 = pool.ingest_track(hike1, report_id="rpt_001")
            self.assertTrue(r1["admitted"])
            self.assertEqual(r1["recorded_date"], "2025-10-03")
            self.assertEqual(r1["recorded_year"], 2025)
            self.assertEqual(pool.count(), 1)

            # Verify zero personal metadata leaked on disk
            index_text = (Path(tmp) / "pool" / "index.json").read_text(encoding="utf-8")
            self.assertNotIn("SecretUserHomeName", index_text)
            self.assertNotIn("secret_file_2025.gpx", index_text)
            self.assertNotIn("PrivateWatch-TestUser", index_text)

            # 4. Exact duplicate re-upload -> rejected as duplicate
            r1_dup = pool.ingest_track(hike1)
            self.assertFalse(r1_dup["admitted"])
            self.assertTrue(r1_dup["duplicate"])
            self.assertEqual(pool.count(), 1)

            # 5. Self-exclusion: querying with hike1 itself returns 0 traces
            self_chunks, total = pool.query_traces_for_track(hike1)
            self.assertEqual(total, 1)
            self.assertEqual(self_chunks, [])

            # 6. Second independent hiker on another date with ~8m GPS jitter -> admitted & both returned for 3rd track
            hike2_gpx = _make_corridor_gpx(
                "Hike 2",
                start_iso="2026-06-15T06:45:00Z",
                lat_offset_deg=-0.00006,
                lon_offset_deg=0.00007,
            )
            hike2 = parse_and_analyze_route_content(hike2_gpx, "hike2.gpx", CANDIDATE_CONFIG)
            r2 = pool.ingest_track(hike2, report_id="rpt_002")
            self.assertTrue(r2["admitted"])
            self.assertEqual(pool.count(), 2)

            target_chunks, total2 = pool.query_traces_for_track(planned_track)
            self.assertEqual(total2, 2)
            self.assertEqual(len({c["parent_id"] for c in target_chunks}), 2)

    def test_pipeline_toggle_and_ab_comparison_with_recent_vs_stale_user_tracks(self):
        with tempfile.TemporaryDirectory() as tmp:
            pool = UserTrackPool(Path(tmp) / "pool")
            cache_dir = str(Path(tmp) / "geo-cache")

            # Seed 2 old tracks (2020 & 2021) first -> should NOT trigger discount
            old1 = parse_and_analyze_route_content(
                _make_corridor_gpx("old1", start_iso="2020-05-01T07:00:00Z", lon_offset_deg=0.00004),
                "old1.gpx",
                CANDIDATE_CONFIG,
            )
            old2 = parse_and_analyze_route_content(
                _make_corridor_gpx("old2", start_iso="2021-08-12T07:00:00Z", lon_offset_deg=-0.00005),
                "old2.gpx",
                CANDIDATE_CONFIG,
            )
            self.assertTrue(pool.ingest_track(old1)["admitted"])
            self.assertTrue(pool.ingest_track(old2)["admitted"])

            target_gpx = _make_corridor_gpx("Target Planned", start_iso=None)
            target_parsed = parse_and_analyze_route_content(target_gpx, "target.gpx", CANDIDATE_CONFIG)
            mock_osm = _mock_sparse_osm_for_track(target_parsed)
            mock_dem = _mock_dem_for_track(target_parsed)
            mock_nom = {"valid": True, "anchors": []}
            mock_traces = _mock_empty_osm_traces()

            with (
                patch("geo_risk.report_adapter.enrich_with_dem", return_value=mock_dem),
                patch("geo_risk.report_adapter.enrich_with_osm", return_value=mock_osm),
                patch("geo_risk.report_adapter.enrich_with_osm_traces", return_value=mock_traces),
                patch("geo_risk.report_adapter.enrich_with_nominatim", return_value=mock_nom),
            ):
                res_stale = run_open_geo_pipeline(
                    content=target_gpx,
                    file_name="target.gpx",
                    cache_dir=cache_dir,
                    cfg=CANDIDATE_CONFIG,
                    l1_mode="none",
                    user_track_pool=pool,
                    use_user_traces=True,
                )
                ab_stale = res_stale["user_track_ab"]
                self.assertEqual(ab_stale["matched_user_tracks"], 2)
                self.assertEqual(ab_stale["matched_recent_3y_user_tracks"], 0)
                self.assertFalse(ab_stale["impact_detected"])
                self.assertEqual(ab_stale["delta"]["primary_hazard_risk"], 0.0)

                # Now add 2 recent user tracks (2025-10-03 & 2026-06-15)
                rec1 = parse_and_analyze_route_content(
                    _make_corridor_gpx("rec1", start_iso="2025-10-03T07:00:00Z", lat_offset_deg=0.00006),
                    "rec1.gpx",
                    CANDIDATE_CONFIG,
                )
                rec2 = parse_and_analyze_route_content(
                    _make_corridor_gpx("rec2", start_iso="2026-06-15T07:00:00Z", lat_offset_deg=-0.00006),
                    "rec2.gpx",
                    CANDIDATE_CONFIG,
                )
                self.assertTrue(pool.ingest_track(rec1)["admitted"])
                self.assertTrue(pool.ingest_track(rec2)["admitted"])

                # Run WITH user traces enabled
                res_on = run_open_geo_pipeline(
                    content=target_gpx,
                    file_name="target.gpx",
                    cache_dir=cache_dir,
                    cfg=CANDIDATE_CONFIG,
                    l1_mode="none",
                    user_track_pool=pool,
                    use_user_traces=True,
                )
                # Run WITH user traces disabled (A/B toggle off)
                res_off = run_open_geo_pipeline(
                    content=target_gpx,
                    file_name="target.gpx",
                    cache_dir=cache_dir,
                    cfg=CANDIDATE_CONFIG,
                    l1_mode="none",
                    user_track_pool=pool,
                    use_user_traces=False,
                )

            score_on = res_on["candidate"]["scores"]["primary_hazard_risk"]
            score_off = res_off["candidate"]["scores"]["primary_hazard_risk"]
            self.assertLess(score_on, score_off)

            ab_on = res_on["user_track_ab"]
            ab_off = res_off["user_track_ab"]
            self.assertTrue(ab_on["enabled_in_report"])
            self.assertFalse(ab_off["enabled_in_report"])
            self.assertTrue(ab_on["impact_detected"])
            self.assertTrue(ab_off["impact_detected"])
            self.assertEqual(ab_on["matched_recent_3y_user_tracks"], 2)
            self.assertEqual(ab_on["user_latest_date"], "2026-06-15")
            self.assertEqual(ab_on["without_user_tracks"]["primary_hazard_risk"], score_off)
            self.assertEqual(ab_on["with_user_tracks"]["primary_hazard_risk"], score_on)
            self.assertEqual(ab_off["without_user_tracks"]["primary_hazard_risk"], score_off)
            self.assertEqual(ab_off["with_user_tracks"]["primary_hazard_risk"], score_on)
            self.assertLess(ab_on["delta"]["primary_hazard_risk"], 0.0)
            self.assertGreater(ab_on["delta"]["changed_segment_count"], 0)

    def test_backfill_from_uploads_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            uploads = Path(tmp) / "uploads"
            uploads.mkdir()
            (uploads / "job_1.gpx").write_text(
                _make_corridor_gpx("Real 1", start_iso="2026-04-01T07:00:00Z"),
                encoding="utf-8",
            )
            (uploads / "job_2.gpx").write_text(
                _make_corridor_gpx("Planned", start_iso=None),
                encoding="utf-8",
            )
            pool = UserTrackPool(Path(tmp) / "pool")
            first = pool.backfill_from_uploads(uploads, CANDIDATE_CONFIG)
            self.assertEqual(first["scanned"], 2)
            self.assertEqual(first["admitted"], 1)
            self.assertEqual(first["rejected"], 1)
            self.assertEqual(pool.count(), 1)

            second = pool.backfill_from_uploads(uploads, CANDIDATE_CONFIG)
            self.assertEqual(second["admitted"], 0)
            self.assertEqual(second["duplicates"], 1)
            self.assertEqual(pool.count(), 1)

    def test_http_api_ingests_toggles_and_serves_comparison(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            uploads_dir = tmp_path / "uploads"
            reports_dir = tmp_path / "reports"
            geo_cache_dir = tmp_path / "geo-cache"
            pool_dir = tmp_path / "user-track-pool"
            index_path = tmp_path / "reports_geo_index.json"
            uploads_dir.mkdir()
            reports_dir.mkdir()
            geo_cache_dir.mkdir()

            pool = UserTrackPool(pool_dir)
            geo_index = ReportGeoIndex(reports_dir, index_path, seed_reports_path=None)

            gpx1 = _make_corridor_gpx("Hike A", start_iso="2025-11-02T08:00:00Z", lat_offset_deg=0.00005)
            gpx2 = _make_corridor_gpx("Hike B", start_iso="2026-07-20T08:00:00Z", lat_offset_deg=-0.00005)
            gpx_target = _make_corridor_gpx("Target Planned", start_iso=None)
            ref_track = parse_and_analyze_route_content(gpx_target, "target.gpx", CANDIDATE_CONFIG)

            mock_dem = _mock_dem_for_track(ref_track)
            mock_osm = _mock_sparse_osm_for_track(ref_track)
            mock_nom = {"valid": True, "anchors": []}
            mock_traces = _mock_empty_osm_traces()

            with (
                patch.object(app, "UPLOADS", uploads_dir),
                patch.object(app, "REPORTS", reports_dir),
                patch.object(app, "GEO_CACHE_ROOT", geo_cache_dir),
                patch.object(app, "USER_TRACK_POOL", pool),
                patch.object(app, "REPORT_GEO_INDEX", geo_index),
                patch.object(app, "ENABLE_USER_TRACES", True),
                patch.object(app, "INGEST_USER_TRACES", True),
                patch("geo_risk.report_adapter.enrich_with_dem", return_value=mock_dem),
                patch("geo_risk.report_adapter.enrich_with_osm", return_value=mock_osm),
                patch("geo_risk.report_adapter.enrich_with_osm_traces", return_value=mock_traces),
                patch("geo_risk.report_adapter.enrich_with_nominatim", return_value=mock_nom),
                patch.dict("os.environ", {"ARK_API_KEY": ""}, clear=False),
            ):
                server = ThreadingHTTPServer(("127.0.0.1", 0), app.TrailRequestHandler)
                port = server.server_address[1]
                t = threading.Thread(target=server.serve_forever, daemon=True)
                t.start()

                def post_analyze(file_name: str, content: str, **extra):
                    body = json.dumps(
                        {"file_name": file_name, "content": content, "model": "open-geo-v7", **extra}
                    ).encode("utf-8")
                    req = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/analyze",
                        data=body,
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=10) as resp:
                        job_id = json.loads(resp.read())["job_id"]
                    for _ in range(80):
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/jobs/{job_id}", timeout=5) as jr:
                            job = json.loads(jr.read())
                        if job["status"] == "succeeded":
                            return job["report_id"]
                        if job["status"] == "failed":
                            raise AssertionError(f"Job failed: {job}")
                        time.sleep(0.05)
                    raise AssertionError("Job timed out")

                def get_json(path: str):
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as resp:
                        return json.loads(resp.read())

                try:
                    post_analyze("hike_a.gpx", gpx1)
                    post_analyze("hike_b.gpx", gpx2)

                    health = get_json("/api/health")
                    self.assertEqual(health["user_tracks"]["pool_count"], 2)
                    self.assertTrue(health["user_tracks"]["enabled"])

                    pool_res = get_json("/api/user-tracks")
                    self.assertEqual(pool_res["count"], 2)

                    rpt_on = post_analyze("target.gpx", gpx_target, use_user_traces=True)
                    mini_on = get_json(f"/api/reports/{rpt_on}?format=miniapp")
                    ab_api = get_json(f"/api/reports/{rpt_on}/user-track-comparison")

                    rpt_off = post_analyze("target.gpx", gpx_target, use_user_traces=False)

                    # Planned route should NOT be ingested into the user track pool
                    self.assertEqual(get_json("/api/user-tracks")["count"], 2)

                    mini_off = get_json(f"/api/reports/{rpt_off}?format=miniapp")
                    self.assertLess(mini_on["overallScore"], mini_off["overallScore"])
                    self.assertTrue(mini_on["geoSummary"]["userTracesEnabled"])
                    self.assertEqual(mini_on["geoSummary"]["userRecent3yTraceCount"], 2)
                    self.assertFalse(mini_off["geoSummary"]["userTracesEnabled"])
                    self.assertEqual(mini_off["geoSummary"]["userRecent3yTraceCount"], 0)

                    self.assertTrue(ab_api["available"])
                    self.assertTrue(ab_api["comparison"]["impact_detected"])
                    self.assertEqual(ab_api["comparison"]["matched_recent_3y_user_tracks"], 2)
                    self.assertLess(ab_api["comparison"]["delta"]["primary_hazard_risk"], 0.0)
                finally:
                    server.shutdown()
                    server.server_close()


if __name__ == "__main__":
    unittest.main()
