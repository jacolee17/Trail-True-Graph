"""Unit tests for parallel geo layers, Overpass mirror racing, DEM batch concurrency, and Nominatim fast-fail."""

from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = ROOT / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from geo_risk import geo_layers, report_adapter  # noqa: E402
from geo_risk.config import CANDIDATE_CONFIG  # noqa: E402


def _make_sample_gpx(base_lat: float = 28.8000, base_lon: float = 120.9000, name: str = "测试并发路线") -> str:
    pts = []
    for i in range(40):
        lat = base_lat + i * 0.0025
        lon = base_lon + i * 0.0025
        ele = 100.0 + i * 12.0
        pts.append(
            f'<trkpt lat="{lat:.6f}" lon="{lon:.6f}"><ele>{ele:.1f}</ele>'
            f'<time>2026-04-01T08:{i:02d}:00Z</time></trkpt>'
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<gpx version="1.1"><trk><name>{name}</name><trkseg>'
        + "".join(pts)
        + "</trkseg></trk></gpx>"
    )


_GEOCODE_ENV_KEYS = (
    "AMAP_WEB_KEY",
    "AMAP_WEB_SECRET",
    "TENCENT_MAP_KEY",
    "TENCENT_MAP_SK",
    "TRAIL_GEOCODE_PROVIDER",
)


