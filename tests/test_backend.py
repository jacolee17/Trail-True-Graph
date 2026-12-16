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

from deepseek_client import (  # noqa: E402
    ArkDeepSeekClient,
    ArkFlashClient,
    DeepSeekClient,
    DoubaoClient,
    _prompt,
    _json_schema,
    _retrieve_and_match,
    _fact_only_text,
    _web_text_facts,
    discover_route_file_url,
    merge_ai_result,
)
from app import (  # noqa: E402
    MAX_AI_LOG_STRING,
    TrailRequestHandler,
    _prepare_report_for_delivery,
    _safe_ai_payload,
)
from editorial_scoring import calibrate_editorial_risk  # noqa: E402
from geo_anchors import build_anchor_queries, extract_geographic_anchors  # noqa: E402
from report_semantics import (  # noqa: E402
    apply_editorial_risk,
    apply_report_presentation,
    apply_web_text_segment_inference,
)
from report_integrity import validate_report_integrity  # noqa: E402
from place_node_mapper import (  # noqa: E402
    empty_place_node_mapping,
    normalize_place_node_mapping,
)
from search_cache import (  # noqa: E402
    EvidenceSearchCache,
    canonical_source_url,
    merge_candidates,
)
from route_engine import analyze_route, parse_route_geometry  # noqa: E402
from runtime_paths import resolve_runtime_root  # noqa: E402
from similarity_engine import (  # noqa: E402
    apply_library_matches,
    match_library,
    match_segment,
)
from track_library import TrackLibrary  # noqa: E402
from web_page_extractor import (  # noqa: E402
    PublicPageExtractor,
    _network_route_file_urls,
)


class GeographicAnchorTests(unittest.TestCase):
    def test_extracts_ordered_place_anchors(self):
        anchors = extract_geographic_anchors(
            "鹏越野-麻田岭-东甸子梁-利华尖-安全沟梁-A队.gpx"
        )

        self.assertEqual(
            anchors,
            ["麻田岭", "东甸子梁", "利华尖", "安全沟梁"],
        )

    def test_removes_team_suffix_from_real_route_name(self):
        self.assertEqual(
            extract_geographic_anchors("鹏越野-麻田岭-东甸子梁越野A队"),
            ["麻田岭", "东甸子梁"],
        )

    def test_builds_adjacent_anchor_queries_without_duplicates(self):
        queries = build_anchor_queries(
            "麻田岭-东甸子梁-利华尖",
            ["麻田岭", "东甸子梁", "利华尖"],
        )
        values = [item["query"] for item in queries]

        self.assertIn("麻田岭 东甸子梁 GPX", values)
        self.assertIn("东甸子梁 利华尖 轨迹下载", values)
        self.assertEqual(len(values), len(set(values)))


class TrackLibraryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.library = TrackLibrary(Path(self.temporary.name))
        self.content = (ROOT / "tests/fixtures/sample-route.gpx").read_text()

    def tearDown(self):
        self.temporary.cleanup()

    def test_imports_persists_and_deduplicates_track(self):
        first = self.library.import_track(
            self.content,
            "history.gpx",
            activity_date="2026-08-01",
            source_url="https://example.com/history",
            source_entity_id="history:1",
        )
        second = self.library.import_track(
            self.content,
            "renamed.gpx",
            activity_date="2026-08-01",
        )

        self.assertFalse(first["duplicate"])
        self.assertTrue(second["duplicate"])
        self.assertEqual(first["track_id"], second["track_id"])
        self.assertEqual(len(self.library.list_tracks()), 1)
        self.assertEqual(len(self.library.load_points(first)), 5)

    def test_infers_activity_date_from_track_timestamp(self):
        record = self.library.import_track(self.content, "history.gpx")

        self.assertEqual(record["activity_date"], "2026-08-10")


class EvidenceSearchCacheTests(unittest.TestCase):
    def test_persists_and_merges_candidates_without_losing_richer_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = EvidenceSearchCache(Path(directory))
            report = {
                "route": {"name": "甲地-乙地"},
                "search_context": {"geographic_anchors": ["甲地", "乙地"]},
            }
            cached = {
                "summary": "首次",
                "candidates": [
                    {
                        "source_url": "https://example.com/track#detail",
                        "entity_id": "track-1",
                        "route_file_url": "https://example.com/track.gpx",
                    }
                ],
            }
            cache.save("deepseek", "model-a", report, cached)
            loaded = cache.load("deepseek", "model-a", report)
            merged = merge_candidates(
                loaded["candidates"],
                [
                    {
                        "source_url": "https://example.com/track",
                        "entity_id": "track-1",
                        "source_title": "路线正文",
                    }
                ],
            )

            self.assertEqual(len(merged), 1)
            self.assertEqual(
                merged[0]["route_file_url"],
                "https://example.com/track.gpx",
            )
            self.assertEqual(merged[0]["source_title"], "路线正文")

    def test_merges_url_variants_even_when_entity_ids_differ(self):
        merged = merge_candidates(
            [
                {
                    "source_url": (
                        "HTTPS://Example.com/route/"
                        "?utm_source=share#map"
                    ),
                    "entity_id": "old-id",
                    "excerpt": "旧摘要",
                },
                {
                    "source_url": "https://example.com/route?from=share",
                    "entity_id": "new-id",
                    "source_title": "完整标题",
                },
            ]
        )

        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["source_url"], "https://example.com/route")
        self.assertEqual(merged[0]["source_title"], "完整标题")
        self.assertEqual(merged[0]["excerpt"], "旧摘要")

    def test_canonical_url_keeps_identity_query_parameters(self):
        first = canonical_source_url(
            "https://example.com/track?trackId=1&utm_source=x"
        )
        second = canonical_source_url(
            "https://example.com/track?trackId=2&utm_source=x"
        )

        self.assertNotEqual(first, second)
        self.assertEqual(
            first,
            "https://example.com/track?trackId=1",
        )


