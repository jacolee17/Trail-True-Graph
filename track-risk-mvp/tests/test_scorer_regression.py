"""Focused regression tests for Track Risk MVP v3 (forward cliff focus, dual-core hazard, segmented cards)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import CANDIDATE_CONFIG
from gpx_parser import parse_and_analyze_gpx
from scorer import evaluate_track


class TestTrackRiskRegression(unittest.TestCase):
    def _base_track(self):
        return {
            "file_name": "synthetic.gpx",
            "summary": {
                "total_km": 10.0,
                "gain_smooth_m": 900,
                "loss_smooth_m": 900,
                "ele_min_m": 1200.0,
                "ele_max_m": 2100.0,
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
                "median_point_spacing_m": 10.0,
            },
            "waypoints": [],
            "segments": [
                {
                    "seg_idx": 0, "label": "0–5 km", "start_km": 0.0, "end_km": 5.0, "length_km": 5.0,
                    "ele_min_m": 1200, "ele_max_m": 1500, "gain_smooth_m": 300, "loss_smooth_m": 100,
                    "grade_p95_pct": 14.0, "grade_max_pct": 20.0,
                    "forward_50m_max_pct": 22.0, "forward_50m_max_vert_m": 11.0,
                    "forward_cliff_events": [], "waypoints": [],
                },
                {
                    "seg_idx": 1, "label": "5–10 km", "start_km": 5.0, "end_km": 10.0, "length_km": 5.0,
                    "ele_min_m": 1500, "ele_max_m": 2100, "gain_smooth_m": 600, "loss_smooth_m": 200,
                    "grade_p95_pct": 42.0, "grade_max_pct": 65.0,
                    "forward_50m_max_pct": 78.0, "forward_50m_max_vert_m": 39.0,
                    "forward_cliff_events": [{
                        "km": 7.4, "span_km": [7.35, 7.45], "span_m": 100, "ele_m": 1900.0,
                        "forward_50m_grade_pct": 78.0, "vert_change_50m_m": -39.0,
                        "direction": "前方陡降/断坎", "severity": "断崖/绝壁风险",
                    }],
                    "waypoints": [],
                },
            ],
        }

    def test_forward_cliff_dominates_over_lateral_dem_cross_slope(self):
        track = self._base_track()
        # Segment 0 has HUGE lateral cross-slope (110%) on a mapped trail, but flat forward (22%).
        # Segment 1 has a TRUE forward 50m cliff (78%) off-trail with moderate cross-slope (35%).
        dem = {
            "valid": True,
            "summary": {"gpx_dem_ele_mae_m": 10.0, "gpx_dem_ele_bias_m": 2.0, "dem_cross_p90_pct": 60.0, "dem_cross_max_pct": 110.0},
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

        # Lateral cliff on a gentle mapped road must stay LOW terrain (< 4.0) and SAFE zone!
        self.assertLess(seg0["terrain"]["score"], 4.0)
        self.assertEqual(seg0["primary_badge"], "🟢")
        # Forward cliff off-trail must trigger coupled 🔴🔴 danger & high route_hazard!
        self.assertTrue(seg1["terrain"]["has_forward_cliff"])
        self.assertGreater(seg1["terrain"]["score"], 8.0)
        self.assertTrue(seg1["coupled_danger"])
        self.assertGreaterEqual(seg1["route_hazard"]["score"], 8.4)
        # Verify View A primary risk is strictly Route Hazard (decoupled from physical)
        self.assertEqual(seg0["primary_risk_score"], seg0["route_hazard"]["score"])
        self.assertEqual(seg1["primary_risk_score"], seg1["route_hazard"]["score"])
        # Verify relative physical triangle indicators are present & sum effort shares to ~100%
        share_sum = sum(z["relative_physical"]["effort_share_pct"] for z in res["risk_zone_cards"])
        self.assertAlmostEqual(share_sum, 100.0, delta=0.5)
        self.assertIn(seg1["relative_physical"]["emoji"], ("🔺", "⚠️", "🔼", "🔽"))
        # Higher-climb seg1 must have strictly higher relative ratio than seg0
        self.assertGreater(seg1["relative_physical"]["ratio"], seg0["relative_physical"]["ratio"])
        # Dual segmented views generated cleanly: 2 distinct risk zones + 2 five-km cards
        self.assertEqual(len(res["risk_zone_cards"]), 2)
        self.assertEqual(len(res["km5_cards"]), 2)
        self.assertIn("L1弱旁证", seg1["trail"]["evidence_level"])
        # Ensure high-risk zones never fall through to '安全顺行' headline
        for z in res["risk_zone_cards"]:
            if z["badge"] in ("🔴", "🔴🔴"):
                self.assertNotIn("安全顺行", z["headline"])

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
        web_none = {"valid": False}
        web_closure = {
            "valid": True,
            "items": [],
            "segment_notes": {
                "s0": {"start_km": 0.0, "end_km": 5.0, "corroboration": "negative", "latest_year": "2026", "note": "冬季大雪封山且管控"},
            },
        }
        res_clean = evaluate_track(track, dem, osm, {"valid": False}, web_none, CANDIDATE_CONFIG)
        res_closed = evaluate_track(track, dem, osm, {"valid": False}, web_closure, CANDIDATE_CONFIG)
        # Seasonal/closure note MUST NOT alter terrain, trail, or primary route_hazard score at all!
        self.assertEqual(res_clean["segments"][0]["terrain"]["score"], res_closed["segments"][0]["terrain"]["score"])
        self.assertEqual(res_clean["segments"][0]["trail"]["score"], res_closed["segments"][0]["trail"]["score"])
        self.assertEqual(res_clean["segments"][0]["route_hazard"]["score"], res_closed["segments"][0]["route_hazard"]["score"])
        self.assertEqual(res_clean["scores"]["primary_hazard_risk"], res_closed["scores"]["primary_hazard_risk"])
        # Yet it MUST appear cleanly in both zone-level seasonal_warnings and track-level hard_alerts!
        self.assertTrue(len(res_closed["risk_zone_cards"][0]["seasonal_warnings"]) == 1)
        self.assertTrue(any("封山/管控 Warning" in a for a in res_closed["hard_alerts"]))

    def test_real_traces_strong_positive_weak_negative(self):
        track = self._base_track()
        dem = {"valid": False}
        osm = {
            "valid": True,
            "summary": {"osm_is_sparse": False, "overall_osm_match_ratio": 0.5, "max_bailout_drivable_km": 2.0, "top_anchored_pois": []},
            "by_segment": {
                "0": {"osm_match_ratio": 0.45, "off_osm_ratio": 0.55, "bailout_drivable_max_km": 2.0, "waterway_near_count": 0, "nearby_cliffs": []},
                "1": {"osm_match_ratio": 0.45, "off_osm_ratio": 0.55, "bailout_drivable_max_km": 2.0, "waterway_near_count": 0, "nearby_cliffs": []},
            },
        }
        res_no_trace = evaluate_track(track, dem, osm, {"valid": False}, {"valid": False}, CANDIDATE_CONFIG, osm_traces={"valid": False})

        # Case A: >=2 recent (<=3y) overlapping traces on seg0 -> lowers hazard;
        # Case B: 0% traces on seg1 -> 0.0 penalty (weak negative)
        traces_recent_multi = {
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
        res_with_recent = evaluate_track(track, dem, osm, {"valid": False}, {"valid": False}, CANDIDATE_CONFIG, osm_traces=traces_recent_multi)
        self.assertEqual(res_no_trace["segments"][1]["route_hazard"]["score"], res_with_recent["segments"][1]["route_hazard"]["score"])
        self.assertLess(res_with_recent["segments"][0]["route_hazard"]["score"], res_no_trace["segments"][0]["route_hazard"]["score"])
        self.assertGreater(res_with_recent["segments"][0]["route_hazard"]["recent_trace_discount"], 1.0)
        self.assertIn("L3-近3年真人实证", res_with_recent["segments"][0]["trail"]["evidence_level"])

        # Case C: Old (>3y) or single recent or undated anonymous traces MUST give EXACTLY 0.0 discount!
        traces_unqualified = {
            "valid": True,
            "summary": {"overall_trace_coverage_pct": 80.0, "matched_distinct_traces": 5, "matched_recent_3y_traces": 1, "latest_verified_year": 2025},
            "by_segment": {
                # Only 1 recent track (needs >=2) + 4 old tracks
                "0": {
                    "trace_coverage_ratio": 0.90, "trace_coverage_pct": 90.0, "distinct_trace_count": 5, "continuous_pass_count": 2,
                    "recent_3y_coverage_ratio": 0.60, "recent_3y_coverage_pct": 60.0, "recent_3y_trace_count": 1, "recent_3y_continuous_count": 1,
                    "latest_year": 2025, "has_anonymous_point_cloud": False,
                },
                # Undated anonymous point cloud only (cannot verify <=3y)
                "1": {
                    "trace_coverage_ratio": 0.80, "trace_coverage_pct": 80.0, "distinct_trace_count": 0, "continuous_pass_count": 0,
                    "recent_3y_coverage_ratio": 0.0, "recent_3y_coverage_pct": 0.0, "recent_3y_trace_count": 0, "recent_3y_continuous_count": 0,
                    "latest_year": None, "has_anonymous_point_cloud": True,
                },
            },
        }
        res_unqual = evaluate_track(track, dem, osm, {"valid": False}, {"valid": False}, CANDIDATE_CONFIG, osm_traces=traces_unqualified)
        self.assertEqual(res_unqual["segments"][0]["route_hazard"]["recent_trace_discount"], 0.0)
        self.assertEqual(res_unqual["segments"][0]["route_hazard"]["score"], res_no_trace["segments"][0]["route_hazard"]["score"])
        self.assertEqual(res_unqual["segments"][1]["route_hazard"]["recent_trace_discount"], 0.0)
        self.assertEqual(res_unqual["segments"][1]["route_hazard"]["score"], res_no_trace["segments"][1]["route_hazard"]["score"])

    def test_real_gpx_segment_gain_consistency(self):
        path = "/Users/jaco/Downloads/鹏越野-麻田岭-东甸子梁越野B队.gpx"
        if not os.path.exists(path):
            self.skipTest("Sample GPX not present")
        trk = parse_and_analyze_gpx(path, CANDIDATE_CONFIG)
        seg_sum = sum(s["gain_smooth_m"] for s in trk["segments"])
        self.assertLess(abs(trk["summary"]["gain_smooth_m"] - seg_sum), 80)


if __name__ == "__main__":
    unittest.main()
