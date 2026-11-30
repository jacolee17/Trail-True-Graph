"""Experiment runner implementing jaco-loop instrumented evaluation on real GPX tracks."""

import json
import os
import sys
import time
from datetime import datetime, timezone
from typing import Any, Dict, List

from config import BASELINE_CONFIG, CANDIDATE_CONFIG, EngineConfig
from geo_layers import (
    enrich_with_dem,
    enrich_with_nominatim,
    enrich_with_osm,
    enrich_with_osm_traces,
    load_web_evidence,
)
from gpx_parser import parse_and_analyze_gpx
from scorer import evaluate_track, render_report_md


PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(PROJECT_DIR, ".cache")
WEB_EVIDENCE_DIR = os.path.join(PROJECT_DIR, "web_evidence")
EXP_ROOT = os.path.join(PROJECT_DIR, "artifacts", "experiments", "exp-001-three-tracks")


def smoke_test_jsonl(path: str) -> None:
    """Verify write -> flush -> read round-trip before recording experiment telemetry."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    probe = {"smoke_test": True, "ts": time.monotonic()}
    with open(path, "w", encoding="utf-8") as f:
        f.write(json.dumps(probe) + "\n")
        f.flush()
    with open(path, "r", encoding="utf-8") as f:
        loaded = json.loads(f.readline())
    assert loaded.get("smoke_test") is True, "JSONL smoke test readback failed"
    # Reset cleanly for actual events
    open(path, "w", encoding="utf-8").close()


def run_suite(gpx_paths: List[str], run_id: str) -> Dict[str, Any]:
    run_dir = os.path.join(EXP_ROOT, run_id)
    reports_dir = os.path.join(run_dir, "reports")
    os.makedirs(reports_dir, exist_ok=True)

    events_path = os.path.join(run_dir, "events.jsonl")
    smoke_test_jsonl(events_path)

    t_start = time.monotonic()
    event_id = 0
    metrics_rows = []

    with open(events_path, "a", encoding="utf-8") as ev_f:
        for gpx_path in gpx_paths:
            t0 = time.monotonic()
            track = parse_and_analyze_gpx(gpx_path, CANDIDATE_CONFIG)

            # 1. Baseline (pure GPX)
            base_eval = evaluate_track(
                track,
                dem={"valid": False},
                osm={"valid": False},
                nominatim={"valid": False},
                web_ev={"valid": False},
                cfg=BASELINE_CONFIG,
            )
            event_id += 1
            ev_f.write(json.dumps({
                "run_id": run_id,
                "config_id": BASELINE_CONFIG.config_id,
                "sample_or_event_id": event_id,
                "monotonic_time_seconds": round(time.monotonic() - t_start, 3),
                "input_raw": {"file_name": track["file_name"], "points": track["provenance"]["raw_point_count"]},
                "features": track["summary"],
                "state_before": None,
                "decision": base_eval["scores"]["overall_badge"],
                "decision_reason": "baseline_gpx_only",
                "state_after": None,
                "output": base_eval["scores"],
                "validity": {"valid": True, "reason": "gpx_parsed_ok"},
            }, ensure_ascii=False) + "\n")
            ev_f.flush()

            # 2. Candidate (DEM + OSM + Real OSM GPS Traces + Nominatim + Web Evidence)
            dem = enrich_with_dem(track, CANDIDATE_CONFIG, CACHE_DIR)
            osm = enrich_with_osm(track, CANDIDATE_CONFIG, CACHE_DIR)
            osm_traces = enrich_with_osm_traces(track, CANDIDATE_CONFIG, CACHE_DIR) if CANDIDATE_CONFIG.enable_osm_traces else {"valid": False}
            nom = enrich_with_nominatim(track, CACHE_DIR)
            web_ev = load_web_evidence(WEB_EVIDENCE_DIR, track["file_name"])

            cand_eval = evaluate_track(track, dem, osm, nom, web_ev, CANDIDATE_CONFIG, osm_traces=osm_traces)
            elapsed_s = round(time.monotonic() - t0, 2)

            event_id += 1
            ev_f.write(json.dumps({
                "run_id": run_id,
                "config_id": CANDIDATE_CONFIG.config_id,
                "sample_or_event_id": event_id,
                "monotonic_time_seconds": round(time.monotonic() - t_start, 3),
                "input_raw": {"file_name": track["file_name"], "points": track["provenance"]["raw_point_count"]},
                "features": {
                    "gpx": track["summary"],
                    "dem": dem.get("summary", {}),
                    "osm": {k: v for k, v in osm.get("summary", {}).items() if k != "top_anchored_pois"},
                    "osm_traces": osm_traces.get("summary", {}),
                    "web_items": len(web_ev.get("items", [])) if web_ev.get("valid") else 0,
                },
                "state_before": base_eval["scores"],
                "decision": cand_eval["scores"]["overall_badge"],
                "decision_reason": f"coupled_segments={cand_eval['scores']['coupled_danger_segments']}",
                "state_after": cand_eval["scores"],
                "output": {
                    "scores": cand_eval["scores"],
                    "nominatim_anchors": cand_eval["nominatim_anchors"],
                    "top_pois": osm.get("summary", {}).get("top_anchored_pois", [])[:10],
                },
                "validity": {
                    "valid": dem.get("valid", False) and osm.get("valid", False),
                    "dem_valid": dem.get("valid", False),
                    "osm_valid": osm.get("valid", False),
                    "osm_traces_valid": osm_traces.get("valid", False),
                    "nominatim_valid": nom.get("valid", False),
                    "web_evidence_valid": web_ev.get("valid", False),
                },
            }, ensure_ascii=False) + "\n")
            ev_f.flush()

            # Write per-track Markdown report & raw structured JSON
            stem = os.path.splitext(track["file_name"])[0]
            md = render_report_md(track, cand_eval, baseline_res=base_eval)
            md_path = os.path.join(reports_dir, f"{stem}_report.md")
            with open(md_path, "w", encoding="utf-8") as f:
                f.write(md)

            json_path = os.path.join(reports_dir, f"{stem}_result.json")
            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "track_summary": track["summary"],
                        "provenance": track["provenance"],
                        "peaks": track["peaks"],
                        "troughs": track["troughs"],
                        "waypoints": track["waypoints"],
                        "baseline": base_eval,
                        "candidate": cand_eval,
                    },
                    f,
                    ensure_ascii=False,
                    indent=2,
                )

            metrics_rows.append({
                "file_name": track["file_name"],
                "elapsed_s": elapsed_s,
                "total_km": track["summary"]["total_km"],
                "gain_smooth_m": track["summary"]["gain_smooth_m"],
                "ele_range_m": [track["summary"]["ele_min_m"], track["summary"]["ele_max_m"]],
                "source_type": track["provenance"]["source_classification"],
                "baseline_scores": base_eval["scores"],
                "candidate_scores": cand_eval["scores"],
                "dem_mae_m": dem.get("summary", {}).get("gpx_dem_ele_mae_m"),
                "dem_cross_max_pct": dem.get("summary", {}).get("dem_cross_max_pct"),
                "osm_match_ratio": osm.get("summary", {}).get("overall_osm_match_ratio"),
                "osm_traces_summary": osm_traces.get("summary", {}),
                "osm_ways_per_km2": osm.get("summary", {}).get("osm_ways_per_km2"),
                "osm_is_sparse": osm.get("summary", {}).get("osm_is_sparse"),
                "max_bailout_km": osm.get("summary", {}).get("max_bailout_drivable_km"),
                "web_items": len(web_ev.get("items", [])) if web_ev.get("valid") else 0,
                "report_path": md_path,
                "result_json_path": json_path,
            })
            print(f"[DONE] {track['file_name']} ({elapsed_s}s) -> overall={cand_eval['scores']['overall_risk']} {cand_eval['scores']['overall_badge']} | OSM={osm.get('summary',{}).get('overall_osm_match_ratio')} | DEM_MAE={dem.get('summary',{}).get('gpx_dem_ele_mae_m')}m")

    manifest = {
        "run_id": run_id,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "mode": "live_real_gpx",
        "configs": {
            "baseline": BASELINE_CONFIG.to_dict(),
            "candidate": CANDIDATE_CONFIG.to_dict(),
        },
        "inputs": gpx_paths,
        "total_elapsed_s": round(time.monotonic() - t_start, 2),
        "status": "completed",
    }
    with open(os.path.join(run_dir, "run-manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    metrics = {
        "run_id": run_id,
        "sample_count": len(metrics_rows),
        "tracks": metrics_rows,
    }
    with open(os.path.join(run_dir, "metrics.json"), "w", encoding="utf-8") as f:
        json.dump(metrics, f, ensure_ascii=False, indent=2)

    return metrics


if __name__ == "__main__":
    run_id = sys.argv[1] if len(sys.argv) > 1 else "run-001-geo-only"
    paths = sys.argv[2:] if len(sys.argv) > 2 else [
        "/Users/jaco/Downloads/伊犁哈萨克自治州徒步20260610094727.gpx",
        "/Users/jaco/Downloads/北京香山sn线.gpx",
        "/Users/jaco/Downloads/鹏越野-麻田岭-东甸子梁越野B队.gpx",
    ]
    res = run_suite(paths, run_id)
    print("\n=== SUMMARY ===")
    print(json.dumps(res, ensure_ascii=False, indent=2))
