"""Run the integrated Trail-True-Graph open-geo-v7 pipeline end-to-end on real GPX/KML tracks."""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))

import app  # noqa: E402


DEFAULT_TRACKS = [
    ROOT / "tests" / "伊犁哈萨克自治州徒步20260610094727.gpx",
    ROOT / "tests" / "北京香山sn线.gpx",
    ROOT / "tests" / "鹏越野-麻田岭-东甸子梁越野B队.gpx",
]


def run_via_http(track_paths: list[Path], out_json: Path) -> dict:
    app.UPLOADS.mkdir(parents=True, exist_ok=True)
    app.REPORTS.mkdir(parents=True, exist_ok=True)
    app.AUDIT.mkdir(parents=True, exist_ok=True)
    app.GEO_CACHE_ROOT.mkdir(parents=True, exist_ok=True)

    server = ThreadingHTTPServer(("127.0.0.1", 0), app.TrailRequestHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    results = []
    try:
        for path in track_paths:
            t0 = time.monotonic()
            content = path.read_text(encoding="utf-8")
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/analyze",
                data=json.dumps(
                    {
                        "file_name": path.name,
                        "content": content,
                        "model": "open-geo-v7",
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                job = json.loads(resp.read().decode("utf-8"))
            job_id = job["job_id"]

            report_id = None
            warning = None
            for _ in range(600):
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/jobs/{job_id}", timeout=15
                ) as r:
                    st = json.loads(r.read().decode("utf-8"))
                if st["status"] == "succeeded":
                    report_id = st["report_id"]
                    warning = st.get("warning")
                    break
                if st["status"] == "failed":
                    raise RuntimeError(f"Job failed for {path.name}: {st.get('error')}")
                time.sleep(0.25)
            if not report_id:
                raise TimeoutError(f"Timed out waiting for {path.name}")

            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/reports/{report_id}", timeout=20
            ) as r:
                full_report = json.loads(r.read().decode("utf-8"))
            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/reports/{report_id}?format=miniapp", timeout=20
            ) as r:
                miniapp_report = json.loads(r.read().decode("utf-8"))
            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/jobs/{job_id}/logs?after=0", timeout=20
            ) as r:
                logs_payload = json.loads(r.read().decode("utf-8"))

            elapsed = round(time.monotonic() - t0, 2)
            sc = full_report["geo_risk"]["scores"]
            print(
                f"[OK] {path.name} ({elapsed}s) | integrity={full_report['integrity']['status']} | "
                f"hazard={sc['primary_hazard_risk']} {sc['primary_hazard_badge']} "
                f"(trail={sc['trail_risk']}, terrain={sc['terrain_risk']}, phys_ref={sc['physical_reference_score']}) | "
                f"zones={len(miniapp_report['viewAZones'])} | km5={len(miniapp_report['fixedDistanceSegments'])} | "
                f"OSM={miniapp_report['geoSummary']['osmMatchPct']}% | "
                f"L3_cov={miniapp_report['geoSummary']['traceCoveragePct']}% "
                f"(recent3y={miniapp_report['geoSummary']['recent3yTraceCount']})"
            )
            results.append(
                {
                    "file_name": path.name,
                    "report_id": report_id,
                    "job_id": job_id,
                    "elapsed_s": elapsed,
                    "warning": warning,
                    "integrity": full_report["integrity"],
                    "scores": sc,
                    "baseline_scores": full_report["geo_risk"]["baseline_scores"],
                    "miniapp_report": miniapp_report,
                    "markdown_report": full_report["geo_risk"]["markdown_report"],
                    "events": logs_payload.get("events", []),
                }
            )
    finally:
        server.shutdown()
        server.server_close()

    bundle = {
        "engine": app.OPEN_GEO.model,
        "track_count": len(results),
        "tracks": results,
    }
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved live bundle -> {out_json}")
    return bundle


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tracks", nargs="*", type=Path)
    parser.add_argument(
        "--out",
        type=Path,
        default=ROOT / ".runtime" / "three-tracks-live-reports.json",
    )
    args = parser.parse_args()
    paths = args.tracks if args.tracks else DEFAULT_TRACKS
    run_via_http(paths, args.out)


if __name__ == "__main__":
    main()
