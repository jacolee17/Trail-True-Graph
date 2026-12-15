"""Regression and integration tests for the open-geo v7 multi-layer risk engine."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))

import app  # noqa: E402
from editorial_scoring import CALIBRATION_VERSION  # noqa: E402
from geo_risk import (  # noqa: E402
    BASELINE_CONFIG,
    CANDIDATE_CONFIG,
    build_backend_report,
    build_miniapp_report,
    evaluate_track,
    parse_and_analyze_gpx,
    parse_and_analyze_route_content,
)
from report_integrity import validate_report_integrity  # noqa: E402
from route_engine import parse_route_xml  # noqa: E402


class TestGeoRiskEngine(unittest.TestCase):
    def _base_track(self):
        return {
            "file_name": "synthetic.gpx",
            "track_name": "Synthetic Ridge",
            "summary": {
                "total_km": 10.0,
                "gain_smooth_m": 900,
                "loss_smooth_m": 900,
                "gain_raw_m": 920,
                "loss_raw_m": 920,
                "ele_min_m": 1200.0,
                "ele_max_m": 2100.0,
                "grade_mean_pct": 14.0,
                "grade_p95_pct": 25.0,
                "grade_max_pct": 65.0,
                "forward_50m_max_pct": 78.0,
                "forward_cliff_event_count": 1,
                "segment_step_km": 5.0,
            },
            "provenance": {
                "has_trackpoint_timestamps": False,
                "jump_anomalies": [],
                "waypoint_count": 0,
                "route_shape": "point_to_point",
                "start_end_dist_m": 8000.0,
                "cleaned_point_count": 1000,
                "valid_ele_ratio": 1.0,
                "median_point_spacing_m": 10.0,
                "source_classification": "planned_or_stripped_route",
            },
            "waypoints": [],
            "profile_points": [
                {"distanceKm": 0.0, "distance_m": 0.0, "elevationM": 1200.0, "elevation_m": 1200.0},
                {"distanceKm": 5.0, "distance_m": 5000.0, "elevationM": 1500.0, "elevation_m": 1500.0},
                {"distanceKm": 10.0, "distance_m": 10000.0, "elevationM": 2100.0, "elevation_m": 2100.0},
            ],
            "segments": [
                {
                    "seg_idx": 0,
                    "label": "0–5 km",
                    "start_km": 0.0,
                    "end_km": 5.0,
                    "length_km": 5.0,
                    "ele_min_m": 1200.0,
                    "ele_max_m": 1500.0,
                    "gain_smooth_m": 300,
                    "loss_smooth_m": 100,
                    "grade_mean_pct": 8.0,
                    "grade_p95_pct": 14.0,
                    "grade_max_pct": 20.0,
                    "forward_50m_max_pct": 22.0,
                    "forward_50m_max_vert_m": 11.0,
                    "forward_cliff_events": [],
                    "waypoints": [],
                },
                {
                    "seg_idx": 1,
                    "label": "5–10 km",
                    "start_km": 5.0,
                    "end_km": 10.0,
                    "length_km": 5.0,
                    "ele_min_m": 1500.0,
                    "ele_max_m": 2100.0,
                    "gain_smooth_m": 600,
                    "loss_smooth_m": 200,
                    "grade_mean_pct": 20.0,
                    "grade_p95_pct": 42.0,
                    "grade_max_pct": 65.0,
                    "forward_50m_max_pct": 78.0,
                    "forward_50m_max_vert_m": 39.0,
                    "forward_cliff_events": [
                        {
                            "km": 7.4,
                            "span_km": [7.35, 7.45],
                            "span_m": 100,
                            "ele_m": 1900.0,
                            "forward_50m_grade_pct": 78.0,
                            "vert_change_50m_m": -39.0,
                            "direction": "前方陡降/断坎",
                            "severity": "断崖/绝壁风险",
                        }
                    ],
                    "waypoints": [],
                },
            ],
        }

    def test_forward_cliff_dominates_over_lateral_dem_cross_slope(self):
        track = self._base_track()
        dem = {
            "valid": True,
            "summary": {
                "gpx_dem_ele_mae_m": 10.0,
                "gpx_dem_ele_bias_m": 2.0,
                "dem_cross_p90_pct": 60.0,
                "dem_cross_max_pct": 110.0,
            },
            "by_segment": {
                "0": {"dem_samples": 10, "dem_along_max_pct": 18.0, "dem_cross_p90_pct": 95.0, "dem_cross_max_pct": 110.0},
                "1": {"dem_samples": 10, "dem_along_max_pct": 72.0, "dem_cross_p90_pct": 30.0, "dem_cross_max_pct": 35.0},
            },
        }
        osm = {
            "valid": True,
            "summary": {"osm_is_sparse": False, "overall_osm_match_ratio": 0.6, "max_bailout_drivable_km": 2.0, "top_anchored_pois": []},
            "by_segment": {
                "0": {"osm_match_ratio": 0.98, "off_osm_ratio": 0.02, "bailout_drivable_max_km": 0.4, "waterway_near_count": 0, "nearby_cliffs": []},
                "1": {"osm_match_ratio": 0.15, "off_osm_ratio": 0.85, "bailout_drivable_max_km": 2.0, "waterway_near_count": 1, "nearby_cliffs": []},
            },
        }
        web_ev = {
            "valid": True,
            "items": [],
            "segment_notes": {
                "early": {"start_km": 0.0, "end_km": 5.0, "corroboration": "strong", "latest_year": "2026"},
                "late": {"start_km": 5.0, "end_km": 10.0, "corroboration": "weak", "latest_year": "—"},
            },
        }
        res = evaluate_track(track, dem, osm, {"valid": False}, web_ev, CANDIDATE_CONFIG)
        seg0, seg1 = res["segments"][0], res["segments"][1]

        self.assertLess(seg0["terrain"]["score"], 4.0)
        self.assertEqual(seg0["primary_badge"], "🟢")
        self.assertTrue(seg1["terrain"]["has_forward_cliff"])
        self.assertTrue(seg1["coupled_danger"])
        self.assertGreaterEqual(seg1["route_hazard"]["score"], 8.4)
        self.assertEqual(len(res["risk_zone_cards"]), 2)
        self.assertEqual(len(res["km5_cards"]), 2)

        # Also validate backend + miniapp report adapters pass integrity gates
        base_res = evaluate_track(track, {"valid": False}, {"valid": False}, {"valid": False}, {"valid": False}, BASELINE_CONFIG)
        backend_report = build_backend_report(
            track=track,
            eval_res=res,
            baseline_res=base_res,
            report_id="rpt_test_georisk",
            job_id="job_test_georisk",
            delivery_version=app.DELIVERY_VERSION,
            calibration_version=CALIBRATION_VERSION,
        )
        integrity = validate_report_integrity(backend_report)
        self.assertEqual(integrity["status"], "passed", integrity["violations"])
        miniapp = backend_report["miniapp_report"]
        self.assertEqual(len(miniapp["viewAZones"]), 2)
        self.assertEqual(len(miniapp["fixedDistanceSegments"]), 2)

    def test_seasonal_closure_is_warning_only_zero_score_impact(self):
        track = self._base_track()
        dem = {
            "valid": True,
            "summary": {"gpx_dem_ele_mae_m": 10.0, "gpx_dem_ele_bias_m": 0.0, "dem_cross_p90_pct": 25.0, "dem_cross_max_pct": 30.0},
            "by_segment": {
                "0": {"dem_samples": 10, "dem_along_max_pct": 18.0, "dem_cross_p90_pct": 20.0, "dem_cross_max_pct": 25.0},
                "1": {"dem_samples": 10, "dem_along_max_pct": 72.0, "dem_cross_p90_pct": 30.0, "dem_cross_max_pct": 35.0},
            },
        }
        osm = {
            "valid": True,
            "summary": {"osm_is_sparse": False, "overall_osm_match_ratio": 0.6, "max_bailout_drivable_km": 2.0, "top_anchored_pois": []},
            "by_segment": {
                "0": {"osm_match_ratio": 0.98, "off_osm_ratio": 0.02, "bailout_drivable_max_km": 0.4, "waterway_near_count": 0, "nearby_cliffs": []},
                "1": {"osm_match_ratio": 0.15, "off_osm_ratio": 0.85, "bailout_drivable_max_km": 2.0, "waterway_near_count": 1, "nearby_cliffs": []},
            },
        }
        web_closure = {
            "valid": True,
            "items": [],
            "segment_notes": {
                "s0": {"start_km": 0.0, "end_km": 5.0, "corroboration": "negative", "latest_year": "2026", "note": "冬季大雪封山且管控"},
            },
        }
        res_clean = evaluate_track(track, dem, osm, {"valid": False}, {"valid": False}, CANDIDATE_CONFIG)
        res_closed = evaluate_track(track, dem, osm, {"valid": False}, web_closure, CANDIDATE_CONFIG)
        self.assertEqual(res_clean["segments"][0]["route_hazard"]["score"], res_closed["segments"][0]["route_hazard"]["score"])
        self.assertEqual(res_clean["scores"]["primary_hazard_risk"], res_closed["scores"]["primary_hazard_risk"])
        self.assertEqual(len(res_closed["risk_zone_cards"][0]["seasonal_warnings"]), 1)
        self.assertTrue(any("封山/管控 Warning" in a for a in res_closed["hard_alerts"]))

    def test_real_traces_strong_positive_weak_negative(self):
        track = self._base_track()
        osm = {
            "valid": True,
            "summary": {"osm_is_sparse": False, "overall_osm_match_ratio": 0.5, "max_bailout_drivable_km": 2.0, "top_anchored_pois": []},
            "by_segment": {
                "0": {"osm_match_ratio": 0.45, "off_osm_ratio": 0.55, "bailout_drivable_max_km": 2.0, "waterway_near_count": 0, "nearby_cliffs": []},
                "1": {"osm_match_ratio": 0.45, "off_osm_ratio": 0.55, "bailout_drivable_max_km": 2.0, "waterway_near_count": 0, "nearby_cliffs": []},
            },
        }
        res_no_trace = evaluate_track(track, {"valid": False}, osm, {"valid": False}, {"valid": False}, CANDIDATE_CONFIG, osm_traces={"valid": False})
        traces_recent = {
            "valid": True,
            "summary": {"overall_trace_coverage_pct": 40.0, "matched_distinct_traces": 3, "matched_recent_3y_traces": 3, "latest_verified_year": 2025},
            "by_segment": {
                "0": {
                    "trace_coverage_ratio": 0.85, "trace_coverage_pct": 85.0, "distinct_trace_count": 3, "continuous_pass_count": 1,
                    "recent_3y_coverage_ratio": 0.85, "recent_3y_coverage_pct": 85.0, "recent_3y_trace_count": 3, "recent_3y_continuous_count": 1,
                    "latest_year": 2025, "has_anonymous_point_cloud": False,
                },
                "1": {
                    "trace_coverage_ratio": 0.0, "trace_coverage_pct": 0.0, "distinct_trace_count": 0, "continuous_pass_count": 0,
                    "recent_3y_coverage_ratio": 0.0, "recent_3y_coverage_pct": 0.0, "recent_3y_trace_count": 0, "recent_3y_continuous_count": 0,
                    "latest_year": None, "has_anonymous_point_cloud": False,
                },
            },
        }
        res_with_recent = evaluate_track(track, {"valid": False}, osm, {"valid": False}, {"valid": False}, CANDIDATE_CONFIG, osm_traces=traces_recent)
        self.assertEqual(res_no_trace["segments"][1]["route_hazard"]["score"], res_with_recent["segments"][1]["route_hazard"]["score"])
        self.assertLess(res_with_recent["segments"][0]["route_hazard"]["score"], res_no_trace["segments"][0]["route_hazard"]["score"])
        self.assertGreater(res_with_recent["segments"][0]["route_hazard"]["recent_trace_discount"], 1.0)

        # Single recent trace or undated anonymous cloud -> 0.0 discount
        traces_unqual = {
            "valid": True,
            "summary": {"overall_trace_coverage_pct": 80.0, "matched_distinct_traces": 5, "matched_recent_3y_traces": 1, "latest_verified_year": 2025},
            "by_segment": {
                "0": {
                    "trace_coverage_ratio": 0.90, "trace_coverage_pct": 90.0, "distinct_trace_count": 5, "continuous_pass_count": 2,
                    "recent_3y_coverage_ratio": 0.60, "recent_3y_coverage_pct": 60.0, "recent_3y_trace_count": 1, "recent_3y_continuous_count": 1,
                    "latest_year": 2025, "has_anonymous_point_cloud": False,
                },
                "1": {
                    "trace_coverage_ratio": 0.80, "trace_coverage_pct": 80.0, "distinct_trace_count": 0, "continuous_pass_count": 0,
                    "recent_3y_coverage_ratio": 0.0, "recent_3y_coverage_pct": 0.0, "recent_3y_trace_count": 0, "recent_3y_continuous_count": 0,
                    "latest_year": None, "has_anonymous_point_cloud": True,
                },
            },
        }
        res_unqual = evaluate_track(track, {"valid": False}, osm, {"valid": False}, {"valid": False}, CANDIDATE_CONFIG, osm_traces=traces_unqual)
        self.assertEqual(res_unqual["segments"][0]["route_hazard"]["recent_trace_discount"], 0.0)
        self.assertEqual(res_unqual["segments"][1]["route_hazard"]["recent_trace_discount"], 0.0)

    def test_real_three_gpx_tracks_parse_and_gain_consistency(self):
        tracks = [
            ("北京香山sn线.gpx", 16.0, 16.5, False),
            ("鹏越野-麻田岭-东甸子梁越野B队.gpx", 38.5, 39.5, False),
            ("伊犁哈萨克自治州徒步20260610094727.gpx", 55.0, 56.5, True),
        ]
        for fname, min_km, max_km, expect_ts in tracks:
            path = ROOT / "tests" / fname
            if not path.is_file():
                self.skipTest(f"{fname} not present")
            trk = parse_and_analyze_gpx(str(path), CANDIDATE_CONFIG)
            self.assertGreaterEqual(trk["summary"]["total_km"], min_km)
            self.assertLessEqual(trk["summary"]["total_km"], max_km)
            self.assertEqual(trk["provenance"]["has_trackpoint_timestamps"], expect_ts)
            seg_sum = sum(s["gain_smooth_m"] for s in trk["segments"])
            self.assertLess(abs(trk["summary"]["gain_smooth_m"] - seg_sum), 80)

        # Ensure route_engine.parse_route_xml also accepts the 15MB / 58k-point Ili GPX
        ili_path = ROOT / "tests" / "伊犁哈萨克自治州徒步20260610094727.gpx"
        if ili_path.is_file():
            name, pts = parse_route_xml(ili_path.read_text(encoding="utf-8"), ili_path.name)
            self.assertTrue(name.startswith("gpx:"))
            self.assertGreater(len(pts), 50_000)

    def test_http_api_open_geo_v7_job_and_miniapp_format(self):
        sample_gpx = (ROOT / "tests" / "fixtures" / "sample-route.gpx").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            mock_dem = {"valid": True, "summary": {"gpx_dem_ele_mae_m": 8.0, "gpx_dem_ele_bias_m": 1.0, "dem_cross_max_pct": 28.0}, "by_segment": {}}
            mock_osm = {"valid": True, "mirror_used": "mock", "summary": {"osm_is_sparse": False, "overall_osm_match_ratio": 0.9, "max_bailout_drivable_km": 0.5, "top_anchored_pois": []}, "by_segment": {}}
            mock_traces = {"valid": True, "summary": {"overall_trace_coverage_pct": 0.0, "matched_distinct_traces": 0, "matched_recent_3y_traces": 0, "overall_recent_3y_coverage_pct": 0.0, "latest_verified_year": None}, "by_segment": {}}
            mock_nom = {"valid": True, "anchors": [{"label": "起点", "km": 0.0, "name": "示例山口"}]}

            with (
                patch.object(app, "UPLOADS", tmp / "uploads"),
                patch.object(app, "REPORTS", tmp / "reports"),
                patch.object(app, "AUDIT", tmp / "audit"),
                patch.object(app, "GEO_CACHE_ROOT", tmp / "geo-cache"),
                patch("geo_risk.report_adapter.enrich_with_dem", return_value=mock_dem),
                patch("geo_risk.report_adapter.enrich_with_osm", return_value=mock_osm),
                patch("geo_risk.report_adapter.enrich_with_osm_traces", return_value=mock_traces),
                patch("geo_risk.report_adapter.enrich_with_nominatim", return_value=mock_nom),
            ):
                server = ThreadingHTTPServer(("127.0.0.1", 0), app.TrailRequestHandler)
                port = server.server_address[1]
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    req = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/analyze",
                        data=json.dumps({
                            "file_name": "sample-route.gpx",
                            "content": sample_gpx,
                            "model": "open-geo-v7",
                        }).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=10) as resp:
                        self.assertEqual(resp.status, 202)
                        job = json.loads(resp.read().decode("utf-8"))

                    report_id = None
                    for _ in range(50):
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/jobs/{job['job_id']}", timeout=10) as r:
                            status_obj = json.loads(r.read().decode("utf-8"))
                        if status_obj["status"] == "succeeded":
                            report_id = status_obj["report_id"]
                            break
                        self.assertNotEqual(status_obj["status"], "failed", status_obj)
                        time.sleep(0.05)
                    self.assertIsNotNone(report_id)

                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/reports/{report_id}", timeout=10) as r:
                        full_report = json.loads(r.read().decode("utf-8"))
                    self.assertEqual(full_report["integrity"]["status"], "passed")
                    self.assertEqual(full_report["geo_risk"]["config_id"], CANDIDATE_CONFIG.config_id)

                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/reports/{report_id}?format=miniapp", timeout=10) as r:
                        miniapp = json.loads(r.read().decode("utf-8"))
                    self.assertEqual(miniapp["engineVersion"], CANDIDATE_CONFIG.config_id)
                    self.assertTrue(len(miniapp["viewAZones"]) >= 1)
                    self.assertTrue(len(miniapp["profilePoints"]) >= 2)
                finally:
                    server.shutdown()
                    server.server_close()

    def test_compact_route_lossless_zero_drift_on_real_gpx_tracks(self):
        import xml.etree.ElementTree as ET
        from geo_risk.gpx_parser import (
            _extract_xml_route,
            compact_route_to_gpx,
            parse_and_analyze_compact_route,
        )

        for fname in (
            "伊犁哈萨克自治州徒步20260610094727.gpx",
            "北京香山sn线.gpx",
            "鹏越野-麻田岭-东甸子梁越野B队.gpx",
        ):
            fpath = ROOT / "tests" / fname
            if not fpath.is_file():
                continue
            orig = parse_and_analyze_gpx(str(fpath), CANDIDATE_CONFIG)
            creator, meta_time, track_name, track_type, wpts, raw_pts = _extract_xml_route(
                ET.parse(str(fpath)).getroot(), fname
            )
            # Build strictly lossless compact_route/1.0 (strip per-point time/extensions, dedup only exact consecutive duplicates)
            compact_pts = []
            for pt in raw_pts:
                item = [pt["lat"], pt["lon"], pt["ele"]]
                if compact_pts and compact_pts[-1] == item:
                    continue
                compact_pts.append(item)
            compact_payload = {
                "schema": "compact-route/1.0",
                "file_name": fname,
                "track_name": track_name,
                "track_type": track_type,
                "creator": creator,
                "metadata_time": meta_time,
                "provenance": dict(orig["provenance"]),
                "wpts": [[w["lat"], w["lon"], w["ele"], w["name"]] for w in wpts],
                "pts": compact_pts,
            }
            comp = parse_and_analyze_compact_route(compact_payload, CANDIDATE_CONFIG)
            for key in (
                "total_km",
                "gain_smooth_m",
                "loss_smooth_m",
                "forward_50m_max_pct",
                "forward_cliff_event_count",
            ):
                self.assertEqual(orig["summary"][key], comp["summary"][key], f"{fname} mismatch on {key}")
            for pkey in (
                "source_classification",
                "has_hr",
                "hr_avg",
                "hr_max",
                "days_spanned",
                "moving_hours",
                "waypoint_count",
            ):
                self.assertEqual(orig["provenance"][pkey], comp["provenance"][pkey], f"{fname} mismatch on {pkey}")

            # Ensure compact_route_to_gpx round-trip also yields identical geometry
            gpx_roundtrip = compact_route_to_gpx(compact_payload)
            rt = parse_and_analyze_route_content(gpx_roundtrip, fname, CANDIDATE_CONFIG)
            self.assertEqual(orig["summary"]["total_km"], rt["summary"]["total_km"])
            self.assertEqual(orig["summary"]["gain_smooth_m"], rt["summary"]["gain_smooth_m"])

    def test_http_api_compact_route_and_gzip_upload(self):
        import gzip
        import urllib.error

        sample_gpx = (ROOT / "tests" / "fixtures" / "sample-route.gpx").read_text(encoding="utf-8")
        orig = parse_and_analyze_route_content(sample_gpx, "sample-route.gpx", CANDIDATE_CONFIG)
        compact_payload = {
            "schema": "compact-route/1.0",
            "file_name": "sample-route.gpx",
            "track_name": orig["track_name"],
            "track_type": "gpx",
            "creator": orig["creator"],
            "metadata_time": None,
            "provenance": dict(orig["provenance"]),
            "wpts": [[w["lat"], w["lon"], w["ele"], w["name"]] for w in orig["waypoints"]],
            "pts": [
                [lat, lon, ele]
                for lat, lon, ele in zip(
                    orig["resampled"]["lats"],
                    orig["resampled"]["lons"],
                    orig["resampled"]["eles"],
                )
            ],
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            mock_dem = {"valid": True, "summary": {"gpx_dem_ele_mae_m": 8.0, "gpx_dem_ele_bias_m": 1.0, "dem_cross_max_pct": 28.0}, "by_segment": {}}
            mock_osm = {"valid": True, "mirror_used": "mock", "summary": {"osm_is_sparse": False, "overall_osm_match_ratio": 0.9, "max_bailout_drivable_km": 0.5, "top_anchored_pois": []}, "by_segment": {}}
            mock_traces = {"valid": True, "summary": {"overall_trace_coverage_pct": 0.0, "matched_distinct_traces": 0, "matched_recent_3y_traces": 0, "overall_recent_3y_coverage_pct": 0.0, "latest_verified_year": None}, "by_segment": {}}
            mock_nom = {"valid": True, "anchors": [{"label": "起点", "km": 0.0, "name": "示例山口"}]}

            with (
                patch.object(app, "UPLOADS", tmp / "uploads"),
                patch.object(app, "REPORTS", tmp / "reports"),
                patch.object(app, "AUDIT", tmp / "audit"),
                patch.object(app, "GEO_CACHE_ROOT", tmp / "geo-cache"),
                patch("geo_risk.report_adapter.enrich_with_dem", return_value=mock_dem),
                patch("geo_risk.report_adapter.enrich_with_osm", return_value=mock_osm),
                patch("geo_risk.report_adapter.enrich_with_osm_traces", return_value=mock_traces),
                patch("geo_risk.report_adapter.enrich_with_nominatim", return_value=mock_nom),
            ):
                server = ThreadingHTTPServer(("127.0.0.1", 0), app.TrailRequestHandler)
                port = server.server_address[1]
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    # 1. Gzip-compressed compact_route/1.0 upload succeeds & passes integrity
                    body_gz = gzip.compress(
                        json.dumps({
                            "file_name": "sample-route.gpx",
                            "compact_route": compact_payload,
                            "model": "open-geo-v7",
                        }).encode("utf-8")
                    )
                    req = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/analyze",
                        data=body_gz,
                        headers={
                            "Content-Type": "application/json",
                            "Content-Encoding": "gzip",
                        },
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=10) as resp:
                        self.assertEqual(resp.status, 202)
                        job = json.loads(resp.read().decode("utf-8"))

                    report_id = None
                    for _ in range(50):
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/jobs/{job['job_id']}", timeout=10) as r:
                            st = json.loads(r.read().decode("utf-8"))
                        if st["status"] == "succeeded":
                            report_id = st["report_id"]
                            break
                        self.assertNotEqual(st["status"], "failed", st)
                        time.sleep(0.05)
                    self.assertIsNotNone(report_id)
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/reports/{report_id}", timeout=10) as r:
                        full_report = json.loads(r.read().decode("utf-8"))
                    self.assertEqual(full_report["integrity"]["status"], "passed")

                    # 2. Invalid compact_route schema rejected synchronously with 400
                    bad_req = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/analyze",
                        data=json.dumps({
                            "file_name": "sample-route.gpx",
                            "compact_route": {"schema": "wrong/0.0", "pts": [[39.9, 116.1, 100]]},
                            "model": "open-geo-v7",
                        }).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with self.assertRaises(urllib.error.HTTPError) as ctx:
                        urllib.request.urlopen(bad_req, timeout=10)
                    self.assertEqual(ctx.exception.code, 400)

                    # 3. Unsupported Content-Encoding returns 415 so client can safely fall back
                    bad_enc_req = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/analyze",
                        data=b"not-br-data",
                        headers={
                            "Content-Type": "application/json",
                            "Content-Encoding": "br",
                        },
                        method="POST",
                    )
                    with self.assertRaises(urllib.error.HTTPError) as enc_ctx:
                        urllib.request.urlopen(bad_enc_req, timeout=10)
                    self.assertEqual(enc_ctx.exception.code, 415)
                finally:
                    server.shutdown()
                    server.server_close()

    def test_dem_cross_check_filters_fake_staircase_and_pause_glitches(self):
        track = self._base_track()
        # Simulate a fake 98% GPS pause jump on a gentle 17.7% DEM slope with 86% OSM match
        track["segments"][1]["forward_50m_max_pct"] = 98.0
        track["segments"][1]["forward_50m_max_vert_m"] = 49.0
        track["segments"][1]["grade_p95_pct"] = 25.0
        track["segments"][1]["grade_max_pct"] = 49.0
        track["segments"][1]["forward_cliff_events"] = [{
            "km": 7.4, "span_km": [7.35, 7.45], "span_m": 50, "ele_m": 5280.0,
            "forward_50m_grade_pct": 98.0, "vert_change_50m_m": -49.0,
            "direction": "前方陡降/断坎", "severity": "断崖/绝壁风险",
        }]
        dem = {
            "valid": True,
            "summary": {"gpx_dem_ele_mae_m": 12.0, "gpx_dem_ele_bias_m": 0.0, "dem_cross_p90_pct": 40.0, "dem_cross_max_pct": 60.0},
            "by_segment": {
                "0": {"dem_samples": 10, "dem_along_max_pct": 14.0, "dem_cross_p90_pct": 25.0, "dem_cross_max_pct": 35.0},
                "1": {"dem_samples": 10, "dem_along_max_pct": 17.7, "dem_cross_p90_pct": 45.0, "dem_cross_max_pct": 60.0},
            },
        }
        osm = {
            "valid": True,
            "summary": {"osm_is_sparse": True, "overall_osm_match_ratio": 0.9, "max_bailout_drivable_km": 4.9, "top_anchored_pois": []},
            "by_segment": {
                "0": {"osm_match_ratio": 0.95, "off_osm_ratio": 0.05, "bailout_drivable_max_km": 4.0, "waterway_near_count": 0, "nearby_cliffs": []},
                "1": {"osm_match_ratio": 0.86, "off_osm_ratio": 0.14, "bailout_drivable_max_km": 4.9, "waterway_near_count": 0, "nearby_cliffs": []},
            },
        }
        res = evaluate_track(track, dem, osm, {"valid": False}, {"valid": False}, CANDIDATE_CONFIG)
        seg1 = res["segments"][1]
        self.assertLessEqual(seg1["terrain"]["forward_50m_max_pct"], 40.0)
        self.assertEqual(seg1["terrain"]["forward_cliff_events"], [])
        self.assertFalse(seg1["terrain"]["has_forward_cliff"])
        self.assertIn(seg1["primary_badge"], ("🟢", "🟡"))

    def test_confirmed_osm_and_recent_l1_does_not_overrate_as_high_risk(self):
        track = self._base_track()
        dem = {
            "valid": True,
            "summary": {"gpx_dem_ele_mae_m": 11.0, "gpx_dem_ele_bias_m": 0.0, "dem_cross_p90_pct": 55.0, "dem_cross_max_pct": 90.0},
            "by_segment": {
                "0": {"dem_samples": 10, "dem_along_max_pct": 15.0, "dem_cross_p90_pct": 25.0, "dem_cross_max_pct": 30.0},
                "1": {"dem_samples": 10, "dem_along_max_pct": 26.0, "dem_cross_p90_pct": 65.0, "dem_cross_max_pct": 90.0},
            },
        }
        osm = {
            "valid": True,
            "summary": {"osm_is_sparse": False, "overall_osm_match_ratio": 0.95, "max_bailout_drivable_km": 0.9, "top_anchored_pois": []},
            "by_segment": {
                "0": {"osm_match_ratio": 0.98, "off_osm_ratio": 0.02, "bailout_drivable_max_km": 0.4, "waterway_near_count": 0, "nearby_cliffs": []},
                "1": {"osm_match_ratio": 0.92, "off_osm_ratio": 0.08, "bailout_drivable_max_km": 0.9, "waterway_near_count": 0, "nearby_cliffs": []},
            },
        }
        web_strong = {
            "valid": True,
            "items": [],
            "segment_notes": {
                "s1": {
                    "start_km": 5.0, "end_km": 10.0, "corroboration": "strong",
                    "latest_year": "2025", "record_fact": "2025年有多支队伍完整走通",
                }
            },
        }
        res_plain = evaluate_track(track, dem, osm, {"valid": False}, {"valid": False}, CANDIDATE_CONFIG)
        res_l1 = evaluate_track(track, dem, osm, {"valid": False}, web_strong, CANDIDATE_CONFIG)
        # Clear OSM path (>=75%) must not be mislabeled as 🔴 missing-path high risk even before L1
        self.assertNotIn(res_plain["segments"][1]["primary_badge"], ("🔴", "🔴🔴"))
        # Adding validated recent L1 strong evidence must meaningfully lower non-coupled hazard
        self.assertLess(res_l1["segments"][1]["route_hazard"]["score"], res_plain["segments"][1]["route_hazard"]["score"] - 0.8)
        self.assertIn(res_l1["segments"][1]["primary_badge"], ("🟢", "🟡"))

    def test_osm_outage_does_not_fabricate_coupled_danger_or_100pct_match(self):
        track = self._base_track()
        res = evaluate_track(track, {"valid": False}, {"valid": False}, {"valid": False}, {"valid": False}, CANDIDATE_CONFIG)
        self.assertEqual(res["scores"]["coupled_danger_segments"], 0)
        mini = build_miniapp_report(track, res)
        for z in mini["viewAZones"]:
            self.assertIsNone(z["osmMatchPct"])
            net_ev = next(e for e in z["evidence"] if e["category"] == "路网")
            self.assertIn("暂不可用", net_ev["summary"])
            self.assertNotIn("100%", net_ev["summary"])

    def test_evidence_severity_coherence_yellow_road_and_terrain_never_red(self):
        track = self._base_track()
        # Case A: clear OSM (91%) + moderate 56% steepness (no >=65% hard cliff) -> [路网]=direct, [路况]=partial
        track["segments"][0].update({
            "grade_p95_pct": 38.0,
            "grade_max_pct": 56.0,
            "forward_50m_max_pct": 56.0,
            "forward_50m_max_vert_m": 28.0,
            "forward_cliff_events": [{
                "km": 2.5, "span_km": [2.45, 2.55], "span_m": 100, "ele_m": 1400.0,
                "forward_50m_grade_pct": 56.0, "vert_change_50m_m": 28.0,
                "direction": "前方陡升/急坎", "severity": "前进极陡坡/急坎",
            }],
        })
        # Case B: partial OSM (48%) + moderate 55% steepness (no >=65% hard cliff) -> [路网]=partial, [路况]=partial
        track["segments"][1].update({
            "grade_p95_pct": 34.0,
            "grade_max_pct": 55.0,
            "forward_50m_max_pct": 55.0,
            "forward_50m_max_vert_m": 27.5,
            "forward_cliff_events": [{
                "km": 7.4, "span_km": [7.35, 7.45], "span_m": 100, "ele_m": 1900.0,
                "forward_50m_grade_pct": 55.0, "vert_change_50m_m": -27.5,
                "direction": "前方陡降/断坎", "severity": "前进极陡坡/急坎",
            }],
        })
        dem = {
            "valid": True,
            "summary": {"gpx_dem_ele_mae_m": 10.0, "gpx_dem_ele_bias_m": 0.0, "dem_cross_p90_pct": 50.0, "dem_cross_max_pct": 85.0},
            "by_segment": {
                "0": {"dem_samples": 10, "dem_along_max_pct": 28.0, "dem_cross_p90_pct": 55.0, "dem_cross_max_pct": 85.0},
                "1": {"dem_samples": 10, "dem_along_max_pct": 30.0, "dem_cross_p90_pct": 50.0, "dem_cross_max_pct": 80.0},
            },
        }
        osm = {
            "valid": True,
            "summary": {"osm_is_sparse": False, "overall_osm_match_ratio": 0.70, "max_bailout_drivable_km": 2.0, "top_anchored_pois": []},
            "by_segment": {
                "0": {"osm_match_ratio": 0.91, "off_osm_ratio": 0.09, "bailout_drivable_max_km": 1.2, "waterway_near_count": 0, "nearby_cliffs": [{"name": "七星崖", "km": 2.5}]},
                "1": {"osm_match_ratio": 0.48, "off_osm_ratio": 0.52, "bailout_drivable_max_km": 2.0, "waterway_near_count": 0, "nearby_cliffs": []},
            },
        }
        res = evaluate_track(track, dem, osm, {"valid": False}, {"valid": False}, CANDIDATE_CONFIG)
        for seg in res["segments"]:
            self.assertFalse(seg["terrain"]["has_hard_cliff"])
            self.assertLessEqual(seg["route_hazard"]["score"], 4.85)
            self.assertIn(seg["primary_badge"], ("🟢", "🟡"))

        # Case C: true >=65% hard cliff on clear OSM MUST still surface 🟠 (not capped)
        track_cliff = self._base_track()
        dem_cliff = {
            "valid": True,
            "summary": {"gpx_dem_ele_mae_m": 10.0, "gpx_dem_ele_bias_m": 0.0, "dem_cross_p90_pct": 40.0, "dem_cross_max_pct": 50.0},
            "by_segment": {
                "0": {"dem_samples": 10, "dem_along_max_pct": 18.0, "dem_cross_p90_pct": 20.0, "dem_cross_max_pct": 25.0},
                "1": {"dem_samples": 10, "dem_along_max_pct": 68.0, "dem_cross_p90_pct": 45.0, "dem_cross_max_pct": 55.0},
            },
        }
        osm_clear = {
            "valid": True,
            "summary": {"osm_is_sparse": False, "overall_osm_match_ratio": 0.95, "max_bailout_drivable_km": 1.0, "top_anchored_pois": []},
            "by_segment": {
                "0": {"osm_match_ratio": 0.98, "off_osm_ratio": 0.02, "bailout_drivable_max_km": 0.5, "waterway_near_count": 0, "nearby_cliffs": []},
                "1": {"osm_match_ratio": 0.92, "off_osm_ratio": 0.08, "bailout_drivable_max_km": 1.0, "waterway_near_count": 0, "nearby_cliffs": []},
            },
        }
        res_cliff = evaluate_track(track_cliff, dem_cliff, osm_clear, {"valid": False}, {"valid": False}, CANDIDATE_CONFIG)
        self.assertTrue(res_cliff["segments"][1]["terrain"]["has_hard_cliff"])
        self.assertEqual(res_cliff["segments"][1]["primary_badge"], "🟠")

    def test_compact_route_point_limit_supports_165k_and_rejects_over_500k(self):
        from geo_risk.gpx_parser import MAX_COMPACT_ROUTE_POINTS, _validate_compact_route

        self.assertEqual(MAX_COMPACT_ROUTE_POINTS, 500_000)
        pts_165k = [[30.0 + i * 1e-6, 96.0 + i * 1e-6, 3800.0] for i in range(165_032)]
        validated = _validate_compact_route({
            "schema": "compact-route/1.0",
            "file_name": "large-multi-day.kml",
            "track_name": "Large Track",
            "track_type": "kml",
            "pts": pts_165k,
        })
        self.assertEqual(len(validated[6]), 165_032)

        with self.assertRaises(ValueError):
            _validate_compact_route({
                "schema": "compact-route/1.0",
                "file_name": "too-many.kml",
                "pts": [[30.0, 96.0, 3800.0]] * (MAX_COMPACT_ROUTE_POINTS + 1),
            })

    def test_corridor_osm_tiling_splits_large_tracks_and_keeps_small_tracks_single(self):
        from geo_risk.geo_layers import _build_osm_corridor_bboxes

        small_track = {
            "summary": {"bbox": {"min_lat": 40.0, "max_lat": 40.08, "min_lon": 116.0, "max_lon": 116.09}},
            "resampled": {"lats": [40.0, 40.04, 40.08], "lons": [116.0, 116.05, 116.09]},
        }
        self.assertEqual(len(_build_osm_corridor_bboxes(small_track, 0.012)), 1)

        long_lats = [30.15 + i * 0.01 for i in range(30)]
        long_lons = [95.74 + i * 0.017 for i in range(30)]
        large_track = {
            "summary": {
                "bbox": {
                    "min_lat": min(long_lats),
                    "max_lat": max(long_lats),
                    "min_lon": min(long_lons),
                    "max_lon": max(long_lons),
                }
            },
            "resampled": {"lats": long_lats, "lons": long_lons},
        }
        tiles = _build_osm_corridor_bboxes(large_track, 0.012)
        self.assertGreaterEqual(len(tiles), 2)
        for s_lat, w_lon, n_lat, e_lon in tiles:
            self.assertLessEqual(n_lat - s_lat, 0.26)
            self.assertLessEqual(e_lon - w_lon, 0.26)

    def test_l1_recent_record_takes_priority_over_stale_osm_traces(self):
        from geo_risk.report_adapter import _build_zone_evidence_items

        zone = {
            "zone_id": 1,
            "badge": "🟡",
            "coupled_danger": False,
            "max_trace_discount": 0.0,
            "max_trace_distinct": 4,
            "trace_coverage_pct": 60.0,
            "max_recent_3y_distinct": 0,
            "recent_3y_coverage_pct": 0.0,
            "trace_latest_year": 2017,
            "has_anon_cloud": False,
            "web_record_facts": ["2025年两步路有多支队伍完整走通曲通C线"],
            "web_condition_facts": [],
            "web_strengths": ["strong"],
            "cliff_events": [],
            "osm_cliffs": [],
            "has_hard_cliff": False,
            "max_fwd_grade": 30.0,
            "min_osm_match": 0.65,
        }
        items = _build_zone_evidence_items(zone)
        rec = next(it for it in items if it["category"] == "记录")
        self.assertEqual(rec["type"], "direct")
        self.assertIn("两步路", rec["summary"])

    def test_coupled_extreme_distinct_from_single_red_in_miniapp_report(self):
        from geo_risk.report_adapter import _badge_to_tone, _zone_display_label

        self.assertEqual(_badge_to_tone("🔴🔴"), "extreme")
        self.assertEqual(_badge_to_tone("🔴"), "critical")
        self.assertNotEqual(_badge_to_tone("🔴🔴"), _badge_to_tone("🔴"))
        self.assertEqual(_zone_display_label("🔴🔴", coupled=True), "极高风险 · 无路断崖")
        self.assertEqual(_zone_display_label("🔴", coupled=False), "高风险")

        track = self._base_track()
        dem = {
            "valid": True,
            "summary": {"gpx_dem_ele_mae_m": 10.0, "gpx_dem_ele_bias_m": 0.0, "dem_cross_p90_pct": 30.0, "dem_cross_max_pct": 40.0},
            "by_segment": {
                "0": {"dem_samples": 10, "dem_along_max_pct": 18.0, "dem_cross_p90_pct": 20.0, "dem_cross_max_pct": 25.0},
                "1": {"dem_samples": 10, "dem_along_max_pct": 72.0, "dem_cross_p90_pct": 30.0, "dem_cross_max_pct": 35.0},
            },
        }
        osm = {
            "valid": True,
            "summary": {"osm_is_sparse": False, "overall_osm_match_ratio": 0.55, "max_bailout_drivable_km": 2.0, "top_anchored_pois": []},
            "by_segment": {
                "0": {"osm_match_ratio": 0.98, "off_osm_ratio": 0.02, "bailout_drivable_max_km": 0.4, "waterway_near_count": 0, "nearby_cliffs": []},
                "1": {"osm_match_ratio": 0.15, "off_osm_ratio": 0.85, "bailout_drivable_max_km": 2.0, "waterway_near_count": 1, "nearby_cliffs": []},
            },
        }
        res = evaluate_track(track, dem, osm, {"valid": False}, {"valid": False}, CANDIDATE_CONFIG)
        mini = build_miniapp_report(track, res)
        self.assertEqual(mini["overallTone"], "extreme")
        self.assertEqual(mini["overallLevel"], "极高风险")
        self.assertEqual(mini["overallBadge"], "🔴🔴")
        coupled_zone = mini["viewAZones"][1]
        self.assertEqual(coupled_zone["road"]["tone"], "extreme")
        self.assertEqual(coupled_zone["road"]["level"], "极高风险 · 无路断崖")
        self.assertIn("请勿贸然进入", coupled_zone["conclusion"])

    def test_osm_v06_map_conversion_and_400_subdivision(self):
        import io
        from geo_risk.geo_layers import _convert_osm_v06_elements, _fetch_osm_v06_map_elements

        raw = [
            {"type": "node", "id": 1, "lat": 44.21, "lon": 81.25},
            {"type": "node", "id": 2, "lat": 44.22, "lon": 81.26},
            {"type": "node", "id": 3, "lat": 44.215, "lon": 81.255, "tags": {"tourism": "camp_site", "name": "2730营地"}},
            {"type": "node", "id": 4, "lat": 44.216, "lon": 81.256, "tags": {"amenity": "bench"}},
            {"type": "way", "id": 10, "nodes": [1, 2], "tags": {"highway": "track", "name": "伊赛牧道"}},
            {"type": "way", "id": 11, "nodes": [1, 2], "tags": {"natural": "wood"}},
        ]
        converted = _convert_osm_v06_elements(raw)
        ways = [el for el in converted if el["type"] == "way"]
        pois = [el for el in converted if el["type"] == "node"]
        self.assertEqual(len(ways), 1)
        self.assertEqual(ways[0]["tags"]["highway"], "track")
        self.assertEqual(len(ways[0]["geometry"]), 2)
        self.assertEqual(len(pois), 1)
        self.assertEqual(pois[0]["tags"]["name"], "2730营地")

        # Simulate HTTP 400 (too many nodes) on parent bbox -> automatic subdivision into track-active quadrants
        calls = []

        class _FakeResp:
            def __init__(self, payload: dict):
                self._buf = json.dumps(payload).encode("utf-8")

            def read(self):
                return self._buf

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_urlopen(req, timeout=20):
            calls.append(req.full_url)
            if len(calls) == 1:
                raise urllib.error.HTTPError(req.full_url, 400, "Too many nodes", {}, io.BytesIO(b""))
            return _FakeResp({"elements": raw})

        with patch("geo_risk.geo_layers.urllib.request.urlopen", side_effect=fake_urlopen):
            els, mirror = _fetch_osm_v06_map_elements(
                44.20, 81.20, 44.30, 81.30,
                track_pts=[(44.21, 81.22)],
                pad=0.005,
            )
        self.assertIsNotNone(els)
        self.assertEqual(mirror, "api.openstreetmap.org/api/0.6/map")
        # 1 failed parent call + only 1 active quadrant (pruned 3 empty quadrants away from track)
        self.assertEqual(len(calls), 2)
        self.assertEqual(len([el for el in els if el["type"] == "way"]), 1)

    def test_static_and_legacy_web_evidence_surfaces_in_record_pill(self):
        from geo_risk.geo_layers import load_web_evidence

        # 1. Static 伊犁 JSON has explicit record_fact and surfaces in [记录]
        ili_ev = load_web_evidence(str(ROOT / "server" / "web_evidence"), "伊犁哈萨克自治州徒步20260610094727.gpx")
        self.assertTrue(ili_ev["valid"])
        for seg_note in ili_ev["segment_notes"].values():
            self.assertTrue(seg_note.get("record_fact"))

        # 2. Legacy note-only web_evidence (without record_fact) still populates web_record_fact via fallback
        track = self._base_track()
        legacy_web = {
            "valid": True,
            "items": [],
            "segment_notes": {
                "seg_a": {
                    "start_km": 0.0,
                    "end_km": 10.0,
                    "corroboration": "medium",
                    "latest_year": "2026",
                    "note": "伊赛牧道主廊道近期多人走通",
                }
            },
        }
        osm = {
            "valid": True,
            "summary": {"osm_is_sparse": False, "overall_osm_match_ratio": 0.85, "max_bailout_drivable_km": 1.0, "top_anchored_pois": []},
            "by_segment": {
                "0": {"osm_match_ratio": 0.9, "off_osm_ratio": 0.1, "bailout_drivable_max_km": 1.0, "waterway_near_count": 0, "nearby_cliffs": []},
                "1": {"osm_match_ratio": 0.8, "off_osm_ratio": 0.2, "bailout_drivable_max_km": 1.0, "waterway_near_count": 0, "nearby_cliffs": []},
            },
        }
        res = evaluate_track(track, {"valid": False}, osm, {"valid": False}, legacy_web, CANDIDATE_CONFIG)
        mini = build_miniapp_report(track, res)
        rec = next(it for it in mini["viewAZones"][0]["evidence"] if it["category"] == "记录")
        self.assertEqual(rec["type"], "direct")
        self.assertIn("伊赛牧道", rec["summary"])
        self.assertNotIn("暂无公开真人通行轨迹", rec["summary"])

        # 3. [路网] >=70% (e.g. 74%) -> direct (green); 65% -> partial (yellow)
        from geo_risk.report_adapter import _build_zone_evidence_items

        base_z = {
            "zone_id": 2,
            "badge": "🟢",
            "coupled_danger": False,
            "max_trace_discount": 0.0,
            "max_trace_distinct": 0,
            "trace_coverage_pct": 0.0,
            "max_recent_3y_distinct": 0,
            "recent_3y_coverage_pct": 0.0,
            "trace_latest_year": None,
            "has_anon_cloud": False,
            "web_record_facts": ["2025年两步路有多条全程走通记录"],
            "web_condition_facts": [],
            "web_strengths": ["medium"],
            "cliff_events": [],
            "osm_cliffs": [],
            "has_hard_cliff": False,
            "max_fwd_grade": 20.0,
        }
        items_74 = _build_zone_evidence_items({**base_z, "min_osm_match": 0.742})
        self.assertEqual(next(it for it in items_74 if it["category"] == "记录")["type"], "direct")
        self.assertEqual(next(it for it in items_74 if it["category"] == "路网")["type"], "direct")
        items_65 = _build_zone_evidence_items({**base_z, "min_osm_match": 0.65})
        self.assertEqual(next(it for it in items_65 if it["category"] == "路网")["type"], "partial")

        # 4. When OSM trace service is unavailable (vs queried 0 traces), wording must distinguish it
        items_unavail = _build_zone_evidence_items({
            **base_z,
            "web_record_facts": [],
            "web_strengths": [],
            "osm_traces_valid": False,
            "osm_traces_service_unavailable": True,
            "min_osm_match": 0.9,
        })
        rec_unavail = next(it for it in items_unavail if it["category"] == "记录")
        self.assertIn("暂不可用", rec_unavail["summary"])
        self.assertNotIn("暂无公开真人通行轨迹", rec_unavail["summary"])

        items_zero = _build_zone_evidence_items({
            **base_z,
            "web_record_facts": [],
            "web_strengths": [],
            "osm_traces_valid": True,
            "osm_traces_service_unavailable": False,
            "min_osm_match": 0.9,
        })
        rec_zero = next(it for it in items_zero if it["category"] == "记录")
        self.assertEqual(rec_zero["summary"], "暂无公开真人通行轨迹")

    def test_report_name_prioritizes_high_alignment_track_name_and_rejects_junk_or_contradiction(self):
        from geo_risk.report_adapter import resolve_report_display_name

        # 1. Real Beijing Sanfeng KML: track name matches POIs/anchors (even with Traditional chars) -> use track name!
        sanfeng_track = {
            "track_name": "导入的 KML 路线",
            "file_name": "三峰连穿_大觉寺—北尖—阳台山—妙峰山—涧沟村—大觉寺.kml",
            "summary": {"total_km": 21.73, "gain_smooth_m": 1841},
            "provenance": {"route_shape": "loop", "days_spanned": 1},
            "waypoints": [],
        }
        sanfeng_eval = {
            "nominatim_anchors": [
                {"name": "海淀區", "province": "北京市", "city": "北京市", "county": "海淀區", "village_or_road": "苏家坨镇"},
                {"name": "门头沟区", "province": "北京市", "city": "北京市", "county": "门头沟区", "village_or_road": "妙峰山镇"},
            ],
            "osm_summary": {
                "top_anchored_pois": [
                    {"name": "旸台山清水院藏经记碑", "kind": "attraction", "dist_m": 116},
                    {"name": "李子峪", "kind": "locality", "dist_m": 11},
                ]
            },
            "web_evidence": {},
        }
        name, ident, meta = resolve_report_display_name(sanfeng_track, sanfeng_eval)
        self.assertEqual(name, "三峰连穿_大觉寺—北尖—阳台山—妙峰山—涧沟村—大觉寺")
        self.assertEqual(ident, "海淀区 — 门头沟区")
        self.assertEqual(meta["chosen_source"], "file_name")
        self.assertGreaterEqual(meta["alignment_score"], 0.55)

        # 2. High-alignment track name beats L1 identified name when track name matches L1 + distance
        chaigu_track = {
            "track_name": "2025 柴古105 最终版",
            "file_name": "2025 柴古105 最终版.gpx",
            "summary": {"total_km": 104.2, "gain_smooth_m": 6200},
            "provenance": {"route_shape": "loop", "days_spanned": 2},
            "waypoints": [],
        }
        chaigu_eval = {
            "nominatim_anchors": [
                {"name": "临海市", "province": "浙江省", "city": "台州市", "county": "临海市", "village_or_road": "括苍镇"},
            ],
            "osm_summary": {"top_anchored_pois": []},
            "web_evidence": {"track_identified_name": "柴古唐斯括苍越野赛105K", "items": []},
        }
        name, ident, meta = resolve_report_display_name(chaigu_track, chaigu_eval)
        self.assertEqual(name, "2025 柴古105 最终版")
        self.assertEqual(ident, "柴古唐斯括苍越野赛105K")
        self.assertEqual(meta["chosen_source"], "track_name")

        # 3. Pure numeric filename -> rejected, falls back to simplified geo name
        num_track = {
            "track_name": "476222789641077039",
            "file_name": "476222789641077039.gpx",
            "summary": {"total_km": 25.37, "gain_smooth_m": 36},
            "provenance": {"route_shape": "loop", "days_spanned": 1},
            "waypoints": [],
        }
        num_eval = {
            "nominatim_anchors": [
                {"name": "朝陽區", "province": "北京市", "city": "北京市", "county": "朝陽區", "village_or_road": "麦子店街道"},
            ],
            "osm_summary": {"top_anchored_pois": []},
            "web_evidence": {},
        }
        name, _, meta = resolve_report_display_name(num_track, num_eval)
        self.assertEqual(name, "朝阳区")
        self.assertEqual(meta["chosen_source"], "geo_anchors")

        # 4. Device auto-export "<prefecture>徒步<timestamp>" -> rejected, falls back to enriched county + close POIs
        ganzi_track = {
            "track_name": "甘孜藏族自治州 徒步",
            "file_name": "甘孜藏族自治州徒步20260508094811.kml",
            "summary": {"total_km": 22.65, "gain_smooth_m": 1180},
            "provenance": {"route_shape": "point_to_point", "days_spanned": None},
            "waypoints": [],
        }
        ganzi_eval = {
            "nominatim_anchors": [
                {"name": "稻城县", "province": "四川省", "city": "甘孜藏族自治州", "county": "稻城县", "village_or_road": "稻城县"},
            ],
            "osm_summary": {
                "top_anchored_pois": [
                    {"name": "央迈勇", "kind": "peak", "dist_m": 2105},
                    {"name": "松多垭口", "kind": "saddle", "dist_m": 4},
                    {"name": "蛇湖營地", "kind": "camp_site", "dist_m": 9},
                ]
            },
            "web_evidence": {},
        }
        name, _, meta = resolve_report_display_name(ganzi_track, ganzi_eval)
        self.assertEqual(name, "稻城县 · 松多垭口 — 蛇湖营地")
        self.assertEqual(meta["chosen_source"], "geo_anchors")

        # 5. Geographic contradiction (mislabeled province) -> rejected
        wrong_geo_track = {
            "track_name": "西藏珠峰大本营穿越",
            "file_name": "西藏珠峰大本营穿越.gpx",
            "summary": {"total_km": 16.0, "gain_smooth_m": 900},
            "provenance": {"route_shape": "loop", "days_spanned": 1},
            "waypoints": [],
        }
        beijing_eval = {
            "nominatim_anchors": [
                {"name": "海淀区", "province": "北京市", "city": "北京市", "county": "海淀区", "village_or_road": "香山街道"},
            ],
            "osm_summary": {"top_anchored_pois": [{"name": "香山", "kind": "peak", "dist_m": 120}]},
            "web_evidence": {"track_identified_name": "北京香山SN线", "items": []},
        }
        name, _, meta = resolve_report_display_name(wrong_geo_track, beijing_eval)
        self.assertEqual(name, "北京香山SN线")
        self.assertIn("region_contradiction", meta["reason"])

        # 6. Explicit distance contradiction -> rejected
        wrong_dist_track = {
            "track_name": "北京香山100K挑战赛",
            "file_name": "北京香山100K挑战赛.gpx",
            "summary": {"total_km": 10.5, "gain_smooth_m": 600},
            "provenance": {"route_shape": "loop", "days_spanned": 1},
            "waypoints": [],
        }
        name, _, meta = resolve_report_display_name(wrong_dist_track, beijing_eval)
        self.assertEqual(name, "北京香山SN线")
        self.assertIn("distance_contradiction", meta["reason"])

    def test_report_name_preserves_single_char_variant_and_blocks_false_positive(self):
        from geo_risk.report_adapter import resolve_report_display_name

        # 1. Single-char variant without separators: 他念他翁盐巴线 vs L1 他念他翁盐登线 -> keep track name!
        tntw_track = {
            "track_name": "他念他翁盐巴线",
            "file_name": "他念他翁盐巴线.kml",
            "summary": {"total_km": 63.24, "gain_smooth_m": 4599},
            "provenance": {"route_shape": "point_to_point", "days_spanned": 4},
            "waypoints": [],
        }
        tntw_eval = {
            "nominatim_anchors": [
                {"name": "纳西民族乡", "province": "西藏自治区", "city": "昌都市", "county": "芒康县", "village_or_road": "纳西民族乡"},
                {"name": "碧土乡", "province": "西藏自治区", "city": "昌都市", "county": "左贡县", "village_or_road": "碧土乡"},
            ],
            "osm_summary": {"top_anchored_pois": [{"name": "晒盐场", "kind": "attraction", "dist_m": 465}]},
            "web_evidence": {
                "track_identified_name": "他念他翁盐登线",
                "items": [
                    {"title": "约伴 | 他念他翁盐登线(自驾+徒步) | 两步路活动约伴"},
                    {"title": "约伴 | 他念他翁重装穿越(拉扎线) | 两步路活动约伴"},
                ],
            },
        }
        name, ident, meta = resolve_report_display_name(tntw_track, tntw_eval)
        self.assertEqual(name, "他念他翁盐巴线")
        self.assertEqual(ident, "他念他翁盐登线")
        self.assertEqual(meta["chosen_source"], "track_name")
        self.assertGreaterEqual(meta["alignment_score"], 0.55)

        # 2. Even if L1 identified name is empty, distinctive 4-char core in L1 titles still aligns
        tntw_eval_titles_only = {
            **tntw_eval,
            "web_evidence": {"track_identified_name": None, "items": tntw_eval["web_evidence"]["items"]},
        }
        name2, _, meta2 = resolve_report_display_name(tntw_track, tntw_eval_titles_only)
        self.assertEqual(name2, "他念他翁盐巴线")
        self.assertEqual(meta2["chosen_source"], "track_name")

        # 3. Same iconic 2-char route core with different direction suffix: 乌孙古道反穿 vs 乌孙古道正穿
        wusun_track = {
            "track_name": "乌孙古道反穿",
            "file_name": "乌孙古道反穿.kml",
            "summary": {"total_km": 118.0, "gain_smooth_m": 4200},
            "provenance": {"route_shape": "point_to_point", "days_spanned": 6},
            "waypoints": [],
        }
        wusun_eval = {
            "nominatim_anchors": [
                {"name": "琼库什台村", "province": "新疆维吾尔自治区", "city": "伊犁哈萨克自治州", "county": "特克斯县", "village_or_road": "琼库什台村"},
            ],
            "osm_summary": {"top_anchored_pois": []},
            "web_evidence": {"track_identified_name": "乌孙古道正穿", "items": []},
        }
        name3, _, meta3 = resolve_report_display_name(wusun_track, wusun_eval)
        self.assertEqual(name3, "乌孙古道反穿")
        self.assertEqual(meta3["chosen_source"], "track_name")

        # 4. Guard against false positives: different trails sharing only generic suffix or province
        wrong_beijing = {
            "track_name": "北京凤凰岭大环线",
            "file_name": "北京凤凰岭大环线.gpx",
            "summary": {"total_km": 12.0, "gain_smooth_m": 700},
            "provenance": {"route_shape": "point_to_point", "days_spanned": None},
            "waypoints": [],
        }
        yangtaishan_eval = {
            "nominatim_anchors": [
                {"name": "苏家坨镇", "province": "北京市", "city": "北京市", "county": "海淀区", "village_or_road": "苏家坨镇"},
            ],
            "osm_summary": {"top_anchored_pois": [{"name": "阳台山", "kind": "peak", "dist_m": 100}]},
            "web_evidence": {"track_identified_name": "北京阳台山大环线", "items": []},
        }
        name4, _, meta4 = resolve_report_display_name(wrong_beijing, yangtaishan_eval)
        self.assertEqual(name4, "北京阳台山大环线")
        self.assertEqual(meta4["chosen_source"], "l1_identified")


if __name__ == "__main__":
    unittest.main()
