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
    convert_validated_to_web_evidence,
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
from geo_risk.report_adapter import _build_zone_evidence_items  # noqa: E402
from geo_risk.scorer import _score_segment_trail, _synthesize_route_hazard, evaluate_track  # noqa: E402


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
        self.assertEqual(skeleton["start_anchor"], "玉普乡")
        self.assertIn("巴拉拉垭口", skeleton["osm_anchors"])
        self.assertIn("松拉垭口", skeleton["osm_anchors"])

    def test_build_extractor_input_preserves_start_and_end_anchors_with_many_pois(self) -> None:
        from geo_risk.l1_extractor import build_extractor_input

        track = {"file_name": "念青东曲通C.kml", "summary": {"total_km": 125.7, "gain_smooth_m": 4647}}
        nom = {
            "valid": True,
            "anchors": [
                {"label": "起点", "km": 0.0, "province": "西藏自治区", "city": "波密县", "name": "倾多镇"},
                {"label": "50%", "km": 62.8, "province": "西藏自治区", "city": "洛隆县", "name": "腊久乡"},
                {"label": "终点", "km": 125.7, "province": "西藏自治区", "city": "波密县", "name": "多吉乡"},
            ],
        }
        osm = {
            "valid": True,
            "summary": {
                "top_anchored_pois": [
                    {"name": f"小村{i}", "kind": "hamlet", "km": float(i * 5)} for i in range(1, 10)
                ] + [
                    {"name": "巴拉拉垭口", "kind": "saddle", "km": 21.15},
                    {"name": "松拉垭口", "kind": "saddle", "km": 96.4},
                ]
            },
        }
        payload = build_extractor_input(track, nom, osm, [])
        skeleton = payload["route_skeleton"]
        self.assertEqual(skeleton["start_anchor"], "倾多镇")
        self.assertEqual(skeleton["end_anchor"], "多吉乡")
        self.assertIn("倾多镇", skeleton["osm_anchors"])
        self.assertIn("多吉乡", skeleton["osm_anchors"])
        self.assertIn("巴拉拉垭口", skeleton["osm_anchors"])
        self.assertIn("松拉垭口", skeleton["osm_anchors"])

    def test_route_traversal_full_route_2bulu_validation_and_propagation(self) -> None:
        from geo_risk.l1_extractor import convert_validated_to_web_evidence
        from geo_risk.scorer import evaluate_track

        raw = json.dumps({
            "route_name": "念青东曲通C",
            "sources": [
                {
                    "id": "src_1",
                    "date": "2025-11",
                    "title": "念青东-曲通C徒步游记 - 两步路",
                    "url": "https://www.2bulu.com/community/gotohuatinfo.htm?id=demo",
                    "snippet": "倾多镇至多吉乡全程130公里，2025年10月完整走通。",
                },
                {
                    "id": "src_2",
                    "date": "2026-03",
                    "title": "某地森林防火封山通告",
                    "snippet": "局部路段临时封山管控。",
                },
            ],
            "route_traversal": {
                "corroboration": "strong",  # Must be capped at medium for route-level
                "latest_year": 2025,
                "matched_distance_km": 130,
                "record_fact": "2025年两步路有多条全程穿越轨迹与游记",
                "condition_fact": "高海拔牧道与垭口路线，近期多人走通",
                "source_ids": ["src_1"],
            },
            "zones": [
                {
                    "zone_id": "zone-1",
                    "corroboration": "none",
                    "latest_year": None,
                    "record_fact": None,
                    "condition_fact": None,
                    "source_ids": [],
                },
                {
                    "zone_id": "zone-2",
                    "corroboration": "none",
                    "latest_year": 2026,
                    "record_fact": None,
                    "condition_fact": "2026年3月局部路段临时封山管控",
                    "source_ids": ["src_2"],
                },
            ],
        }, ensure_ascii=False)
        validated = parse_and_validate_llm_output(
            raw,
            allowed_zone_ids={"zone-1", "zone-2"},
            allowed_source_ids=None,
            current_year=2026,
            route_distance_km=125.7,
        )
        self.assertTrue(validated["valid"])
        rt = validated["route_traversal"]
        self.assertIsNotNone(rt)
        self.assertEqual(rt["corroboration"], "medium")
        self.assertEqual(rt["latest_year"], 2025)
        self.assertEqual(rt["record_fact"], "2025年两步路有多条全程穿越轨迹与游记")

        disputed = [
            {"zone_id": "zone-1", "start_km": 0.0, "end_km": 2.5},
            {"zone_id": "zone-2", "start_km": 2.5, "end_km": 5.0},
        ]
        web_ev = convert_validated_to_web_evidence(validated, disputed, validated["sources"], {"decision": "llm_extracted"})

        # Build a minimal 4-segment track:
        # seg 0 -> zone-1 none, seg 1 -> zone-2 closure, seg 2 -> uncovered, seg 3 -> coupled_danger redline
        def _seg(idx: int, s_km: float, e_km: float, *, cliff: bool = False) -> dict:
            return {
                "seg_idx": idx,
                "label": f"{s_km}–{e_km} km",
                "start_km": s_km,
                "end_km": e_km,
                "length_km": e_km - s_km,
                "gain_smooth_m": 120.0,
                "loss_smooth_m": 80.0,
                "grade_p95_pct": 42.0 if cliff else 12.0,
                "grade_max_pct": 80.0 if cliff else 18.0,
                "steep_pct_ge35": 20.0 if cliff else 0.0,
                "forward_50m_max_pct": 80.0 if cliff else 18.0,
                "forward_50m_max_vert_m": 40.0 if cliff else 9.0,
                "forward_50m_p95_pct": 42.0 if cliff else 12.0,
                "forward_cliff_events": (
                    [{
                        "km": s_km + 1.0,
                        "direction": "急升",
                        "forward_50m_grade_pct": 80.0,
                        "vert_change_50m_m": 40.0,
                        "severity": "断崖/绝壁风险",
                    }]
                    if cliff
                    else []
                ),
                "steep_50m_pct_ge35": 20.0 if cliff else 0.0,
                "ele_start_m": 3800.0,
                "ele_end_m": 3840.0,
                "ele_max_m": 3900.0,
                "ele_min_m": 3780.0,
                "waypoints": [],
            }

        track = {
            "file_name": "念青东曲通C.kml",
            "summary": {
                "total_km": 10.0,
                "gain_smooth_m": 480.0,
                "loss_smooth_m": 320.0,
                "ele_max_m": 3900.0,
                "ele_min_m": 3780.0,
                "forward_50m_max_pct": 80.0,
                "forward_cliff_event_count": 1,
            },
            "provenance": {"has_trackpoint_timestamps": False, "waypoint_count": 0, "jump_anomalies": []},
            "segments": [
                _seg(0, 0.0, 2.5),
                _seg(1, 2.5, 5.0),
                _seg(2, 5.0, 7.5),
                _seg(3, 7.5, 10.0, cliff=True),
            ],
        }
        osm = {
            "valid": True,
            "summary": {"osm_is_sparse": False, "top_anchored_pois": []},
            "by_segment": {
                0: {"osm_match_ratio": 0.2, "off_osm_ratio": 0.8, "bailout_drivable_max_km": 8.0, "waterway_near_count": 0, "osm_cliffs": []},
                1: {"osm_match_ratio": 0.2, "off_osm_ratio": 0.8, "bailout_drivable_max_km": 8.0, "waterway_near_count": 0, "osm_cliffs": []},
                2: {"osm_match_ratio": 0.7, "off_osm_ratio": 0.3, "bailout_drivable_max_km": 4.0, "waterway_near_count": 0, "osm_cliffs": []},
                3: {"osm_match_ratio": 0.1, "off_osm_ratio": 0.9, "bailout_drivable_max_km": 8.0, "waterway_near_count": 0, "osm_cliffs": []},
            },
        }
        ev = evaluate_track(track, {"valid": False}, osm, {"valid": False}, web_ev, CANDIDATE_CONFIG)
        # Seg 0 (zone-1 none) and Seg 2 (uncovered) inherit route_traversal medium record
        self.assertEqual(ev["segments"][0]["trail"]["web_strength"], "medium")
        self.assertIn("两步路", ev["segments"][0]["trail"]["web_record_fact"])
        self.assertEqual(ev["segments"][2]["trail"]["web_strength"], "medium")
        self.assertIn("两步路", ev["segments"][2]["trail"]["web_record_fact"])
        # Seg 1 (zone-2 closure warning) preserves its closure condition_fact without being overwritten
        self.assertEqual(ev["segments"][1]["trail"]["web_strength"], "none")
        self.assertIn("封山管控", ev["segments"][1]["trail"]["web_condition_fact"])
        # Seg 3 (unmapped hard cliff) MUST retain coupled_danger 🔴🔴 hard redline even with route_traversal
        self.assertTrue(ev["segments"][3]["coupled_danger"])
        self.assertEqual(ev["segments"][3]["primary_badge"], "🔴🔴")

    def test_route_traversal_mileage_anti_extrapolation_rejects_short_loop(self) -> None:
        for matched_dist in (19, None):
            raw = json.dumps({
                "route_name": "麻田岭穿越",
                "sources": [
                    {
                        "id": "src_1",
                        "date": "2026-09",
                        "title": "青崖子—东甸子梁19公里穿越",
                        "snippet": "经典19公里草甸主线走通，路况良好。",
                    }
                ],
                "route_traversal": {
                    "corroboration": "medium",
                    "latest_year": 2026,
                    "matched_distance_km": matched_dist,
                    "record_fact": "2026年有多条走通轨迹",
                    "condition_fact": "草甸路况良好",
                    "source_ids": ["src_1"],
                },
                "zones": [],
            }, ensure_ascii=False)
            res = parse_and_validate_llm_output(
                raw,
                allowed_zone_ids=set(),
                allowed_source_ids=None,
                current_year=2026,
                route_distance_km=38.9,
            )
            self.assertTrue(res["valid"])
            self.assertEqual(res["route_traversal"]["corroboration"], "weak")

    def test_l2_cache_version_v2_ignores_stale_unversioned_files(self) -> None:
        from geo_risk.llm_gate import L1_CACHE_VERSION

        with tempfile.TemporaryDirectory() as tmp:
            fp = "abc1234567890abcdef12345"
            legacy_dir = Path(tmp) / "l2-llm-cache"
            legacy_dir.mkdir(parents=True, exist_ok=True)
            (legacy_dir / f"{fp}.json").write_text(
                json.dumps({"_cached_at": 9999999999, "payload": {"valid": True, "track_identified_name": "旧缓存"}}),
                encoding="utf-8",
            )
            # Legacy unversioned file must NOT be returned
            self.assertIsNone(load_l2_cache(tmp, fp))
            saved = save_l2_cache(tmp, fp, {"valid": True, "track_identified_name": "新版v2"})
            self.assertIsNotNone(saved)
            self.assertTrue(saved.name.startswith(f"{L1_CACHE_VERSION}_"))
            hit = load_l2_cache(tmp, fp)
            self.assertEqual(hit["track_identified_name"], "新版v2")

    def test_route_traversal_condition_fact_never_leaks_to_segment_road_condition(self) -> None:
        from geo_risk.report_adapter import _build_zone_evidence_items

        # 1. LLM puts whole-route summary in route_traversal AND mistakenly repeats it in zone-2
        raw = json.dumps({
            "route_name": "外伊犁西天山横穿",
            "sources": [
                {
                    "id": "src_1",
                    "date": "2026-07",
                    "title": "外伊犁西天山横穿5天56公里实录",
                    "snippet": "5天全程56.55公里，4个垭口翻越，乱石流沙坡，末段接国家公园公路，大阿拉木图湖输水管道步道可走。",
                }
            ],
            "route_traversal": {
                "corroboration": "medium",
                "latest_year": 2026,
                "matched_distance_km": 56.5,
                "record_fact": "2026年8264有5天全程56.55公里重装横穿实录",
                "condition_fact": "4个垭口翻越，乱石流沙坡，末段接国家公园公路可走通",
                "source_ids": ["src_1"],
            },
            "zones": [
                {
                    "zone_id": "zone-1",
                    "corroboration": "none",
                    "latest_year": None,
                    "record_fact": None,
                    "condition_fact": None,
                    "source_ids": [],
                },
                {
                    "zone_id": "zone-2",
                    "corroboration": "medium",
                    "latest_year": 2026,
                    "record_fact": "2026年8264横穿记录经过",
                    "condition_fact": "4个垭口翻越，乱石流沙坡，末段接国家公园公路可走通",
                    "source_ids": ["src_1"],
                },
                {
                    "zone_id": "zone-3",
                    "corroboration": "medium",
                    "latest_year": 2026,
                    "record_fact": "2026年游记确认可通行",
                    "condition_fact": "沿输水管道步道出山，路迹清晰",
                    "source_ids": ["src_1"],
                },
            ],
        }, ensure_ascii=False)
        validated = parse_and_validate_llm_output(
            raw,
            allowed_zone_ids={"zone-1", "zone-2", "zone-3"},
            allowed_source_ids=None,
            current_year=2026,
            route_distance_km=55.6,
        )
        self.assertTrue(validated["valid"])
        # Whole-route condition copied into zone-2 is stripped; true segment condition on zone-3 is kept
        self.assertIsNone(validated["zones"]["zone-2"]["condition_fact"])
        self.assertEqual(validated["zones"]["zone-3"]["condition_fact"], "沿输水管道步道出山，路迹清晰")

        # 2. When evaluated through scorer, route_traversal gives record_fact but NEVER leaks condition_fact
        web_ev = convert_validated_to_web_evidence(
            validated,
            [
                {"zone_id": "zone-1", "start_km": 0.0, "end_km": 5.0},
                {"zone_id": "zone-2", "start_km": 5.0, "end_km": 10.0},
                {"zone_id": "zone-3", "start_km": 10.0, "end_km": 15.0},
            ],
            validated.get("sources") or [],
            {"decision": "llm_extracted"},
        )

        def _seg(idx: int, s_km: float, e_km: float, gain: float = 120.0) -> dict:
            return {
                "seg_idx": idx,
                "label": f"{s_km}–{e_km} km",
                "start_km": s_km,
                "end_km": e_km,
                "length_km": e_km - s_km,
                "gain_smooth_m": gain,
                "loss_smooth_m": 40.0,
                "grade_p95_pct": 18.0,
                "grade_max_pct": 24.0,
                "steep_pct_ge35": 0.0,
                "forward_50m_max_pct": 24.0,
                "forward_50m_max_vert_m": 12.0,
                "forward_50m_p95_pct": 18.0,
                "forward_cliff_events": [],
                "steep_50m_pct_ge35": 0.0,
                "waypoints": [],
                "ele_start_m": 2500.0,
                "ele_end_m": 2620.0,
                "ele_max_m": 2650.0,
                "ele_min_m": 2500.0,
            }

        track = {
            "file_name": "哈萨克斯坦-外伊犁西天山.kml",
            "summary": {
                "total_km": 15.0,
                "gain_smooth_m": 360.0,
                "loss_smooth_m": 120.0,
                "ele_max_m": 2650.0,
                "ele_min_m": 2500.0,
                "forward_cliff_events": [],
                "forward_cliff_event_count": 0,
                "forward_50m_max_pct": 24.0,
            },
            "provenance": {"has_trackpoint_timestamps": False, "waypoint_count": 0, "jump_anomalies": []},
            "segments": [_seg(0, 0.0, 5.0), _seg(1, 5.0, 10.0, gain=400.0), _seg(2, 10.0, 15.0)],
        }
        osm = {
            "valid": True,
            "summary": {"osm_is_sparse": False, "top_anchored_pois": []},
            "by_segment": {
                0: {"osm_match_ratio": 0.9, "drivable_ratio": 0.0, "dirt_track_ratio": 0.1, "foot_trail_ratio": 0.8, "off_osm_ratio": 0.1, "bailout_drivable_max_km": 4.0, "waterway_near_count": 0, "osm_cliffs": []},
                1: {"osm_match_ratio": 0.1, "drivable_ratio": 0.0, "dirt_track_ratio": 0.0, "foot_trail_ratio": 0.1, "off_osm_ratio": 0.9, "bailout_drivable_max_km": 9.0, "waterway_near_count": 0, "osm_cliffs": []},
                2: {"osm_match_ratio": 0.95, "drivable_ratio": 0.0, "dirt_track_ratio": 0.0, "foot_trail_ratio": 0.95, "off_osm_ratio": 0.05, "bailout_drivable_max_km": 2.0, "waterway_near_count": 0, "osm_cliffs": []},
            },
        }
        ev = evaluate_track(track, {"valid": False}, osm, {"valid": False}, web_ev, CANDIDATE_CONFIG)
        # Seg 0 inherits route_traversal record_fact, NOT its whole-route condition_fact
        self.assertIn("56.55公里", ev["segments"][0]["trail"]["web_record_fact"])
        self.assertIsNone(ev["segments"][0]["trail"]["web_condition_fact"])
        # Seg 2 keeps its true segment-specific condition_fact
        self.assertEqual(ev["segments"][2]["trail"]["web_condition_fact"], "沿输水管道步道出山，路迹清晰")

        # Zone evidence items for zone 1 & zone 2 never mention "4个垭口" or "末段接"
        self.assertGreaterEqual(len(ev["risk_zone_cards"]), 2)
        for z in ev["risk_zone_cards"]:
            items = _build_zone_evidence_items(z)
            cond_item = next(it for it in items if it["category"] == "路况")
            self.assertNotIn("4个垭口", cond_item["summary"])
            self.assertNotIn("末段接", cond_item["summary"])
        # Zone covering seg 0 (foot_trail_ratio 0.8) renders segment-specific trail surface copy
        z0_cond = next(it for it in _build_zone_evidence_items(ev["risk_zone_cards"][0]) if it["category"] == "路况")
        self.assertIn("山野步道", z0_cond["summary"])

    def test_call_ark_flash_uses_1214_default_and_surfaces_http_error_code(self) -> None:
        import io
        import urllib.error
        from geo_risk.l1_extractor import (
            DEFAULT_ARK_FLASH_MODEL,
            DEFAULT_DEEPSEEK_FLASH_MODEL,
            DEFAULT_FLASH_MODEL,
            _resolve_l1_provider_config,
            call_ark_flash,
        )

        self.assertEqual(DEFAULT_ARK_FLASH_MODEL, "deepseek-v4-1-flash-economy-261214")
        self.assertEqual(DEFAULT_FLASH_MODEL, "deepseek-v4-1-flash-economy-261214")
        self.assertEqual(DEFAULT_DEEPSEEK_FLASH_MODEL, "deepseek-flash")

        class _FakeResp:
            def __init__(self, body: dict):
                self._raw = json.dumps(body).encode("utf-8")

            def read(self) -> bytes:
                return self._raw

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        fake_ok = _FakeResp({
            "status": "completed",
            "model": "deepseek-v4-1-flash-economy-261214",
            "output": [{"type": "message", "content": [{"type": "output_text", "text": "{}"}]}],
            "usage": {"total_tokens": 10},
        })
        with patch.dict("os.environ", {"ARK_API_KEY": "test-key"}, clear=True):
            with patch("urllib.request.urlopen", return_value=fake_ok) as opened:
                res = call_ark_flash("sys", {"k": "v"})
        self.assertTrue(res["ok"])
        self.assertEqual(res["provider"], "ark")
        sent = json.loads(opened.call_args.args[0].data.decode("utf-8"))
        self.assertEqual(sent["model"], "deepseek-v4-1-flash-economy-261214")
        self.assertEqual(sent["thinking"], {"type": "disabled"})

        # Env override still takes precedence (ARK_FLASH_MODEL and ARK_L1_FLASH_MODEL)
        fake_override = _FakeResp({
            "status": "completed",
            "model": "custom-endpoint-id",
            "output": [{"type": "message", "content": [{"type": "output_text", "text": "{}"}]}],
        })
        with patch.dict(
            "os.environ",
            {"ARK_API_KEY": "test-key", "ARK_FLASH_MODEL": "custom-endpoint-id"},
            clear=True,
        ):
            with patch("urllib.request.urlopen", return_value=fake_override) as opened:
                res_override = call_ark_flash("sys", {"k": "v"})
        self.assertTrue(res_override["ok"])
        self.assertEqual(json.loads(opened.call_args.args[0].data.decode("utf-8"))["model"], "custom-endpoint-id")

        # Structured Ark HTTPError body surfaces error code in reason
        http_err = urllib.error.HTTPError(
            url="https://ark.cn-beijing.volces.com/api/v3/responses",
            code=404,
            msg="Not Found",
            hdrs=None,
            fp=io.BytesIO(json.dumps({"error": {"code": "ModelNotOpen", "message": "not activated"}}).encode("utf-8")),
        )
        with patch.dict("os.environ", {"ARK_API_KEY": "test-key"}, clear=True):
            with patch("urllib.request.urlopen", side_effect=http_err):
                res_err = call_ark_flash("sys", {"k": "v"})
        self.assertFalse(res_err["ok"])
        self.assertEqual(res_err["model"], "deepseek-v4-1-flash-economy-261214")
        self.assertEqual(res_err["reason"], "http_404:ModelNotOpen")

        # DeepSeek Official API: auto-selected when only DEEPSEEK_API_KEY is set or L1_FLASH_PROVIDER=deepseek
        with patch.dict(
            "os.environ",
            {"ARK_API_KEY": "ark-k", "DEEPSEEK_API_KEY": "ds-k", "L1_FLASH_PROVIDER": "deepseek"},
            clear=True,
        ):
            cfg_ds = _resolve_l1_provider_config()
            self.assertEqual(cfg_ds["provider"], "deepseek")
            self.assertEqual(cfg_ds["model"], "deepseek-flash")
            self.assertEqual(cfg_ds["endpoint"], "https://api.deepseek.com/responses")

        fake_ds_ok = _FakeResp({
            "status": "completed",
            "model": "deepseek-flash",
            "output": [
                {
                    "type": "web_search_call",
                    "status": "completed",
                    "kind": "search",
                    "action": {
                        "type": "search",
                        "queries": ["伊赛牧道 两步路"],
                        "sources": [{"url": "https://example.com/yisai", "title": "伊赛牧道实测"}],
                    },
                },
                {"type": "message", "content": [{"type": "output_text", "text": "{\"route_name\": null, \"zones\": []}"}]},
            ],
            "usage": {"input_tokens": 1100, "output_tokens": 90},
        })
        with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "ds-only-key"}, clear=True):
            with patch("urllib.request.urlopen", return_value=fake_ds_ok) as opened:
                res_ds = call_ark_flash("sys-prompt", {"k": "v"}, use_web_search=True)
        self.assertTrue(res_ds["ok"])
        self.assertEqual(res_ds["provider"], "deepseek")
        req_sent = opened.call_args.args[0]
        self.assertEqual(req_sent.full_url, "https://api.deepseek.com/responses")
        body_ds = json.loads(req_sent.data.decode("utf-8"))
        self.assertEqual(body_ds["model"], "deepseek-flash")
        self.assertEqual(body_ds["reasoning"], {"effort": "none"})
        self.assertEqual(body_ds["tools"], [{"type": "deepseek_web_search"}])
        self.assertEqual(res_ds["citations"], [{"title": "伊赛牧道实测", "url": "https://example.com/yisai"}])

        from geo_risk.l1_extractor import get_l1_flash_status
        with patch.dict("os.environ", {"ARK_API_KEY": "ark-k"}, clear=True):
            st_ark = get_l1_flash_status()
            self.assertTrue(st_ark["configured"])
            self.assertEqual(st_ark["provider"], "ark")
            self.assertEqual(st_ark["model"], "deepseek-v4-1-flash-economy-261214")
        with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "ds-k"}, clear=True):
            st_ds = get_l1_flash_status()
            self.assertTrue(st_ds["configured"])
            self.assertEqual(st_ds["provider"], "deepseek")
            self.assertEqual(st_ds["model"], "deepseek-flash")
        with patch.dict("os.environ", {"ARK_API_KEY": "ark-k", "L1_FLASH_PROVIDER": "deepseek"}, clear=True):
            st_missing = get_l1_flash_status()
            self.assertFalse(st_missing["configured"])
            self.assertEqual(st_missing["provider"], "deepseek")


if __name__ == "__main__":
    unittest.main()
