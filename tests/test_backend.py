import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))

from deepseek_client import _retrieve_and_match, merge_ai_result  # noqa: E402
from route_engine import analyze_route  # noqa: E402


class RouteEngineTests(unittest.TestCase):
    def test_parses_gpx_and_calculates_geometry(self):
        content = (ROOT / "tests/fixtures/sample-route.gpx").read_text()
        report, search_packages = analyze_route(content, "sample-route.gpx")

        self.assertEqual(report["route"]["name"], "真实接入测试路线")
        self.assertEqual(report["route"]["point_count"], 5)
        self.assertEqual(report["route"]["distance_km"], 5.9)
        self.assertEqual(report["route"]["ascent_m"], 200)
        self.assertEqual(report["route"]["descent_m"], 140)
        self.assertEqual(len(report["segments"]), 2)
        self.assertEqual(len(search_packages), 2)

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


class EvidenceAdmissionTests(unittest.TestCase):
    def setUp(self):
        content = (ROOT / "tests/fixtures/sample-route.gpx").read_text()
        self.report, _ = analyze_route(content, "sample-route.gpx")

    @staticmethod
    def _candidate(number):
        return {
            "segment_id": "seg_01",
            "type": "partial_overlap",
            "source_url": "https://example.com/track/{}".format(number),
            "source_title": "测试轨迹 {}".format(number),
            "entity_id": "test:{}".format(number),
            "track_id": str(number),
            "activity_date": "2026-08-01",
            "direction": "same",
            "overlap_start_km": 0,
            "overlap_end_km": 5,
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
        merged = merge_ai_result(self.report, ai_result, "deepseek-v4-pro")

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
        merged = merge_ai_result(self.report, ai_result, "deepseek-v4-pro")

        self.assertEqual(merged["evidence_summary"]["admitted_count"], 0)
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
        merged = merge_ai_result(self.report, ai_result, "deepseek-v4-pro")

        self.assertEqual(merged["evidence_summary"]["admitted_count"], 1)

    def test_blocks_private_evidence_urls(self):
        self.assertEqual(
            _retrieve_and_match(
                "http://169.254.169.254/latest/meta-data/",
                "credentials",
            ),
            (False, False),
        )


if __name__ == "__main__":
    unittest.main()
