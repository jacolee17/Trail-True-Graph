"""Hot SQLite feedback prior index for fast historical-report corroboration.

Stores compact (~1-2 KB) structured priors extracted from passed analysis reports
in a zero-dependency SQLite WAL index (`runtime/feedback_index.sqlite`) so
subsequent analyses on the same route or overlapping mountain corridor can
reuse validated L1 web evidence and route identity in <2 ms with 0 LLM calls,
while keeping full compressed reports untouched on disk.
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import threading
import time
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .gpx_parser import haversine_m
from .llm_gate import _grid_1km, compute_route_fingerprint
from .storage_codec import iter_json_files, read_json_auto

FEEDBACK_INDEX_SCHEMA = "feedback-index/1.0"
DEFAULT_PRIOR_MAX_AGE_DAYS = 90
DEFAULT_SAMPLE_POINTS = 40
DEFAULT_CORRIDOR_TOLERANCE_M = 400.0
DEFAULT_MIN_CORRIDOR_OVERLAP = 0.75


def _parse_iso_ts(raw: Any) -> Optional[float]:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _sample_points_evenly(
    pts: Sequence[Sequence[float]],
    max_points: int = DEFAULT_SAMPLE_POINTS,
) -> List[List[float]]:
    n = len(pts)
    if n == 0:
        return []
    if n <= max_points:
        out: List[List[float]] = []
        for p in pts:
            coord = [round(float(p[0]), 5), round(float(p[1]), 5)]
            if not out or out[-1] != coord:
                out.append(coord)
        return out
    step = (n - 1) / float(max_points - 1)
    out = []
    for k in range(max_points):
        p = pts[int(round(k * step))]
        coord = [round(float(p[0]), 5), round(float(p[1]), 5)]
        if not out or out[-1] != coord:
            out.append(coord)
    return out


def extract_sample_points_from_track(
    track: Dict[str, Any],
    max_points: int = DEFAULT_SAMPLE_POINTS,
) -> List[List[float]]:
    resampled = track.get("resampled") or {}
    lats = resampled.get("lats") or []
    lons = resampled.get("lons") or []
    n = min(len(lats), len(lons))
    if n < 2:
        return []
    raw_pts = [(float(lats[i]), float(lons[i])) for i in range(n)]
    return _sample_points_evenly(raw_pts, max_points=max_points)


def extract_sample_points_from_report(
    report: Dict[str, Any],
    max_points: int = DEFAULT_SAMPLE_POINTS,
) -> List[List[float]]:
    mini = report.get("miniapp_report") if isinstance(report.get("miniapp_report"), dict) else {}
    overlay = report.get("map_overlay") or mini.get("mapOverlay")
    if not isinstance(overlay, dict):
        return []
    all_pts: List[List[float]] = []
    for zone in overlay.get("zones") or []:
        if not isinstance(zone, dict):
            continue
        for pt in zone.get("points") or []:
            if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                coord = [float(pt[0]), float(pt[1])]
                if not all_pts or all_pts[-1] != coord:
                    all_pts.append(coord)
    if len(all_pts) < 2:
        return []
    return _sample_points_evenly(all_pts, max_points=max_points)


def compute_fingerprint_from_points(
    pts: Sequence[Sequence[float]],
    distance_km: float,
) -> str:
    """Compute the same 1 km grid route fingerprint as llm_gate.compute_route_fingerprint."""
    total_km = int(round(float(distance_km or 0.0)))
    n = len(pts)
    if n >= 2:
        indices = [0, n // 4, n // 2, (3 * n) // 4, n - 1]
        cells = [_grid_1km(float(pts[i][0]), float(pts[i][1])) for i in indices]
    else:
        cells = ["0.00,0.000", "0.00,0.000"]
    raw = "|".join(cells + [str(total_km)])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _has_substantive_web_evidence(web_ev: Any) -> bool:
    if not isinstance(web_ev, dict) or not web_ev.get("valid"):
        return False
    if str(web_ev.get("track_identified_name") or "").strip():
        return True
    items = web_ev.get("items")
    if isinstance(items, list) and any(isinstance(it, dict) and (it.get("title") or it.get("fact")) for it in items):
        return True
    rt = web_ev.get("route_traversal")
    if isinstance(rt, dict) and rt.get("corroboration") in {"strong", "medium", "weak"}:
        return True
    seg_notes = web_ev.get("segment_notes")
    if isinstance(seg_notes, dict):
        for note in seg_notes.values():
            if not isinstance(note, dict):
                continue
            if note.get("corroboration") in {"strong", "medium", "weak"}:
                return True
            if note.get("condition_fact") or note.get("record_fact") or note.get("note"):
                return True
    return False


def _sanitize_web_evidence_for_prior(web_ev: Dict[str, Any]) -> Dict[str, Any]:
    """Keep full structured L1 evidence while stripping chained prior metadata."""
    cleaned = deepcopy(web_ev)
    cleaned.pop("feedback_prior", None)
    return cleaned


def _point_to_polyline_min_m(
    p_lat: float,
    p_lon: float,
    poly: Sequence[Sequence[float]],
    cos_lat: float,
) -> float:
    """Fast local-tangent minimum distance (meters) from point p to polyline segments."""
    m_per_deg_lat = 111_320.0
    m_per_deg_lon = 111_320.0 * max(0.05, cos_lat)
    best_sq = float("inf")
    n = len(poly)
    if n == 0:
        return best_sq
    if n == 1:
        dy = (p_lat - float(poly[0][0])) * m_per_deg_lat
        dx = (p_lon - float(poly[0][1])) * m_per_deg_lon
        return math.hypot(dx, dy)

    for i in range(n - 1):
        a_lat = float(poly[i][0])
        a_lon = float(poly[i][1])
        b_lat = float(poly[i + 1][0])
        b_lon = float(poly[i + 1][1])
        px = (p_lon - a_lon) * m_per_deg_lon
        py = (p_lat - a_lat) * m_per_deg_lat
        bx = (b_lon - a_lon) * m_per_deg_lon
        by = (b_lat - a_lat) * m_per_deg_lat
        seg_len_sq = bx * bx + by * by
        if seg_len_sq <= 1e-9:
            d_sq = px * px + py * py
        else:
            t = (px * bx + py * by) / seg_len_sq
            if t < 0.0:
                t = 0.0
            elif t > 1.0:
                t = 1.0
            dx = px - t * bx
            dy = py - t * by
            d_sq = dx * dx + dy * dy
        if d_sq < best_sq:
            best_sq = d_sq
    return math.sqrt(best_sq)


def _symmetric_corridor_overlap(
    pts_a: Sequence[Sequence[float]],
    pts_b: Sequence[Sequence[float]],
    tolerance_m: float,
) -> float:
    """Compute symmetric fraction of corridor points within tolerance_m of the other polyline."""
    if len(pts_a) < 2 or len(pts_b) < 2:
        return 0.0
    mid_lat = float(pts_a[len(pts_a) // 2][0])
    cos_lat = math.cos(math.radians(mid_lat))
    hit_a = sum(
        1 for p in pts_a if _point_to_polyline_min_m(float(p[0]), float(p[1]), pts_b, cos_lat) <= tolerance_m
    )
    fwd = hit_a / float(len(pts_a))
    if fwd < 0.3:
        return 0.0
    hit_b = sum(
        1 for p in pts_b if _point_to_polyline_min_m(float(p[0]), float(p[1]), pts_a, cos_lat) <= tolerance_m
    )
    rev = hit_b / float(len(pts_b))
    return min(fwd, rev)


def _adapt_web_evidence_for_track(
    stored_ev: Dict[str, Any],
    *,
    cand_km: float,
    target_km: float,
    direction: str,
    dist_ratio: float,
) -> Optional[Dict[str, Any]]:
    """Adapt prior web_evidence safely to the target track's geometry and direction."""
    ev = deepcopy(stored_ev)
    ev["valid"] = True
    scale = (target_km / cand_km) if cand_km > 0.1 else 1.0
    aligned_ratio = 0.85 <= dist_ratio <= 1.18

    if direction == "forward" and aligned_ratio:
        if abs(scale - 1.0) > 0.03 and isinstance(ev.get("segment_notes"), dict):
            scaled_notes: Dict[str, Any] = {}
            for zid, note in ev["segment_notes"].items():
                if not isinstance(note, dict):
                    continue
                item = dict(note)
                if item.get("start_km") is not None and item.get("end_km") is not None:
                    item["start_km"] = round(max(0.0, float(item["start_km"]) * scale), 2)
                    item["end_km"] = round(min(target_km, float(item["end_km"]) * scale), 2)
                scaled_notes[zid] = item
            ev["segment_notes"] = scaled_notes
        return ev

    if direction == "reversed" and aligned_ratio:
        if isinstance(ev.get("segment_notes"), dict):
            mirrored: Dict[str, Any] = {}
            for zid, note in ev["segment_notes"].items():
                if not isinstance(note, dict):
                    continue
                item = dict(note)
                if item.get("start_km") is not None and item.get("end_km") is not None:
                    old_s = float(item["start_km"]) * scale
                    old_e = float(item["end_km"]) * scale
                    new_s = round(max(0.0, target_km - old_e), 2)
                    new_e = round(min(target_km, target_km - old_s), 2)
                    if new_e > new_s:
                        item["start_km"] = new_s
                        item["end_km"] = new_e
                        mirrored[zid] = item
            ev["segment_notes"] = mirrored
        # Zone IDs reverse when hiked backwards; rely on km-mapped segment_notes instead
        ev["zone_overrides"] = {}
        return ev

    # Shifted trailhead or looser distance match: keep route-level facts only,
    # never attach zone-specific km notes to potentially offset segments.
    ev["segment_notes"] = {}
    ev["zone_overrides"] = {}
    if not _has_substantive_web_evidence(ev):
        return None
    return ev