class RuntimePathTests(unittest.TestCase):
    def test_prefers_explicit_writable_runtime(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            explicit = root / "explicit"

            result = resolve_runtime_root(
                root / "project",
                environ={"TRAIL_RUNTIME": str(explicit)},
                home=root / "home",
                temporary_root=root / "tmp",
            )

            self.assertEqual(result.path, explicit.resolve())
            self.assertEqual(result.source, "environment")
            self.assertTrue(result.writable)

    def test_falls_back_when_project_runtime_is_not_writable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project_runtime = (root / "project" / ".runtime").resolve()
            if sys.platform == "darwin":
                user_state = (
                    root
                    / "home"
                    / "Library"
                    / "Application Support"
                    / "Trail True Graph"
                    / "runtime"
                ).resolve()
            else:
                user_state = (
                    root / "home" / ".local" / "state" / "trail-true-graph"
                ).resolve()

            def writable(path):
                return path != project_runtime

            with patch("runtime_paths._is_writable_directory", side_effect=writable):
                result = resolve_runtime_root(
                    root / "project",
                    environ={},
                    home=root / "home",
                    temporary_root=root / "tmp",
                )

            self.assertEqual(result.path, user_state)
            self.assertEqual(result.source, "user_state")

    def test_uses_temporary_runtime_when_other_candidates_are_blocked(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            temporary = (root / "tmp").resolve()

            with patch(
                "runtime_paths._is_writable_directory",
                side_effect=lambda path: path == temporary,
            ):
                result = resolve_runtime_root(
                    root / "project",
                    environ={},
                    home=root / "home",
                    temporary_root=temporary,
                )

            self.assertEqual(result.path, temporary)
            self.assertEqual(result.source, "temporary")

    def test_upload_write_failure_returns_structured_json(self):
        with tempfile.TemporaryDirectory() as directory:
            blocked = Path(directory) / "not-a-directory"
            blocked.write_text("block", encoding="ascii")
            server = ThreadingHTTPServer(
                ("127.0.0.1", 0),
                TrailRequestHandler,
            )
            thread = threading.Thread(
                target=server.serve_forever,
                daemon=True,
            )
            thread.start()
            payload = json.dumps(
                {
                    "file_name": "route.gpx",
                    "content": "<gpx></gpx>",
                    "model": "deepseek-v4-pro",
                }
            ).encode()
            request = urllib.request.Request(
                "http://127.0.0.1:{}/api/analyze".format(
                    server.server_port
                ),
                data=payload,
                headers={"Content-Type": "application/json"},
            )
            try:
                with patch("app.UPLOADS", blocked):
                    with self.assertRaises(urllib.error.HTTPError) as caught:
                        urllib.request.urlopen(request, timeout=3)
                self.assertEqual(caught.exception.code, 500)
                body = json.loads(caught.exception.read().decode())
                self.assertEqual(
                    body["error"]["code"],
                    "RUNTIME_WRITE_FAILED",
                )
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)


class PlaceNodeMappingTests(unittest.TestCase):
    def setUp(self):
        self.report = {
            "segments": [
                {"id": "seg_01", "start_km": 0, "end_km": 5},
                {"id": "seg_02", "start_km": 5, "end_km": 10},
                {"id": "seg_03", "start_km": 10, "end_km": 15},
            ]
        }
        self.sources = [
            {
                "source_url": "https://example.com/core-a",
                "source_title": "核心路线 A",
                "activity_date": "2025-06-22",
                "verification_status": "verified_page_body",
            },
            {
                "source_url": "https://example.com/core-b",
                "source_title": "核心路线 B",
                "activity_date": "2024-06-15",
                "verification_status": "verified_page_body",
            },
            {
                "source_url": "https://example.com/outer",
                "source_title": "外围路线",
                "activity_date": "2023-08-19",
                "verification_status": "verified_page_body",
            },
            {
                "source_url": "https://example.com/brand",
                "source_title": "同品牌不同路线",
            },
        ]

    def test_normalizes_allowlists_and_builds_segment_ledger(self):
        model_result = {
            "nodes": [
                {
                    "name": "东甸子梁",
                    "aliases": [],
                    "target_segment_ids": ["seg_01", "seg_missing"],
                    "confidence": "medium",
                    "basis": "核心路线节点",
                    "source_urls": [
                        "https://example.com/core-a",
                        "https://invented.example/node",
                    ],
                }
            ],
            "source_routes": [
                {
                    "label": "核心路线 A",
                    "ordered_nodes": ["麻田岭", "东甸子梁"],
                    "distance_km": 13.3,
                    "activity_date": "2025-06-22",
                    "evidence_kind": "route_page",
                    "corridor_role": "core",
                    "target_segment_ids": [
                        "seg_01",
                        "seg_03",
                        "seg_missing",
                    ],
                    "mapping_confidence": "medium",
                    "facts": ["核心节点重复出现"],
                    "mapping_basis": "路线名称和里程",
                    "source_urls": ["https://example.com/core-a"],
                },
                {
                    "label": "核心路线 B",
                    "ordered_nodes": ["麻田岭", "东甸子梁"],
                    "distance_km": 15.8,
                    "activity_date": "2024-06-15",
                    "evidence_kind": "route_page",
                    "corridor_role": "core",
                    "target_segment_ids": ["seg_01"],
                    "mapping_confidence": "high",
                    "facts": ["同一核心节点链"],
                    "mapping_basis": "共享节点",
                    "source_urls": ["https://example.com/core-b"],
                },
                {
                    "label": "外围路线",
                    "ordered_nodes": ["安全沟梁"],
                    "distance_km": 9.5,
                    "activity_date": "2023-08-19",
                    "evidence_kind": "activity_page",
                    "corridor_role": "peripheral",
                    "target_segment_ids": ["seg_02"],
                    "mapping_confidence": "medium",
                    "facts": ["外围活动记录"],
                    "mapping_basis": "外围节点",
                    "source_urls": ["https://example.com/outer"],
                },
                {
                    "label": "同品牌不同路线",
                    "ordered_nodes": [],
                    "distance_km": 36.9,
                    "activity_date": None,
                    "evidence_kind": "brand_only",
                    "corridor_role": "core",
                    "target_segment_ids": ["seg_03"],
                    "mapping_confidence": "high",
                    "facts": ["只匹配品牌"],
                    "mapping_basis": "品牌名",
                    "source_urls": ["https://example.com/brand"],
                },
            ],
            "conflicts": [],
            "limitations": ["网页映射不是几何匹配。"],
        }

        result = normalize_place_node_mapping(
            self.report,
            model_result,
            self.sources,
            provider="doubao",
            model="doubao-seed-2-1-pro-260628",
        )

        strengths = [
            item["evidence_strength"]
            for item in result["segment_ledger"]
        ]
        self.assertEqual(strengths, ["core_route", "peripheral", "none"])
        self.assertEqual(
            result["segment_ledger"][0]["supporting_route_count"],
            2,
        )
        self.assertEqual(result["nodes"][0]["target_km_min"], 0.0)
        self.assertEqual(result["nodes"][0]["target_km_max"], 5.0)
        self.assertNotIn("invented.example", json.dumps(result))
        self.assertEqual(
            result["source_routes"][-1]["target_segment_ids"],
            [],
        )
        self.assertEqual(
            result["source_routes"][0]["target_segment_ids"],
            ["seg_01"],
        )

    def test_empty_mapping_has_one_none_row_per_segment(self):
        result = empty_place_node_mapping(
            self.report,
            status="failed",
            provider="doubao",
            model="test",
            limitation="映射失败。",
        )

        self.assertEqual(result["status"], "failed")
        self.assertEqual(
            [item["evidence_strength"] for item in result["segment_ledger"]],
            ["none", "none", "none"],
        )

    def test_exact_route_waypoint_overrides_editorial_node(self):
        self.report["search_context"] = {
            "route_waypoints": [
                {
                    "name": "山口",
                    "distance_km": 6.2,
                    "segment_id": "seg_02",
                    "offset_m": 12,
                }
            ]
        }
        model_result = {
            "nodes": [
                {
                    "name": "山口",
                    "aliases": [],
                    "target_segment_ids": ["seg_03"],
                    "confidence": "low",
                    "basis": "网页猜测",
                    "source_urls": ["https://example.com/core-a"],
                }
            ],
            "source_routes": [],
            "conflicts": [],
            "limitations": [],
        }

        result = normalize_place_node_mapping(
            self.report,
            model_result,
            self.sources,
            provider="doubao",
            model="test",
        )

        self.assertEqual(len(result["nodes"]), 1)
        self.assertEqual(result["nodes"][0]["target_segment_ids"], ["seg_02"])
        self.assertEqual(
            result["nodes"][0]["placement_method"],
            "route_waypoint_projection",
        )

    def test_caps_source_span_from_published_distance(self):
        self.report["route"] = {"distance_km": 47.8}
        self.report["segments"] = [
            {
                "id": "seg_{:02d}".format(index + 1),
                "start_km": index * 5,
                "end_km": min((index + 1) * 5, 47.8),
            }
            for index in range(10)
        ]
        model_result = {
            "nodes": [],
            "source_routes": [
                {
                    "label": "19km 来源",
                    "distance_km": 19,
                    "evidence_kind": "route_page",
                    "corridor_role": "core",
                    "target_segment_ids": [
                        "seg_{:02d}".format(index + 1)
                        for index in range(9)
                    ],
                    "mapping_confidence": "high",
                    "source_urls": ["https://example.com/core-a"],
                },
                {
                    "label": "8.5km 来源",
                    "distance_km": 8.5,
                    "evidence_kind": "route_page",
                    "corridor_role": "core",
                    "target_segment_ids": [
                        "seg_{:02d}".format(index + 1)
                        for index in range(6)
                    ],
                    "mapping_confidence": "medium",
                    "source_urls": ["https://example.com/core-b"],
                },
            ],
            "conflicts": [],
            "limitations": [],
        }

        result = normalize_place_node_mapping(
            self.report,
            model_result,
            self.sources,
            provider="doubao",
            model="test",
        )

        first, second = result["source_routes"]
        self.assertEqual(len(first["target_segment_ids"]), 5)
        self.assertEqual(first["coverage_cap_km"], 24.0)
        self.assertTrue(first["coverage_truncated"])
        self.assertEqual(len(second["target_segment_ids"]), 3)
        self.assertEqual(second["coverage_cap_km"], 13.5)
        self.assertTrue(second["coverage_truncated"])

    def test_unknown_distance_is_weak_low_and_at_most_two_segments(self):
        model_result = {
            "nodes": [],
            "source_routes": [
                {
                    "label": "未知里程来源",
                    "distance_km": None,
                    "evidence_kind": "route_page",
                    "corridor_role": "core",
                    "target_segment_ids": ["seg_01", "seg_02", "seg_03"],
                    "mapping_confidence": "high",
                    "source_urls": ["https://example.com/core-a"],
                }
            ],
            "conflicts": [],
            "limitations": [],
        }

        result = normalize_place_node_mapping(
            self.report,
            model_result,
            self.sources,
            provider="doubao",
            model="test",
        )

        route = result["source_routes"][0]
        self.assertEqual(route["corridor_role"], "weak")
        self.assertEqual(route["mapping_confidence"], "low")
        self.assertEqual(route["target_segment_ids"], ["seg_01", "seg_02"])
        self.assertEqual(
            result["segment_ledger"][0]["evidence_strength"],
            "weak",
        )

    def test_editorial_node_is_limited_to_source_supported_position(self):
        model_result = {
            "nodes": [
                {
                    "name": "麻田岭",
                    "target_segment_ids": ["seg_01", "seg_02", "seg_03"],
                    "confidence": "high",
                    "source_urls": ["https://example.com/core-a"],
                }
            ],
            "source_routes": [
                {
                    "label": "核心路线 A",
                    "distance_km": 4,
                    "evidence_kind": "route_page",
                    "corridor_role": "core",
                    "target_segment_ids": ["seg_02", "seg_03"],
                    "mapping_confidence": "medium",
                    "source_urls": ["https://example.com/core-a"],
                }
            ],
            "conflicts": [],
            "limitations": [],
        }

        result = normalize_place_node_mapping(
            self.report,
            model_result,
            self.sources,
            provider="doubao",
            model="test",
        )

        node = result["nodes"][0]
        self.assertEqual(node["target_segment_ids"], ["seg_02", "seg_03"])
        self.assertEqual(node["confidence"], "low")
        self.assertEqual(node["model_target_segment_ids"], [
            "seg_01",
            "seg_02",
            "seg_03",
        ])

    def test_reference_report_is_repaired_by_integrity_gates(self):
        report = json.loads(
            (ROOT / "server/examples/example.json").read_text(
                encoding="utf-8"
            )
        )
        sources = [
            {
                "source_url": item["source"]["url"],
                "source_title": item["source"]["title"],
                "activity_date": item.get("activity", {}).get("date"),
            }
            for item in report["clues"]
        ]
        mapping = normalize_place_node_mapping(
            report,
            report["place_node_mapping"],
            sources,
            provider="doubao",
            model="test",
        )
        report["place_node_mapping"] = mapping
        editorial = calibrate_editorial_risk(
            report,
            report["editorial_risk"],
        )

        routes = mapping["source_routes"]
        self.assertLessEqual(
            len(next(item for item in routes if item["distance_km"] == 19)[
                "target_segment_ids"
            ]),
            5,
        )
        ledger = {
            item["segment_id"]: item
            for item in mapping["segment_ledger"]
        }
        for segment_id in ("seg_05", "seg_06", "seg_07"):
            self.assertNotEqual(
                ledger[segment_id]["evidence_strength"],
                "core_route",
            )
        critical = {
            item["segment_id"]
            for item in editorial["segments"]
            if item["overall_level"] == "critical"
        }
        self.assertTrue({"seg_07", "seg_08", "seg_09"}.issubset(critical))
        self.assertNotIn("seg_05", critical)
        for item in editorial["segments"]:
            self.assertEqual(item["risk_level"], item["overall_level"])
            self.assertTrue(
                item["conclusion"].startswith(
                    {
                        "low": "低风险",
                        "moderate": "中等风险",
                        "high": "高风险",
                        "critical": "最高风险",
                    }[item["overall_level"]]
                )
            )
        self.assertTrue(
            all(
                item["route_status"] == "insufficient_evidence"
                for item in report["segments"]
            )
        )


class SimilarityEngineTests(unittest.TestCase):
    def setUp(self):
        content = (ROOT / "tests/fixtures/sample-route.gpx").read_text()
        self.report, self.packages = analyze_route(content, "sample-route.gpx")
        self.points = parse_route_geometry(content, "sample-route.gpx")

    def test_matches_contiguous_route_units(self):
        overlap = match_segment(self.packages[0], self.points)

        self.assertIsNotNone(overlap)
        self.assertGreaterEqual(overlap["coverage_ratio"], 0.8)
        self.assertTrue(overlap["continuous"])
        self.assertEqual(overlap["method"], "backend_geometry_v2")

    def test_rejects_far_track(self):
        far = parse_route_geometry(
            "<gpx><trk><trkseg>"
            '<trkpt lat="10" lon="10"/>'
            '<trkpt lat="10.1" lon="10.1"/>'
            "</trkseg></trk></gpx>",
            "far.gpx",
        )

        self.assertIsNone(match_segment(self.packages[0], far))

    def test_does_not_stitch_separate_track_segments(self):
        split_content = """<gpx version="1.1"><trk><name>分段轨迹</name>
          <trkseg>
            <trkpt lat="30.000000" lon="120.000000"/>
            <trkpt lat="30.010000" lon="120.010000"/>
            <trkpt lat="30.020000" lon="120.020000"/>
          </trkseg>
          <trkseg>
            <trkpt lat="30.020000" lon="120.020000"/>
            <trkpt lat="30.030000" lon="120.030000"/>
            <trkpt lat="30.040000" lon="120.040000"/>
          </trkseg>
        </trk></gpx>"""
        split_points = parse_route_geometry(split_content, "split.gpx")

        overlap = match_segment(self.packages[0], split_points)

        self.assertEqual(sum(point.break_before for point in split_points), 1)
        self.assertGreaterEqual(overlap["coverage_ratio"], 0.8)
        self.assertFalse(overlap["continuous"])
        self.assertLess(overlap["continuous_ratio"], 0.8)

    def test_applies_library_matches_without_stitching_tracks(self):
        records = [
            {
                "track_id": "trk_a",
                "name": "历史轨迹 A",
                "activity_date": "2026-08-01",
                "source_provider": "private_import",
                "source_url": None,
                "source_entity_id": None,
            },
            {
                "track_id": "trk_b",
                "name": "历史轨迹 B",
                "activity_date": "2025-08-01",
                "source_provider": "private_import",
                "source_url": None,
                "source_entity_id": None,
            },
        ]
        result = match_library(
            self.packages,
            records,
            lambda _record: self.points,
        )
        merged = apply_library_matches(self.report, result)

        self.assertEqual(merged["route_library"]["matched_track_count"], 2)
        self.assertEqual(
            merged["segments"][0]["route_existence"]["continuous_track_count"],
            2,
        )
        self.assertEqual(
            merged["segments"][0]["route_status"],
            "confirmed_traversed",
        )

    def test_track_without_date_is_matched_but_not_admitted(self):
        record = {
            "track_id": "trk_undated",
            "name": "无日期轨迹",
            "activity_date": None,
            "source_provider": "private_import",
            "source_url": None,
            "source_entity_id": None,
        }
        result = match_library(
            self.packages,
            [record],
            lambda _record: self.points,
        )
        merged = apply_library_matches(self.report, result)

        self.assertEqual(merged["route_library"]["matched_track_count"], 1)
        self.assertEqual(merged["evidence_summary"]["admitted_count"], 0)
        self.assertEqual(merged["evidence"], [])

    def test_library_application_does_not_inflate_page_count_from_clues(self):
        self.report["evidence_summary"].update(
            {
                "candidate_count": 1,
                "clue_count": 2,
            }
        )
        result = match_library(
            self.packages,
            [],
            lambda _record: self.points,
        )

        merged = apply_library_matches(self.report, result)

        self.assertEqual(merged["evidence_summary"]["candidate_count"], 1)


class RouteEngineTests(unittest.TestCase):
    def test_projects_named_gpx_waypoint_to_route_mileage(self):
        content = """<gpx version="1.1">
          <wpt lat="30.060000" lon="120.000000"><name>山口</name></wpt>
          <trk><name>甲地-乙地</name><trkseg>
            <trkpt lat="30.000000" lon="120.000000"/>
            <trkpt lat="30.020000" lon="120.000000"/>
            <trkpt lat="30.040000" lon="120.000000"/>
            <trkpt lat="30.060000" lon="120.000000"/>
            <trkpt lat="30.080000" lon="120.000000"/>
            <trkpt lat="30.100000" lon="120.000000"/>
          </trkseg></trk>
        </gpx>"""

        report, _ = analyze_route(content, "waypoints.gpx")

        waypoint = report["search_context"]["route_waypoints"][0]
        self.assertEqual(waypoint["name"], "山口")
        self.assertEqual(waypoint["segment_id"], "seg_02")
        self.assertEqual(
            waypoint["placement_method"],
            "route_waypoint_projection",
        )
        self.assertEqual(waypoint["offset_m"], 0)

    def test_parses_gpx_and_calculates_geometry(self):
        content = (ROOT / "tests/fixtures/sample-route.gpx").read_text()
        report, search_packages = analyze_route(content, "sample-route.gpx")

        self.assertEqual(report["route"]["name"], "真实接入测试路线")
        self.assertEqual(report["route"]["point_count"], 5)
        self.assertEqual(report["route"]["distance_km"], 5.9)
        self.assertEqual(report["route"]["ascent_m"], 198)
        self.assertEqual(report["route"]["descent_m"], 138)
        self.assertEqual(report["route"]["raw_ascent_m"], 200)
        self.assertEqual(report["route"]["raw_descent_m"], 140)
        self.assertEqual(report["place_node_mapping"]["status"], "pending")
        self.assertEqual(
            report["place_node_mapping"]["method"],
            "structured_editorial_mapping",
        )
        self.assertEqual(report["route"]["elevation_balance_residual_m"], 0)
        self.assertEqual(
            report["provenance"]["elevation_method"],
            "distance-resample-25m/1.0",
        )
        self.assertEqual(len(report["segments"]), 2)
        self.assertEqual(len(search_packages), 2)
        self.assertEqual(search_packages[0]["schema_version"], "trail-search-package/2.0")
        self.assertTrue(search_packages[0]["micro_segments"])
        self.assertEqual(report["analysis_grid"]["micro_segment_length_m"], 200.0)
        self.assertEqual(report["normalization"]["raw_point_count"], 5)
        self.assertLessEqual(
            abs(
                sum(segment["terrain"]["ascent_m"] for segment in report["segments"])
                - report["route"]["ascent_m"]
            ),
            1,
        )

    def test_parses_kml_gx_track(self):
        content = """<?xml version="1.0"?>
        <kml xmlns="http://www.opengis.net/kml/2.2"
             xmlns:gx="http://www.google.com/kml/ext/2.2">
          <Document><name>GX 测试</name><Placemark><gx:Track>
            <gx:coord>120.0 30.0 100</gx:coord>
            <gx:coord>120.01 30.01 180</gx:coord>
          </gx:Track></Placemark></Document>
        </kml>"""
        report, _ = analyze_route(content, "route.kml")

        self.assertEqual(report["route"]["name"], "GX 测试")
        self.assertEqual(report["route"]["source_format"], "kml")
        self.assertEqual(report["route"]["point_count"], 2)

    def test_rejects_empty_geometry(self):
        with self.assertRaisesRegex(ValueError, "有效轨迹点少于 2 个"):
            analyze_route("<gpx version='1.1'></gpx>", "empty.gpx")

    def test_track_name_takes_priority_over_waypoint_name(self):
        content = """<?xml version="1.0"?>
        <gpx version="1.1">
          <wpt lat="30" lon="120"><name>终点</name></wpt>
          <trk><name>麻田岭主路线</name><trkseg>
            <trkpt lat="30" lon="120"/>
            <trkpt lat="30.01" lon="120.01"/>
          </trkseg></trk>
        </gpx>"""
        report, _ = analyze_route(content, "route.gpx")

        self.assertEqual(report["route"]["name"], "麻田岭主路线")

    def test_normalization_removes_duplicates_and_isolated_spikes(self):
        content = """<gpx version="1.1"><trk><name>清洗测试</name><trkseg>
          <trkpt lat="30.000000" lon="120.000000"/>
          <trkpt lat="30.000001" lon="120.000001"/>
          <trkpt lat="30.001000" lon="120.000000"/>
          <trkpt lat="40.000000" lon="130.000000"/>
          <trkpt lat="30.002000" lon="120.000000"/>
          <trkpt lat="30.003000" lon="120.000000"/>
        </trkseg></trk></gpx>"""

        report, packages = analyze_route(content, "normalize.gpx")

        self.assertEqual(report["normalization"]["duplicates_removed"], 1)
        self.assertEqual(report["normalization"]["spikes_removed"], 1)
        self.assertEqual(report["normalization"]["break_count"], 0)
        self.assertEqual(report["route"]["point_count"], 4)
        self.assertTrue(packages[0]["micro_segments"])

    def test_dense_small_climbs_are_not_discarded(self):
        points = "".join(
            '<trkpt lat="30.{:06d}" lon="120"><ele>{}</ele></trkpt>'.format(
                index * 9,
                100 + index,
            )
            for index in range(21)
        )
        report, _ = analyze_route(
            "<gpx><trk><trkseg>{}</trkseg></trk></gpx>".format(points),
            "small-climbs.gpx",
        )

        self.assertGreater(report["route"]["ascent_m"], 15)
        self.assertEqual(report["route"]["descent_m"], 0)
        self.assertEqual(report["route"]["elevation_balance_residual_m"], 0)

    def test_centered_window_limits_single_point_slope_spike(self):
        content = """<gpx><trk><trkseg>
          <trkpt lat="30.0000" lon="120"><ele>100</ele></trkpt>
          <trkpt lat="30.0009" lon="120"><ele>100</ele></trkpt>
          <trkpt lat="30.0018" lon="120"><ele>200</ele></trkpt>
          <trkpt lat="30.0027" lon="120"><ele>100</ele></trkpt>
          <trkpt lat="30.0036" lon="120"><ele>100</ele></trkpt>
        </trkseg></trk></gpx>"""
        report, _ = analyze_route(content, "spike.gpx")

        self.assertLess(report["terrain_summary"]["max_slope_percent"], 110)
        self.assertGreater(
            report["terrain_summary"]["grade_abs_mean_percent"],
            0,
        )
        self.assertLess(
            report["terrain_summary"]["grade_abs_mean_percent"],
            report["terrain_summary"]["max_slope_percent"],
        )
        self.assertEqual(
            report["provenance"]["slope_method"],
            "centered-window-100m/1.0",
        )

    def test_elevation_metrics_do_not_cross_track_breaks(self):
        content = """<gpx><trk>
          <trkseg>
            <trkpt lat="30.0000" lon="120"><ele>100</ele></trkpt>
            <trkpt lat="30.0010" lon="120"><ele>110</ele></trkpt>
          </trkseg>
          <trkseg>
            <trkpt lat="30.0010" lon="120"><ele>1000</ele></trkpt>
            <trkpt lat="30.0020" lon="120"><ele>1010</ele></trkpt>
          </trkseg>
        </trk></gpx>"""
        report, _ = analyze_route(content, "break.gpx")

        self.assertEqual(report["normalization"]["break_count"], 1)
        self.assertLess(report["route"]["ascent_m"], 30)
        self.assertEqual(report["route"]["descent_m"], 0)
        self.assertEqual(report["route"]["elevation_balance_residual_m"], 0)


class EvidenceAdmissionTests(unittest.TestCase):
    def setUp(self):
        content = (ROOT / "tests/fixtures/sample-route.gpx").read_text()
        self.report, self.search_packages = analyze_route(
            content, "sample-route.gpx"
        )
        self.candidate_points = parse_route_geometry(
            content, "sample-route.gpx"
        )

    @staticmethod
    def _candidate(number):
        return {
            "segment_id": "seg_01",
            "type": "partial_overlap",
            "source_url": "https://example.com/track/{}".format(number),
            "source_title": "测试轨迹 {}".format(number),
            "entity_id": "test:{}".format(number),
            "track_id": str(number),
            "route_file_url": "https://example.com/track/{}.gpx".format(number),
            "activity_date": "2026-08-01",
            "direction": "same",
            "excerpt": "目标段完整通过记录。",
        }

    @patch("deepseek_client._retrieve_and_match", return_value=(True, True))
    def test_two_recent_sources_confirm_traversal(self, _retrieve):
        ai_result = {
            "summary": "检索完成",
            "segments": [
                {
                    "segment_id": "seg_01",
                    "search_summary": "找到两条记录",
                    "evidence": [self._candidate(1), self._candidate(2)],
                }
            ],
        }
        merged = merge_ai_result(
            self.report,
            ai_result,
            "deepseek-v4-pro",
            self.search_packages,
            route_file_loader=lambda _url, _candidate: self.candidate_points,
        )

        self.assertEqual(merged["evidence_summary"]["admitted_count"], 2)
        self.assertEqual(
            merged["segments"][0]["route_status"], "confirmed_traversed"
        )

    @patch("deepseek_client._retrieve_and_match", return_value=(False, False))
    def test_unreachable_sources_do_not_enter_counts(self, _retrieve):
        ai_result = {
            "summary": "检索完成",
            "segments": [
                {
                    "segment_id": "seg_01",
                    "search_summary": "找到一个候选",
                    "evidence": [self._candidate(1)],
                }
            ],
        }
        merged = merge_ai_result(
            self.report,
            ai_result,
            "deepseek-v4-pro",
            self.search_packages,
        )

        self.assertEqual(merged["evidence_summary"]["admitted_count"], 0)
        self.assertEqual(merged["evidence_summary"]["candidate_count"], 1)
        self.assertEqual(merged["evidence_summary"]["clue_count"], 1)
        self.assertEqual(
            merged["segments"][0]["route_status"], "insufficient_evidence"
        )

    @patch("deepseek_client._retrieve_and_match", return_value=(True, True))
    def test_duplicate_entities_count_once(self, _retrieve):
        candidate = self._candidate(1)
        ai_result = {
            "summary": "检索完成",
            "segments": [
                {
                    "segment_id": "seg_01",
                    "search_summary": "重复来源",
                    "evidence": [candidate, dict(candidate)],
                }
            ],
        }
        merged = merge_ai_result(
            self.report,
            ai_result,
            "deepseek-v4-pro",
            self.search_packages,
            route_file_loader=lambda _url, _candidate: self.candidate_points,
        )

        self.assertEqual(merged["evidence_summary"]["admitted_count"], 1)

    @patch("deepseek_client._retrieve_and_match", return_value=(False, False))
    def test_same_page_with_different_entity_ids_counts_once(self, _retrieve):
        first = self._candidate(1)
        first["route_file_url"] = None
        second = dict(first)
        second.update(
            {
                "source_url": (
                    first["source_url"]
                    + "/?utm_source=cache#details"
                ),
                "entity_id": "model-generated-alternate-id",
                "source_title": "更完整的标题",
            }
        )
        merged = merge_ai_result(
            self.report,
            {"summary": "重复页面", "candidates": [first, second]},
            "deepseek-v4-pro",
            self.search_packages,
        )

        summary = merged["evidence_summary"]
        self.assertEqual(summary["candidate_observation_count"], 2)
        self.assertEqual(summary["candidate_count"], 1)
        self.assertEqual(summary["clue_count"], 1)
        self.assertEqual(summary["search_result_only_count"], 1)

    @patch("deepseek_client._retrieve_and_match", return_value=(True, True))
    def test_same_track_across_segments_counts_as_one_track(self, _retrieve):
        candidate = self._candidate(1)
        ai_result = {
            "summary": "同一轨迹覆盖两个分段",
            "segments": [
                {
                    "segment_id": "seg_01",
                    "search_summary": "覆盖第一段",
                    "evidence": [candidate],
                },
                {
                    "segment_id": "seg_02",
                    "search_summary": "覆盖第二段",
                    "evidence": [candidate],
                },
            ],
        }

        merged = merge_ai_result(
            self.report,
            ai_result,
            "deepseek-v4-pro",
            self.search_packages,
            route_file_loader=lambda _url, _candidate: self.candidate_points,
        )

        self.assertEqual(len(merged["evidence"]), 2)
        self.assertEqual(merged["evidence_summary"]["candidate_count"], 1)
        self.assertEqual(merged["evidence_summary"]["admitted_count"], 1)

    def test_blocks_private_evidence_urls(self):
        self.assertEqual(
            _retrieve_and_match(
                "http://169.254.169.254/latest/meta-data/",
                "credentials",
            ),
            (False, False),
        )

    @patch("deepseek_client._retrieve_and_match", return_value=(True, True))
    def test_missing_date_stays_a_clue(self, _retrieve):
        candidate = self._candidate(1)
        candidate["activity_date"] = None
        ai_result = {
            "summary": "找到相关页面",
            "segments": [
                {
                    "segment_id": "seg_01",
                    "search_summary": "只有文字线索",
                    "evidence": [candidate],
                }
            ],
        }

        merged = merge_ai_result(
            self.report,
            ai_result,
            "deepseek-v4-pro",
            self.search_packages,
            route_file_loader=lambda _url, _candidate: self.candidate_points,
        )

        self.assertEqual(merged["evidence_summary"]["candidate_count"], 1)
        self.assertEqual(merged["evidence_summary"]["admitted_count"], 1)
        self.assertEqual(merged["evidence_summary"]["recent_count"], 0)
        self.assertEqual(merged["evidence_summary"]["clue_count"], 1)
        self.assertIn("missing_date", merged["clues"][0]["reasons"])

    @patch("deepseek_client._retrieve_and_match", return_value=(False, False))
    def test_legacy_segment_assignment_is_removed_from_clue(self, _retrieve):
        ai_result = {
            "summary": "找到相关页面",
            "segments": [
                {
                    "segment_id": "route-level-slug",
                    "search_summary": "模型没有使用分段编号",
                    "evidence": [self._candidate(1)],
                }
            ],
        }

        merged = merge_ai_result(
            self.report,
            ai_result,
            "deepseek-v4-pro",
            self.search_packages,
        )

        self.assertEqual(merged["evidence_summary"]["candidate_count"], 1)
        self.assertEqual(merged["evidence_summary"]["admitted_count"], 0)
        self.assertEqual(merged["evidence_summary"]["clue_count"], 1)
        self.assertIsNone(merged["clues"][0]["segment_id"])
        self.assertEqual(merged["clues"][0]["segment_ids"], [])

    @patch("deepseek_client._retrieve_and_match", return_value=(True, True))
    def test_candidate_without_route_file_stays_a_clue(self, _retrieve):
        candidate = self._candidate(1)
        candidate["route_file_url"] = None
        ai_result = {
            "summary": "找到网页",
            "segments": [
                {
                    "segment_id": "seg_01",
                    "search_summary": "网页没有轨迹文件",
                    "evidence": [candidate],
                }
            ],
        }

        merged = merge_ai_result(
            self.report,
            ai_result,
            "deepseek-v4-pro",
            self.search_packages,
        )

        self.assertEqual(merged["evidence_summary"]["admitted_count"], 0)
        self.assertEqual(merged["clues"][0]["reason"], "missing_route_file")

    @patch("deepseek_client._retrieve_and_match", return_value=(True, True))
    def test_route_level_candidate_never_inherits_segment(self, _retrieve):
        candidate = self._candidate(1)
        candidate["route_file_url"] = None
        anchor = self.report["search_context"]["geographic_anchors"][0]
        candidate["matched_anchors"] = [anchor, "模型自造地点"]
        for key in ("segment_id", "type", "direction"):
            candidate.pop(key, None)
        merged = merge_ai_result(
            self.report,
            {"summary": "找到网页", "candidates": [candidate]},
            "deepseek-v4-pro",
            self.search_packages,
            route_file_discoverer=lambda _url: None,
        )

        self.assertIsNone(merged["clues"][0]["segment_id"])
        self.assertEqual(merged["clues"][0]["segment_ids"], [])
        self.assertEqual(merged["clues"][0]["matched_anchors"], [anchor])
        self.assertEqual(
            merged["overall"]["evidence_focus_segment_id"],
            None,
        )

    def test_verified_page_route_file_enters_geometry_matching(self):
        candidate = self._candidate(1)
        candidate["route_file_url"] = None
        page_result = {
            "status": "verified",
            "method": "browser_rendered",
            "retrieved_at": "2026-08-18T00:00:00+00:00",
            "requested_url": candidate["source_url"],
            "final_url": candidate["source_url"],
            "title": candidate["source_title"],
            "text": "must stay internal",
            "content_hash": "sha256:test",
            "excerpt_matched": True,
            "route_file_urls": ["https://example.com/files/route.gpx"],
            "snapshot_path": None,
            "block_reason": None,
        }

        merged = merge_ai_result(
            self.report,
            {"summary": "找到网页和轨迹", "candidates": [candidate]},
            "deepseek-v4-pro",
            self.search_packages,
            route_file_loader=lambda _url, _candidate: self.candidate_points,
            page_extractor=lambda _url, _excerpt, _callback: page_result,
        )

        self.assertEqual(merged["evidence_summary"]["admitted_count"], 1)
        self.assertEqual(merged["evidence_summary"]["verified_web_clue_count"], 1)
        self.assertEqual(
            merged["evidence_summary"]["discovered_route_file_count"],
            1,
        )
        self.assertNotIn("text", merged["clues"][0]["web_validation"])
        self.assertIsNone(merged["clues"][0]["segment_id"])

    def test_explicit_route_file_is_matched_when_page_is_unverified(self):
        candidate = self._candidate(1)
        page_result = {
            "status": "unverified",
            "method": "search_result_only",
            "retrieved_at": "2026-09-07T00:00:00+00:00",
            "requested_url": candidate["source_url"],
            "final_url": candidate["source_url"],
            "title": candidate["source_title"],
            "text": candidate["excerpt"],
            "content_hash": None,
            "excerpt_matched": False,
            "route_file_urls": [],
            "snapshot_path": None,
            "block_reason": None,
        }

        merged = merge_ai_result(
            self.report,
            {"summary": "找到公开轨迹", "candidates": [candidate]},
            "deepseek-v4-pro",
            self.search_packages,
            route_file_loader=lambda _url, _candidate: self.candidate_points,
            page_extractor=lambda _url, _excerpt, _callback: page_result,
        )

        self.assertEqual(merged["evidence_summary"]["admitted_count"], 1)
        self.assertEqual(
            merged["evidence_summary"]["search_result_only_count"],
            1,
        )
        self.assertFalse(merged["evidence"][0]["validation"]["page_verified"])
        self.assertTrue(
            merged["evidence"][0]["validation"]["route_file_retrieved"]
        )

    @patch("deepseek_client._retrieve_and_match", return_value=(True, True))
    def test_non_overlapping_route_file_stays_a_clue(self, _retrieve):
        candidate = self._candidate(1)
        far_content = """<gpx version="1.1"><trk><trkseg>
          <trkpt lat="10" lon="10"/><trkpt lat="10.01" lon="10.01"/>
        </trkseg></trk></gpx>"""
        far_points = parse_route_geometry(far_content, "far.gpx")
        ai_result = {
            "summary": "找到其他地区轨迹",
            "segments": [
                {
                    "segment_id": "seg_01",
                    "search_summary": "轨迹不重合",
                    "evidence": [candidate],
                }
            ],
        }

        merged = merge_ai_result(
            self.report,
            ai_result,
            "deepseek-v4-pro",
            self.search_packages,
            route_file_loader=lambda _url, _candidate: far_points,
        )

        self.assertEqual(merged["evidence_summary"]["admitted_count"], 0)
        self.assertEqual(merged["clues"][0]["reason"], "geometry_no_overlap")


class DeepSeekClientTests(unittest.TestCase):
    @patch(
        "deepseek_client._fetch_public_url",
        return_value=(
            b'<html><a href="/downloads/history.gpx">download</a></html>',
            "text/html",
            "https://example.com/routes/1",
        ),
    )
    @patch("deepseek_client._public_source_url", return_value=True)
    def test_discovers_public_track_file_link(self, _public, _fetch):
        self.assertEqual(
            discover_route_file_url("https://example.com/routes/1"),
            "https://example.com/downloads/history.gpx",
        )

    def test_direct_page_match_does_not_start_browser(self):
        browser_calls = []
        extractor = PublicPageExtractor(
            lambda _url: (
                "<html><body>麻田岭公开徒步记录</body></html>".encode(),
                "text/html",
                "https://example.com/route",
            ),
            lambda _url: True,
            browser_renderer=lambda url: browser_calls.append(url),
        )

        result = extractor.extract(
            "https://example.com/route",
            "麻田岭公开徒步记录",
        )

        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["method"], "direct_http")
        self.assertEqual(browser_calls, [])

    def test_browser_fallback_verifies_body_and_discovers_gpx(self):
        extractor = PublicPageExtractor(
            lambda _url: (
                b"<html><body>Loading...</body></html>",
                "text/html",
                "https://example.com/route",
            ),
            lambda _url: True,
            browser_renderer=lambda _url: (
                (
                    '<html><body>麻田岭公开徒步记录'
                    '<a href="/files/route.gpx">GPX</a>'
                    "</body></html>"
                ).encode(),
                "text/html",
                "https://example.com/route",
            ),
        )

        result = extractor.extract(
            "https://example.com/route",
            "麻田岭公开徒步记录",
        )

        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["method"], "browser_rendered")
        self.assertEqual(
            result["route_file_urls"],
            ["https://example.com/files/route.gpx"],
        )

    def test_browser_does_not_upgrade_search_text_without_body_match(self):
        extractor = PublicPageExtractor(
            lambda _url: (
                b"<html><body>Loading...</body></html>",
                "text/html",
                "https://example.com/route",
            ),
            lambda _url: True,
            browser_renderer=lambda _url: (
                b"<html><body>Other public route</body></html>",
                "text/html",
                "https://example.com/route",
            ),
        )

        result = extractor.extract(
            "https://example.com/route",
            "Search result claimed text",
        )

        self.assertEqual(result["status"], "unverified")
        self.assertFalse(result["excerpt_matched"])

    def test_browser_marks_challenge_page_blocked(self):
        extractor = PublicPageExtractor(
            lambda _url: (
                b"<html><body>Loading...</body></html>",
                "text/html",
                "https://example.com/route",
            ),
            lambda _url: True,
            browser_renderer=lambda _url: (
                b"<html><body>Verify you are human CAPTCHA</body></html>",
                "text/html",
                "https://example.com/route",
            ),
        )

        result = extractor.extract(
            "https://example.com/route",
            "麻田岭公开徒步记录",
        )

        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["method"], "browser_rendered")

    def test_network_log_discovers_only_route_files(self):
        with tempfile.TemporaryDirectory() as directory:
            netlog = Path(directory) / "network.json"
            netlog.write_text(
                json.dumps(
                    {
                        "events": [
                            {"params": {"url": "https://cdn.test/route.gpx?x=1"}},
                            {"params": {"url": "https://cdn.test/app.js"}},
                        ]
                    }
                )
            )

            self.assertEqual(
                _network_route_file_urls(netlog),
                ["https://cdn.test/route.gpx?x=1"],
            )

    def test_snapshot_stores_hash_not_page_body_or_secret(self):
        with tempfile.TemporaryDirectory() as directory:
            extractor = PublicPageExtractor(
                lambda _url: (
                    b"<html><body>Route text API_KEY=secret-value</body></html>",
                    "text/html",
                    "https://example.com/route",
                ),
                lambda _url: True,
                snapshot_dir=Path(directory),
            )

            result = extractor.extract(
                "https://example.com/route",
                "Route text",
            )
            snapshot = Path(result["snapshot_path"]).read_text()

            self.assertNotIn("secret-value", snapshot)
            self.assertNotIn("Route text", snapshot)
            self.assertIn("content_hash", snapshot)

    def test_ai_log_payload_redacts_secrets_and_large_strings(self):
        value = _safe_ai_payload(
            {
                "authorization": "Bearer secret",
                "deepseek_api_key": "secret",
                "output": "x" * (MAX_AI_LOG_STRING + 10),
            }
        )

        self.assertEqual(value["authorization"], "[redacted]")
        self.assertEqual(value["deepseek_api_key"], "[redacted]")
        self.assertTrue(value["output"].endswith("...[truncated]"))

    def test_schema_returns_route_level_candidates(self):
        schema = _json_schema(["seg_01", "seg_02"])
        candidate = schema["properties"]["candidates"]["items"]["properties"]

        self.assertNotIn("segments", schema["properties"])
        self.assertNotIn("segment_id", candidate)
        self.assertIn("route_file_url", candidate)
        self.assertIn("matched_anchors", candidate)

    def test_web_text_fact_selection_excludes_unrelated_copy(self):
        selected = _web_text_facts(
            "页面导航与广告。路线全程20公里，爬升600米。"
            "普通版权声明。最后1.5公里下坡很陡。"
        )

        self.assertIn("路线全程20公里", selected)
        self.assertIn("下坡很陡", selected)
        self.assertNotIn("版权声明", selected)

    def test_web_text_output_removes_advice_but_keeps_risk_fact(self):
        fact = _fact_only_text(
            "最后1.5公里下坡很陡，注意防滑，建议携带登山杖。"
        )

        self.assertEqual(fact, "最后1.5公里下坡很陡")

    def test_web_text_risk_maps_only_allowed_target_segments(self):
        client = DeepSeekClient()
        client.api_key = "test-key"
        report = {
            "route": {"name": "测试路线", "distance_km": 10},
            "search_context": {"geographic_anchors": ["甲地", "乙地"]},
            "segments": [
                {"id": "seg_01", "start_km": 0, "end_km": 5},
                {"id": "seg_02", "start_km": 5, "end_km": 10},
            ],
        }
        model_result = {
            "scope": "model-value",
            "overall_level": "moderate",
            "overall_summary": "网页描述野路与局部陡降。",
            "segments": [
                {
                    "label": "7.5-9公里",
                    "boundary_type": "source_mileage",
                    "risk_level": "moderate",
                    "risk_dimensions": ["descent", "surface"],
                    "facts": ["最后1.5公里下坡很陡。"],
                    "source_urls": [
                        "https://example.com/verified",
                        "https://invented.example/route",
                    ],
                    "mapping_status": "approximate_target_segments",
                    "target_segment_ids": ["seg_02", "invented_segment"],
                    "mapping_basis": "来源里程7.5-9公里落在目标5-10公里段。",
                }
            ],
            "conflicts": [],
            "limitations": [],
        }
        response = {
            "output_text": json.dumps(model_result, ensure_ascii=False)
        }
        pages = [
            {
                "status": "verified",
                "excerpt_matched": True,
                "source_title": "已核验页面",
                "final_url": "https://example.com/verified",
                "text": "路线约9公里，最后1.5公里下坡很陡。",
                "text_source": "page_body",
            },
            {
                "status": "unverified",
                "excerpt_matched": False,
                "source_title": "未核验页面",
                "final_url": "https://example.com/unverified",
                "text": "该文字不得进入模型。",
                "text_source": "unmatched_page",
            },
        ]

        with patch.object(client, "_request", return_value=response) as request:
            result = client.infer_web_text_risk(report, pages)

        prompt = request.call_args.args[0]["input"]
        payload = request.call_args.args[0]
        self.assertIn("最后1.5公里下坡很陡", prompt)
        self.assertNotIn("该文字不得进入模型", prompt)
        self.assertNotIn("<gpx", prompt.lower())
        self.assertIn('"segment_id": "seg_02"', prompt)
        self.assertNotIn("coordinates", prompt)
        self.assertEqual(payload["model"], "deepseek-v4-flash")
        self.assertEqual(payload["reasoning"], {"effort": "low"})
        self.assertEqual(payload["tool_choice"], "none")
        self.assertEqual(result["input_source_count"], 1)
        self.assertEqual(result["input_verified_source_count"], 1)
        self.assertEqual(result["input_search_excerpt_count"], 0)
        self.assertEqual(
            result["segments"][0]["mapping_status"],
            "approximate_target_segments",
        )
        self.assertEqual(
            result["segments"][0]["target_segment_ids"],
            ["seg_02"],
        )
        self.assertEqual(
            result["segments"][0]["source_urls"],
            ["https://example.com/verified"],
        )

    def test_doubao_uses_ark_responses_contract(self):
        with patch.dict(
            "os.environ",
            {
                "ARK_API_KEY": "ark-test-key",
                "DOUBAO_MODEL": "doubao-seed-2-1-pro-260628",
            },
        ):
            client = DoubaoClient()

        self.assertTrue(client.configured)
        self.assertEqual(client.provider_name, "doubao")
        self.assertEqual(
            client.endpoint,
            "https://ark.cn-beijing.volces.com/api/v3/responses",
        )
        self.assertEqual(
            client._thinking_fields(),
            {
                "thinking": {"type": "enabled"},
                "reasoning": {"effort": "medium"},
            },
        )
        self.assertEqual(
            client._thinking_fields(low=True),
            {
                "thinking": {"type": "enabled"},
                "reasoning": {"effort": "medium"},
            },
        )
        self.assertEqual(client.request_timeout, 300)

    def test_deepseek_v4_pro_uses_ark_responses_contract(self):
        with patch.dict(
            "os.environ",
            {
                "ARK_API_KEY": "ark-test-key",
                "ARK_DEEPSEEK_MODEL": "deepseek-v4-pro-ga-260813",
            },
        ):
            client = ArkDeepSeekClient()

        self.assertTrue(client.configured)
        self.assertEqual(client.provider_name, "deepseek")
        self.assertEqual(
            client.endpoint,
            "https://ark.cn-beijing.volces.com/api/v3/responses",
        )
        self.assertEqual(client.model, "deepseek-v4-pro-ga-260813")
        self.assertEqual(
            client._thinking_fields(),
            {"reasoning": {"effort": "medium"}},
        )
        self.assertEqual(client.request_timeout, 300)

    def _capture_pipeline_payloads(self, client):
        report = {
            "route": {"name": "甲地-乙地", "distance_km": 5},
            "search_context": {"geographic_anchors": ["甲地", "乙地"]},
            "terrain_summary": {},
            "segments": [
                {
                    "id": "seg_01",
                    "start_km": 0,
                    "end_km": 5,
                    "terrain": {},
                    "route_status": "insufficient_evidence",
                    "route_existence": {"admitted_track_count": 0},
                }
            ],
            "place_node_mapping": {
                "status": "completed",
                "nodes": [],
                "source_routes": [
                    {
                        "label": "甲地-乙地路线",
                        "source_urls": ["https://example.com/route"],
                    }
                ],
                "segment_ledger": [
                    {
                        "segment_id": "seg_01",
                        "evidence_strength": "peripheral",
                        "mapping_confidence": "medium",
                        "supporting_route_count": 1,
                        "facts": ["全程5公里"],
                        "source_urls": ["https://example.com/route"],
                    }
                ],
                "limitations": [],
            },
        }
        pages = [
            {
                "status": "verified",
                "excerpt_matched": True,
                "source_title": "甲地-乙地路线",
                "final_url": "https://example.com/route",
                "activity_date": "2026-01-01",
                "text": "甲地到乙地全程5公里，局部陡坡。",
                "text_source": "page_body",
            }
        ]
        empty_response = {"status": "completed", "output": []}
        search_result = {
            "output_text": json.dumps(
                {"summary": "检索完成", "candidates": []},
                ensure_ascii=False,
            )
        }
        web_risk_result = {
            "output_text": json.dumps(
                {
                    "overall_level": "moderate",
                    "overall_summary": "局部陡坡。",
                    "segments": [],
                    "conflicts": [],
                    "limitations": [],
                },
                ensure_ascii=False,
            )
        }
        mapping_result = {
            "output_text": json.dumps(
                {
                    "nodes": [],
                    "source_routes": [],
                    "conflicts": [],
                    "limitations": [],
                },
                ensure_ascii=False,
            )
        }
        editorial_result = {
            "output_text": json.dumps(
                {
                    "conclusion": "局部风险需关注。",
                    "summary": "网页旁证与地形共同参与编辑判断。",
                    "scores": {
                        "road_condition": 5,
                        "terrain": 6,
                        "endurance": 5,
                        "overall": 5.5,
                    },
                    "segments": [
                        {
                            "segment_id": "seg_01",
                            "risk_level": "moderate",
                            "road_condition_level": "moderate",
                            "terrain_level": "moderate",
                            "endurance_level": "moderate",
                            "overall_level": "moderate",
                            "conclusion": "中等风险",
                            "rationale": "局部陡坡。",
                            "factual_basis": ["局部陡坡"],
                            "source_urls": ["https://example.com/route"],
                        }
                    ],
                    "limitations": [],
                },
                ensure_ascii=False,
            )
        }
        captured_payloads = []

        with patch.object(
            client,
            "_request",
            side_effect=[
                empty_response,
                search_result,
                empty_response,
                search_result,
            ],
        ) as request:
            client.search(report, [], retry_empty_candidates=True)
            captured_payloads.extend(
                item.args[0] for item in request.call_args_list
            )

        for method, final_response in (
            (client.infer_web_text_risk, web_risk_result),
            (client.infer_place_node_mapping, mapping_result),
            (client.infer_editorial_risk, editorial_result),
        ):
            with patch.object(
                client,
                "_request",
                side_effect=[empty_response, final_response],
            ) as request:
                method(report, pages)
                captured_payloads.extend(
                    item.args[0] for item in request.call_args_list
                )

        self.assertEqual(len(captured_payloads), 10)
        self.assertEqual(
            sum(
                payload.get("tool_choice") == {"type": "web_search"}
                for payload in captured_payloads
            ),
            2,
        )
        return captured_payloads

    def test_all_flash_pipeline_payloads_use_flash_model(self):
        with patch.dict("os.environ", {"ARK_API_KEY": "ark-test-key"}, clear=True):
            client = ArkFlashClient()
        for payload in self._capture_pipeline_payloads(client):
            self.assertEqual(payload["model"], "deepseek-v4-1-flash-1214-261214")
            self.assertIn(payload["reasoning"]["effort"], {"low", "medium"})

    def test_all_doubao_pipeline_payloads_use_medium_reasoning(self):
        with patch.dict(
            "os.environ",
            {
                "ARK_API_KEY": "ark-test-key",
                "DOUBAO_MODEL": "doubao-seed-2-1-pro-260628",
            },
        ):
            client = DoubaoClient()
        captured_payloads = self._capture_pipeline_payloads(client)
        for payload in captured_payloads:
            self.assertEqual(
                payload.get("thinking"),
                {"type": "enabled"},
            )
            self.assertEqual(
                payload.get("reasoning"),
                {"effort": "medium"},
            )
            self.assertNotIn("reasoning_effort", payload)
            self.assertNotEqual(
                payload.get("thinking", {}).get("type"),
                "disabled",
            )

    def test_provider_timeout_is_reported_as_runtime_error(self):
        client = DeepSeekClient(api_key="test-key", request_timeout=7)
        with patch(
            "deepseek_client.urllib.request.urlopen",
            side_effect=TimeoutError,
        ):
            with self.assertRaisesRegex(
                RuntimeError,
                "deepseek API 在 7 秒后响应超时",
            ):
                client._request({"model": "test"})

    def test_place_node_mapping_uses_text_without_geometry_or_risk(self):
        client = DeepSeekClient(api_key="test-key")
        report = {
            "route": {"name": "甲地-乙地", "distance_km": 10},
            "search_context": {"geographic_anchors": ["甲地", "乙地"]},
            "segments": [
                {"id": "seg_01", "start_km": 0, "end_km": 5},
                {"id": "seg_02", "start_km": 5, "end_km": 10},
            ],
        }
        pages = [
            {
                "status": "verified",
                "excerpt_matched": True,
                "source_title": "甲地到乙地路线",
                "final_url": "https://example.com/route",
                "activity_date": "2025-01-02",
                "text": "甲地到乙地路线，全程8公里。",
                "text_source": "page_body",
            }
        ]
        model_result = {
            "nodes": [
                {
                    "name": "乙地",
                    "aliases": [],
                    "target_segment_ids": ["seg_02"],
                    "confidence": "medium",
                    "basis": "目标路线终点",
                    "source_urls": ["https://example.com/route"],
                }
            ],
            "source_routes": [
                {
                    "label": "甲地到乙地路线",
                    "ordered_nodes": ["甲地", "乙地"],
                    "distance_km": 8,
                    "activity_date": "2025-01-02",
                    "evidence_kind": "route_page",
                    "corridor_role": "core",
                    "target_segment_ids": ["seg_01", "seg_02"],
                    "mapping_confidence": "medium",
                    "facts": ["全程8公里"],
                    "mapping_basis": "共享起终点",
                    "source_urls": ["https://example.com/route"],
                }
            ],
            "conflicts": [],
            "limitations": [],
        }
        with patch.object(
            client,
            "_request",
            return_value={"output_text": json.dumps(model_result)},
        ) as request:
            result = client.infer_place_node_mapping(report, pages)

        prompt = request.call_args.args[0]["input"]
        self.assertIn('"segment_id": "seg_01"', prompt)
        self.assertIn("ordered_nodes", prompt)
        self.assertNotIn("<gpx", prompt.lower())
        self.assertNotIn("坡度", prompt.split("网页来源：", 1)[-1])
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["nodes"][0]["target_km_min"], 5.0)

    def test_editorial_risk_uses_terrain_and_allowlists_citations(self):
        client = DeepSeekClient()
        client.api_key = "test-key"
        report = {
            "route": {
                "name": "测试路线",
                "distance_km": 10,
                "ascent_m": 800,
                "descent_m": 700,
            },
            "terrain_summary": {"grade_abs_p95_percent": 31},
            "place_node_mapping": {
                "status": "completed",
                "nodes": [],
                "source_routes": [
                    {
                        "label": "路线页面",
                        "source_urls": ["https://example.com/route"],
                    }
                ],
                "segment_ledger": [
                    {
                        "segment_id": "seg_01",
                        "evidence_strength": "peripheral",
                        "mapping_confidence": "medium",
                        "supporting_route_count": 1,
                        "facts": ["路线全程10公里"],
                        "source_urls": ["https://example.com/route"],
                    }
                ],
                "limitations": [],
            },
            "segments": [
                {
                    "id": "seg_01",
                    "start_km": 0,
                    "end_km": 5,
                    "terrain": {
                        "grade_abs_mean_percent": 12,
                        "grade_abs_p95_percent": 30,
                        "max_slope_percent": 42,
                        "ascent_m": 400,
                        "descent_m": 350,
                    },
                    "route_status": "insufficient_evidence",
                    "route_existence": {"admitted_track_count": 0},
                }
            ],
        }
        model_result = {
            "scope": "editorial_risk",
            "conclusion": "路况不确定性与陡坡叠加",
            "summary": "目标段缺少连续通过证据，同时坡度突出。",
            "scores": {
                "road_condition": 7.5,
                "terrain": 8.5,
                "endurance": 6.0,
                "overall": 8.2,
            },
            "segments": [
                {
                    "segment_id": "seg_01",
                    "risk_level": "critical",
                    "road_condition_level": "high",
                    "terrain_level": "critical",
                    "endurance_level": "high",
                    "overall_level": "critical",
                    "conclusion": "危险未知段",
                    "rationale": "证据不足与平均坡度12%叠加。",
                    "factual_basis": ["平均坡度12%"],
                    "source_urls": [
                        "https://example.com/route",
                        "https://invented.example/route",
                    ],
                    "mapping_basis": "网页节点与目标路线同名。",
                }
            ],
            "limitations": ["网页旁证不等于几何重合。"],
        }
        pages = [
            {
                "status": "verified",
                "excerpt_matched": True,
                "source_title": "路线页面",
                "final_url": "https://example.com/route",
                "text": "路线全程10公里，局部陡坡。",
                "text_source": "page_body",
            }
        ]
        with patch.object(
            client,
            "_request",
            return_value={"output_text": json.dumps(model_result)},
        ) as request:
            result = client.infer_editorial_risk(report, pages)

        prompt = request.call_args.args[0]["input"]
        self.assertIn('"grade_abs_mean_percent": 12', prompt)
        self.assertNotIn('"max_slope_percent"', prompt)
        self.assertIn('"evidence_strength": "peripheral"', prompt)
        self.assertNotIn("网页正文或搜索摘录", prompt)
        self.assertNotIn("page_text", prompt)
        self.assertNotIn("<gpx", prompt.lower())
        self.assertEqual(result["scores"]["overall"], 8.2)
        self.assertEqual(result["segments"][0]["terrain_level"], "high")
        self.assertEqual(
            result["segments"][0]["source_urls"],
            ["https://example.com/route"],
        )

    def test_core_route_ledger_caps_unsupported_high_road_uncertainty(self):
        client = DeepSeekClient(api_key="test-key")
        report = {
            "route": {"name": "测试路线", "distance_km": 5},
            "terrain_summary": {},
            "place_node_mapping": {
                "status": "completed",
                "nodes": [],
                "source_routes": [
                    {
                        "source_urls": [
                            "https://example.com/a",
                            "https://example.com/b",
                        ]
                    }
                ],
                "segment_ledger": [
                    {
                        "segment_id": "seg_01",
                        "evidence_strength": "core_route",
                        "mapping_confidence": "medium",
                        "supporting_route_count": 2,
                        "facts": ["两条路线覆盖同一核心节点链"],
                        "source_urls": [
                            "https://example.com/a",
                            "https://example.com/b",
                        ],
                    }
                ],
                "limitations": [],
            },
            "segments": [
                {
                    "id": "seg_01",
                    "start_km": 0,
                    "end_km": 5,
                    "terrain": {},
                    "route_status": "insufficient_evidence",
                    "route_existence": {},
                }
            ],
        }
        model_result = {
            "scope": "editorial_risk",
            "conclusion": "测试",
            "summary": "测试",
            "scores": {
                "road_condition": 7,
                "terrain": 4,
                "endurance": 4,
                "overall": 5,
            },
            "segments": [
                {
                    "segment_id": "seg_01",
                    "risk_level": "high",
                    "road_condition_level": "high",
                    "terrain_level": "moderate",
                    "endurance_level": "moderate",
                    "overall_level": "high",
                    "conclusion": "路况不确定",
                    "rationale": "没有几何证据。",
                    "factual_basis": ["两条核心路线旁证"],
                    "source_urls": ["https://example.com/a"],
                    "mapping_basis": "模型自行映射",
                }
            ],
            "limitations": [],
        }
        with patch.object(
            client,
            "_request",
            return_value={"output_text": json.dumps(model_result)},
        ):
            result = client.infer_editorial_risk(report, [])

        segment = result["segments"][0]
        self.assertEqual(segment["road_condition_level"], "moderate")
        self.assertEqual(segment["risk_level"], segment["overall_level"])
        self.assertEqual(
            segment["mapping_basis"],
            "证据账本：core_route，2条去重来源，映射置信度medium。",
        )

    def test_calibrates_reference_route_scores_from_ledger_and_geometry(self):
        strengths = (
            ["core_route"] * 4
            + ["peripheral"] * 3
            + ["weak"] * 3
        )
        report = {
            "route": {
                "distance_km": 47.8,
                "raw_ascent_m": 2397,
                "raw_descent_m": 2885,
            },
            "terrain_summary": {
                "grade_abs_mean_percent": 10.3,
                "grade_abs_p95_percent": 33,
                "max_slope_percent": 68.2,
                "continuous_steep_m": {"30": 600},
            },
            "place_node_mapping": {
                "segment_ledger": [
                    {
                        "segment_id": "seg_{:02d}".format(index + 1),
                        "evidence_strength": strength,
                    }
                    for index, strength in enumerate(strengths)
                ]
            },
            "segments": [
                {
                    "id": "seg_{:02d}".format(index + 1),
                    "start_km": index * 5,
                    "route_existence": {"admitted_track_count": 0},
                    "terrain": {
                        "grade_abs_mean_percent": 10.3,
                        "grade_abs_p95_percent": 33,
                        "ascent_m": 240,
                        "descent_m": 290,
                    },
                }
                for index in range(10)
            ],
        }
        editorial = {
            "scores": {
                "road_condition": 6.8,
                "terrain": 7.2,
                "endurance": 7.8,
                "overall": 7.5,
            },
            "segments": [],
        }

        result = calibrate_editorial_risk(report, editorial)

        self.assertEqual(
            result["scores"],
            {
                "road_condition": 7.5,
                "terrain": 7.2,
                "endurance": 8.5,
                "overall": 7.7,
            },
        )
        self.assertEqual(result["model_scores"]["overall"], 7.5)

    def test_maximum_grade_alone_does_not_raise_terrain_level(self):
        report = {
            "route": {"distance_km": 5},
            "terrain_summary": {
                "grade_abs_mean_percent": 3,
                "grade_abs_p95_percent": 8,
                "max_slope_percent": 90,
                "continuous_steep_m": {},
            },
            "place_node_mapping": {
                "segment_ledger": [
                    {
                        "segment_id": "seg_01",
                        "evidence_strength": "core_route",
                    }
                ]
            },
            "segments": [
                {
                    "id": "seg_01",
                    "start_km": 0,
                    "terrain": {
                        "grade_abs_mean_percent": 3,
                        "grade_abs_p95_percent": 8,
                        "max_slope_percent": 90,
                        "continuous_steep_m": {},
                    },
                    "route_existence": {"admitted_track_count": 1},
                }
            ],
        }
        editorial = {
            "scores": {},
            "segments": [
                {
                    "segment_id": "seg_01",
                    "road_condition_level": "low",
                    "terrain_level": "high",
                    "endurance_level": "low",
                    "overall_level": "high",
                    "risk_level": "high",
                    "conclusion": "模型原结论",
                }
            ],
        }

        result = calibrate_editorial_risk(report, editorial)

        self.assertEqual(result["segments"][0]["terrain_level"], "low")

    def test_calibration_rewrites_conclusion_to_match_final_level(self):
        report = {
            "route": {"distance_km": 5},
            "terrain_summary": {},
            "place_node_mapping": {
                "segment_ledger": [
                    {
                        "segment_id": "seg_01",
                        "evidence_strength": "none",
                        "mapping_confidence": "low",
                        "supporting_route_count": 0,
                    }
                ]
            },
            "segments": [
                {
                    "id": "seg_01",
                    "start_km": 0,
                    "terrain": {
                        "grade_abs_mean_percent": 16,
                        "grade_abs_p95_percent": 40,
                        "max_slope_percent": 60,
                        "ascent_m": 500,
                        "continuous_steep_m": {"30": 300},
                    },
                    "route_existence": {"admitted_track_count": 0},
                }
            ],
        }
        editorial = {
            "scores": {},
            "segments": [
                {
                    "segment_id": "seg_01",
                    "risk_level": "high",
                    "overall_level": "high",
                    "conclusion": "综合风险高",
                }
            ],
        }

        result = calibrate_editorial_risk(report, editorial)
        segment = result["segments"][0]

        self.assertEqual(segment["overall_level"], "critical")
        self.assertEqual(segment["risk_level"], "critical")
        self.assertTrue(segment["conclusion"].startswith("最高风险"))
        self.assertEqual(segment["model_conclusion"], "综合风险高")


