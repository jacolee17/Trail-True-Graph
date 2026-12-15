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
        with geo_layers._HOST_SEM_LOCK:
            geo_layers._HOST_SEMAPHORES.clear()

    def tearDown(self) -> None:
        with geo_layers._ENDPOINT_HEALTH_LOCK:
            geo_layers._ENDPOINT_HEALTH.clear()
        with geo_layers._HOST_SEM_LOCK:
            geo_layers._HOST_SEMAPHORES.clear()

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

    def test_select_overpass_mirrors_deduplicated_asia_and_env_override(self) -> None:
        with mock.patch.dict(os.environ, {"TRAIL_OVERPASS_MIRRORS": ""}, clear=False):
            # Legacy redirecting aliases must NOT be in default mirrors
            self.assertNotIn("https://overpass.kumi.systems/api/interpreter", geo_layers.OVERPASS_MIRRORS)
            self.assertNotIn("https://maps.mail.ru/osm/tools/overpass/api/interpreter", geo_layers.OVERPASS_MIRRORS)
            # China/Asia bbox auto-adds Asia Overpass mirror
            asia_mirrors = geo_layers._select_overpass_mirrors(28.7, 120.8, 28.9, 121.0)
            self.assertIn(geo_layers.OVERPASS_ASIA_MIRROR, asia_mirrors)
            # Europe bbox skips Asia-only mirror
            eu_mirrors = geo_layers._select_overpass_mirrors(46.5, 7.8, 46.7, 8.0)
            self.assertNotIn(geo_layers.OVERPASS_ASIA_MIRROR, eu_mirrors)

        with mock.patch.dict(
            os.environ,
            {"TRAIL_OVERPASS_MIRRORS": "https://custom1.example/interpreter, https://custom2.example/interpreter"},
            clear=False,
        ):
            custom = geo_layers._select_overpass_mirrors(28.7, 120.8, 28.9, 121.0)
            self.assertEqual(
                custom,
                ["https://custom1.example/interpreter", "https://custom2.example/interpreter"],
            )

    def test_overpass_redirect_post_body_drop_recovers_via_get_fallback(self) -> None:
        class _RedirectResp(io.BytesIO):
            def __init__(self, payload: bytes, final_url: str) -> None:
                super().__init__(payload)
                self._final_url = final_url

            def geturl(self) -> str:
                return self._final_url

        seen_calls: list[tuple[str, bool]] = []
        valid_json = json.dumps(
            {"elements": [{"type": "way", "id": 42, "tags": {"highway": "path"}, "geometry": []}]}
        ).encode("utf-8")

        def fake_urlopen(req, timeout=10):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            has_body = getattr(req, "data", None) is not None
            seen_calls.append((url, has_body))
            if has_body:
                # Simulate 301 redirect stripping POST body -> HTML page from target URL
                return _RedirectResp(
                    b'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE html><html><title>Overpass</title></html>',
                    "https://overpass.private.coffee/api/interpreter",
                )
            self.assertTrue(url.startswith("https://overpass.private.coffee/api/interpreter?data="))
            return _RedirectResp(valid_json, url)

        with mock.patch.object(geo_layers.urllib.request, "urlopen", side_effect=fake_urlopen):
            data = urllib.parse.urlencode({"data": '[out:json][timeout:18];way["highway"](28,120,28.1,120.1);out geom;'}).encode("utf-8")
            parsed, used = geo_layers._query_single_overpass(
                "https://old-alias.example/api/interpreter", data, 18
            )

        self.assertIsNotNone(parsed)
        self.assertEqual(used, "https://old-alias.example/api/interpreter")
        self.assertEqual(len(seen_calls), 2)
        self.assertTrue(seen_calls[0][1])   # First attempt POST
        self.assertFalse(seen_calls[1][1])  # Automatic retry GET ?data=...

    def test_per_host_semaphore_prevents_concurrent_burst_on_same_mirror(self) -> None:
        mirror = "https://maps.vk.com/osm/tools/overpass/api/interpreter"
        state = {"in_flight": 0, "max_in_flight": 0}
        lock = threading.Lock()
        body = json.dumps({"elements": []}).encode("utf-8")

        def fake_urlopen(req, timeout=10):
            with lock:
                state["in_flight"] += 1
                state["max_in_flight"] = max(state["max_in_flight"], state["in_flight"])
            try:
                time.sleep(0.08)
                return io.BytesIO(body)
            finally:
                with lock:
                    state["in_flight"] -= 1

        data = urllib.parse.urlencode({"data": "[out:json];out;"}).encode("utf-8")
        with mock.patch.object(geo_layers.urllib.request, "urlopen", side_effect=fake_urlopen):
            from concurrent.futures import ThreadPoolExecutor

            with ThreadPoolExecutor(max_workers=3) as ex:
                futs = [ex.submit(geo_layers._query_single_overpass, mirror, data, 10) for _ in range(3)]
                results = [f.result() for f in futs]

        self.assertTrue(all(r[0] is not None for r in results))
        self.assertEqual(state["max_in_flight"], 1)

    def test_fetch_osm_bbox_falls_back_to_wave3_highway_only_query(self) -> None:
        seen_queries: list[str] = []
        hw_body = json.dumps(
            {
                "elements": [
                    {
                        "type": "way",
                        "id": 99,
                        "tags": {"highway": "path"},
                        "geometry": [{"lat": 28.80, "lon": 120.90}, {"lat": 28.81, "lon": 120.91}],
                    }
                ]
            }
        ).encode("utf-8")

        def fake_urlopen(req, timeout=10):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "api.openstreetmap.org" in url:
                raise TimeoutError("osm v0.6 timed out")
            raw_data = (req.data or b"").decode("utf-8", errors="replace")
            q = urllib.parse.parse_qs(raw_data).get("data", [""])[0]
            seen_queries.append(q)
            if 'node["natural"' in q:
                # Wave 1 (full) and Wave 2 (lite) fail with 504
                raise TimeoutError("504 gateway timeout")
            # Wave 3 (highway-only) succeeds
            return io.BytesIO(hw_body)

        with (
            mock.patch.object(geo_layers.time, "sleep", return_value=None),
            mock.patch.object(geo_layers.urllib.request, "urlopen", side_effect=fake_urlopen),
        ):
            els, info = geo_layers._fetch_osm_bbox_elements(28.80, 120.90, 28.85, 120.95)

        self.assertIsNotNone(els)
        self.assertEqual(len(els), 1)
        self.assertIn("(hw-only)", info)
        self.assertTrue(any('node["natural"' in q for q in seen_queries))
        self.assertTrue(any('way["highway"]' in q and 'node["natural"' not in q for q in seen_queries))

    def test_enrich_with_osm_preserves_partial_tiles_without_penalizing_uncovered_segments(self) -> None:
        from geo_risk.gpx_parser import parse_and_analyze_route_content

        # Build a ~35 km track spanning > 0.18 deg so _build_osm_corridor_bboxes produces >= 2 tiles
        pts = []
        for i in range(120):
            lat = 28.8000 + i * 0.0025  # 0.30 deg span (~33 km)
            lon = 120.9000 + i * 0.0010
            pts.append(
                f'<trkpt lat="{lat:.6f}" lon="{lon:.6f}"><ele>{200.0 + i * 5:.1f}</ele>'
                f'<time>2026-04-01T08:{i // 60:02d}:{i % 60:02d}Z</time></trkpt>'
            )
        long_gpx = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<gpx version="1.1"><trk><name>长线测试</name><trkseg>'
            + "".join(pts)
            + "</trkseg></trk></gpx>"
        )
        track = parse_and_analyze_route_content(long_gpx, "long_partial.gpx", CANDIDATE_CONFIG)
        boxes = geo_layers._build_osm_corridor_bboxes(track, CANDIDATE_CONFIG.osm_bbox_pad_deg)
        self.assertGreaterEqual(len(boxes), 2)

        def fake_fetch_bbox(s_lat, w_lon, n_lat, e_lon, **_kwargs):
            # Only first (southern) tile succeeds with a matching trail; northern tile fails
            if s_lat <= boxes[0][0] + 1e-4:
                geom = [
                    {"lat": 28.8000 + i * 0.0025, "lon": 120.9000 + i * 0.0010}
                    for i in range(70)
                ]
                return (
                    [{"type": "way", "id": 1, "tags": {"highway": "path", "name": "古道"}, "geometry": geom}],
                    "https://maps.vk.com/osm/tools/overpass/api/interpreter",
                )
            return None, "simulated tile failure"

        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(geo_layers, "_fetch_osm_bbox_elements", side_effect=fake_fetch_bbox):
                res = geo_layers.enrich_with_osm(track, CANDIDATE_CONFIG, td)
                cache_files = list(Path(td).glob("osm_geom_v2_*.json*"))

        self.assertTrue(res["valid"])
        self.assertIn("partial", res["mirror_used"])
        self.assertEqual(res["summary"].get("partial_tiles"), f"1/{len(boxes)}")
        # Early segments inside succeeded tile have high road match
        first_seg_idx = track["segments"][0]["seg_idx"]
        last_seg_idx = track["segments"][-1]["seg_idx"]
        self.assertIn(first_seg_idx, res["by_segment"])
        self.assertGreaterEqual(res["by_segment"][first_seg_idx]["osm_match_ratio"], 0.9)
        # Uncovered northern segment must NOT be falsely scored as off_osm (omitted -> pending)
        self.assertNotIn(last_seg_idx, res["by_segment"])
        # Partial results must NOT poison disk cache
        self.assertEqual(cache_files, [])

    def test_osm_traces_timeout_marks_service_unavailable_without_poisoning_cache(self) -> None:
        from geo_risk.gpx_parser import parse_and_analyze_route_content

        gpx = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<gpx version="1.1"><trk><name>亚丁测试</name><trkseg>'
            '<trkpt lat="28.3900" lon="100.3500"><ele>4100</ele></trkpt>'
            '<trkpt lat="28.3950" lon="100.3520"><ele>4200</ele></trkpt>'
            '<trkpt lat="28.4000" lon="100.3540"><ele>4300</ele></trkpt>'
            '</trkseg></trk></gpx>'
        )
        track = parse_and_analyze_route_content(gpx, "yading_test.gpx", CANDIDATE_CONFIG)
        fake_trace = {
            "id": "p0_t0_s0_c0",
            "name": "yading_2025.gpx",
            "years": [2025],
            "pts": [[28.3900, 100.3500, 2025], [28.3950, 100.3520, 2025], [28.4000, 100.3540, 2025]],
        }

        with tempfile.TemporaryDirectory() as td:
            # First call: network timeout -> valid=False, service_unavailable=True, NO cache written
            with mock.patch.object(
                geo_layers,
                "_fetch_osm_trace_tile",
                return_value=([], False, "timeout:timed out"),
            ):
                res_fail = geo_layers.enrich_with_osm_traces(track, CANDIDATE_CONFIG, td)
                cache_after_fail = list(Path(td).glob("osm_traces_v2_*.json*"))

            self.assertFalse(res_fail["valid"])
            self.assertTrue(res_fail["summary"].get("service_unavailable"))
            self.assertIn("timeout", str(res_fail.get("reason") or ""))
            self.assertEqual(cache_after_fail, [])

            # Second call: service recovers -> succeeds and writes v2 cache
            with mock.patch.object(
                geo_layers,
                "_fetch_osm_trace_tile",
                return_value=([dict(fake_trace)], True, None),
            ):
                res_ok = geo_layers.enrich_with_osm_traces(track, CANDIDATE_CONFIG, td)
                cache_after_ok = list(Path(td).glob("osm_traces_v2_*.json*"))

            self.assertTrue(res_ok["valid"])
            self.assertFalse(res_ok["summary"].get("service_unavailable"))
            self.assertEqual(res_ok["summary"].get("raw_trace_segments_fetched"), 1)
            self.assertGreater(res_ok["summary"].get("overall_trace_coverage_pct", 0.0), 0.0)
            self.assertEqual(len(cache_after_ok), 1)

    def test_direct_openstreetmap_timeout_is_60s_and_supports_gzip(self) -> None:
        import gzip

        seen_timeouts: dict[str, list[int]] = {"traces": [], "map": []}

        class _FakeGzipResp:
            def __init__(self, payload: bytes, gzipped: bool = False) -> None:
                self._data = gzip.compress(payload) if gzipped else payload
                self.headers = {"Content-Encoding": "gzip"} if gzipped else {}

            def read(self) -> bytes:
                return self._data

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        map_payload = json.dumps(
            {
                "elements": [
                    {"type": "node", "id": 1, "lat": 28.80, "lon": 120.90},
                    {"type": "node", "id": 2, "lat": 28.81, "lon": 120.91},
                    {"type": "way", "id": 10, "nodes": [1, 2], "tags": {"highway": "path"}},
                ]
            }
        ).encode("utf-8")
        gpx_payload = (
            b'<?xml version="1.0" encoding="UTF-8"?>'
            b'<gpx version="1.0"><trk><name>t</name><trkseg>'
            b'<trkpt lat="28.800" lon="120.900"><time>2025-05-01T00:00:00Z</time></trkpt>'
            b'<trkpt lat="28.801" lon="120.901"><time>2025-05-01T00:01:00Z</time></trkpt>'
            b'<trkpt lat="28.802" lon="120.902"><time>2025-05-01T00:02:00Z</time></trkpt>'
            b'</trkseg></trk></gpx>'
        )

        def fake_urlopen_ok(req, timeout=None):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "/api/0.6/trackpoints" in url:
                seen_timeouts["traces"].append(timeout)
                return _FakeGzipResp(gpx_payload, gzipped=True)
            if "/api/0.6/map.json" in url:
                seen_timeouts["map"].append(timeout)
                return _FakeGzipResp(map_payload, gzipped=True)
            raise AssertionError(f"Unexpected URL: {url}")

        with (
            mock.patch.dict(os.environ, {}, clear=False),
            mock.patch.object(geo_layers.urllib.request, "urlopen", side_effect=fake_urlopen_ok),
        ):
            os.environ.pop("TRAIL_OSM_DIRECT_TIMEOUT_S", None)
            traces, ok, err = geo_layers._fetch_osm_trace_tile(28.80, 120.90, 28.82, 120.92, max_pages=1)
            els, info = geo_layers._fetch_osm_v06_map_elements(28.80, 120.90, 28.82, 120.92)

        self.assertTrue(ok)
        self.assertIsNone(err)
        self.assertEqual(len(traces), 1)
        self.assertEqual(seen_timeouts["traces"], [60])
        self.assertIsNotNone(els)
        self.assertEqual(info, "api.openstreetmap.org/api/0.6/map")
        self.assertEqual(seen_timeouts["map"], [60])

        # TimeoutError must not trigger a second 60s retry on OSM v0.6 map
        timeout_calls = 0

        def fake_urlopen_timeout(req, timeout=None):
            nonlocal timeout_calls
            timeout_calls += 1
            raise TimeoutError("timed out")

        with mock.patch.object(geo_layers.urllib.request, "urlopen", side_effect=fake_urlopen_timeout):
            els2, err2 = geo_layers._fetch_osm_v06_map_elements(28.80, 120.90, 28.82, 120.92, attempts=2)

        self.assertIsNone(els2)
        self.assertIn("timed out", err2)
        self.assertEqual(timeout_calls, 1)

    def test_osm_traces_does_not_retry_on_ipv6_network_unreachable_or_sni_rst(self) -> None:
        calls = 0

        def fake_urlopen_enetunreach(req, timeout=None):
            nonlocal calls
            calls += 1
            raise urllib.error.URLError(OSError(101, "Network is unreachable"))

        with (
            mock.patch.dict(os.environ, {}, clear=False),
            mock.patch.object(geo_layers.urllib.request, "urlopen", side_effect=fake_urlopen_enetunreach),
        ):
            os.environ.pop("TRAIL_GEO_PROXY_BASE", None)
            os.environ.pop("TRAIL_OSM_API_BASE", None)
            traces, ok, err = geo_layers._fetch_osm_trace_tile(28.80, 120.90, 28.82, 120.92, max_pages=1)

        self.assertFalse(ok)
        self.assertEqual(traces, [])
        self.assertEqual(calls, 1)
        self.assertIn("Network is unreachable", str(err))

        # Reset cooldown and verify ConnectionResetError (SNI RST) also fails in 1 attempt
        geo_layers._ENDPOINT_HEALTH.clear()
        rst_calls = 0

        def fake_urlopen_rst(req, timeout=None):
            nonlocal rst_calls
            rst_calls += 1
            raise ConnectionResetError(104, "Connection reset by peer")

        with mock.patch.object(geo_layers.urllib.request, "urlopen", side_effect=fake_urlopen_rst):
            traces2, ok2, err2 = geo_layers._fetch_osm_trace_tile(28.80, 120.90, 28.82, 120.92, max_pages=1)

        self.assertFalse(ok2)
        self.assertEqual(traces2, [])
        self.assertEqual(rst_calls, 1)
        self.assertIn("Connection reset", str(err2))

    def test_tencent_status_121_skips_nominatim_for_bigdatacloud_and_keeps_cache(self) -> None:
        from geo_risk.gpx_parser import parse_and_analyze_route_content

        calls = {"tencent": 0, "nominatim": 0, "bigdatacloud": 0}
        calls_lock = threading.Lock()

        def fake_urlopen(req, timeout=5):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "apis.map.qq.com" in url:
                with calls_lock:
                    calls["tencent"] += 1
                return io.BytesIO(
                    json.dumps({"status": 121, "message": "此key每日调用量已达到上限"}).encode("utf-8")
                )
            if "nominatim.openstreetmap.org" in url:
                with calls_lock:
                    calls["nominatim"] += 1
                raise AssertionError("Nominatim must be skipped when domestic key fails and BigDataCloud works")
            if "api.bigdatacloud.net" in url:
                with calls_lock:
                    calls["bigdatacloud"] += 1
                payload = {
                    "principalSubdivision": "浙江省",
                    "city": "台州市",
                    "locality": "临海市",
                    "localityInfo": {"administrative": [{"adminLevel": 6, "name": "临海市"}]},
                }
                return io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
            raise AssertionError(f"unexpected url: {url}")

        track = parse_and_analyze_route_content(_make_sample_gpx(), "tx_121.gpx", CANDIDATE_CONFIG)
        with tempfile.TemporaryDirectory() as td:
            with (
                self._clean_geocode_env(),
                mock.patch.dict(os.environ, {"TENCENT_MAP_KEY": "TX-QUOTA-KEY"}, clear=False),
                mock.patch.object(geo_layers.urllib.request, "urlopen", side_effect=fake_urlopen),
            ):
                os.environ.pop("TRAIL_GEO_PROXY_BASE", None)
                res1 = geo_layers.enrich_with_nominatim(track, td)
                # Second call while Tencent is cooled down should return cached BigDataCloud with 0 new network calls
                prev_bdc = calls["bigdatacloud"]
                res2 = geo_layers.enrich_with_nominatim(track, td)

        self.assertTrue(res1["valid"])
        self.assertEqual(res1["provider"], "bigdatacloud")
        self.assertEqual(calls["tencent"], 1)
        self.assertEqual(calls["nominatim"], 0)
        self.assertGreaterEqual(prev_bdc, 5)
        self.assertTrue(geo_layers._is_endpoint_cooled_down(geo_layers.TENCENT_REGEO_URL))
        self.assertTrue(res2["valid"])
        self.assertEqual(calls["bigdatacloud"], prev_bdc)

    def test_geo_proxy_base_routes_overseas_layers_with_key_scoped_to_proxy(self) -> None:
        seen: list[tuple[str, str]] = []

        def fake_urlopen(req, timeout=None):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            key = req.get_header("X-proxy-key") or ""
            seen.append((url, key))
            if "/dem/v1/elevation" in url:
                return io.BytesIO(json.dumps({"elevation": [123.4]}).encode("utf-8"))
            if "/osm/api/0.6/trackpoints" in url:
                return io.BytesIO(b'<?xml version="1.0"?><gpx version="1.0"></gpx>')
            if "/osm/api/0.6/map.json" in url:
                return io.BytesIO(json.dumps({"elements": []}).encode("utf-8"))
            raise AssertionError(f"unexpected url: {url}")

        with (
            mock.patch.dict(
                os.environ,
                {
                    "TRAIL_GEO_PROXY_BASE": "https://geo-proxy.youlume.cn/",
                    "TRAIL_GEO_PROXY_KEY": "proxy-secret-xyz",
                },
                clear=False,
            ),
            mock.patch.object(geo_layers.urllib.request, "urlopen", side_effect=fake_urlopen),
        ):
            os.environ.pop("TRAIL_OSM_API_BASE", None)
            os.environ.pop("TRAIL_OVERPASS_MIRRORS", None)

            mirrors = geo_layers._select_overpass_mirrors(28.8, 121.0, 28.9, 121.1)
            self.assertEqual(mirrors[0], "https://geo-proxy.youlume.cn/overpass/api/interpreter")
            self.assertEqual(mirrors[1], "https://geo-proxy.youlume.cn/overpass-coffee/api/interpreter")
            # Proxy secret must never be attached to third-party direct mirrors
            direct_hdrs = geo_layers._build_request_headers("https://maps.vk.com/osm/tools/overpass/api/interpreter")
            self.assertNotIn("X-Proxy-Key", direct_hdrs)

            eles = geo_layers._fetch_open_meteo_batch([28.8], [121.0])
            self.assertEqual(eles, [123.4])
            _, ok_tr, _ = geo_layers._fetch_osm_trace_tile(28.8, 121.0, 28.82, 121.02, max_pages=1)
            self.assertTrue(ok_tr)
            els_map, label_map = geo_layers._fetch_osm_v06_map_elements(28.8, 121.0, 28.82, 121.02)
            self.assertEqual(els_map, [])
            self.assertEqual(label_map, "geo-proxy.youlume.cn/osm/api/0.6/map")

        self.assertEqual(len(seen), 3)
        for u, k in seen:
            self.assertTrue(u.startswith("https://geo-proxy.youlume.cn/"))
            self.assertEqual(k, "proxy-secret-xyz")

    def test_osm_traces_parallel_pages_after_full_page0_and_early_stop(self) -> None:
        # 1. Dense 6-page tile: pages 1..5 run concurrently (3 workers) and preserve ascending page order
        in_flight = 0
        max_in_flight = 0
        lock = threading.Lock()

        def fake_parse_dense(raw: bytes, page: int):
            tr = {
                "id": f"p{page}_t0_s0_c0",
                "name": f"page-{page}",
                "years": [2025],
                "pts": [[28.80, 120.90, 2025], [28.801, 120.901, 2025], [28.802, 120.902, 2025]],
            }
            return [tr], 5000

        def fake_urlopen_dense(req, timeout=None):
            nonlocal in_flight, max_in_flight
            with lock:
                in_flight += 1
                max_in_flight = max(max_in_flight, in_flight)
            try:
                time.sleep(0.12)
                return io.BytesIO(b"<gpx/>")
            finally:
                with lock:
                    in_flight -= 1

        with (
            mock.patch.object(geo_layers, "_parse_osm_trace_gpx_page", side_effect=fake_parse_dense),
            mock.patch.object(geo_layers.urllib.request, "urlopen", side_effect=fake_urlopen_dense),
        ):
            t0 = time.monotonic()
            traces, ok, err = geo_layers._fetch_osm_trace_tile(28.80, 120.90, 28.82, 120.92, max_pages=6)
            elapsed = time.monotonic() - t0

        self.assertTrue(ok)
        self.assertIsNone(err)
        self.assertEqual([t["id"] for t in traces], [f"p{i}_t0_s0_c0" for i in range(6)])
        # Page 0 (~0.12s) + 5 pages across 3 workers (~0.24s) should finish well under serial 0.72s
        self.assertLess(elapsed, 0.58)
        self.assertGreaterEqual(max_in_flight, 2)
        self.assertLessEqual(max_in_flight, 3)

        # 2. Sparse tile (<4950 pts on page 0): stops immediately after 1 request
        sparse_pages: list[int] = []

        def fake_urlopen_sparse(req, timeout=None):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            pg = int(urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["page"][0])
            sparse_pages.append(pg)
            return io.BytesIO(b"<gpx/>")

        with (
            mock.patch.object(geo_layers, "_parse_osm_trace_gpx_page", return_value=([], 42)),
            mock.patch.object(geo_layers.urllib.request, "urlopen", side_effect=fake_urlopen_sparse),
        ):
            _, ok_s, _ = geo_layers._fetch_osm_trace_tile(28.80, 120.90, 28.82, 120.92, max_pages=6)

        self.assertTrue(ok_s)
        self.assertEqual(sparse_pages, [0])

        # 3. Early-stop skip: page 0 is full, page 1 finishes short quickly -> queued pages 4 & 5 skipped
        seen_pages_early: list[int] = []
        early_lock = threading.Lock()

        def fake_urlopen_early(req, timeout=None):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            pg = int(urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["page"][0])
            with early_lock:
                seen_pages_early.append(pg)
            if pg == 1:
                time.sleep(0.01)
            elif pg in {2, 3}:
                time.sleep(0.12)
            return io.BytesIO(b"<gpx/>")

        def fake_parse_early(raw: bytes, page: int):
            return ([], 5000 if page == 0 else 10)

        with (
            mock.patch.object(geo_layers, "_parse_osm_trace_gpx_page", side_effect=fake_parse_early),
            mock.patch.object(geo_layers.urllib.request, "urlopen", side_effect=fake_urlopen_early),
        ):
            _, ok_e, _ = geo_layers._fetch_osm_trace_tile(28.80, 120.90, 28.82, 120.92, max_pages=6)

        self.assertTrue(ok_e)
        self.assertNotIn(4, seen_pages_early)
        self.assertNotIn(5, seen_pages_early)

    def test_china_coverage_polygon_excludes_neighboring_overseas_regions_and_thins_nominatim(self) -> None:
        from geo_risk.gpx_parser import parse_and_analyze_route_content

        # 1. Accurate China border coverage (must include border trails, exclude neighboring countries)
        for la, lo in [
            (40.052, 116.095),  # Beijing
            (48.72, 87.01),     # Kanas
            (43.05, 81.10),     # Xiata / Zhaosu
            (28.14, 86.85),     # Everest North BC
            (29.0446, 98.5906), # Taniantaweng
            (27.286, 100.066),  # Haba
            (18.88, 109.68),    # Hainan
            (22.39, 114.22),    # Hong Kong
            (23.47, 120.96),    # Taiwan
            (53.47, 122.36),    # Mohe
        ]:
            self.assertFalse(geo_layers._is_out_of_china(la, lo), f"Expected China coverage for ({la}, {lo})")

        for la, lo in [
            (43.02641, 76.61119),  # Kazakhstan Almaty (West Tian Shan)
            (42.49, 78.39),        # Kyrgyzstan Karakol
            (27.71, 85.32),        # Nepal Kathmandu
            (28.00, 86.85),        # Nepal EBC South
            (28.60, 84.00),        # Nepal Annapurna ACT
            (34.15, 77.58),        # India Ladakh
            (47.92, 106.92),       # Mongolia Ulaanbaatar
            (36.25, 137.64),       # Japan Alps
            (33.36, 126.53),       # Korea Jeju
            (22.34, 103.84),       # Vietnam Sapa
        ]:
            self.assertTrue(geo_layers._is_out_of_china(la, lo), f"Expected overseas for ({la}, {lo})")

        # 2. Almaty 10km point-to-point track skips AMap/Tencent and makes <=3 thinned Nominatim calls
        almaty_pts = [
            f'<trkpt lat="{43.00 + i * 0.002:.5f}" lon="{76.61 + i * 0.004:.5f}"><ele>{2500 + (i % 5) * 80}</ele></trkpt>'
            for i in range(40)
        ]
        almaty_gpx = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<gpx version="1.1"><trk><name>西天山</name><trkseg>'
            + "".join(almaty_pts)
            + "</trkseg></trk></gpx>"
        ).encode("utf-8")
        track = parse_and_analyze_route_content(almaty_gpx, "west_tianshan.gpx", CANDIDATE_CONFIG)

        nom_calls: list[str] = []

        def fake_urlopen_almaty(req, timeout=10):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "restapi.amap.com" in url or "apis.map.qq.com" in url:
                raise AssertionError(f"Domestic geocoder must be skipped for Kazakhstan track: {url}")
            self.assertIn("nominatim.openstreetmap.org", url)
            nom_calls.append(url)
            return io.BytesIO(json.dumps({
                "name": "Қарасай ауданы",
                "display_name": "Қарасай ауданы, 阿拉木图州, 哈萨克斯坦",
                "address": {"state": "阿拉木图州", "county": "Қарасай ауданы"},
            }, ensure_ascii=False).encode("utf-8"))

        with tempfile.TemporaryDirectory() as td:
            with (
                self._clean_geocode_env({"AMAP_WEB_KEY": "amap_k", "TENCENT_MAP_KEY": "tx_k"}),
                mock.patch.object(geo_layers.time, "sleep", return_value=None),
                mock.patch.object(geo_layers.urllib.request, "urlopen", side_effect=fake_urlopen_almaty),
            ):
                res = geo_layers.enrich_with_nominatim(track, td)

        self.assertTrue(res["valid"])
        self.assertEqual(res["provider"], "nominatim")
        self.assertLessEqual(len(nom_calls), 3)
        self.assertGreaterEqual(len(nom_calls), 2)
        self.assertNotIn("fallback_reason", res)

        # 3. Amap infocode=20000 (out-of-coverage INVALID_PARAMS) must NOT cool down AMAP_REGEO_URL
        def fake_urlopen_20000(req, timeout=10):
            return io.BytesIO(json.dumps({"status": "0", "infocode": "20000", "info": "INVALID_PARAMS"}).encode("utf-8"))

        with (
            self._clean_geocode_env({"AMAP_WEB_KEY": "amap_k"}),
            mock.patch.object(geo_layers.urllib.request, "urlopen", side_effect=fake_urlopen_20000),
        ):
            out = geo_layers._reverse_geocode_amap([("起点", 0.0, 43.0, 76.6)], "amap_k")
        self.assertIn("amap_20000", out[0]["error"])
        self.assertFalse(geo_layers._is_endpoint_cooled_down(geo_layers.AMAP_REGEO_URL))


if __name__ == "__main__":
    unittest.main()
