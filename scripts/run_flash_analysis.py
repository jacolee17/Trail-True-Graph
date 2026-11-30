"""Run a fresh Flash analysis without an HTTP server or persisted credentials."""

import argparse
import getpass
import io
import json
import os
from pathlib import Path
import signal
import sys
import tempfile
import time
import urllib.request
from urllib.parse import urlsplit
import uuid
import warnings


def complete_risk_report(report):
    editorial = report.get("editorial_risk") or {}
    expected = [item.get("id") for item in report.get("segments", [])]
    actual = [item.get("segment_id") for item in editorial.get("segments", [])]
    scores = editorial.get("scores") or {}
    return (
        report.get("provenance", {}).get("analysis_status") == "completed"
        and report.get("place_node_mapping", {}).get("status") == "completed"
        and editorial.get("status") == "completed"
        and report.get("integrity", {}).get("status") == "passed"
        and bool(expected)
        and len(expected) == len(actual)
        and set(expected) == set(actual)
        and all(
            type(scores.get(axis)) in (int, float) and 0 <= scores[axis] <= 10
            for axis in ("road_condition", "terrain", "endurance", "overall")
        )
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("route", type=Path)
    parser.add_argument("--timeout", type=int, default=1200)
    args = parser.parse_args()
    if not args.route.is_file():
        parser.error("Route file does not exist")
    key = os.environ.get("ARK_API_KEY")
    if not key:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            try:
                key = getpass.getpass("Ark API key (hidden): ")
            except getpass.GetPassWarning:
                parser.error("Secure terminal input unavailable; use ARK_API_KEY")
    if not key.strip():
        parser.error("ARK_API_KEY is required")
    os.environ["ARK_API_KEY"] = key.strip()
    os.environ["TRAIL_AI_MODE"] = "deepseek"
    runtime = Path(tempfile.mkdtemp(prefix="trail-flash-v41-"))
    os.environ["TRAIL_RUNTIME"] = str(runtime)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))

    import app

    def sanitize(value):
        if isinstance(value, dict):
            if value.get("type") in {"reasoning", "reasoning_text", "summary_text"}:
                return {"type": value["type"], "redacted": True}
            return {
                k: sanitize(v) for k, v in value.items()
                if k.lower() not in {
                    "authorization", "api_key", "ark_api_key",
                    "reasoning_content", "encrypted_content",
                }
            }
        if isinstance(value, list):
            return [sanitize(item) for item in value]
        if isinstance(value, str):
            if "<think>" in value or "</think>" in value:
                return "[redacted non-final model content]"
            return value.replace(key.strip(), "[redacted]")
        return value

    original_write = app._write_json
    app._write_json = lambda path, value: original_write(path, sanitize(value))
    original_log = app._append_ai_log
    started = time.monotonic()

    def log(job_id, kind, title, data):
        original_log(job_id, kind, title, sanitize(data))
        app._write_json(runtime / "job.json", app.JOBS[job_id])
        print(json.dumps({
            "elapsed_s": round(time.monotonic() - started, 1),
            "kind": kind, "title": title,
        }, ensure_ascii=False), flush=True)

    app._append_ai_log = log
    original_urlopen = urllib.request.urlopen

    def local_debug_only(request, *positional, **kwargs):
        url = request.full_url if hasattr(request, "full_url") else str(request)
        parsed = urlsplit(url)
        if parsed.hostname in {"localhost", "127.0.0.1", "::1"}:
            if parsed.path == "/event" and hasattr(request, "data"):
                try:
                    event = sanitize(json.loads(request.data))
                except (TypeError, ValueError):
                    event = {"error": "unparseable local debug event"}
                with (runtime / "debug.jsonl").open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(event, ensure_ascii=False) + "\n")
                return io.BytesIO(b"{}")
            raise RuntimeError("Local HTTP requests disabled in analysis runner")
        return original_urlopen(request, *positional, **kwargs)

    urllib.request.urlopen = local_debug_only
    job_id = "job_" + uuid.uuid4().hex[:16]
    upload = app.UPLOADS / (job_id + args.route.suffix.lower())
    upload.parent.mkdir(parents=True, exist_ok=True)
    upload.write_bytes(args.route.read_bytes())
    app.JOBS[job_id] = {
        "job_id": job_id, "file_name": args.route.name, "upload_path": str(upload),
        "model": "deepseek-v4.1-flash", "status": "queued", "progress": {},
        "report_id": None, "error": None, "warning": None, "ai_logs": [],
        "updated_at": app._now(),
    }

    def timed_out(signum, frame):
        raise SystemExit("Overall analysis timeout exceeded")

    signal.signal(signal.SIGALRM, timed_out)
    signal.alarm(args.timeout)
    print(json.dumps({"runtime": str(runtime), "job_id": job_id,
                      "model": app.FLASH.model, "fresh_cache": True}), flush=True)
    try:
        app._process_job(job_id)
    finally:
        signal.alarm(0)
        app._write_json(runtime / "job.json", app.JOBS[job_id])
        print(json.dumps({
            "runtime": str(runtime), "status": app.JOBS[job_id]["status"],
            "report_id": app.JOBS[job_id]["report_id"],
            "elapsed_s": round(time.monotonic() - started, 1),
        }), flush=True)
    report_id = app.JOBS[job_id].get("report_id")
    report_path = app.REPORTS / (str(report_id) + ".json")
    report = json.loads(report_path.read_text()) if report_path.is_file() else {}
    complete = complete_risk_report(report)
    summary = {
        "job_id": job_id, "report_id": report_id, "complete_risk_inference": complete,
        "elapsed_s": round(time.monotonic() - started, 1),
        "model": report.get("provenance", {}).get("model"),
        "evidence_summary": report.get("evidence_summary"),
        "scores": report.get("editorial_risk", {}).get("scores"),
        "integrity": report.get("integrity"),
    }
    app._write_json(runtime / "verification.json", summary)
    print(json.dumps(sanitize(summary), ensure_ascii=False), flush=True)
    if not complete:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
