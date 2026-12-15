#!/usr/bin/env python3
"""Lossless offline migration tool to compress Trail-True-Graph runtime storage
and build/refresh the SQLite FeedbackIndex.

Compresses existing plain files in all 6 runtime buckets:
  1. reports/*.json                  -> *.json.gz
  2. reports-archive/*.json          -> *.json.gz
  3. audit/jobs/*.json               -> *.json.gz
  4. uploads/*.{gpx,kml,compact.json}-> *.gz
  5. user-track-pool/tracks/*.json   -> *.json.gz
  6. geo-cache/**/*.json             -> *.json.gz

Hot small index files are intentionally kept plain for instant startup:
  - reports_geo_index.json
  - user-track-pool/index.json
  - audit/jobs.jsonl
  - feedback_index.sqlite

Every migrated file is atomically written, read back, and verified for 100%
equality before its plain original is removed. Original mtime is preserved.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = ROOT / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from geo_risk.feedback_index import FeedbackIndex
from geo_risk.storage_codec import (
    GZIP_LEVEL,
    read_bytes_auto,
    read_json_auto,
    write_json_gz,
    write_text_gz,
)


def _should_skip_file(path: Path) -> bool:
    name = path.name
    lower = name.lower()
    if name.startswith(".") or lower.endswith(".tmp") or lower.endswith(".gz"):
        return True
    if lower in {"reports_geo_index.json", "index.json", "jobs.jsonl"}:
        return True
    return False


def _collect_bucket_files(runtime_dir: Path) -> List[Tuple[str, Path, bool]]:
    """Return list of (bucket_name, file_path, is_json)."""
    items: List[Tuple[str, Path, bool]] = []
    buckets: List[Tuple[str, Path, bool, bool]] = [
        ("reports", runtime_dir / "reports", True, False),
        ("reports-archive", runtime_dir / "reports-archive", True, False),
        ("audit/jobs", runtime_dir / "audit" / "jobs", True, False),
        ("user-track-pool/tracks", runtime_dir / "user-track-pool" / "tracks", True, False),
        ("geo-cache", runtime_dir / "geo-cache", True, True),
        ("uploads", runtime_dir / "uploads", False, False),
    ]
    for bucket, directory, is_json, recursive in buckets:
        if not directory.is_dir():
            continue
        iterator = directory.rglob("*") if recursive else directory.iterdir()
        for entry in sorted(iterator):
            if not entry.is_file() or _should_skip_file(entry):
                continue
            lower = entry.name.lower()
            if is_json:
                if lower.endswith(".json"):
                    items.append((bucket, entry, True))
            else:
                if lower.endswith(".compact.json"):
                    items.append((bucket, entry, True))
                elif lower.endswith(".gpx") or lower.endswith(".kml"):
                    items.append((bucket, entry, False))
    return items


def _migrate_one_file(
    path: Path,
    *,
    is_json: bool,
    dry_run: bool,
    compresslevel: int,
) -> Dict[str, Any]:
    orig_stat = path.stat()
    orig_bytes = orig_stat.st_size
    raw = path.read_bytes()

    if is_json:
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as err:
            return {"status": "error", "error": f"invalid_json:{err}", "before": orig_bytes, "after": orig_bytes}
        compact_bytes = json.dumps(parsed, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        gz_bytes = gzip.compress(compact_bytes, compresslevel=compresslevel, mtime=0)
        if dry_run:
            return {"status": "would_compress", "before": orig_bytes, "after": len(gz_bytes)}
        target = write_json_gz(
            path,
            parsed,
            compresslevel=compresslevel,
            remove_plain_sibling=False,
        )
        # Round-trip verification before deleting plain original
        verified = read_json_auto(target)
        if verified != parsed:
            target.unlink(missing_ok=True)
            return {"status": "error", "error": "roundtrip_mismatch", "before": orig_bytes, "after": orig_bytes}
        os.utime(target, (orig_stat.st_atime, orig_stat.st_mtime))
        after_bytes = target.stat().st_size
        path.unlink()
        return {"status": "compressed", "before": orig_bytes, "after": after_bytes, "target": str(target)}

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as err:
        return {"status": "error", "error": f"invalid_utf8:{err}", "before": orig_bytes, "after": orig_bytes}
    gz_bytes = gzip.compress(raw, compresslevel=compresslevel, mtime=0)
    if dry_run:
        return {"status": "would_compress", "before": orig_bytes, "after": len(gz_bytes)}
    target = write_text_gz(
        path,
        text,
        compresslevel=compresslevel,
        remove_plain_sibling=False,
    )
    verified_bytes = read_bytes_auto(target, decompress_gz=True)
    if verified_bytes != raw:
        target.unlink(missing_ok=True)
        return {"status": "error", "error": "roundtrip_mismatch", "before": orig_bytes, "after": orig_bytes}
    os.utime(target, (orig_stat.st_atime, orig_stat.st_mtime))
    after_bytes = target.stat().st_size
    path.unlink()
    return {"status": "compressed", "before": orig_bytes, "after": after_bytes, "target": str(target)}


def _prune_stale_geo_cache(geo_cache_dir: Path, max_age_days: int, *, dry_run: bool) -> Dict[str, Any]:
    stats = {"pruned_files": 0, "freed_bytes": 0}
    if max_age_days <= 0 or not geo_cache_dir.is_dir():
        return stats
    cutoff = time.time() - max_age_days * 86400.0
    for entry in sorted(geo_cache_dir.rglob("*")):
        if not entry.is_file():
            continue
        if entry.name.startswith(".") or entry.name.endswith(".tmp"):
            continue
        try:
            st = entry.stat()
        except OSError:
            continue
        if st.st_mtime < cutoff:
            stats["pruned_files"] += 1
            stats["freed_bytes"] += st.st_size
            if not dry_run:
                try:
                    entry.unlink()
                except OSError:
                    pass
    return stats


def migrate_runtime_storage(
    runtime_dir: Path,
    *,
    dry_run: bool = False,
    compresslevel: int = GZIP_LEVEL,
    rebuild_feedback_index: bool = True,
    prune_geo_cache_days: int = 0,
    seed_reports_path: Optional[Path] = None,
) -> Dict[str, Any]:
    runtime_dir = Path(runtime_dir)
    bucket_stats: Dict[str, Dict[str, int]] = {}
    errors: List[Dict[str, str]] = []
    total_before = 0
    total_after = 0
    total_migrated = 0

    for bucket, fpath, is_json in _collect_bucket_files(runtime_dir):
        bstat = bucket_stats.setdefault(bucket, {"files": 0, "before_bytes": 0, "after_bytes": 0, "errors": 0})
        res = _migrate_one_file(fpath, is_json=is_json, dry_run=dry_run, compresslevel=compresslevel)
        if res["status"] == "error":
            bstat["errors"] += 1
            errors.append({"file": str(fpath), "error": str(res.get("error"))})
            continue
        bstat["files"] += 1
        bstat["before_bytes"] += int(res["before"])
        bstat["after_bytes"] += int(res["after"])
        total_before += int(res["before"])
        total_after += int(res["after"])
        total_migrated += 1

    prune_stats = _prune_stale_geo_cache(
        runtime_dir / "geo-cache",
        prune_geo_cache_days,
        dry_run=dry_run,
    )

    feedback_stats: Optional[Dict[str, Any]] = None
    if rebuild_feedback_index and not dry_run:
        fb = FeedbackIndex(runtime_dir / "feedback_index.sqlite")
        try:
            backfill = fb.backfill_from_reports(
                runtime_dir / "reports",
                archive_dir=runtime_dir / "reports-archive",
                seed_reports_path=seed_reports_path,
            )
            feedback_stats = {
                "backfill": backfill,
                "index": fb.get_stats(),
            }
        finally:
            fb.close()

    saved_bytes = max(0, total_before - total_after)
    saved_pct = round(100.0 * saved_bytes / total_before, 1) if total_before > 0 else 0.0

    return {
        "runtime_dir": str(runtime_dir),
        "dry_run": dry_run,
        "compresslevel": compresslevel,
        "total_files": total_migrated,
        "before_bytes": total_before,
        "after_bytes": total_after,
        "saved_bytes": saved_bytes,
        "saved_pct": saved_pct,
        "buckets": bucket_stats,
        "prune_geo_cache": prune_stats,
        "feedback_index": feedback_stats,
        "errors": errors,
    }


def _fmt_mb(num_bytes: int) -> str:
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024.0:.1f} KB"
    return f"{num_bytes / (1024.0 * 1024.0):.2f} MB"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Losslessly compress Trail-True-Graph runtime storage to .gz and build FeedbackIndex."
    )
    default_runtime = (
        Path(os.environ["TRAIL_RUNTIME"]).expanduser()
        if os.environ.get("TRAIL_RUNTIME", "").strip()
        else ROOT / ".runtime"
    )
    parser.add_argument(
        "--runtime-dir",
        type=Path,
        default=default_runtime,
        help="Path to Trail-True-Graph runtime directory (default: $TRAIL_RUNTIME or <repo>/.runtime)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Measure compression savings without modifying files on disk",
    )
    parser.add_argument(
        "--level",
        type=int,
        default=GZIP_LEVEL,
        help=f"Gzip compression level 1-9 (default: {GZIP_LEVEL})",
    )
    parser.add_argument(
        "--no-feedback-index",
        action="store_true",
        help="Skip building/refreshing feedback_index.sqlite",
    )
    parser.add_argument(
        "--prune-geo-cache-days",
        type=int,
        default=0,
        help="Optional: prune geo-cache files older than N days (default: 0 = disabled)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print machine-readable JSON summary",
    )
    args = parser.parse_args(argv)

    summary = migrate_runtime_storage(
        args.runtime_dir,
        dry_run=args.dry_run,
        compresslevel=max(1, min(9, args.level)),
        rebuild_feedback_index=not args.no_feedback_index,
        prune_geo_cache_days=max(0, args.prune_geo_cache_days),
    )

    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        mode = "DRY-RUN" if summary["dry_run"] else "APPLIED"
        print(f"=== Trail-True-Graph Runtime Storage Compression ({mode}) ===")
        print(f"Runtime dir: {summary['runtime_dir']}")
        if not summary["buckets"]:
            print("No uncompressed files found to migrate.")
        else:
            for bucket, st in summary["buckets"].items():
                before = st["before_bytes"]
                after = st["after_bytes"]
                pct = round(100.0 * (before - after) / before, 1) if before > 0 else 0.0
                print(
                    f"  - {bucket:24s} | {st['files']:4d} files | "
                    f"{_fmt_mb(before):>10s} -> {_fmt_mb(after):>10s} (-{pct:.1f}%)"
                )
        print(
            f"Total: {summary['total_files']} files | "
            f"{_fmt_mb(summary['before_bytes'])} -> {_fmt_mb(summary['after_bytes'])} "
            f"(saved {_fmt_mb(summary['saved_bytes'])}, -{summary['saved_pct']}%)"
        )
        if summary["prune_geo_cache"]["pruned_files"]:
            p = summary["prune_geo_cache"]
            print(f"Pruned stale geo-cache: {p['pruned_files']} files ({_fmt_mb(p['freed_bytes'])})")
        if summary["feedback_index"]:
            fi = summary["feedback_index"]
            print(
                f"FeedbackIndex SQLite: {fi['index']['total_reports']} reports "
                f"({fi['index']['with_web_evidence']} with L1 web priors, "
                f"{fi['index']['db_size_kb']} KB)"
            )
        if summary["errors"]:
            print(f"Errors ({len(summary['errors'])}):")
            for err in summary["errors"]:
                print(f"  ! {err['file']}: {err['error']}")

    return 1 if summary["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