class ReportIntegrityTests(unittest.TestCase):
    def _report(self):
        return {
            "route": {"distance_km": 5},
            "segments": [
                {"id": "seg_01", "start_km": 0, "end_km": 5}
            ],
            "clues": [
                {"source": {"url": "https://example.com/a"}}
            ],
            "evidence_summary": {
                "candidate_observation_count": 1,
                "candidate_count": 1,
                "clue_count": 1,
                "verified_web_clue_count": 0,
                "search_result_only_count": 0,
                "blocked_web_clue_count": 0,
            },
            "place_node_mapping": {
                "status": "completed",
                "source_routes": [
                    {
                        "source_urls": ["https://example.com/a"],
                        "distance_km": 5,
                        "coverage_cap_km": 5,
                        "target_segment_ids": ["seg_01"],
                    }
                ],
                "segment_ledger": [
                    {
                        "segment_id": "seg_01",
                        "evidence_strength": "weak",
                    }
                ],
            },
            "editorial_risk": {
                "status": "completed",
                "segments": [
                    {
                        "segment_id": "seg_01",
                        "risk_level": "high",
                        "overall_level": "high",
                        "road_condition_level": "high",
                        "terrain_level": "moderate",
                        "endurance_level": "low",
                        "conclusion": "高风险：网页证据较弱。",
                    }
                ],
            },
        }

    def test_accepts_report_that_satisfies_all_invariants(self):
        result = validate_report_integrity(self._report())

        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["violations"], [])
        self.assertEqual(result["version"], "report-integrity/2.0")

    def test_rejects_level_narrative_and_duplicate_url_violations(self):
        report = self._report()
        report["editorial_risk"]["segments"][0].update(
            {
                "risk_level": "critical",
                "overall_level": "critical",
                "conclusion": "高风险：旧文案。",
            }
        )
        report["clues"].append(
            {"source": {"url": "https://example.com/a/?utm_source=x"}}
        )

        result = validate_report_integrity(report)
        codes = {item["code"] for item in result["violations"]}

        self.assertEqual(result["status"], "failed")
        self.assertIn("NARRATIVE_LEVEL_MISMATCH", codes)
        self.assertIn("DUPLICATE_EVIDENCE_URL", codes)

    def test_rejects_missing_ledger_and_over_cap_source(self):
        report = self._report()
        report["segments"].append(
            {"id": "seg_02", "start_km": 5, "end_km": 10}
        )
        report["place_node_mapping"]["source_routes"][0].update(
            {
                "coverage_cap_km": 5,
                "target_segment_ids": ["seg_01", "seg_02"],
            }
        )

        result = validate_report_integrity(report)
        codes = {item["code"] for item in result["violations"]}

        self.assertIn("MISSING_LEDGER_ROW", codes)
        self.assertIn("SOURCE_COVERAGE_EXCEEDED", codes)

    def test_rejects_inconsistent_evidence_counts(self):
        report = self._report()
        report["evidence_summary"].update(
            {
                "candidate_observation_count": 0,
                "candidate_count": 0,
                "clue_count": 9,
            }
        )

        result = validate_report_integrity(report)
        codes = {item["code"] for item in result["violations"]}

        self.assertIn("EVIDENCE_COUNT_MISMATCH", codes)
        self.assertIn("EVIDENCE_COUNT_ORDER_INVALID", codes)

    def test_editorial_risk_is_primary_without_changing_route_status(self):
        report = {
            "overall": {"conclusion": "旧结论"},
            "segments": [
                {
                    "id": "seg_01",
                    "route_status": "insufficient_evidence",
                    "terrain": {},
                    "terrain_focus": {"level": "high", "facts": []},
                }
            ],
            "editorial_risk": {
                "status": "completed",
                "conclusion": "中后段风险叠加",
                "summary": "网页旁证与坡度共同判断。",
                "scores": {
                    "road_condition": 7.5,
                    "terrain": 8.5,
                    "endurance": 8.5,
                    "overall": 8.2,
                },
                "segments": [
                    {
                        "segment_id": "seg_01",
                        "risk_level": "critical",
                        "conclusion": "危险未知段",
                        "rationale": "证据不足与陡坡叠加。",
                    }
                ],
            },
        }

        result = apply_editorial_risk(report)

        self.assertEqual(
            result["overall"]["conclusion"],
            "综合风险 8.2 / 10",
        )
        self.assertEqual(
            result["overall"]["summary"],
            "中后段风险叠加",
        )
        self.assertEqual(
            result["segments"][0]["route_status"],
            "insufficient_evidence",
        )
        self.assertEqual(
            result["segments"][0]["editorial_risk"]["risk_level"],
            "critical",
        )

    def test_applies_text_mapping_without_changing_route_evidence_status(self):
        report = {
            "segments": [
                {
                    "id": "seg_01",
                    "start_km": 0,
                    "end_km": 5,
                    "route_status": "insufficient_evidence",
                    "terrain": {},
                    "terrain_focus": {"level": "normal", "facts": []},
                    "priority": "unknown",
                },
                {
                    "id": "seg_02",
                    "start_km": 5,
                    "end_km": 10,
                    "route_status": "confirmed_traversed",
                    "terrain": {},
                    "terrain_focus": {"level": "normal", "facts": []},
                    "priority": "normal",
                },
            ],
            "overall": {"priority_segment_id": "seg_01"},
            "web_text_risk": {
                "status": "completed",
                "segments": [
                    {
                        "risk_level": "high",
                        "mapping_status": "approximate_target_segments",
                        "target_segment_ids": ["seg_01", "seg_02"],
                        "facts": ["7.5至9公里为陡下坡"],
                        "source_urls": ["https://example.com/route"],
                        "mapping_basis": "路线节点与总里程相近。",
                    }
                ],
            },
        }

        result = apply_web_text_segment_inference(report)

        self.assertEqual(
            result["segments"][0]["conclusion"],
            "网页文本推断：较高风险",
        )
        self.assertEqual(
            result["segments"][0]["route_status"],
            "insufficient_evidence",
        )
        self.assertNotIn("text_inference", result["segments"][1])
        self.assertEqual(
            result["overall"]["priority_segment_id"],
            "seg_01",
        )

    def test_applies_unknown_risk_mapping_as_information_gap(self):
        report = {
            "segments": [
                {
                    "id": "seg_01",
                    "start_km": 0,
                    "end_km": 5,
                    "route_status": "insufficient_evidence",
                    "terrain": {},
                    "terrain_focus": {"level": "normal", "facts": []},
                    "priority": "unknown",
                }
            ],
            "overall": {"priority_segment_id": "seg_01"},
            "web_text_risk": {
                "status": "completed",
                "segments": [
                    {
                        "risk_level": "unknown",
                        "mapping_status": "approximate_target_segments",
                        "target_segment_ids": ["seg_01"],
                        "facts": ["路线全程约30公里"],
                        "source_urls": ["https://example.com/route"],
                        "mapping_basis": "路线节点和总里程相近。",
                    }
                ],
            },
        }

        result = apply_web_text_segment_inference(report)

        self.assertEqual(
            result["segments"][0]["conclusion"],
            "网页文本推断：风险信息不足",
        )
        self.assertIn(
            "可能有相关路线描述",
            result["overall"]["conclusion"],
        )

    def test_presentation_uses_terrain_without_claiming_route_failure(self):
        report = {
            "segments": [
                {
                    "id": "seg_01",
                    "route_status": "insufficient_evidence",
                    "terrain": {
                        "max_slope_percent": 45,
                        "grade_abs_p95_percent": 31,
                        "ascent_m": 300,
                    },
                    "terrain_focus": {"level": "high", "facts": []},
                    "priority": "unknown",
                    "conclusion": "网页文本推断：风险信息不足",
                },
                {
                    "id": "seg_02",
                    "route_status": "insufficient_evidence",
                    "terrain": {},
                    "terrain_focus": {"level": "normal", "facts": []},
                    "priority": "unknown",
                    "conclusion": "暂无逐段轨迹文件证据",
                },
            ],
            "overall": {
                "conclusion": "风险信息不足",
                "priority_segment_id": "seg_01",
            },
        }

        result = apply_report_presentation(report)

        self.assertEqual(
            result["segments"][0]["presentation"],
            {"priority": "high", "level": "地形突出"},
        )
        self.assertEqual(
            result["segments"][0]["route_status"],
            "insufficient_evidence",
        )
        self.assertEqual(
            result["overall"]["presentation_priority"],
            "high",
        )

    def test_prompt_contains_search_packages_but_no_raw_gpx(self):
        report = {"route": {"name": "测试路线", "distance_km": 1}}
        packages = [{"segment_id": "seg_01", "micro_segments": []}]
        prompt = _prompt(report, packages)

        self.assertIn("原始 GPX 不会提供", prompt)
        self.assertIn("不得返回或推断 segment_id", prompt)
        self.assertNotIn("<gpx", prompt.lower())
        self.assertNotIn("micro_segments", prompt)
        self.assertNotIn('"segment_id"', prompt)

    def test_empty_search_output_triggers_synthesis_request(self):
        client = DeepSeekClient()
        client.api_key = "test-key"
        search_response = {
            "status": "completed",
            "output": [
                {"type": "reasoning", "content": "searched"},
                {"type": "web_search_call", "id": "search_1"},
            ],
            "usage": {"total_tokens": 100},
        }
        final_json = {
            "summary": "检索完成",
            "candidates": [],
        }
        synthesis_response = {
            "status": "completed",
            "output": [
                {
                    "type": "message",
                    "content": [
                        {
                            "type": "output_text",
                            "text": json.dumps(final_json, ensure_ascii=False),
                        }
                    ],
                }
            ],
        }
        report = {
            "route": {
                "name": "测试路线",
                "source_format": "gpx",
                "point_count": 2,
                "distance_km": 1,
            }
        }
        search_package = {
            "segment_id": "seg_01",
            "start_km": 0,
            "end_km": 1,
        }

        events = []
        with patch.object(
            client,
            "_request",
            side_effect=[search_response, synthesis_response],
        ) as request:
            result = client.search(
                report,
                [search_package],
                event_callback=lambda kind, title, data: events.append(
                    (kind, title, data)
                ),
            )

        self.assertEqual(result, final_json)
        self.assertEqual(request.call_count, 2)
        search_payload = request.call_args_list[0].args[0]
        self.assertNotIn("<gpx", search_payload["input"].lower())
        synthesis_payload = request.call_args_list[1].args[0]
        self.assertEqual(synthesis_payload["tool_choice"], "none")
        self.assertEqual(
            synthesis_payload["input"][-1]["content"],
            "Use the completed web-search results above. "
            "Do not search again. Return the final route-level "
            "JSON now. Do not assign candidates to segments.",
        )
        self.assertEqual(
            [event[0] for event in events],
            ["raw_response", "synthesis", "raw_response", "normalized"],
        )

    def test_invalid_sparse_retry_keeps_first_candidates(self):
        client = DeepSeekClient()
        client.api_key = "test-key"
        first = {
            "output_text": json.dumps(
                {
                    "summary": "首轮",
                    "candidates": [
                        {
                            "source_url": "https://example.com/route",
                            "source_title": "路线",
                            "entity_id": "route-1",
                            "track_id": None,
                            "route_file_url": None,
                            "activity_date": None,
                            "excerpt": "路线全程20公里",
                            "matched_anchors": [],
                        }
                    ],
                }
            )
        }
        invalid_retry = {"output_text": "not json", "output": []}
        events = []
        with patch.object(
            client,
            "_request",
            side_effect=[first, invalid_retry],
        ):
            result = client.search(
                {
                    "route": {"name": "测试路线", "distance_km": 20},
                    "search_context": {},
                },
                [],
                event_callback=lambda kind, title, data: events.append(
                    (kind, title, data)
                ),
                retry_empty_candidates=True,
            )

        self.assertEqual(len(result["candidates"]), 1)
        self.assertTrue(
            any(
                event[1].startswith("补充搜索未形成结构化结果")
                for event in events
            )
        )


