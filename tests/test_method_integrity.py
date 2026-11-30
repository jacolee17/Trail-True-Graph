"""Counterexamples from the method review; no network or model dependency."""

import json
import sys
import unittest
from contextlib import ExitStack
from copy import deepcopy
from datetime import date
from pathlib import Path
from unittest.mock import patch
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))

import app
from app import _prepare_report_for_delivery
from deepseek_client import DeepSeekClient, merge_ai_result
from editorial_scoring import calibrate_editorial_risk
from place_node_mapper import empty_place_node_mapping, normalize_place_node_mapping
from report_integrity import validate_report_integrity
from route_engine import analyze_route, parse_route_geometry
from similarity_engine import apply_library_matches, match_segment


def report_fixture():
    report, packages = analyze_route(
        (ROOT / "tests/fixtures/sample-route.gpx").read_text(), "sample.gpx"
    )
    report["place_node_mapping"] = empty_place_node_mapping(report, status="completed")
    return report, packages


def model_fixture(report):
    return {
        "status": "completed",
        "scores": dict.fromkeys(("road_condition", "terrain", "endurance", "overall"), 1),
        "segments": [
            {
                "segment_id": s["id"],
                "risk_level": "low",
                "overall_level": "low",
                "road_condition_level": "low",
                "terrain_level": "low",
                "endurance_level": "low",
                "conclusion": "模型判断",
                "rationale": "网页记载林间路，后程爬升增加体能负荷。",
                "factual_basis": ["网页记载林间路"],
                "source_urls": [],
            }
            for s in report["segments"]
        ],
    }