class FeedbackIndex:
    """Thread-safe SQLite WAL index of structured priors from historical reports."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self._lock = threading.Lock()
        self._conn: Optional[sqlite3.Connection] = None
        self._queries = 0
        self._hits = 0
        self._ensure_schema()

    def _connect_locked(self) -> sqlite3.Connection:
        if self._conn is not None:
            return self._conn
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        self._conn = conn
        return conn

    def _ensure_schema(self) -> None:
        with self._lock:
            conn = self._connect_locked()
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS report_priors (
                    report_id TEXT PRIMARY KEY,
                    track_md5 TEXT,
                    route_fingerprint TEXT,
                    min_lat REAL NOT NULL,
                    max_lat REAL NOT NULL,
                    min_lon REAL NOT NULL,
                    max_lon REAL NOT NULL,
                    start_lat REAL NOT NULL,
                    start_lon REAL NOT NULL,
                    end_lat REAL NOT NULL,
                    end_lon REAL NOT NULL,
                    distance_km REAL NOT NULL,
                    ascent_m REAL,
                    route_name TEXT,
                    identified_name TEXT,
                    overall_score REAL,
                    overall_level TEXT,
                    has_valid_web_evidence INTEGER NOT NULL DEFAULT 0,
                    web_evidence_json TEXT,
                    sample_points_json TEXT NOT NULL,
                    zone_summaries_json TEXT,
                    validity_json TEXT,
                    source_kind TEXT NOT NULL DEFAULT 'runtime',
                    generated_at TEXT,
                    created_ts REAL NOT NULL,
                    updated_ts REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_rp_fingerprint
                    ON report_priors(route_fingerprint);
                CREATE INDEX IF NOT EXISTS idx_rp_md5
                    ON report_priors(track_md5);
                CREATE INDEX IF NOT EXISTS idx_rp_bbox
                    ON report_priors(min_lat, max_lat, min_lon, max_lon);
                CREATE INDEX IF NOT EXISTS idx_rp_web_ts
                    ON report_priors(has_valid_web_evidence, created_ts DESC);
                """
            )
            conn.commit()

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except sqlite3.Error:
                    pass
                self._conn = None

    def count(self) -> int:
        with self._lock:
            conn = self._connect_locked()
            row = conn.execute("SELECT COUNT(*) AS c FROM report_priors").fetchone()
            return int(row["c"]) if row else 0

    def upsert_from_report(
        self,
        report: Dict[str, Any],
        *,
        track: Optional[Dict[str, Any]] = None,
        route_fingerprint: Optional[str] = None,
        source_kind: str = "runtime",
        require_passed: bool = True,
    ) -> bool:
        """Extract compact structured priors from a report and upsert into SQLite."""
        if not isinstance(report, dict):
            return False
        if require_passed:
            integrity = report.get("integrity") or {}
            if integrity.get("status") != "passed":
                return False

        mini = report.get("miniapp_report") if isinstance(report.get("miniapp_report"), dict) else {}
        route = report.get("route") if isinstance(report.get("route"), dict) else {}
        geo = report.get("geo_risk") if isinstance(report.get("geo_risk"), dict) else {}
        prov = report.get("provenance") if isinstance(report.get("provenance"), dict) else {}
        scores = geo.get("scores") if isinstance(geo.get("scores"), dict) else {}

        report_id = str(report.get("report_id") or mini.get("id") or "").strip()
        if not report_id:
            return False

        sample_pts = (
            extract_sample_points_from_track(track)
            if isinstance(track, dict)
            else []
        )
        if len(sample_pts) < 2:
            sample_pts = extract_sample_points_from_report(report)
        if len(sample_pts) < 2:
            return False

        distance_km = float(
            (track.get("summary") or {}).get("total_km")
            if isinstance(track, dict) and (track.get("summary") or {}).get("total_km") is not None
            else (
                route.get("distance_km")
                if route.get("distance_km") is not None
                else (mini.get("distanceKm") or 0.0)
            )
        )
        if distance_km <= 0.0:
            return False

        ascent_raw = (
            route.get("ascent_m")
            if route.get("ascent_m") is not None
            else mini.get("ascentM")
        )
        ascent_m = float(ascent_raw) if isinstance(ascent_raw, (int, float)) else None

        lats = [p[0] for p in sample_pts]
        lons = [p[1] for p in sample_pts]
        min_lat, max_lat = min(lats), max(lats)
        min_lon, max_lon = min(lons), max(lons)
        start_lat, start_lon = sample_pts[0][0], sample_pts[0][1]
        end_lat, end_lon = sample_pts[-1][0], sample_pts[-1][1]

        fp = str(route_fingerprint or geo.get("route_fingerprint") or "").strip()
        if not fp:
            if isinstance(track, dict):
                fp = compute_route_fingerprint(track)
            else:
                fp = compute_fingerprint_from_points(sample_pts, distance_km)

        track_md5 = (
            str(
                report.get("track_md5")
                or route.get("track_md5")
                or mini.get("trackMd5")
                or ""
            )
            .strip()
            .lower()
            or None
        )

        raw_we = geo.get("web_evidence")
        has_valid_we = 1 if _has_substantive_web_evidence(raw_we) else 0
        we_json = (
            json.dumps(_sanitize_web_evidence_for_prior(raw_we), ensure_ascii=False, separators=(",", ":"))
            if has_valid_we and isinstance(raw_we, dict)
            else None
        )

        zone_cards = geo.get("risk_zone_cards") or []
        zone_summaries = [
            {
                "zone_id": z.get("zone_id"),
                "start_km": z.get("start_km"),
                "end_km": z.get("end_km"),
                "anchor_title": str(z.get("anchor_title") or "")[:64],
                "badge": z.get("badge"),
                "hazard_max": z.get("hazard_max"),
                "coupled_danger": bool(z.get("coupled_danger")),
            }
            for z in zone_cards
            if isinstance(z, dict)
        ]

        tr_sm = geo.get("osm_traces_summary") or {}
        validity_obj = {
            "dem_valid": bool(geo.get("dem_summary")),
            "osm_valid": bool(geo.get("osm_summary")),
            "osm_traces_valid": bool(tr_sm)
            and not bool(tr_sm.get("osm_service_unavailable") or tr_sm.get("service_unavailable")),
            "nominatim_valid": bool(geo.get("nominatim_anchors")),
            "web_evidence_valid": bool(has_valid_we),
        }

        generated_at = str(prov.get("generated_at") or "").strip()
        created_ts = _parse_iso_ts(generated_at)
        if created_ts is None:
            gen_ms = mini.get("generatedAt")
            if isinstance(gen_ms, (int, float)) and gen_ms > 0:
                created_ts = float(gen_ms) / 1000.0
            else:
                created_ts = time.time()
        if not generated_at:
            generated_at = datetime.fromtimestamp(created_ts, tz=timezone.utc).isoformat()
        now_ts = time.time()

        overall_score_raw = scores.get("primary_hazard_risk")
        if overall_score_raw is None:
            overall_score_raw = mini.get("overallScore")
        overall_score = float(overall_score_raw) if isinstance(overall_score_raw, (int, float)) else None

        route_name = str(mini.get("routeName") or route.get("name") or "")[:120]
        identified_name = str(
            mini.get("identifiedName")
            or (raw_we.get("track_identified_name") if isinstance(raw_we, dict) else "")
            or ""
        )[:120] or None
        overall_level = str(mini.get("overallLevel") or (report.get("overall") or {}).get("conclusion") or "")[:64]

        with self._lock:
            conn = self._connect_locked()
            conn.execute(
                """
                INSERT INTO report_priors (
                    report_id, track_md5, route_fingerprint,
                    min_lat, max_lat, min_lon, max_lon,
                    start_lat, start_lon, end_lat, end_lon,
                    distance_km, ascent_m,
                    route_name, identified_name, overall_score, overall_level,
                    has_valid_web_evidence, web_evidence_json,
                    sample_points_json, zone_summaries_json, validity_json,
                    source_kind, generated_at, created_ts, updated_ts
                ) VALUES (
                    ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?,
                    ?, ?, ?, ?,
                    ?, ?,
                    ?, ?, ?,
                    ?, ?, ?, ?
                )
                ON CONFLICT(report_id) DO UPDATE SET
                    track_md5 = excluded.track_md5,
                    route_fingerprint = excluded.route_fingerprint,
                    min_lat = excluded.min_lat,
                    max_lat = excluded.max_lat,
                    min_lon = excluded.min_lon,
                    max_lon = excluded.max_lon,
                    start_lat = excluded.start_lat,
                    start_lon = excluded.start_lon,
                    end_lat = excluded.end_lat,
                    end_lon = excluded.end_lon,
                    distance_km = excluded.distance_km,
                    ascent_m = excluded.ascent_m,
                    route_name = excluded.route_name,
                    identified_name = excluded.identified_name,
                    overall_score = excluded.overall_score,
                    overall_level = excluded.overall_level,
                    has_valid_web_evidence = excluded.has_valid_web_evidence,
                    web_evidence_json = excluded.web_evidence_json,
                    sample_points_json = excluded.sample_points_json,
                    zone_summaries_json = excluded.zone_summaries_json,
                    validity_json = excluded.validity_json,
                    source_kind = excluded.source_kind,
                    generated_at = excluded.generated_at,
                    created_ts = excluded.created_ts,
                    updated_ts = excluded.updated_ts
                """,
                (
                    report_id,
                    track_md5,
                    fp,
                    min_lat,
                    max_lat,
                    min_lon,
                    max_lon,
                    start_lat,
                    start_lon,
                    end_lat,
                    end_lon,
                    round(distance_km, 3),
                    round(ascent_m, 1) if ascent_m is not None else None,
                    route_name,
                    identified_name,
                    round(overall_score, 2) if overall_score is not None else None,
                    overall_level,
                    has_valid_we,
                    we_json,
                    json.dumps(sample_pts, separators=(",", ":")),
                    json.dumps(zone_summaries, ensure_ascii=False, separators=(",", ":")),
                    json.dumps(validity_obj, separators=(",", ":")),
                    source_kind,
                    generated_at,
                    created_ts,
                    now_ts,
                ),
            )
            conn.commit()
        return True

    def backfill_from_reports(
        self,
        reports_dir: Path,
        *,
        archive_dir: Optional[Path] = None,
        seed_reports_path: Optional[Path] = None,
        force: bool = False,
    ) -> Dict[str, int]:
        """Populate SQLite prior index from existing .json / .json.gz reports."""
        with self._lock:
            conn = self._connect_locked()
            existing_ids = (
                set()
                if force
                else {
                    str(r["report_id"])
                    for r in conn.execute("SELECT report_id FROM report_priors").fetchall()
                }
            )

        stats = {"scanned": 0, "indexed": 0, "skipped": 0, "errors": 0}

        if seed_reports_path and Path(seed_reports_path).is_file():
            try:
                raw_seeds = read_json_auto(Path(seed_reports_path))
                for item in raw_seeds if isinstance(raw_seeds, list) else []:
                    if not isinstance(item, dict):
                        continue
                    rid = str(item.get("report_id") or (item.get("miniapp_report") or {}).get("id") or "")
                    if not rid:
                        continue
                    stats["scanned"] += 1
                    if rid in existing_ids:
                        stats["skipped"] += 1
                        continue
                    if self.upsert_from_report(item, source_kind="seed", require_passed=False):
                        stats["indexed"] += 1
                        existing_ids.add(rid)
                    else:
                        stats["skipped"] += 1
            except (OSError, json.JSONDecodeError):
                stats["errors"] += 1

        dirs: List[Tuple[Path, str]] = [(Path(reports_dir), "runtime")]
        if archive_dir is not None:
            dirs.append((Path(archive_dir), "archived"))

        for directory, kind in dirs:
            for stem, rpt_path in iter_json_files(directory, reverse=True):
                stats["scanned"] += 1
                if stem in existing_ids:
                    stats["skipped"] += 1
                    continue
                try:
                    data = read_json_auto(rpt_path)
                except (OSError, json.JSONDecodeError):
                    stats["errors"] += 1
                    continue
                if self.upsert_from_report(data, source_kind=kind, require_passed=True):
                    stats["indexed"] += 1
                    existing_ids.add(str(data.get("report_id") or stem))
                else:
                    stats["skipped"] += 1

        stats["total"] = self.count()
        return stats

    def query_prior_web_evidence(
        self,
        track: Dict[str, Any],
        *,
        max_age_days: int = DEFAULT_PRIOR_MAX_AGE_DAYS,
        min_corridor_overlap: float = DEFAULT_MIN_CORRIDOR_OVERLAP,
        corridor_tolerance_m: float = DEFAULT_CORRIDOR_TOLERANCE_M,
        exclude_report_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Query high-confidence validated L1 web_evidence from historical reports.

        Tier 1: exact 1 km grid route fingerprint match (~0.1 ms).
        Tier 2: SQLite bbox + distance window prefilter -> symmetric corridor
                polyline overlap verification (~0.5-1.5 ms).
        """
        t0 = time.monotonic()
        total_km = float((track.get("summary") or {}).get("total_km") or 0.0)
        if total_km < 0.5:
            return None
        track_pts = extract_sample_points_from_track(track)
        if len(track_pts) < 3:
            return None

        fp = compute_route_fingerprint(track)
        now_ts = time.time()
        cutoff_ts = now_ts - max(1, int(max_age_days)) * 86400.0

        with self._lock:
            self._queries += 1
            conn = self._connect_locked()
            exact_rows = conn.execute(
                """
                SELECT report_id, distance_km, start_lat, start_lon, end_lat, end_lon,
                       web_evidence_json, sample_points_json, created_ts
                FROM report_priors
                WHERE has_valid_web_evidence = 1
                  AND route_fingerprint = ?
                  AND created_ts >= ?
                ORDER BY created_ts DESC
                LIMIT 5
                """,
                (fp, cutoff_ts),
            ).fetchall()

        for row in exact_rows:
            rid = str(row["report_id"])
            if exclude_report_id and rid == exclude_report_id:
                continue
            cand_km = float(row["distance_km"] or 0.0)
            if cand_km <= 0.0:
                continue
            dist_ratio = total_km / cand_km
            if not (0.80 <= dist_ratio <= 1.25):
                continue
            try:
                stored_ev = json.loads(row["web_evidence_json"])
            except (TypeError, json.JSONDecodeError):
                continue
            if not _has_substantive_web_evidence(stored_ev):
                continue
            adapted = _adapt_web_evidence_for_track(
                stored_ev,
                cand_km=cand_km,
                target_km=total_km,
                direction="forward",
                dist_ratio=dist_ratio,
            )
            if adapted is None:
                continue
            latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
            age_days = max(0.0, (now_ts - float(row["created_ts"] or now_ts)) / 86400.0)
            adapted["feedback_prior"] = {
                "source_report_id": rid,
                "match_kind": "exact_fingerprint",
                "overlap_ratio": 1.0,
                "distance_ratio": round(dist_ratio, 3),
                "direction": "forward",
                "age_days": round(age_days, 1),
                "latency_ms": latency_ms,
            }
            with self._lock:
                self._hits += 1
            return adapted

        # Tier 2: Spatial bbox + distance ratio prefilter -> symmetric polyline overlap
        lats = [p[0] for p in track_pts]
        lons = [p[1] for p in track_pts]
        pad_deg = 0.008
        min_lat, max_lat = min(lats) - pad_deg, max(lats) + pad_deg
        min_lon, max_lon = min(lons) - pad_deg, max(lons) + pad_deg
        min_dist = total_km * 0.78
        max_dist = total_km * 1.28

        with self._lock:
            conn = self._connect_locked()
            cand_rows = conn.execute(
                """
                SELECT report_id, distance_km, start_lat, start_lon, end_lat, end_lon,
                       web_evidence_json, sample_points_json, created_ts
                FROM report_priors
                WHERE has_valid_web_evidence = 1
                  AND created_ts >= ?
                  AND max_lat >= ? AND min_lat <= ?
                  AND max_lon >= ? AND min_lon <= ?
                  AND distance_km BETWEEN ? AND ?
                ORDER BY created_ts DESC
                LIMIT 25
                """,
                (cutoff_ts, min_lat, max_lat, min_lon, max_lon, min_dist, max_dist),
            ).fetchall()

        t_start = track_pts[0]
        t_end = track_pts[-1]
        end_tol_m = max(1500.0, min(3500.0, total_km * 100.0))

        best_candidate: Optional[Tuple[Tuple[float, float, float], Dict[str, Any]]] = None

        for row in cand_rows:
            rid = str(row["report_id"])
            if exclude_report_id and rid == exclude_report_id:
                continue
            cand_km = float(row["distance_km"] or 0.0)
            if cand_km <= 0.0:
                continue
            dist_ratio = total_km / cand_km
            try:
                cand_pts = json.loads(row["sample_points_json"])
                stored_ev = json.loads(row["web_evidence_json"])
            except (TypeError, json.JSONDecodeError):
                continue
            if not isinstance(cand_pts, list) or len(cand_pts) < 2:
                continue
            if not _has_substantive_web_evidence(stored_ev):
                continue

            overlap = _symmetric_corridor_overlap(track_pts, cand_pts, corridor_tolerance_m)
            if overlap < min_corridor_overlap:
                continue

            c_start = (float(row["start_lat"]), float(row["start_lon"]))
            c_end = (float(row["end_lat"]), float(row["end_lon"]))
            fwd_err = max(
                haversine_m(t_start[0], t_start[1], c_start[0], c_start[1]),
                haversine_m(t_end[0], t_end[1], c_end[0], c_end[1]),
            )
            rev_err = max(
                haversine_m(t_start[0], t_start[1], c_end[0], c_end[1]),
                haversine_m(t_end[0], t_end[1], c_start[0], c_start[1]),
            )
            if fwd_err <= end_tol_m and fwd_err <= rev_err:
                direction = "forward"
            elif rev_err <= end_tol_m and rev_err < fwd_err:
                direction = "reversed"
            else:
                direction = "shifted"

            adapted = _adapt_web_evidence_for_track(
                stored_ev,
                cand_km=cand_km,
                target_km=total_km,
                direction=direction,
                dist_ratio=dist_ratio,
            )
            if adapted is None:
                continue

            created_ts = float(row["created_ts"] or now_ts)
            rank_key = (overlap, -abs(1.0 - dist_ratio), created_ts)
            if best_candidate is None or rank_key > best_candidate[0]:
                age_days = max(0.0, (now_ts - created_ts) / 86400.0)
                best_candidate = (
                    rank_key,
                    {
                        "ev": adapted,
                        "meta": {
                            "source_report_id": rid,
                            "match_kind": "corridor_overlap",
                            "overlap_ratio": round(overlap, 3),
                            "distance_ratio": round(dist_ratio, 3),
                            "direction": direction,
                            "age_days": round(age_days, 1),
                        },
                    },
                )

        if best_candidate is None:
            return None

        latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
        chosen = best_candidate[1]
        chosen["meta"]["latency_ms"] = latency_ms
        chosen["ev"]["feedback_prior"] = chosen["meta"]
        with self._lock:
            self._hits += 1
        return chosen["ev"]

    def query_corridor_priors(
        self,
        track: Dict[str, Any],
        *,
        limit: int = 5,
        corridor_tolerance_m: float = 500.0,
    ) -> List[Dict[str, Any]]:
        """Return lightweight metadata for historical reports covering the same corridor."""
        track_pts = extract_sample_points_from_track(track)
        if len(track_pts) < 2:
            return []
        lats = [p[0] for p in track_pts]
        lons = [p[1] for p in track_pts]
        pad_deg = 0.01
        with self._lock:
            conn = self._connect_locked()
            rows = conn.execute(
                """
                SELECT report_id, route_name, identified_name, distance_km,
                       overall_score, overall_level, has_valid_web_evidence,
                       sample_points_json, generated_at
                FROM report_priors
                WHERE max_lat >= ? AND min_lat <= ?
                  AND max_lon >= ? AND min_lon <= ?
                ORDER BY created_ts DESC
                LIMIT 30
                """,
                (min(lats) - pad_deg, max(lats) + pad_deg, min(lons) - pad_deg, max(lons) + pad_deg),
            ).fetchall()

        matches: List[Tuple[float, Dict[str, Any]]] = []
        for row in rows:
            try:
                cand_pts = json.loads(row["sample_points_json"])
            except (TypeError, json.JSONDecodeError):
                continue
            ov = _symmetric_corridor_overlap(track_pts, cand_pts, corridor_tolerance_m)
            if ov < 0.45:
                continue
            matches.append(
                (
                    ov,
                    {
                        "report_id": row["report_id"],
                        "route_name": row["route_name"],
                        "identified_name": row["identified_name"],
                        "distance_km": row["distance_km"],
                        "overall_score": row["overall_score"],
                        "overall_level": row["overall_level"],
                        "has_valid_web_evidence": bool(row["has_valid_web_evidence"]),
                        "overlap_ratio": round(ov, 3),
                        "generated_at": row["generated_at"],
                    },
                )
            )
        matches.sort(key=lambda item: -item[0])
        return [item[1] for item in matches[:limit]]

    def get_stats(self) -> Dict[str, Any]:
        with self._lock:
            conn = self._connect_locked()
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_reports,
                    SUM(CASE WHEN has_valid_web_evidence = 1 THEN 1 ELSE 0 END) AS with_web_evidence
                FROM report_priors
                """
            ).fetchone()
            queries = self._queries
            hits = self._hits
        size_bytes = 0
        for p in (
            self.db_path,
            self.db_path.with_name(self.db_path.name + "-wal"),
            self.db_path.with_name(self.db_path.name + "-shm"),
        ):
            if p.is_file():
                try:
                    size_bytes += p.stat().st_size
                except OSError:
                    pass
        total_reports = int(row["total_reports"] or 0) if row else 0
        with_we = int(row["with_web_evidence"] or 0) if row else 0
        return {
            "schema": FEEDBACK_INDEX_SCHEMA,
            "total_reports": total_reports,
            "with_web_evidence": with_we,
            "db_size_kb": round(size_bytes / 1024.0, 1),
            "queries": queries,
            "hits": hits,
            "hit_rate": round(hits / queries, 3) if queries > 0 else 0.0,
        }
