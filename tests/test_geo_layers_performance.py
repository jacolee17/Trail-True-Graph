"""Unit tests for parallel geo layers, Overpass mirror racing, DEM batch concurrency, and Nominatim fast-fail."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = ROOT / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from geo_risk import geo_layers, report_adapter  # noqa: E402
from geo_risk.config import CANDIDATE_CONFIG  # noqa: E402


def _make_sample_gpx() -> str:
    pts = []
    for i in range(40):
        lat = 28.8000 + i * 0.0025
        lon = 120.9000 + i * 0.0025
        ele = 100.0 + i * 12.0
        pts.append(
            f'<trkpt lat="{lat:.6f}" lon="{lon:.6f}"><ele>{ele:.1f}</ele>'
            f'<time>2026-04-01T08:{i:02d}:00Z</time></trkpt>'
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<gpx version="1.1"><trk><name>测试并发路线</name><trkseg>'
        + "".join(pts)
        + "</trkseg></trk></gpx>"
    )


class GeoLayersPerformanceTests(unittest.TestCase):
    def setUp(self) -> None:
        with geo_layers._ENDPOINT_HEALTH_LOCK:
            geo_layers._ENDPOINT_HEALTH.clear()

    def tearDown(self) -> None:
        with geo_layers._ENDPOINT_HEALTH_LOCK:
            geo_layers._ENDPOINT_HEALTH.clear()

    def test_four_geo_layers_run_concurrently_in_pipeline(self) -> None:
        def slow_dem(*_args, **_kwargs):
            time.sleep(0.22)
            return {"valid": False, "samples": [], "summary": {}, "by_segment": {}}

        def slow_osm(*_args, **_kwargs):
            time.sleep(0.22)
            return {"valid": False, "by_segment": {}, "summary": {}}

        def slow_traces(*_args, **_kwargs):
            time.sleep(0.22)
            return {"valid": False, "by_segment": {}, "summary": {}}

        def slow_nom(*_args, **_kwargs):
            time.sleep(0.22)
            return {"valid": False, "anchors": []}

        with tempfile.TemporaryDirectory() as td:
            with (
                mock.patch.object(report_adapter, "enrich_with_dem", side_effect=slow_dem),
                mock.patch.object(report_adapter, "enrich_with_osm", side_effect=slow_osm),
                mock.patch.object(report_adapter, "enrich_with_osm_traces", side_effect=slow_traces),
                mock.patch.object(report_adapter, "enrich_with_nominatim", side_effect=slow_nom),
            ):
                t0 = time.monotonic()
                report_adapter.run_open_geo_pipeline(
                    content=_make_sample_gpx(),
                    file_name="parallel_test.gpx",
                    cache_dir=td,
                    cfg=CANDIDATE_CONFIG,
                    l1_mode="none",
                )
                elapsed = time.monotonic() - t0
        # Serial would take >= 0.88s; parallel 4-way must finish well under 0.65s
        self.assertLess(elapsed, 0.65)

    def test_overpass_mirror_race_returns_winner_without_waiting_for_slow_mirrors(self) -> None:
        fast_mirror = geo_layers.OVERPASS_MIRRORS[0]
        body = json.dumps({"elements": [{"type": "way", "id": 1, "tags": {"highway": "path"}, "geometry": []}]}).encode("utf-8")

        def fake_urlopen(req, timeout=10):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if url == fast_mirror:
                time.sleep(0.03)
                return io.BytesIO(body)
            # Slow / hung overseas mirrors
            time.sleep(1.5)
            raise TimeoutError("timed out")

        with mock.patch.object(geo_layers.urllib.request, "urlopen", side_effect=fake_urlopen):
            t0 = time.monotonic()
            parsed, mirror = geo_layers._query_overpass("[out:json];node(0,0,1,1);out;", timeout_s=5)
            elapsed = time.monotonic() - t0

        self.assertIsNotNone(parsed)
        self.assertEqual(mirror, fast_mirror)
        # Must NOT block waiting for the 1.5s slow loser mirrors
        self.assertLess(elapsed, 0.5)

    def test_nominatim_circuit_breaker_trips_after_two_failures_and_uses_bigdatacloud_fallback(self) -> None:
        calls = {"nominatim": 0, "bigdatacloud": 0}
        calls_lock = threading.Lock()

        def fake_urlopen(req, timeout=10):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "nominatim.openstreetmap.org" in url:
                with calls_lock:
                    calls["nominatim"] += 1
                raise TimeoutError("nominatim unreachable")
            if "api.bigdatacloud.net" in url:
                with calls_lock:
                    calls["bigdatacloud"] += 1
                payload = {
                    "principalSubdivision": "浙江省",
                    "city": "台州市",
                    "locality": "临海市",
                    "localityInfo": {
                        "administrative": [
                            {"adminLevel": 6, "name": "临海市"},
                            {"adminLevel": 8, "name": "括苍镇"},
                        ]
                    },
                }
                return io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
            raise AssertionError(f"unexpected url: {url}")

        from geo_risk.gpx_parser import parse_and_analyze_route_content

        track = parse_and_analyze_route_content(_make_sample_gpx(), "cb_test.gpx", CANDIDATE_CONFIG)
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(geo_layers.urllib.request, "urlopen", side_effect=fake_urlopen):
                res = geo_layers.enrich_with_nominatim(track, td)

        # Must trip circuit breaker at 2 failures (NOT all 7 targets!)
        self.assertEqual(calls["nominatim"], 2)
        self.assertGreaterEqual(calls["bigdatacloud"], 5)
        self.assertTrue(res["valid"])
        self.assertEqual(res["provider"], "bigdatacloud")
        self.assertEqual(res["anchors"][0]["province"], "浙江省")
        self.assertEqual(res["anchors"][0]["county"], "临海市")
        self.assertTrue(geo_layers._is_endpoint_cooled_down(geo_layers.NOMINATIM_REVERSE_HOST))

    def test_dem_parallel_batches_preserve_exact_order(self) -> None:
        from geo_risk.gpx_parser import parse_and_analyze_route_content

        track = parse_and_analyze_route_content(_make_sample_gpx(), "dem_order.gpx", CANDIDATE_CONFIG)
        seen_batches = 0
        lock = threading.Lock()

        def fake_fetch_batch(lats, lons):
            nonlocal seen_batches
            with lock:
                seen_batches += 1
            # Return deterministic elevation encoded directly from latitude to verify ordering
            time.sleep(0.02)
            return [round(lat * 100.0, 2) for lat in lats]

        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(geo_layers, "_fetch_open_meteo_batch", side_effect=fake_fetch_batch):
                res = geo_layers.enrich_with_dem(track, CANDIDATE_CONFIG, td)

        self.assertTrue(res["valid"])
        self.assertGreaterEqual(seen_batches, 2)
        # First sample has lower latitude than last sample -> DEM elevation must strictly increase
        samples = res["samples"]
        self.assertGreater(len(samples), 10)
        self.assertLess(samples[0]["dem_ele"], samples[-1]["dem_ele"])


if __name__ == "__main__":
    unittest.main()
