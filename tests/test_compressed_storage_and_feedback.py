"""Tests for Phase 1 lossless gzip storage + LRU cache + migration script
and Phase 2 hot SQLite FeedbackIndex + full end-to-end feedback ('反哺') loop."""

from __future__ import annotations

import gzip
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = ROOT / "server"
SCRIPTS_DIR = ROOT / "scripts"
for p in (SERVER_DIR, SCRIPTS_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import app as server_app
from audit_store import AuditStore
from compress_runtime_storage import migrate_runtime_storage
from geo_risk import geo_layers
from geo_risk.config import CANDIDATE_CONFIG
from geo_risk.feedback_index import FeedbackIndex
from geo_risk.gpx_parser import parse_and_analyze_route_content
from geo_risk.llm_gate import compute_route_fingerprint, load_l2_cache, save_l2_cache
from geo_risk.map_overlay import ReportGeoIndex
from geo_risk.report_adapter import build_backend_report, run_open_geo_pipeline
from geo_risk.storage_codec import (
    is_gzip_bytes,
    iter_json_files,
    read_bytes_auto,
    read_json_auto,
    read_text_auto,
    resolve_any_path,
    resolve_json_path,
    write_json_gz,
    write_text_gz,
)
from geo_risk.user_tracks import UserTrackPool


def _make_corridor_gpx(
    name: str,
    *,
    start_iso: str | None = "2026-06-10T08:00:00Z",
    lat_offset_deg: float = 0.0,
    lon_offset_deg: float = 0.0,
    n_points: int = 80,
    lat_step: float = 0.0006,
    lon_step: float = 0.0003,
    reverse: bool = False,
) -> str:
    pts = []
    t0 = datetime.fromisoformat(start_iso.replace("Z", "+00:00")) if start_iso else None
    indices = list(range(n_points - 1, -1, -1)) if reverse else list(range(n_points))
    for step_idx, i in enumerate(indices):
        lat = 30.2000 + i * lat_step + lat_offset_deg
        lon = 102.8000 + i * lon_step + lon_offset_deg
        ele = 2200.0 + i * 8.0
        time_tag = ""
        if t0 is not None:
            ts = (t0 + timedelta(seconds=step_idx * 45)).strftime("%Y-%m-%dT%H:%M:%SZ")
            time_tag = f"<time>{ts}</time>"
        pts.append(f'<trkpt lat="{lat:.6f}" lon="{lon:.6f}"><ele>{ele:.1f}</ele>{time_tag}</trkpt>')
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<gpx version="1.1"><trk><name>{name}</name><trkseg>'
        + "".join(pts)
        + "</trkseg></trk></gpx>"
    )


def _mock_dem_for_track(track: dict) -> dict:
    by_seg = {}
    for seg in track["segments"]:
        by_seg[seg["seg_idx"]] = {
            "dem_samples": 6,
            "dem_along_max_pct": 18.0,
            "dem_cross_p90_pct": 20.0,
            "dem_cross_max_pct": 25.0,
        }
    return {
        "valid": True,
        "by_segment": by_seg,
        "summary": {
            "gpx_dem_ele_mae_m": 8.0,
            "gpx_dem_ele_bias_m": 1.0,
            "dem_cross_p90_pct": 20.0,
            "dem_cross_max_pct": 25.0,
        },
    }


def _mock_sparse_osm_for_track(track: dict) -> dict:
    by_seg = {}
    for seg in track["segments"]:
        by_seg[seg["seg_idx"]] = {
            "osm_match_ratio": 0.15,
            "off_osm_ratio": 0.85,
            "bailout_drivable_max_km": 3.5,
            "waterway_near_count": 0,
            "nearby_cliffs": [],
            "anchored_pois": [],
        }
    return {
        "valid": True,
        "mirror_used": "mock",
        "by_segment": by_seg,
        "summary": {
            "overall_osm_match_ratio": 0.15,
            "max_bailout_drivable_km": 3.5,
            "osm_is_sparse": False,
            "anchored_poi_count": 0,
            "top_anchored_pois": [],
        },
    }


def _mock_empty_osm_traces() -> dict:
    return {
        "valid": True,
        "provider": "OpenStreetMap Public GPS Traces API v0.6",
        "by_segment": {},
        "summary": {
            "overall_trace_coverage_ratio": 0.0,
            "overall_trace_coverage_pct": 0.0,
            "overall_recent_3y_coverage_pct": 0.0,
            "matched_distinct_traces": 0,
            "matched_recent_3y_traces": 0,
            "latest_verified_year": None,
            "has_anonymous_point_cloud": False,
        },
    }