class MethodIntegrityTests(unittest.TestCase):
    def test_disconnected_coverage_never_becomes_continuous(self):
        pt = lambda m: '<trkpt lat="{}" lon="0"/>'.format(m / 111195)
        target = "<gpx><trk><trkseg>" + "".join(pt(m) for m in range(0, 5001, 1000)) + "</trkseg></trk></gpx>"
        broken = "<gpx><trk>" + "".join(
            "<trkseg>" + pt(m) + pt(m + 800) + "</trkseg>"
            for m in range(0, 5000, 1000)
        ) + "</trk></gpx>"
        report, packages = analyze_route(target, "target.gpx")
        overlap = match_segment(packages[0], parse_route_geometry(broken, "broken.gpx"))
        self.assertFalse(overlap["continuous"])
        result = {
            "matches": [
                {"track": {"track_id": str(i), "name": "broken", "activity_date": date.today().isoformat()},
                 "segments": [{"segment_id": "seg_01", "overlap": overlap}]}
                for i in range(2)
            ],
            "library_track_count": 2, "matched_track_count": 2, "skipped": [],
        }
        apply_library_matches(report, result)
        self.assertEqual(report["segments"][0]["route_existence"]["continuous_track_count"], 0)
        self.assertNotEqual(report["segments"][0]["route_status"], "confirmed_traversed")

    def test_verified_and_blocked_clues_pass_integrity(self):
        for status in ("verified", "blocked"):
            with self.subTest(status=status):
                report, packages = report_fixture()
                merge_ai_result(
                    report,
                    {"candidates": [{"source_url": "https://example.com/route", "source_title": "route",
                                     "entity_id": "a", "excerpt": "route facts"}]},
                    "test", packages, route_file_discoverer=lambda _: None,
                    page_extractor=lambda *args: {
                        "status": status, "excerpt_matched": status == "verified",
                        "final_url": "https://example.com/route", "route_file_urls": [],
                    },
                )
                self.assertEqual(validate_report_integrity(report)["status"], "passed")

    def test_kml_points_and_components_are_separate(self):
        kml = """<kml><Document>
        <Placemark><name>CP</name><Point><coordinates>120.01,30,100</coordinates></Point></Placemark>
        <Placemark><name>Track</name><LineString><coordinates>120,30,100 120,30.01,200</coordinates></LineString></Placemark>
        <Placemark><LineString><coordinates>120.01,30.01,300 120.01,30.02,400</coordinates></LineString></Placemark>
        </Document></kml>"""
        report, _ = analyze_route(kml, "track.kml")
        self.assertEqual(report["route"]["name"], "Track")
        self.assertEqual(report["route"]["point_count"], 4)
        self.assertEqual(report["normalization"]["break_count"], 1)
        self.assertAlmostEqual(report["route"]["distance_km"], 2.2, places=1)

    def test_missing_elevation_keeps_valid_runs_and_marks_unknown(self):
        points = "".join(
            '<trkpt lat="{}" lon="120">{}</trkpt>'.format(
                30 + i * .001, "" if i == 5 else "<ele>{}</ele>".format(100 + i * 40)
            ) for i in range(11)
        )
        report, _ = analyze_route("<gpx><trk><trkseg>" + points + "</trkseg></trk></gpx>", "missing.gpx")
        terrain = report["segments"][0]["terrain"]
        self.assertIsNotNone(terrain["grade_abs_mean_percent"])
        self.assertLess(terrain["elevation_coverage_ratio"], 1)
        report["place_node_mapping"] = empty_place_node_mapping(report, status="completed")
        result = calibrate_editorial_risk(report, model_fixture(report))
        self.assertEqual(result["segments"][0]["terrain_level"], "unknown")
        self.assertIsNone(result["scores"]["terrain"])

    def test_road_evidence_precedence(self):
        report, _ = report_fixture()
        ledger = report["place_node_mapping"]["segment_ledger"][0]
        ledger.update(evidence_strength="core_route", facts=["该段近期封路"])
        result = calibrate_editorial_risk(report, model_fixture(report))
        self.assertEqual(result["segments"][0]["road_condition_level"], "high")
        ledger.update(evidence_strength="none", facts=[])
        report["segments"][0].update(
            route_status="confirmed_traversed",
            route_existence={"admitted_track_count": 2, "continuous_track_count": 2, "recent_track_count": 2},
        )
        result = calibrate_editorial_risk(report, model_fixture(report))
        self.assertEqual(result["segments"][0]["road_condition_level"], "low")

    def test_downhill_coupling_is_not_weaker_than_uphill(self):
        report, _ = report_fixture()
        for ascent, descent in ((600, 0), (0, 600)):
            report["segments"][0]["terrain"].update(
                grade_abs_mean_percent=20, grade_abs_p95_percent=40,
                continuous_steep_m={"30": 500}, ascent_m=ascent, descent_m=descent,
            )
            result = calibrate_editorial_risk(report, model_fixture(report))
            self.assertEqual(result["segments"][0]["risk_level"], "critical")

    def test_failed_mapping_does_not_call_model_or_issue_scores(self):
        report, _ = report_fixture()
        report["place_node_mapping"]["status"] = "failed"
        client = DeepSeekClient(api_key="test")
        with patch.object(client, "_request") as request:
            result = client.infer_editorial_risk(report, [])
        request.assert_not_called()
        self.assertNotEqual(result["status"], "completed")
        self.assertFalse(result["scores"])

    def test_invalid_mapping_json_retries_once_without_guessing(self):
        report, _ = report_fixture()
        client = DeepSeekClient(api_key="test")
        pages = [{
            "source_title": "路线页面", "final_url": "https://example.com/route",
            "status": "verified", "excerpt_matched": True, "text_source": "page_body",
            "text": "这条路线长5公里，经过山口和村庄。",
        }]
        valid = {"nodes": [], "source_routes": [], "conflicts": [], "limitations": []}
        with patch.object(client, "_request", side_effect=[
            {"output_text": '{"nodes":['},
            {"output_text": json.dumps(valid)},
        ]) as request:
            result = client.infer_place_node_mapping(report, pages)
        self.assertEqual(request.call_count, 2)
        self.assertEqual(result["status"], "completed")
        with patch.object(client, "_request", return_value={"output_text": '{"nodes":['}) as request:
            with self.assertRaises(ValueError):
                client.infer_place_node_mapping(report, pages)
        self.assertEqual(request.call_count, 2)

    def test_editorial_bijection(self):
        report, _ = report_fixture()
        good = calibrate_editorial_risk(report, model_fixture(report))
        for items in ([], good["segments"][:-1], [good["segments"][0]] * len(report["segments"])):
            with self.subTest(items=len(items)):
                report["editorial_risk"] = {**good, "segments": items}
                self.assertEqual(validate_report_integrity(report)["status"], "failed")

    def test_model_missing_or_duplicate_segment_rejected(self):
        report, _ = report_fixture()
        client = DeepSeekClient(api_key="test")
        model = model_fixture(report)
        model["segments"] = model["segments"][:1] * len(report["segments"])
        with patch.object(client, "_request", return_value={"output_text": json.dumps(model)}):
            with self.assertRaises(ValueError):
                client.infer_editorial_risk(report, [])

    def test_calibration_is_idempotent_and_preserves_rationale(self):
        report, _ = report_fixture()
        original = model_fixture(report)
        once = calibrate_editorial_risk(report, deepcopy(original))
        twice = calibrate_editorial_risk(report, deepcopy(once))
        self.assertEqual(once, twice)
        self.assertEqual(twice["model_output"]["segments"][0]["rationale"], original["segments"][0]["rationale"])
        self.assertIn("后程爬升", twice["segments"][0]["rationale"])
        self.assertEqual(twice["model_scores"], original["scores"])

    def test_old_passed_report_requires_migration(self):
        report, _ = report_fixture()
        report["integrity"] = {"status": "passed", "violations": []}
        report["editorial_risk"] = model_fixture(report)
        report["segments"][0]["terrain"].pop("grade_abs_mean_percent")
        report["segments"][0]["summary"] = "最大坡度42%"
        migrated = _prepare_report_for_delivery(report)
        self.assertIsNot(migrated, report)
        self.assertIsNone(migrated["segments"][0]["terrain"]["grade_abs_mean_percent"])
        self.assertEqual(migrated["editorial_risk"]["status"], "needs_reanalysis")
        self.assertNotIn("最大坡度", migrated["segments"][0]["summary"])
        self.assertEqual(migrated, _prepare_report_for_delivery(deepcopy(migrated)))

    def test_mapping_quality_and_anchor_clipping(self):
        report = {"route": {"distance_km": 50}, "segments": [
            {"id": "seg_{:02d}".format(i + 1), "start_km": i * 5, "end_km": (i + 1) * 5}
            for i in range(10)
        ], "search_context": {"route_waypoints": [
            {"name": "山口", "segment_id": "seg_09", "distance_km": 42, "offset_m": 0}
        ]}}
        sources = [{"source_url": "https://example.com/" + str(i),
                    "verification_status": "search_excerpt"} for i in range(2)]
        raw = {"source_routes": [
            {"source_urls": [s["source_url"]], "distance_km": 19,
             "evidence_kind": "regional_reference", "corridor_role": "core",
             "mapping_confidence": "high", "ordered_nodes": ["山口"],
             "target_segment_ids": [s["id"] for s in report["segments"]]}
            for s in sources
        ]}
        mapping = normalize_place_node_mapping(report, raw, sources, "test", "test")
        for route in mapping["source_routes"]:
            self.assertEqual(route["verification_status"], "search_excerpt")
            self.assertEqual(route["corridor_role"], "weak")
            self.assertIn("seg_09", route["target_segment_ids"])
            self.assertNotEqual(route["mapping_confidence"], "high")
        self.assertFalse(any(row["evidence_strength"] == "core_route" for row in mapping["segment_ledger"]))

    def test_flat_and_absent_elevation_are_different(self):
        for elevation, expected in (("<ele>100</ele>", "low"), ("", "unknown")):
            content = "<gpx><trk><trkseg>" + "".join(
                '<trkpt lat="{}" lon="120">{}</trkpt>'.format(30 + i * .001, elevation)
                for i in range(3)
            ) + "</trkseg></trk></gpx>"
            report, _ = analyze_route(content, "flat.gpx")
            report["place_node_mapping"] = empty_place_node_mapping(report, status="completed")
            result = calibrate_editorial_risk(report, model_fixture(report))
            self.assertEqual(result["segments"][0]["terrain_level"], expected)

    def test_negated_closure_does_not_override_core_support(self):
        report, _ = report_fixture()
        report["place_node_mapping"]["segment_ledger"][0].update(
            evidence_strength="core_route", facts=["没有封路，路线正常"]
        )
        result = calibrate_editorial_risk(report, model_fixture(report))
        self.assertEqual(result["segments"][0]["road_condition_level"], "low")

    def test_migration_recomputes_mean_from_upload_without_model(self):
        report, _ = report_fixture()
        report["job_id"] = "job_abcd"
        report["segments"][0]["terrain"].pop("grade_abs_mean_percent")
        report["provenance"]["geometry_engine_version"] = "python-stdlib/3.0"
        fake_upload = ROOT / "tests/fixtures/sample-route.gpx"
        with patch("app.UPLOADS") as uploads, patch("app._match_private_library", return_value={
            "matches": [], "library_track_count": 0, "matched_track_count": 0, "skipped": [],
        }):
            uploads.__truediv__.return_value = fake_upload
            prepared = _prepare_report_for_delivery(report)
        self.assertEqual(prepared["geometry_migration"], "recomputed_from_upload")
        self.assertIsNotNone(prepared["segments"][0]["terrain"]["grade_abs_mean_percent"])
        self.assertEqual(prepared["editorial_risk"]["status"], "needs_reanalysis")

    def test_library_facts_enter_risk_prompt_before_inference(self):
        report, packages = report_fixture()
        points = parse_route_geometry(
            (ROOT / "tests/fixtures/sample-route.gpx").read_text(), "sample.gpx"
        )
        matches = [
            {"track": {"track_id": str(i), "name": "reference", "activity_date": date.today().isoformat()},
             "segments": [{"segment_id": p["segment_id"], "overlap": match_segment(p, points)} for p in packages]}
            for i in range(2)
        ]
        library_result = {"matches": matches, "library_track_count": 2, "matched_track_count": 2, "skipped": []}
        client = DeepSeekClient(api_key="test")
        seen = []

        def infer(received, pages, **kwargs):
            seen.append(deepcopy(received))
            return calibrate_editorial_risk(received, model_fixture(received))

        jobs = {"job_test": {
            "job_id": "job_test", "file_name": "sample.gpx", "model": "deepseek-v4-pro",
            "upload_path": str(ROOT / "tests/fixtures/sample-route.gpx"), "ai_logs": [],
        }}
        with ExitStack() as stack:
            stack.enter_context(patch("app.JOBS", jobs))
            stack.enter_context(patch("app.AI_MODE", "deepseek"))
            stack.enter_context(patch.dict(app.MODEL_PROVIDERS, {"deepseek-v4-pro": client}))
            stack.enter_context(patch("app.SEARCH_CACHE", Mock(load=Mock(return_value=None))))
            stack.enter_context(patch("app._match_private_library", return_value=library_result))
            stack.enter_context(patch("app._write_json"))
            stack.enter_context(patch.object(client, "search", return_value={"candidates": []}))
            stack.enter_context(patch.object(client, "infer_place_node_mapping", side_effect=lambda r, *a, **kw: empty_place_node_mapping(r, status="completed")))
            stack.enter_context(patch.object(client, "infer_editorial_risk", side_effect=infer))
            app._process_job("job_test")
        self.assertEqual(jobs["job_test"]["status"], "succeeded", jobs["job_test"].get("error"))
        self.assertEqual(len(seen), 1)
        self.assertTrue(all(s["route_status"] == "confirmed_traversed" for s in seen[0]["segments"]))
        self.assertEqual(jobs["job_test"]["report"]["evidence_summary"]["candidate_count"], 0)
        self.assertEqual(jobs["job_test"]["report"]["evidence_summary"]["admitted_count"], 2)

    def test_regional_and_duplicate_verified_sources_cannot_make_core(self):
        report, _ = report_fixture()
        sources = [{"source_url": "https://example.com/" + str(i),
                    "verification_status": "verified_page_body", "content_hash": "same-body"} for i in range(2)]
        for kind in ("route_page", "regional_reference"):
            raw = {"source_routes": [{
                "source_urls": [s["source_url"]], "distance_km": 5,
                "evidence_kind": kind, "corridor_role": "core",
                "mapping_confidence": "high", "ordered_nodes": [],
                "target_segment_ids": ["seg_01"],
            } for s in sources]}
            mapping = normalize_place_node_mapping(report, raw, sources, "test", "test")
            self.assertNotEqual(mapping["segment_ledger"][0]["evidence_strength"], "core_route")


if __name__ == "__main__":
    unittest.main()
