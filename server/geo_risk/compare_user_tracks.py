"""CLI utility to backfill user-uploaded tracks and run A/B risk comparisons (without vs with user tracks)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1]
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from geo_risk import CANDIDATE_CONFIG, UserTrackPool, run_open_geo_pipeline  # noqa: E402
from runtime_paths import resolve_runtime_root  # noqa: E402


def main() -> int:
    root = SERVER_DIR.parent
    runtime_root = resolve_runtime_root(root).path

    parser = argparse.ArgumentParser(
        description="Compare Open-Geo v7 route risk analysis WITH vs WITHOUT crowdsourced user tracks."
    )
    parser.add_argument("track", nargs="?", help="Path to GPX/KML file to compare")
    parser.add_argument(
        "--pool-dir",
        default=str(runtime_root / "user-track-pool"),
        help="UserTrackPool directory (default: <runtime>/user-track-pool)",
    )
    parser.add_argument(
        "--cache-dir",
        default=str(runtime_root / "geo-cache"),
        help="Geo cache directory (default: <runtime>/geo-cache)",
    )
    parser.add_argument(
        "--backfill-uploads",
        default=None,
        help="Optional runtime/uploads directory to backfill eligible real tracks into the pool before comparing",
    )
    parser.add_argument(
        "--l1-mode",
        default="none",
        choices=["auto", "dynamic", "static", "none"],
        help="L1 web evidence mode (default: none for fast deterministic A/B)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print raw JSON comparison output",
    )
    args = parser.parse_args()

    pool = UserTrackPool(Path(args.pool_dir))
    if args.backfill_uploads:
        stats = pool.backfill_from_uploads(Path(args.backfill_uploads), CANDIDATE_CONFIG)
        if not args.json:
            print(f"[backfill] {json.dumps(stats, ensure_ascii=False)}")

    if not args.track:
        summary = {
            "pool_dir": str(pool.root_dir),
            "pool_count": pool.count(),
            "tracks": pool.list_tracks(),
        }
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    pipeline = run_open_geo_pipeline(
        file_path=args.track,
        cache_dir=args.cache_dir,
        cfg=CANDIDATE_CONFIG,
        l1_mode=args.l1_mode,
        user_track_pool=pool,
        use_user_traces=True,
        compute_user_track_ab=True,
    )
    ab = pipeline.get("user_track_ab") or {}
    if args.json:
        print(json.dumps(ab, ensure_ascii=False, indent=2))
        return 0

    wo = ab.get("without_user_tracks") or {}
    wi = ab.get("with_user_tracks") or {}
    delta = ab.get("delta") or {}
    print(f"\n=== 用户实测轨迹反哺 A/B 对比：{Path(args.track).name} ===")
    print(
        f"轨迹池总量: {ab.get('pool_total_tracks', 0)} 条 | "
        f"匹配到用户实测: {ab.get('matched_user_tracks', 0)} 条"
        f"（近3年 {ab.get('matched_recent_3y_user_tracks', 0)} 条，"
        f"日期: {', '.join(ab.get('matched_user_dates') or []) or '无'}）"
    )
    print(
        f"  不用用户轨迹: 通险 {wo.get('primary_hazard_risk')} {wo.get('primary_hazard_badge')} | "
        f"路况 {wo.get('trail_risk')} | 近3年重合 {wo.get('matched_recent_3y_traces')} 条 ({wo.get('recent_3y_coverage_pct')}%)"
    )
    print(
        f"  启用用户轨迹: 通险 {wi.get('primary_hazard_risk')} {wi.get('primary_hazard_badge')} | "
        f"路况 {wi.get('trail_risk')} | 近3年重合 {wi.get('matched_recent_3y_traces')} 条 ({wi.get('recent_3y_coverage_pct')}%)"
    )
    print(
        f"  差值 (With - Without): 通险 {delta.get('primary_hazard_risk'):+} | "
        f"路况 {delta.get('trail_risk'):+} | 变化分段 {delta.get('changed_segment_count', 0)} 段"
    )
    for seg in delta.get("changed_segments") or []:
        print(
            f"    - [{seg['label']}] {seg['without_hazard']} {seg['without_badge']} -> "
            f"{seg['with_hazard']} {seg['with_badge']} ({seg['delta_hazard']:+}), "
            f"降险 {seg['without_discount']} -> {seg['with_discount']}, "
            f"用户实测 {seg['user_recent_3y_traces']} 条 (最新 {seg.get('user_latest_date') or '—'})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