def _make_fake_l1_web_evidence(route_name: str = "云雾岭穿越", total_km: float = 6.0) -> dict:
    return {
        "valid": True,
        "source_mode": "llm_flash_l1",
        "track_identified_name": route_name,
        "discovery_method": "gatekeeper_single_flash_l1",
        "items": [
            {
                "id": "src_1",
                "title": f"2026年{route_name}全程实走轨迹（两步路）",
                "date": "2026-07",
                "url": "https://example.com/trail-report-1",
                "fact": f"2026年7月多支队伍沿{route_name}全程走通，前段林间土路清晰，中段碎石垭口可通行。",
            }
        ],
        "route_traversal": {
            "corroboration": "medium",
            "latest_year": "2026",
            "matched_distance_km": round(total_km, 1),
            "note": "2026年两步路有多条全程穿越实录；山脊土路与牧道贯通",
            "record_fact": "2026年两步路有多条全程穿越实录",
            "condition_fact": "山脊土路与牧道贯通",
            "source_ids": ["src_1"],
            "scope": "route_traversal",
        },
        "segment_notes": {
            "zone-1": {
                "start_km": 1.0,
                "end_km": 2.5,
                "corroboration": "medium",
                "latest_year": "2026",
                "note": "2026年有走通记录；林下牧道清晰",
                "record_fact": "2026年有走通记录",
                "condition_fact": "林下牧道清晰",
                "source_ids": ["src_1"],
            }
        },
        "zone_overrides": {
            "zone-1": {
                "corroboration": "medium",
                "latest_year": 2026,
                "record_fact": "2026年有走通记录",
                "condition_fact": "林下牧道清晰",
                "source_ids": ["src_1"],
            }
        },
        "llm_meta": {
            "decision": "llm_extracted",
            "model": "mock-flash",
            "elapsed_s": 1.2,
            "source_count": 1,
        },
    }