class FrontendEvidenceContractTests(unittest.TestCase):
    def test_phone_report_uses_average_absolute_grade(self):
        html = (ROOT / "prototype/core-mobile-flow.html").read_text()

        self.assertIn("平均坡度", html)
        self.assertIn("grade_abs_mean_percent", html)
        self.assertNotIn("最大坡度", html)
        self.assertNotIn("segment.terrain.max_slope_percent", html)

    def test_phone_report_separates_web_and_track_counts(self):
        html = (ROOT / "prototype/core-mobile-flow.html").read_text()

        self.assertIn("已核验网页旁证", html)
        self.assertIn("待核实搜索结果", html)
        self.assertIn("可逐段比对轨迹", html)
        self.assertIn("verified_web_clue_count", html)
        self.assertIn("search_result_only_count", html)
        self.assertNotIn("AI 网页文本分段", html)
        self.assertNotIn("web-text-risk", html)

    def test_example_history_card_uses_stable_report(self):
        html = (
            ROOT / "prototype" / "core-mobile-flow.html"
        ).read_text(encoding="utf-8")
        report = json.loads(
            (
                ROOT / "server" / "examples" / "example.json"
            ).read_text(encoding="utf-8")
        )

        self.assertIn('data-history-report="example"', html)
        self.assertIn("/api/reports/${encodeURIComponent(reportId)}", html)
        self.assertIn("segment.presentation?.priority", html)
        self.assertIn("report.overall.presentation_priority", html)
        self.assertIn("const profileHeight = 184", html)
        self.assertIn("const profilePlotTop = 28", html)
        self.assertIn("const profilePlotBottom = 153", html)
        self.assertNotIn('height="142" fill="${color}"', html)
        self.assertIn('data-model="doubao-seed-2.1-pro"', html)
        self.assertEqual(report["report_id"], "example")
        self.assertIsNone(report["job_id"])
        self.assertEqual(
            report["route"]["name"],
            "鹏越野-麻田岭-东甸子梁越野A队",
        )
        self.assertEqual(
            report["editorial_risk"]["scores"],
            {
                "road_condition": 7.5,
                "terrain": 8.5,
                "endurance": 8.5,
                "overall": 8.2,
            },
        )
        self.assertEqual(
            [
                item["evidence_strength"]
                for item in report["place_node_mapping"]["segment_ledger"]
            ],
            [
                "core_route",
                "core_route",
                "core_route",
                "core_route",
                "peripheral",
                "peripheral",
                "peripheral",
                "weak",
                "weak",
                "weak",
            ],
        )
        self.assertEqual(
            [
                item["segment_id"]
                for item in report["editorial_risk"]["segments"]
                if item["overall_level"] == "critical"
            ],
            ["seg_07", "seg_09"],
        )

    def test_legacy_example_is_revalidated_before_delivery(self):
        report = json.loads(
            (
                ROOT / "server" / "examples" / "example.json"
            ).read_text(encoding="utf-8")
        )

        prepared = _prepare_report_for_delivery(report)

        self.assertEqual(prepared["integrity"]["status"], "passed")
        self.assertNotIn(
            "最大坡度",
            json.dumps(prepared["segments"], ensure_ascii=False),
        )
        self.assertTrue(
            all(
                item["terrain"].get("grade_abs_mean_percent") is not None
                for item in prepared["segments"]
            )
        )
        self.assertEqual(prepared["editorial_risk"]["status"], "needs_reanalysis")
        self.assertEqual(prepared["editorial_risk"]["scores"], {})
        self.assertEqual(prepared["legacy_analysis"]["editorial_risk"], report["editorial_risk"])
        self.assertTrue(
            all(
                len(item.get("target_segment_ids", [])) <= 5
                for item in prepared["place_node_mapping"]["source_routes"]
            )
        )


if __name__ == "__main__":
    unittest.main()
