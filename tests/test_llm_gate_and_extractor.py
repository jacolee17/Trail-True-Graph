"""Unit tests for Gatekeeper, L2 fingerprint cache, Flash L1 extractor, 5-step validator, and redlines."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))

from geo_risk.config import CANDIDATE_CONFIG  # noqa: E402
from geo_risk.l1_extractor import (  # noqa: E402
    clean_source_snippet,
    extract_l1_evidence_with_flash,
    parse_and_validate_llm_output,
    prepare_sources,
)
from geo_risk.llm_gate import (  # noqa: E402
    compute_route_fingerprint,
    load_l2_cache,
    save_l2_cache,
    select_disputed_zones,
)
from geo_risk.scorer import _score_segment_trail, _synthesize_route_hazard  # noqa: E402


class TestLlmGateAndExtractor(unittest.TestCase):
    def test_xiangshan_like_track_skips_llm_completely(self) -> None:
        eval_res = {
            "risk_zone_cards": [
                {
                    "zone_id": 1,
                    "start_km": 0.0,
                    "end_km": 5.0,
                    "min_osm_match": 1.0,
                    "max_recent_3y_distinct": 2,
                    "max_trace_discount": 0.9,
                    "max_hazard": 3.49,
                    "coupled_danger": False,
                },
                {
                    "zone_id": 2,
                    "start_km": 5.0,
                    "end_km": 16.2,
                    "min_osm_match": 0.92,
                    "max_recent_3y_distinct": 0,
                    "max_trace_discount": 0.0,
                    "max_hazard": 2.8,
                    "coupled_danger": False,
                },
            ]
        }
        disputed = select_disputed_zones(eval_res)
        self.assertEqual(disputed, [])

    def test_gatekeeper_selects_sparse_and_high_hazard_and_caps_at_4(self) -> None:
        zones = []
        for idx in range(1, 7):
            zones.append({
                "zone_id": idx,
                "start_km": float((idx - 1) * 5),
                "end_km": float(idx * 5),
                "min_osm_match": 0.25 if idx == 6 else 0.45,
                "max_recent_3y_distinct": 0,
                "max_trace_discount": 0.0,
                "max_hazard": 8.6 if idx == 6 else 5.0 + idx * 0.2,
                "coupled_danger": idx == 6,
            })
        disputed = select_disputed_zones({"risk_zone_cards": zones}, max_zones=4)
        self.assertEqual(len(disputed), 4)
        self.assertEqual(disputed[0]["zone_id"], "zone-6")
        self.assertTrue(disputed[0]["coupled"])

    def test_invalid_json_returns_invalid(self) -> None:
        res = parse_and_validate_llm_output(
            "not valid json at all",
            allowed_zone_ids={"zone-1"},
            allowed_source_ids={"src_1"},
            current_year=2026,
        )
        self.assertFalse(res["valid"])
        self.assertEqual(res["reason"], "invalid_json")

    def test_fabricated_zone_and_missing_source_ids_are_blocked(self) -> None:
        raw = json.dumps({
            "route_name": "未知",
            "zones": [
                {
                    "zone_id": "zone-999",
                    "corroboration": "strong",
                    "latest_year": 2026,
                    "record_fact": "2026年有人走通",
                    "condition_fact": "土路清晰",
                    "source_ids": ["src_1"],
                },
                {
                    "zone_id": "zone-1",
                    "corroboration": "strong",
                    "latest_year": 2026,
                    "record_fact": "记录：2026年有人走通",
                    "condition_fact": "路况：建议携带登山杖防滑",
                    "source_ids": [],
                },
            ],
        }, ensure_ascii=False)
        res = parse_and_validate_llm_output(
            raw,
            allowed_zone_ids={"zone-1"},
            allowed_source_ids={"src_1"},
            current_year=2026,
        )
        self.assertTrue(res["valid"])
        self.assertIsNone(res["route_name"])
        self.assertNotIn("zone-999", res["zones"])
        self.assertEqual(res["zones"]["zone-1"]["corroboration"], "none")
        self.assertIsNone(res["zones"]["zone-1"]["record_fact"])
        self.assertIsNone(res["zones"]["zone-1"]["condition_fact"])

    def test_stale_year_capped_to_weak_and_forbidden_advice_filtered(self) -> None:
        raw = json.dumps({
            "route_name": "伊赛牧道",
            "zones": [
                {
                    "zone_id": "zone-1",
                    "corroboration": "strong",
                    "latest_year": 2021,
                    "record_fact": "记录：2021年有队伍穿越走通",
                    "condition_fact": "路况：风景绝美建议携带登山杖",
                    "source_ids": ["src_1"],
                },
                {
                    "zone_id": "zone-2",
                    "corroboration": "strong",
                    "latest_year": None,
                    "record_fact": "近期有公开记录走通",
                    "condition_fact": "碎石陡坡可通，无断崖阻断",
                    "source_ids": ["src_1"],
                },
            ],
        }, ensure_ascii=False)
        res = parse_and_validate_llm_output(
            raw,
            allowed_zone_ids={"zone-1", "zone-2"},
            allowed_source_ids={"src_1"},
            current_year=2026,
        )
        self.assertEqual(res["route_name"], "伊赛牧道")
        # 2021 < 2024 -> capped to weak
        self.assertEqual(res["zones"]["zone-1"]["corroboration"], "weak")
        self.assertEqual(res["zones"]["zone-1"]["record_fact"], "2021年有队伍穿越走通")
        # Forbidden words -> dropped
        self.assertIsNone(res["zones"]["zone-1"]["condition_fact"])
        # Missing year -> strong capped to medium
        self.assertEqual(res["zones"]["zone-2"]["corroboration"], "medium")
        self.assertEqual(res["zones"]["zone-2"]["condition_fact"], "碎石陡坡可通，无断崖阻断")

    def test_timeout_silently_falls_back(self) -> None:
        track = {"file_name": "test.gpx", "summary": {"total_km": 12.0, "gain_smooth_m": 800}}
        disputed = [{
            "zone_id": "zone-1",
            "start_km": 0.0,
            "end_km": 5.0,
            "min_osm_pct": 20.0,
            "recent_3y": 0,
            "max_fwd_grade": 55.0,
            "coupled": True,
            "gap_reason": "high_hazard_unverified",
            "anchor_title": "垭口",
        }]
        with patch("geo_risk.l1_extractor.call_ark_flash", return_value={"ok": False, "reason": "request_error:TimeoutError", "elapsed_s": 12.0}):
            res = extract_l1_evidence_with_flash(track, {}, {}, disputed)
        self.assertFalse(res["valid"])
        self.assertEqual(res["llm_meta"]["decision"], "llm_fallback")

    def test_coupled_danger_hard_redline_cannot_be_cleared_by_l1_alone(self) -> None:
        seg = {"waypoints": []}
        osm_seg = {
            "osm_match_ratio": 0.15,
            "off_osm_ratio": 0.85,
            "bailout_drivable_max_km": 6.0,
            "waterway_near_count": 0,
        }
        # Strong L1 web note tries to discount trail_risk by -1.2 (from ~6.8 to ~5.6 < 6.0)
        web_note = {"corroboration": "strong", "latest_year": "2026", "note": "2026年有人走通"}
        trail = _score_segment_trail(seg, osm_seg, False, web_note, CANDIDATE_CONFIG, trace_seg=None)
        terrain = {"score": 7.5, "has_forward_cliff": True}
        hz = _synthesize_route_hazard(trail, terrain, CANDIDATE_CONFIG)
        self.assertTrue(hz["coupled_danger"])
        self.assertGreaterEqual(hz["score"], 8.4)
        self.assertEqual(hz["badge"], "🔴🔴")

    def test_snippet_cleaning_and_l2_fingerprint_cache(self) -> None:
        long_text = "前导广告" * 40 + "2730营地至垭口碎石陡坡可通无断崖阻断" + "尾随攻略" * 40
        cleaned = clean_source_snippet(long_text, anchors=["2730营地"], max_chars=180)
        self.assertLessEqual(len(cleaned), 180)
        self.assertIn("2730营地", cleaned)

        prepared = prepare_sources(
            [{"title": "测试2025年7月", "content": long_text}],
            anchors=["2730营地"],
            max_sources=5,
        )
        self.assertEqual(len(prepared), 1)
        self.assertEqual(prepared[0]["date"], "2025-07")

        track_a = {
            "summary": {"total_km": 38.9},
            "resampled": {"lats": [40.1, 40.15, 40.2, 40.25, 40.3], "lons": [114.5, 114.55, 114.6, 114.65, 114.7]},
        }
        fp = compute_route_fingerprint(track_a)
        with tempfile.TemporaryDirectory() as tmp:
            save_l2_cache(tmp, fp, {"valid": True, "track_identified_name": "测试线"})
            hit = load_l2_cache(tmp, fp)
            self.assertIsNotNone(hit)
            self.assertEqual(hit["track_identified_name"], "测试线")

    def test_anti_extrapolation_caps_strong_without_zone_anchor(self) -> None:
        raw = json.dumps({
            "route_name": "麻田岭穿越",
            "sources": [
                {
                    "id": "src_1",
                    "date": "2026-09",
                    "title": "青崖子—东甸子梁—安全沟梁19公里穿越",
                    "snippet": "经典19公里草甸主线走通，路况良好。",
                }
            ],
            "zones": [
                {
                    "zone_id": "zone-3",
                    "corroboration": "strong",
                    "latest_year": 2026,
                    "record_fact": "2026年有队伍经东甸子梁走通",
                    "condition_fact": "草甸主线路况良好",
                    "source_ids": ["src_1"],
                }
            ],
        }, ensure_ascii=False)
        res = parse_and_validate_llm_output(
            raw,
            allowed_zone_ids={"zone-3"},
            allowed_source_ids=None,
            current_year=2026,
            zone_anchors_map={"zone-3": ["大台子村", "曹庄子村"]},
        )
        self.assertTrue(res["valid"])
        # Source does not mention 大台子村 or 曹庄子村 -> strong must be capped to medium
        self.assertEqual(res["zones"]["zone-3"]["corroboration"], "medium")

    def test_build_extractor_input_reads_geo_layers_anchor_schema(self) -> None:
        from geo_risk.l1_extractor import build_extractor_input

        track = {"file_name": "念青东曲通C.kml", "summary": {"total_km": 125.7, "gain_smooth_m": 4647}}
        nom = {
            "valid": True,
            "anchors": [
                {"label": "起点", "km": 0.0, "province": "西藏自治区", "city": "林芝市", "county": "波密县", "name": "玉普乡"},
            ],
        }
        osm = {
            "valid": True,
            "summary": {
                "top_anchored_pois": [
                    {"name": "巴拉拉垭口", "kind": "saddle", "km": 21.15},
                    {"name": "松拉垭口", "kind": "saddle", "km": 96.4},
                ]
            },
        }
        payload = build_extractor_input(track, nom, osm, [])
        skeleton = payload["route_skeleton"]
        self.assertIn("西藏自治区", skeleton["region"])
        self.assertIn("波密县", skeleton["region"])
        self.assertIn("巴拉拉垭口", skeleton["osm_anchors"])
        self.assertIn("松拉垭口", skeleton["osm_anchors"])


if __name__ == "__main__":
    unittest.main()