class StorageCodecAndPhase1Tests(unittest.TestCase):
    def test_lossless_gzip_roundtrip_and_real_seed_compression_ratio(self) -> None:
        seed_path = ROOT / "server" / "public_reports_seed.json"
        seeds = json.loads(seed_path.read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(seeds), 3)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            total_plain = 0
            total_gz = 0
            for item in seeds:
                rid = item["report_id"]
                plain_path = tmp_dir / f"{rid}.json"
                pretty = json.dumps(item, ensure_ascii=False, indent=2) + "\n"
                plain_path.write_text(pretty, encoding="utf-8")
                plain_size = plain_path.stat().st_size
                total_plain += plain_size

                gz_path = write_json_gz(plain_path, item)
                self.assertEqual(gz_path.name, f"{rid}.json.gz")
                self.assertTrue(gz_path.is_file())
                # Stale plain sibling should be cleaned up automatically
                self.assertFalse(plain_path.exists())
                self.assertTrue(is_gzip_bytes(gz_path.read_bytes()))

                gz_size = gz_path.stat().st_size
                total_gz += gz_size

                t0 = time.monotonic()
                loaded = read_json_auto(plain_path)  # resolves sibling .json.gz transparently
                elapsed_ms = (time.monotonic() - t0) * 1000.0
                self.assertEqual(loaded, item)
                self.assertLess(elapsed_ms, 50.0)

            savings_pct = 100.0 * (total_plain - total_gz) / total_plain
            self.assertGreaterEqual(savings_pct, 85.0, f"Expected >=85% savings, got {savings_pct:.1f}%")

            # Corrupt gzip raises OSError cleanly
            bad_gz = tmp_dir / "corrupt.json.gz"
            bad_gz.write_bytes(b"\x1f\x8b\x08\x00corrupt-payload")
            with self.assertRaises(OSError):
                read_json_auto(bad_gz)

    def test_dual_format_audit_store_and_geo_index_compat(self) -> None:
        seed_path = ROOT / "server" / "public_reports_seed.json"
        seeds = json.loads(seed_path.read_text(encoding="utf-8"))
        base_rpt = seeds[0]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reports_dir = root / "reports"
            archive_dir = root / "reports-archive"
            audit_dir = root / "audit"
            uploads_dir = root / "uploads"
            for d in (reports_dir, archive_dir, audit_dir, uploads_dir):
                d.mkdir(parents=True, exist_ok=True)

            # 1. Legacy plain .json report + new compressed .json.gz report with same track_md5
            r_old = json.loads(json.dumps(base_rpt))
            r_old["report_id"] = "rpt_dual_old"
            r_old["job_id"] = "job_dual_old"
            r_old["track_md5"] = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
            r_old["miniapp_report"]["id"] = "rpt_dual_old"
            r_old["miniapp_report"]["trackMd5"] = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
            r_old["miniapp_report"]["generatedAt"] = 1790000000000
            r_old["integrity"] = {"status": "passed"}

            r_new = json.loads(json.dumps(base_rpt))
            r_new["report_id"] = "rpt_dual_new"
            r_new["job_id"] = "job_dual_new"
            r_new["track_md5"] = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
            r_new["miniapp_report"]["id"] = "rpt_dual_new"
            r_new["miniapp_report"]["trackMd5"] = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
            r_new["miniapp_report"]["generatedAt"] = 1795000000000
            r_new["integrity"] = {"status": "passed"}

            # Write old as compressed .json.gz and new as compressed .json.gz
            write_json_gz(reports_dir / "rpt_dual_old.json", r_old)
            idx = ReportGeoIndex(reports_dir, root / "reports_geo_index.json", archive_dir=archive_dir)
            self.assertIsNotNone(idx.get_map_overlay("rpt_dual_old"))

            write_json_gz(reports_dir / "rpt_dual_new.json", r_new)
            idx.upsert_report(r_new, evict_superseded_files=True)

            # Old compressed file moved to archive_dir intact as .json.gz
            self.assertFalse((reports_dir / "rpt_dual_old.json.gz").exists())
            self.assertTrue((archive_dir / "rpt_dual_old.json.gz").is_file())
            self.assertTrue((reports_dir / "rpt_dual_new.json.gz").is_file())
            self.assertIsNotNone(idx.get_map_overlay("rpt_dual_old"))
            self.assertIsNotNone(idx.get_map_overlay("rpt_dual_new"))

            # Also plant a legacy plain .json in archive_dir
            r_legacy = json.loads(json.dumps(base_rpt))
            r_legacy["report_id"] = "rpt_legacy_plain"
            r_legacy["job_id"] = "job_legacy_plain"
            r_legacy["track_md5"] = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
            (archive_dir / "rpt_legacy_plain.json").write_text(
                json.dumps(r_legacy, ensure_ascii=False), encoding="utf-8"
            )

            # Compressed upload + plain upload
            write_text_gz(uploads_dir / "job_dual_new.gpx.gz", "<gpx><trk/></gpx>")
            (uploads_dir / "job_plain.gpx").write_text("<gpx/>", encoding="utf-8")

            store = AuditStore(audit_dir, reports_dir, archive_dir, uploads_dir)
            store.record_job_outcome(
                {
                    "job_id": "job_dual_new",
                    "status": "succeeded",
                    "model": "open-geo-v7",
                    "file_name": "test.gpx",
                    "upload_path": str(uploads_dir / "job_dual_new.gpx.gz"),
                    "report_id": "rpt_dual_new",
                    "ai_logs": [{"id": 1, "stage": "complete", "message": "ok"}],
                },
                report=r_new,
                elapsed_s=3.2,
            )

            # Job audit persisted as .json.gz and readable via get_job_record
            self.assertTrue((audit_dir / "jobs" / "job_dual_new.json.gz").is_file())
            job_rec = store.get_job_record("job_dual_new")
            self.assertIsNotNone(job_rec)
            self.assertEqual(job_rec["upload_file"], "job_dual_new.gpx")
            self.assertEqual(job_rec["archive_state"], "active")

            # Upload resolves both via logical name and .gz name
            up_resolved = store.resolve_upload_path("job_dual_new.gpx")
            self.assertIsNotNone(up_resolved)
            self.assertEqual(read_text_auto(up_resolved), "<gpx><trk/></gpx>")

            listing = store.list_records(limit=50)
            self.assertEqual(listing["counts"]["all"], 3)
            self.assertEqual(listing["storage"]["active_reports_count"], 1)
            self.assertEqual(listing["storage"]["archived_reports_count"], 2)
            self.assertEqual(listing["storage"]["compressed_reports_count"], 2)
            self.assertEqual(listing["storage"]["plain_reports_count"], 1)

    def test_user_track_pool_gzip_lru_cache_and_gz_backfill(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pool_dir = root / "user-track-pool"
            uploads_dir = root / "uploads"
            uploads_dir.mkdir(parents=True)

            pool = UserTrackPool(pool_dir, max_cache_tracks=2)
            tracks = []
            for idx, (day, off) in enumerate((("2025-10-01", 0.00004), ("2026-03-15", -0.00004), ("2026-08-20", 0.00008))):
                gpx = _make_corridor_gpx(f"Hike {idx}", start_iso=f"{day}T08:00:00Z", lat_offset_deg=off)
                t = parse_and_analyze_route_content(gpx, f"hike_{idx}.gpx", CANDIDATE_CONFIG)
                tracks.append(t)
                res = pool.ingest_track(t)
                self.assertTrue(res["admitted"])

            # Verify .json.gz files written on disk and LRU capped at 2
            gz_files = list((pool_dir / "tracks").glob("*.json.gz"))
            self.assertEqual(len(gz_files), 3)
            self.assertEqual(pool.get_cache_stats()["cached_tracks"], 2)

            # Reload from disk into a fresh pool with LRU cap 4
            reloaded = UserTrackPool(pool_dir, max_cache_tracks=4)
            self.assertEqual(reloaded.count(), 3)
            target = parse_and_analyze_route_content(
                _make_corridor_gpx("Planned", start_iso=None), "planned.gpx", CANDIDATE_CONFIG
            )
            traces1, total1 = reloaded.query_traces_for_track(target)
            self.assertEqual(total1, 3)
            self.assertEqual(len(traces1), 3)
            st1 = reloaded.get_cache_stats()
            self.assertEqual(st1["misses"], 3)
            self.assertEqual(st1["hits"], 0)

            # Second query hits in-memory LRU cache (0 disk reads!)
            traces2, _ = reloaded.query_traces_for_track(target)
            self.assertEqual(len(traces2), 3)
            st2 = reloaded.get_cache_stats()
            self.assertEqual(st2["misses"], 3)
            self.assertEqual(st2["hits"], 3)
            self.assertEqual(st2["hit_rate"], 0.5)

            # Backfill from compressed .gpx.gz upload
            gpx_new = _make_corridor_gpx("Hike Backfill", start_iso="2026-09-01T07:00:00Z", lat_offset_deg=-0.00009)
            write_text_gz(uploads_dir / "job_bf1.gpx.gz", gpx_new)
            bf_res = reloaded.backfill_from_uploads(uploads_dir, CANDIDATE_CONFIG)
            self.assertEqual(bf_res["scanned"], 1)
            self.assertEqual(bf_res["admitted"], 1)
            self.assertEqual(reloaded.count(), 4)

    def test_geo_cache_and_l2_cache_gzip_and_legacy_plain_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            # Legacy plain geo-cache file still readable
            (td / "legacy_key.json").write_text(json.dumps({"ok": True, "v": 1}), encoding="utf-8")
            self.assertEqual(geo_layers._cache_read(str(td), "legacy_key"), {"ok": True, "v": 1})

            # New write creates .json.gz and cleans up plain sibling
            geo_layers._cache_write(str(td), "legacy_key", {"ok": True, "v": 2})
            self.assertTrue((td / "legacy_key.json.gz").is_file())
            self.assertFalse((td / "legacy_key.json").exists())
            self.assertEqual(geo_layers._cache_read(str(td), "legacy_key"), {"ok": True, "v": 2})

            # L2 cache reads legacy plain v2 file, writes .json.gz, ignores unversioned
            fp = "feedbeef1234567890abcdef"
            l2_dir = td / "l2-llm-cache"
            l2_dir.mkdir(parents=True)
            (l2_dir / f"{fp}.json").write_text(
                json.dumps({"_cached_at": time.time(), "payload": {"valid": True, "track_identified_name": "OLD"}}),
                encoding="utf-8",
            )
            self.assertIsNone(load_l2_cache(str(td), fp))
            (l2_dir / f"v2_{fp}.json").write_text(
                json.dumps({"_cached_at": time.time(), "payload": {"valid": True, "track_identified_name": "PLAIN_V2"}}),
                encoding="utf-8",
            )
            self.assertEqual(load_l2_cache(str(td), fp)["track_identified_name"], "PLAIN_V2")
            saved = save_l2_cache(str(td), fp, {"valid": True, "track_identified_name": "GZ_V2"})
            self.assertTrue(saved.name.endswith(".json.gz"))
            self.assertFalse((l2_dir / f"v2_{fp}.json").exists())
            self.assertEqual(load_l2_cache(str(td), fp)["track_identified_name"], "GZ_V2")

    def test_offline_migration_script_dry_run_apply_and_verify(self) -> None:
        seed_path = ROOT / "server" / "public_reports_seed.json"
        seeds = json.loads(seed_path.read_text(encoding="utf-8"))

        with tempfile.TemporaryDirectory() as tmp:
            rt = Path(tmp) / ".runtime"
            for sub in ("reports", "reports-archive", "audit/jobs", "uploads", "user-track-pool/tracks", "geo-cache/l2-llm-cache"):
                (rt / sub).mkdir(parents=True, exist_ok=True)

            # Seed plain files across all 6 buckets
            for idx, rpt in enumerate(seeds):
                r = json.loads(json.dumps(rpt))
                r["integrity"] = {"status": "passed"}
                target_dir = rt / ("reports" if idx < 2 else "reports-archive")
                p = target_dir / f"{r['report_id']}.json"
                p.write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")

            (rt / "audit" / "jobs" / "job_mig_1.json").write_text(
                json.dumps({"job_id": "job_mig_1", "status": "succeeded", "events": [{"id": i, "msg": "x" * 120} for i in range(40)]}, indent=2),
                encoding="utf-8",
            )
            gpx_text = _make_corridor_gpx("Migration Test", n_points=120)
            (rt / "uploads" / "job_mig_1.gpx").write_text(gpx_text, encoding="utf-8")
            (rt / "user-track-pool" / "tracks" / "utrk_mig1.json").write_text(
                json.dumps({"track_id": "utrk_mig1", "chunks": [[[30.2 + i * 0.0005, 102.8 + i * 0.0002, 2026] for i in range(80)]]}),
                encoding="utf-8",
            )
            (rt / "geo-cache" / "osm_geom_v2_abc.json").write_text(
                json.dumps({"elements": [{"id": i, "type": "way", "tags": {"highway": "path"}} for i in range(100)]}),
                encoding="utf-8",
            )

            # Hot plain indexes must NOT be compressed by migration
            (rt / "reports_geo_index.json").write_text(json.dumps({"schema": "reports-geo-index/1.0", "items": []}), encoding="utf-8")
            (rt / "user-track-pool" / "index.json").write_text(json.dumps({"schema": "user-track-pool/1.0", "tracks": {}}), encoding="utf-8")
            (rt / "audit" / "jobs.jsonl").write_text('{"job_id":"job_mig_1","status":"succeeded"}\n', encoding="utf-8")

            # Dry run leaves all files untouched
            dry = migrate_runtime_storage(rt, dry_run=True)
            self.assertGreaterEqual(dry["saved_pct"], 80.0)
            self.assertEqual(dry["errors"], [])
            self.assertTrue((rt / "uploads" / "job_mig_1.gpx").is_file())
            self.assertFalse((rt / "uploads" / "job_mig_1.gpx.gz").exists())

            # Real migration compresses all 6 buckets & builds FeedbackIndex
            applied = migrate_runtime_storage(rt, dry_run=False, rebuild_feedback_index=True)
            self.assertEqual(applied["errors"], [])
            self.assertGreaterEqual(applied["saved_pct"], 80.0)
            self.assertEqual(applied["total_files"], len(seeds) + 4)

            # Plain heavy files removed, .gz files present and readable
            self.assertFalse((rt / "uploads" / "job_mig_1.gpx").exists())
            self.assertTrue((rt / "uploads" / "job_mig_1.gpx.gz").is_file())
            self.assertEqual(read_text_auto(rt / "uploads" / "job_mig_1.gpx.gz"), gpx_text)
            self.assertTrue((rt / "audit" / "jobs" / "job_mig_1.json.gz").is_file())
            self.assertTrue((rt / "user-track-pool" / "tracks" / "utrk_mig1.json.gz").is_file())
            self.assertTrue((rt / "geo-cache" / "osm_geom_v2_abc.json.gz").is_file())

            # Hot plain indexes untouched
            self.assertTrue((rt / "reports_geo_index.json").is_file())
            self.assertFalse((rt / "reports_geo_index.json.gz").exists())
            self.assertTrue((rt / "user-track-pool" / "index.json").is_file())
            self.assertTrue((rt / "audit" / "jobs.jsonl").is_file())

            # FeedbackIndex built with all 3 migrated reports
            self.assertIsNotNone(applied["feedback_index"])
            self.assertEqual(applied["feedback_index"]["index"]["total_reports"], len(seeds))

            # AuditStore & ReportGeoIndex seamlessly read migrated .json.gz files
            store = AuditStore(rt / "audit", rt / "reports", rt / "reports-archive", rt / "uploads")
            self.assertEqual(store.get_storage_stats()["compressed_reports_count"], len(seeds))
            self.assertEqual(store.get_storage_stats()["plain_reports_count"], 0)
            self.assertIsNotNone(store.get_job_record("job_mig_1"))


class FeedbackIndexAndEndToEndFeedbackTests(unittest.TestCase):
    def test_feedback_index_exact_corridor_reversed_rejection_and_ttl(self) -> None:
        gpx_base = _make_corridor_gpx("云雾岭主线", start_iso="2026-06-10T08:00:00Z")
        base_track = parse_and_analyze_route_content(gpx_base, "base.gpx", CANDIDATE_CONFIG)
        total_km = base_track["summary"]["total_km"]

        # Build a genuine passed report using the real scorer + adapter
        fake_web = _make_fake_l1_web_evidence("云雾岭穿越", total_km=total_km)
        mock_dem = _mock_dem_for_track(base_track)
        mock_osm = _mock_sparse_osm_for_track(base_track)
        mock_nom = {"valid": True, "anchors": []}
        mock_traces = _mock_empty_osm_traces()

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fb = FeedbackIndex(root / "feedback_index.sqlite")
            try:
                with (
                    patch("geo_risk.report_adapter.enrich_with_dem", return_value=mock_dem),
                    patch("geo_risk.report_adapter.enrich_with_osm", return_value=mock_osm),
                    patch("geo_risk.report_adapter.enrich_with_osm_traces", return_value=mock_traces),
                    patch("geo_risk.report_adapter.enrich_with_nominatim", return_value=mock_nom),
                    patch("geo_risk.report_adapter.extract_l1_evidence_with_flash", return_value=fake_web),
                ):
                    pipe = run_open_geo_pipeline(
                        content=gpx_base,
                        file_name="base.gpx",
                        cache_dir=str(root / "geo-cache"),
                        cfg=CANDIDATE_CONFIG,
                        l1_mode="dynamic",
                        feedback_index=fb,
                    )
                report = build_backend_report(
                    track=pipe["track"],
                    eval_res=pipe["candidate"],
                    baseline_res=pipe["baseline"],
                    report_id="rpt_prior_001",
                    job_id="job_prior_001",
                    delivery_version=server_app.DELIVERY_VERSION,
                    calibration_version=server_app.CALIBRATION_VERSION,
                )
                report["integrity"] = {"status": "passed"}
                self.assertTrue(fb.upsert_from_report(report, track=pipe["track"]))
                self.assertEqual(fb.get_stats()["with_web_evidence"], 1)

                # 1. Exact fingerprint hit (different filename)
                same_track = parse_and_analyze_route_content(gpx_base, "renamed_track.gpx", CANDIDATE_CONFIG)
                hit_exact = fb.query_prior_web_evidence(same_track)
                self.assertIsNotNone(hit_exact)
                self.assertEqual(hit_exact["feedback_prior"]["match_kind"], "exact_fingerprint")
                self.assertEqual(hit_exact["feedback_prior"]["source_report_id"], "rpt_prior_001")
                self.assertEqual(hit_exact["track_identified_name"], "云雾岭穿越")
                self.assertLess(hit_exact["feedback_prior"]["latency_ms"], 25.0)
                self.assertIn("zone-1", hit_exact["segment_notes"])

                # 2. Corridor overlap hit (shifted ~150m + slightly truncated -> different fingerprint!)
                gpx_shifted = _make_corridor_gpx(
                    "未知轨迹2026",
                    start_iso=None,
                    lat_offset_deg=0.0012,
                    lon_offset_deg=0.0005,
                    n_points=76,
                )
                shifted_track = parse_and_analyze_route_content(gpx_shifted, "shifted.gpx", CANDIDATE_CONFIG)
                self.assertNotEqual(
                    compute_route_fingerprint(base_track),
                    compute_route_fingerprint(shifted_track),
                )
                hit_corridor = fb.query_prior_web_evidence(shifted_track)
                self.assertIsNotNone(hit_corridor)
                self.assertEqual(hit_corridor["feedback_prior"]["match_kind"], "corridor_overlap")
                self.assertEqual(hit_corridor["feedback_prior"]["direction"], "forward")
                self.assertGreaterEqual(hit_corridor["feedback_prior"]["overlap_ratio"], 0.75)
                self.assertEqual(hit_corridor["track_identified_name"], "云雾岭穿越")

                # 3. Reversed direction along same corridor -> mirrors segment_notes km!
                gpx_rev = _make_corridor_gpx("反穿轨迹", start_iso=None, reverse=True)
                rev_track = parse_and_analyze_route_content(gpx_rev, "rev.gpx", CANDIDATE_CONFIG)
                hit_rev = fb.query_prior_web_evidence(rev_track)
                self.assertIsNotNone(hit_rev)
                self.assertEqual(hit_rev["feedback_prior"]["direction"], "reversed")
                mirrored_note = hit_rev["segment_notes"]["zone-1"]
                # Original [1.0, 2.5] mirrored on ~total_km should start near total_km - 2.5
                self.assertAlmostEqual(mirrored_note["start_km"], round(total_km - 2.5, 2), delta=0.25)
                self.assertAlmostEqual(mirrored_note["end_km"], round(total_km - 1.0, 2), delta=0.25)

                # 4. Anti-extrapolation: 2.5x longer track along extended corridor must NOT hit
                gpx_long = _make_corridor_gpx("超长延伸线", start_iso=None, n_points=200)
                long_track = parse_and_analyze_route_content(gpx_long, "long.gpx", CANDIDATE_CONFIG)
                self.assertIsNone(fb.query_prior_web_evidence(long_track))

                # 5. Far-away mountain must NOT hit
                gpx_far = _make_corridor_gpx("远方雪山", start_iso=None, lat_offset_deg=2.0, lon_offset_deg=2.0)
                far_track = parse_and_analyze_route_content(gpx_far, "far.gpx", CANDIDATE_CONFIG)
                self.assertIsNone(fb.query_prior_web_evidence(far_track))

                # 6. TTL expiry: mark stored record 120 days old -> rejected under max_age_days=90
                old_report = json.loads(json.dumps(report))
                old_report["provenance"]["generated_at"] = (
                    datetime.now(timezone.utc) - timedelta(days=120)
                ).isoformat()
                fb.upsert_from_report(old_report, track=pipe["track"])
                self.assertIsNone(fb.query_prior_web_evidence(same_track, max_age_days=90))
            finally:
                fb.close()

    def test_end_to_end_http_dual_feedback_l3_and_l1_prior_with_zero_llm_calls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            uploads_dir = root / "uploads"
            reports_dir = root / "reports"
            archive_dir = root / "reports-archive"
            audit_dir = root / "audit"
            geo_cache_dir = root / "geo-cache"
            pool_dir = root / "user-track-pool"
            fb_db_path = root / "feedback_index.sqlite"
            for d in (uploads_dir, reports_dir, archive_dir, audit_dir, geo_cache_dir):
                d.mkdir(parents=True, exist_ok=True)

            pool = UserTrackPool(pool_dir, max_cache_tracks=32)
            geo_index = ReportGeoIndex(
                reports_dir,
                root / "reports_geo_index.json",
                seed_reports_path=None,
                archive_dir=archive_dir,
            )
            fb_index = FeedbackIndex(fb_db_path)

            gpx1 = _make_corridor_gpx("云雾岭实走A", start_iso="2025-11-05T08:00:00Z", lat_offset_deg=0.00005)
            gpx2 = _make_corridor_gpx("云雾岭实走B", start_iso="2026-07-18T08:00:00Z", lat_offset_deg=-0.00005)
            # Target planned route: shifted slightly + 76 pts so L2 fingerprint differs -> tests corridor FeedbackIndex!
            gpx_target = _make_corridor_gpx(
                "未知计划路线",
                start_iso=None,
                lat_offset_deg=0.00012,
                lon_offset_deg=0.00008,
                n_points=76,
            )

            ref_track = parse_and_analyze_route_content(gpx1, "hike_a.gpx", CANDIDATE_CONFIG)
            llm_calls = {"count": 0}

            def fake_llm_extract(track, nom, osm, disputed, **kwargs):
                llm_calls["count"] += 1
                return _make_fake_l1_web_evidence(
                    "云雾岭穿越",
                    total_km=track["summary"]["total_km"],
                )

            def fake_dem(track, cfg, cache_dir):
                return _mock_dem_for_track(track)

            def fake_osm(track, cfg, cache_dir):
                return _mock_sparse_osm_for_track(track)

            with (
                patch.object(server_app, "UPLOADS", uploads_dir),
                patch.object(server_app, "REPORTS", reports_dir),
                patch.object(server_app, "REPORTS_ARCHIVE", archive_dir),
                patch.object(server_app, "AUDIT", audit_dir),
                patch.object(server_app, "GEO_CACHE_ROOT", geo_cache_dir),
                patch.object(server_app, "USER_TRACK_POOL", pool),
                patch.object(server_app, "REPORT_GEO_INDEX", geo_index),
                patch.object(server_app, "FEEDBACK_INDEX", fb_index),
                patch.object(server_app, "ENABLE_USER_TRACES", True),
                patch.object(server_app, "INGEST_USER_TRACES", True),
                patch("geo_risk.report_adapter.enrich_with_dem", side_effect=fake_dem),
                patch("geo_risk.report_adapter.enrich_with_osm", side_effect=fake_osm),
                patch("geo_risk.report_adapter.enrich_with_osm_traces", return_value=_mock_empty_osm_traces()),
                patch("geo_risk.report_adapter.enrich_with_nominatim", return_value={"valid": True, "anchors": []}),
                patch("geo_risk.report_adapter.extract_l1_evidence_with_flash", side_effect=fake_llm_extract),
                patch.dict("os.environ", {"TRAIL_ADMIN_TOKEN": ""}, clear=False),
            ):
                server = ThreadingHTTPServer(("127.0.0.1", 0), server_app.TrailRequestHandler)
                port = server.server_address[1]
                t = threading.Thread(target=server.serve_forever, daemon=True)
                t.start()

                def post_analyze(file_name: str, content: str, **extra):
                    body = json.dumps(
                        {"file_name": file_name, "content": content, "model": "open-geo-v7", **extra}
                    ).encode("utf-8")
                    req = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/analyze",
                        data=body,
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=10) as resp:
                        job_id = json.loads(resp.read())["job_id"]
                    for _ in range(100):
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/jobs/{job_id}", timeout=5) as jr:
                            job = json.loads(jr.read())
                        if job["status"] == "succeeded":
                            return job_id, job["report_id"]
                        if job["status"] == "failed":
                            raise AssertionError(f"Job failed: {job}")
                        time.sleep(0.05)
                    raise AssertionError("Job timed out")

                def get_json(path: str):
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as resp:
                        return json.loads(resp.read())

                def get_bytes(path: str):
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as resp:
                        return resp.status, dict(resp.headers.items()), resp.read()

                try:
                    # Run 1: Calls LLM once -> persists compressed report + upload + audit + user track + FeedbackIndex
                    job1, rpt1 = post_analyze("hike_a.gpx", gpx1)
                    self.assertEqual(llm_calls["count"], 1)
                    self.assertTrue((reports_dir / f"{rpt1}.json.gz").is_file())
                    self.assertFalse((reports_dir / f"{rpt1}.json").exists())
                    self.assertTrue((uploads_dir / f"{job1}.gpx.gz").is_file())
                    self.assertTrue((audit_dir / "jobs" / f"{job1}.json.gz").is_file())
                    self.assertEqual(pool.count(), 1)
                    self.assertEqual(fb_index.get_stats()["with_web_evidence"], 1)

                    # Wipe L2 disk cache so Run 2 & Run 3 MUST rely on Phase 2 FeedbackIndex!
                    l2_dir = geo_cache_dir / "l2-llm-cache"
                    if l2_dir.is_dir():
                        for f in l2_dir.iterdir():
                            f.unlink()

                    # Run 2: Different recorded activity along same corridor -> hits FeedbackIndex (0 new LLM calls!)
                    job2, rpt2 = post_analyze("hike_b.gpx", gpx2)
                    self.assertEqual(llm_calls["count"], 1, "Run 2 must reuse FeedbackIndex prior with 0 new LLM calls")
                    self.assertEqual(pool.count(), 2)

                    # Wipe L2 disk cache again before Run 3
                    if l2_dir.is_dir():
                        for f in l2_dir.iterdir():
                            f.unlink()

                    # Run 3: Planned route (slightly shifted + 76 pts) -> triggers BOTH L3 user track feedback
                    # (from compressed .json.gz + LRU cache) AND Phase 2 SQLite FeedbackIndex L1 prior!
                    job3, rpt3 = post_analyze("unknown_plan.gpx", gpx_target)
                    self.assertEqual(llm_calls["count"], 1, "Run 3 corridor must hit FeedbackIndex with 0 new LLM calls")

                    # Verify Run 3 report carries BOTH feedback loops
                    full3 = get_json(f"/api/reports/{rpt3}")
                    mini3 = get_json(f"/api/reports/{rpt3}?format=miniapp")
                    overlay3 = get_json(f"/api/reports/{rpt3}/map-overlay")
                    ab3 = get_json(f"/api/reports/{rpt3}/user-track-comparison")

                    # Phase 2 FeedbackIndex prior assertions
                    fp_meta = full3["geo_risk"].get("feedback_prior")
                    self.assertIsNotNone(fp_meta)
                    self.assertIn(fp_meta["source_report_id"], {rpt1, rpt2})
                    self.assertEqual(mini3["identifiedName"], "云雾岭穿越")
                    self.assertTrue(full3["geo_risk"]["web_evidence"]["valid"])
                    self.assertLess(fp_meta["latency_ms"], 25.0)

                    # Verify audit log captured feedback_prior_hit cleanly
                    job3_logs = get_json(f"/api/jobs/{job3}/logs")
                    llm_events = [e for e in job3_logs["events"] if e.get("kind") == "llm_gate"]
                    self.assertEqual(len(llm_events), 1)
                    self.assertEqual(llm_events[0]["data"]["decision"], "feedback_prior_hit")
                    self.assertEqual(llm_events[0]["data"]["llm_calls"], 0)

                    # Phase 1 L3 UserTrackPool feedback assertions
                    self.assertTrue(ab3["available"])
                    self.assertTrue(ab3["comparison"]["impact_detected"])
                    self.assertEqual(ab3["comparison"]["matched_recent_3y_user_tracks"], 2)
                    self.assertLess(ab3["comparison"]["delta"]["primary_hazard_risk"], 0.0)
                    self.assertGreater(len(overlay3["zones"]), 0)

                    # Admin APIs serve decompressed upload, JSON/Markdown reports, and compressed stats
                    audit_res = get_json("/api/admin/audit")
                    self.assertGreaterEqual(audit_res["storage"]["compressed_reports_count"], 3)
                    self.assertEqual(audit_res["storage"]["plain_reports_count"], 0)
                    self.assertGreater(audit_res["storage"]["feedback_index_kb"], 0.0)

                    st_up, hdr_up, raw_up = get_bytes(f"/api/admin/uploads/{job1}.gpx")
                    self.assertEqual(st_up, 200)
                    self.assertIn(f'filename="{job1}.gpx"', hdr_up.get("Content-Disposition", ""))
                    self.assertEqual(raw_up.decode("utf-8"), gpx1)

                    st_md, _, raw_md = get_bytes(f"/api/admin/reports/{rpt3}?format=markdown")
                    self.assertEqual(st_md, 200)
                    md_text = raw_md.decode("utf-8")
                    self.assertIn("2026年两步路有多条全程穿越实录", md_text)
                    self.assertIn("含用户实测2条", md_text)

                    # /api/health reports both FeedbackIndex & UserTrackPool LRU cache hits
                    health = get_json("/api/health")
                    self.assertGreaterEqual(health["feedback_index"]["total_reports"], 3)
                    self.assertGreaterEqual(health["feedback_index"]["hits"], 2)
                    self.assertGreaterEqual(health["user_tracks"]["cache"]["hits"], 2)
                finally:
                    server.shutdown()
                    server.server_close()
                    fb_index.close()


if __name__ == "__main__":
    unittest.main()