class GeoLayersPerformanceTests(unittest.TestCase):
    def setUp(self) -> None:
        with geo_layers._ENDPOINT_HEALTH_LOCK:
            geo_layers._ENDPOINT_HEALTH.clear()

    def tearDown(self) -> None:
        with geo_layers._ENDPOINT_HEALTH_LOCK:
            geo_layers._ENDPOINT_HEALTH.clear()

    def _clean_geocode_env(self, overrides: dict[str, str] | None = None):
        env = {k: "" for k in _GEOCODE_ENV_KEYS}
        if overrides:
            env.update(overrides)
        return mock.patch.dict(os.environ, env, clear=False)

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
            with self._clean_geocode_env(), mock.patch.object(
                geo_layers.urllib.request, "urlopen", side_effect=fake_urlopen
            ):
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

    def test_wgs84_to_gcj02_china_vs_overseas(self) -> None:
        g_lat, g_lon = geo_layers._wgs84_to_gcj02(39.9087, 116.3975)
        # Beijing WGS-84 -> GCJ-02 shifts northeast by ~+0.0014 lat / +0.0062 lon
        self.assertAlmostEqual(g_lat - 39.9087, 0.0014, delta=0.0005)
        self.assertAlmostEqual(g_lon - 116.3975, 0.0062, delta=0.0005)
        # Overseas coordinates (Zurich) must remain untouched
        z_lat, z_lon = geo_layers._wgs84_to_gcj02(47.3769, 8.5417)
        self.assertEqual((z_lat, z_lon), (47.3769, 8.5417))

    def test_amap_batch_reverse_geocode_single_request_signature_and_empty_city_list(self) -> None:
        from geo_risk.gpx_parser import parse_and_analyze_route_content

        track = parse_and_analyze_route_content(
            _make_sample_gpx(base_lat=40.4200, base_lon=116.5200, name="北京怀柔线"),
            "huairou.gpx",
            CANDIDATE_CONFIG,
        )
        seen_urls: list[str] = []

        def fake_urlopen(req, timeout=10):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            seen_urls.append(url)
            self.assertIn("restapi.amap.com/v3/geocode/regeo", url)
            parsed = urllib.parse.urlparse(url)
            qs = urllib.parse.parse_qs(parsed.query)
            self.assertEqual(qs["batch"][0], "true")
            # Verify MD5 signature over sorted raw params + secret
            sig = qs.pop("sig")[0]
            raw_qs = "&".join(f"{k}={qs[k][0]}" for k in sorted(qs.keys()))
            expected_sig = hashlib.md5((raw_qs + "amap_secret_xyz").encode("utf-8")).hexdigest()
            self.assertEqual(sig, expected_sig)

            loc_parts = qs["location"][0].split("|")
            # First location must be lon,lat in GCJ-02 (not raw WGS-84)
            lon0, lat0 = (float(x) for x in loc_parts[0].split(","))
            exp_lat0, exp_lon0 = geo_layers._wgs84_to_gcj02(
                track["resampled"]["lats"][0], track["resampled"]["lons"][0]
            )
            self.assertAlmostEqual(lat0, exp_lat0, places=5)
            self.assertAlmostEqual(lon0, exp_lon0, places=5)

            regeocodes = [
                {
                    "formatted_address": "北京市怀柔区渤海镇箭扣村",
                    "addressComponent": {
                        "province": "北京市",
                        "city": [],  # Amap municipality quirk: empty JSON list!
                        "district": "怀柔区",
                        "township": "渤海镇",
                        "neighborhood": {"name": []},
                        "streetNumber": {"street": []},
                    },
                }
                for _ in loc_parts
            ]
            return io.BytesIO(
                json.dumps({"status": "1", "info": "OK", "regeocodes": regeocodes}, ensure_ascii=False).encode("utf-8")
            )

        with tempfile.TemporaryDirectory() as td:
            with (
                self._clean_geocode_env({"AMAP_WEB_KEY": "amap_k1", "AMAP_WEB_SECRET": "amap_secret_xyz"}),
                mock.patch.object(geo_layers.urllib.request, "urlopen", side_effect=fake_urlopen),
            ):
                res = geo_layers.enrich_with_nominatim(track, td)

        # All anchors resolved in 1 single batch HTTP request
        self.assertEqual(len(seen_urls), 1)
        self.assertTrue(res["valid"])
        self.assertEqual(res["provider"], "amap")
        self.assertGreaterEqual(len(res["anchors"]), 5)
        a0 = res["anchors"][0]
        self.assertEqual(a0["province"], "北京市")
        self.assertEqual(a0["city"], "北京市")
        self.assertEqual(a0["county"], "怀柔区")
        self.assertEqual(a0["name"], "渤海镇")
        # Stored coordinates remain WGS-84
        self.assertAlmostEqual(a0["lat"], round(track["resampled"]["lats"][0], 5), places=5)

    def test_tencent_reverse_geocode_signature_qps_retry_and_preference(self) -> None:
        from geo_risk.gpx_parser import parse_and_analyze_route_content

        track = parse_and_analyze_route_content(_make_sample_gpx(), "kuocang.gpx", CANDIDATE_CONFIG)
        lock = threading.Lock()
        call_count = 0
        retried_once = False

        def fake_urlopen(req, timeout=10):
            nonlocal call_count, retried_once
            url = req.full_url if hasattr(req, "full_url") else str(req)
            self.assertIn("apis.map.qq.com/ws/geocoder/v1", url)
            parsed = urllib.parse.urlparse(url)
            qs = urllib.parse.parse_qs(parsed.query)
            sig = qs.pop("sig")[0]
            raw_qs = "&".join(f"{k}={qs[k][0]}" for k in sorted(qs.keys()))
            expected_sig = hashlib.md5(f"/ws/geocoder/v1?{raw_qs}tx_sk_999".encode("utf-8")).hexdigest()
            self.assertEqual(sig, expected_sig)

            # Verify Tencent lat,lon ordering in GCJ-02
            lat_v, lon_v = (float(x) for x in qs["location"][0].split(","))
            self.assertTrue(28.0 < lat_v < 30.0)
            self.assertTrue(120.0 < lon_v < 122.0)

            with lock:
                call_count += 1
                if call_count == 2 and not retried_once:
                    retried_once = True
                    return io.BytesIO(
                        json.dumps({"status": 120, "message": "此key每秒请求量已达到上限"}, ensure_ascii=False).encode("utf-8")
                    )

            payload = {
                "status": 0,
                "message": "Success",
                "result": {
                    "address": "浙江省台州市临海市括苍镇",
                    "formatted_addresses": {"recommend": "临海市括苍山风景区附近"},
                    "address_component": {
                        "province": "浙江省",
                        "city": "台州市",
                        "district": "临海市",
                        "street": "",
                    },
                    "address_reference": {
                        "town": {"title": "括苍镇"},
                        "landmark_l2": {"title": "括苍山风景区"},
                    },
                },
            }
            return io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8"))

        with tempfile.TemporaryDirectory() as td:
            with (
                self._clean_geocode_env({
                    "AMAP_WEB_KEY": "unused_amap",
                    "TENCENT_MAP_KEY": "tx_key_123",
                    "TENCENT_MAP_SK": "tx_sk_999",
                    "TRAIL_GEOCODE_PROVIDER": "tencent",
                }),
                mock.patch.object(geo_layers.time, "sleep", return_value=None),
                mock.patch.object(geo_layers.urllib.request, "urlopen", side_effect=fake_urlopen),
            ):
                res = geo_layers.enrich_with_nominatim(track, td)

        self.assertTrue(retried_once)
        self.assertTrue(res["valid"])
        self.assertEqual(res["provider"], "tencent")
        self.assertTrue(all(a.get("display_name") for a in res["anchors"]))
        self.assertEqual(res["anchors"][0]["province"], "浙江省")
        self.assertEqual(res["anchors"][0]["city"], "台州市")
        self.assertEqual(res["anchors"][0]["county"], "临海市")
        self.assertEqual(res["anchors"][0]["name"], "括苍山风景区")

    def test_domestic_fallback_from_amap_to_tencent_on_amap_error(self) -> None:
        from geo_risk.gpx_parser import parse_and_analyze_route_content

        track = parse_and_analyze_route_content(_make_sample_gpx(), "fallback_tx.gpx", CANDIDATE_CONFIG)
        hits = {"amap": 0, "tencent": 0}
        lock = threading.Lock()

        def fake_urlopen(req, timeout=10):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "restapi.amap.com" in url:
                with lock:
                    hits["amap"] += 1
                return io.BytesIO(
                    json.dumps({"status": "0", "infocode": "10001", "info": "INVALID_USER_KEY"}).encode("utf-8")
                )
            if "apis.map.qq.com" in url:
                with lock:
                    hits["tencent"] += 1
                payload = {
                    "status": 0,
                    "result": {
                        "address": "浙江省台州市临海市",
                        "address_component": {"province": "浙江省", "city": "台州市", "district": "临海市"},
                        "address_reference": {"town": {"title": "括苍镇"}},
                    },
                }
                return io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
            raise AssertionError(f"unexpected url: {url}")

        with tempfile.TemporaryDirectory() as td:
            with (
                self._clean_geocode_env({
                    "AMAP_WEB_KEY": "bad_amap_key",
                    "TENCENT_MAP_KEY": "good_tx_key",
                    "TRAIL_GEOCODE_PROVIDER": "auto",
                }),
                mock.patch.object(geo_layers.urllib.request, "urlopen", side_effect=fake_urlopen),
            ):
                res = geo_layers.enrich_with_nominatim(track, td)

        self.assertEqual(hits["amap"], 1)
        self.assertGreaterEqual(hits["tencent"], 5)
        self.assertTrue(res["valid"])
        self.assertEqual(res["provider"], "tencent")
        self.assertTrue(geo_layers._is_endpoint_cooled_down(geo_layers.AMAP_REGEO_URL))

    def test_overseas_track_skips_domestic_providers_and_uses_nominatim(self) -> None:
        from geo_risk.gpx_parser import parse_and_analyze_route_content

        track = parse_and_analyze_route_content(
            _make_sample_gpx(base_lat=46.5500, base_lon=7.9000, name="Swiss Alps"),
            "alps.gpx",
            CANDIDATE_CONFIG,
        )

        def fake_urlopen(req, timeout=10):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "restapi.amap.com" in url or "apis.map.qq.com" in url:
                raise AssertionError(f"domestic provider must not be called for overseas track: {url}")
            self.assertIn("nominatim.openstreetmap.org", url)
            payload = {
                "name": "Lauterbrunnen",
                "display_name": "Lauterbrunnen, Bern, Switzerland",
                "address": {"state": "Bern", "county": "Interlaken-Oberhasli", "village": "Lauterbrunnen"},
            }
            return io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8"))

        with tempfile.TemporaryDirectory() as td:
            with (
                self._clean_geocode_env({"AMAP_WEB_KEY": "amap_k", "TENCENT_MAP_KEY": "tx_k"}),
                mock.patch.object(geo_layers.time, "sleep", return_value=None),
                mock.patch.object(geo_layers.urllib.request, "urlopen", side_effect=fake_urlopen),
            ):
                res = geo_layers.enrich_with_nominatim(track, td)

        self.assertTrue(res["valid"])
        self.assertEqual(res["provider"], "nominatim")
        self.assertEqual(res["anchors"][0]["name"], "Lauterbrunnen")

    def test_bigdatacloud_cache_auto_upgrades_when_domestic_key_added(self) -> None:
        from geo_risk.gpx_parser import parse_and_analyze_route_content

        track = parse_and_analyze_route_content(_make_sample_gpx(), "upgrade_cache.gpx", CANDIDATE_CONFIG)

        def fake_urlopen(req, timeout=10):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "nominatim.openstreetmap.org" in url:
                raise TimeoutError("blocked")
            if "api.bigdatacloud.net" in url:
                return io.BytesIO(
                    json.dumps({"principalSubdivision": "浙江省", "city": "台州市", "locality": "临海市"}).encode("utf-8")
                )
            if "restapi.amap.com" in url:
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
                cnt = len(qs["location"][0].split("|"))
                return io.BytesIO(
                    json.dumps({
                        "status": "1",
                        "regeocodes": [
                            {
                                "formatted_address": "浙江省台州市临海市括苍镇",
                                "addressComponent": {
                                    "province": "浙江省",
                                    "city": "台州市",
                                    "district": "临海市",
                                    "township": "括苍镇",
                                },
                            }
                            for _ in range(cnt)
                        ],
                    }, ensure_ascii=False).encode("utf-8")
                )
            raise AssertionError(f"unexpected url: {url}")

        with tempfile.TemporaryDirectory() as td:
            with (
                self._clean_geocode_env(),
                mock.patch.object(geo_layers.urllib.request, "urlopen", side_effect=fake_urlopen),
            ):
                res1 = geo_layers.enrich_with_nominatim(track, td)
            self.assertEqual(res1["provider"], "bigdatacloud")

            with (
                self._clean_geocode_env({"AMAP_WEB_KEY": "new_amap_key"}),
                mock.patch.object(geo_layers.urllib.request, "urlopen", side_effect=fake_urlopen),
            ):
                res2 = geo_layers.enrich_with_nominatim(track, td)
                status = geo_layers.get_reverse_geocode_status()

        self.assertTrue(res2["valid"])
        self.assertEqual(res2["provider"], "amap")
        self.assertEqual(res2["anchors"][0]["name"], "括苍镇")
        self.assertEqual(status["active_china_primary"], "amap")
        self.assertTrue(status["amap_configured"])
        self.assertFalse(status["tencent_configured"])


if __name__ == "__main__":
    unittest.main()
