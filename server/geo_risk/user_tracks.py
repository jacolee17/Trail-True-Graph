"""Crowdsourced real-activity user track pool for L3 open-geo risk corroboration.

Design goals:
- Anti-pollution admission gate: only real human-recorded tracks with valid
  timestamps (real_recorded_activity) and hiking-plausible speeds enter the pool.
  Planned/drawn routes without timestamps and driving tracks (>25 km/h) are rejected.
- Anti-replay deduplication & self-exclusion: re-uploading the same GPX/KML file
  never creates duplicate pool entries and never corroborates itself.
- Privacy by design: stores only anonymized coordinate chunks, bbox, total_km,
  and recording date/year — never filenames, device metadata, HR, or user IDs.
"""

from __future__ import annotations

import hashlib
import json
import threading
import uuid
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .config import CANDIDATE_CONFIG, EngineConfig
from .gpx_parser import (
    haversine_m,
    parse_and_analyze_compact_route,
    parse_and_analyze_route_content,
)
from .llm_gate import compute_route_fingerprint
from .storage_codec import (
    read_json_auto,
    read_text_auto,
    resolve_json_path,
    strip_gz_suffix,
    write_json_gz,
)

USER_TRACK_POOL_SCHEMA = "user-track-pool/1.0"
DEFAULT_MAX_TRACK_CACHE = 500
MIN_ADMITTED_KM = 0.3
MAX_P95_SPEED_KMH = 25.0
MAX_HIGH_SPEED_SEGMENTS = 2
CHUNK_SPLIT_GAP_M = 350.0


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_recorded_date(prov: Dict[str, Any]) -> Tuple[Optional[str], Optional[int]]:
    """Extract (YYYY-MM-DD, year) from track provenance timestamps."""
    max_year = max(2030, datetime.now(timezone.utc).year + 1)
    for key in ("start_time_utc", "end_time_utc"):
        raw = prov.get(key)
        if not isinstance(raw, str):
            continue
        text = raw.strip()
        if len(text) < 10:
            continue
        date_part = text[:10]
        try:
            dt = datetime.strptime(date_part, "%Y-%m-%d")
        except ValueError:
            continue
        if 2005 <= dt.year <= max_year:
            return date_part, dt.year
    return None, None


def compute_track_signatures(track: Dict[str, Any]) -> Dict[str, Any]:
    """Compute stable geometry and activity signatures for deduplication & self-exclusion.

    - geometry_sig: 16 evenly sampled points at ~1m precision (5 decimals) + rounded km.
      Identifies the exact same underlying GPX/KML geometry even if renamed or stripped.
    - activity_key: minute-level start/end UTC timestamps + 1km-grid route fingerprint.
      Identifies the exact same recorded activity even if resampled or lightly re-exported.
    """
    resampled = track.get("resampled") or {}
    lats = resampled.get("lats") or []
    lons = resampled.get("lons") or []
    summary = track.get("summary") or {}
    prov = track.get("provenance") or {}
    total_km = round(float(summary.get("total_km") or 0.0), 2)
    route_fp = compute_route_fingerprint(track)

    if lats and lons and len(lats) == len(lons):
        n = len(lats)
        sample_count = min(16, n)
        if sample_count <= 1:
            indices = [0]
        else:
            step = (n - 1) / float(sample_count - 1)
            indices = [int(round(i * step)) for i in range(sample_count)]
        geom_tokens = [f"{float(lats[i]):.5f},{float(lons[i]):.5f}" for i in indices]
    else:
        bb = summary.get("bbox") or {}
        geom_tokens = [
            f"{float(bb.get('min_lat', 0.0)):.5f},{float(bb.get('min_lon', 0.0)):.5f}",
            f"{float(bb.get('max_lat', 0.0)):.5f},{float(bb.get('max_lon', 0.0)):.5f}",
        ]
    geom_raw = "|".join(geom_tokens + [f"{total_km:.2f}"])
    geometry_sig = hashlib.sha256(geom_raw.encode("utf-8")).hexdigest()[:24]

    start_raw = prov.get("start_time_utc")
    end_raw = prov.get("end_time_utc")
    activity_key: Optional[str] = None
    if isinstance(start_raw, str) and len(start_raw.strip()) >= 16:
        s_min = start_raw.strip()[:16]
        e_min = end_raw.strip()[:16] if isinstance(end_raw, str) and len(end_raw.strip()) >= 16 else ""
        act_raw = f"{s_min}|{e_min}|{route_fp}|{round(total_km, 1):.1f}"
        activity_key = hashlib.sha256(act_raw.encode("utf-8")).hexdigest()[:24]

    return {
        "route_fingerprint": route_fp,
        "geometry_sig": geometry_sig,
        "activity_key": activity_key,
    }


def evaluate_track_admission(track: Dict[str, Any]) -> Tuple[bool, str, Optional[str], Optional[int]]:
    """Validate whether an analyzed track qualifies as genuine human-recorded L3 evidence."""
    prov = track.get("provenance") or {}
    summary = track.get("summary") or {}
    resampled = track.get("resampled") or {}

    if (
        prov.get("source_classification") != "real_recorded_activity"
        or not prov.get("has_trackpoint_timestamps")
    ):
        return False, "not_real_recorded_activity", None, None

    recorded_date, recorded_year = _parse_recorded_date(prov)
    if not recorded_date or recorded_year is None:
        return False, "invalid_recorded_date", None, None

    total_km = float(summary.get("total_km") or 0.0)
    if total_km < MIN_ADMITTED_KM:
        return False, "track_too_short", recorded_date, recorded_year

    lats = resampled.get("lats") or []
    lons = resampled.get("lons") or []
    if len(lats) < 3 or len(lats) != len(lons):
        return False, "insufficient_geometry_points", recorded_date, recorded_year

    speed_p95 = prov.get("speed_p95_kmh")
    if isinstance(speed_p95, (int, float)) and float(speed_p95) > MAX_P95_SPEED_KMH:
        return False, "high_speed_vehicle_suspected", recorded_date, recorded_year

    high_speed_segs = int(prov.get("high_speed_segments_gt25kmh") or 0)
    if high_speed_segs > MAX_HIGH_SPEED_SEGMENTS or (high_speed_segs >= 1 and total_km < 5.0):
        return False, "high_speed_vehicle_suspected", recorded_date, recorded_year

    return True, "ok", recorded_date, recorded_year


def _extract_anonymized_chunks(track: Dict[str, Any], recorded_year: int) -> List[List[List[Any]]]:
    """Extract contiguous ~25m-spaced anonymized [lat, lon, year] chunks split at >350m gaps."""
    resampled = track.get("resampled") or {}
    lats = resampled.get("lats") or []
    lons = resampled.get("lons") or []
    n = min(len(lats), len(lons))
    if n < 3:
        return []

    chunks: List[List[List[Any]]] = []
    cur: List[List[Any]] = [[round(float(lats[0]), 6), round(float(lons[0]), 6), recorded_year]]
    for i in range(1, n):
        d = haversine_m(float(lats[i - 1]), float(lons[i - 1]), float(lats[i]), float(lons[i]))
        pt = [round(float(lats[i]), 6), round(float(lons[i]), 6), recorded_year]
        if d > CHUNK_SPLIT_GAP_M:
            if len(cur) >= 3:
                chunks.append(cur)
            cur = [pt]
        else:
            cur.append(pt)
    if len(cur) >= 3:
        chunks.append(cur)
    return chunks


def _bbox_intersects_dict(a: Dict[str, float], b: Dict[str, float], pad_deg: float = 0.006) -> bool:
    return not (
        a["max_lon"] + pad_deg < b["min_lon"]
        or a["min_lon"] - pad_deg > b["max_lon"]
        or a["max_lat"] + pad_deg < b["min_lat"]
        or a["min_lat"] - pad_deg > b["max_lat"]
    )


class UserTrackPool:
    """Thread-safe persistent pool of anonymized real user-uploaded outdoor tracks."""

    def __init__(
        self,
        root_dir: Path,
        *,
        max_cache_tracks: int = DEFAULT_MAX_TRACK_CACHE,
    ) -> None:
        self.root_dir = Path(root_dir)
        self.index_path = self.root_dir / "index.json"
        self.tracks_dir = self.root_dir / "tracks"
        self._lock = threading.Lock()
        self._entries: Dict[str, Dict[str, Any]] = {}
        self._max_cache_tracks = max(0, int(max_cache_tracks))
        self._chunk_cache: "OrderedDict[str, List[List[List[Any]]]]" = OrderedDict()
        self._cache_hits = 0
        self._cache_misses = 0
        self._load()

    def _load(self) -> None:
        if not self.index_path.is_file():
            return
        try:
            data = json.loads(self.index_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        raw_tracks = data.get("tracks") if isinstance(data, dict) else None
        if not isinstance(raw_tracks, dict):
            return
        for tid, meta in raw_tracks.items():
            if not isinstance(meta, dict):
                continue
            if resolve_json_path(self.tracks_dir, str(tid)) is not None:
                self._entries[str(tid)] = meta

    def _cache_put_locked(self, track_id: str, chunks: List[List[List[Any]]]) -> None:
        if self._max_cache_tracks <= 0:
            return
        self._chunk_cache[track_id] = chunks
        self._chunk_cache.move_to_end(track_id)
        while len(self._chunk_cache) > self._max_cache_tracks:
            self._chunk_cache.popitem(last=False)

    def get_cache_stats(self) -> Dict[str, Any]:
        with self._lock:
            total = self._cache_hits + self._cache_misses
            return {
                "cached_tracks": len(self._chunk_cache),
                "max_cache_tracks": self._max_cache_tracks,
                "hits": self._cache_hits,
                "misses": self._cache_misses,
                "hit_rate": round(self._cache_hits / total, 3) if total > 0 else 0.0,
            }

    def _persist_locked(self) -> None:
        self.root_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.index_path.with_suffix(".tmp")
        payload = {
            "schema": USER_TRACK_POOL_SCHEMA,
            "updated_at": _now_iso(),
            "tracks": self._entries,
        }
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(self.index_path)

    def count(self) -> int:
        with self._lock:
            return len(self._entries)

    def list_tracks(self) -> List[Dict[str, Any]]:
        with self._lock:
            items = [
                {
                    "track_id": meta["track_id"],
                    "recorded_date": meta.get("recorded_date"),
                    "recorded_year": meta.get("recorded_year"),
                    "total_km": meta.get("total_km"),
                    "point_count": meta.get("point_count"),
                    "chunk_count": meta.get("chunk_count"),
                    "bbox": meta.get("bbox"),
                    "ingested_at": meta.get("ingested_at"),
                }
                for meta in self._entries.values()
            ]
        items.sort(key=lambda item: (item.get("recorded_date") or "", item.get("ingested_at") or ""), reverse=True)
        return items

    def ingest_track(
        self,
        track: Dict[str, Any],
        *,
        report_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Validate, deduplicate, anonymize, and persist a user-uploaded track into the pool."""
        ok, reason, recorded_date, recorded_year = evaluate_track_admission(track)
        if not ok or recorded_year is None or not recorded_date:
            return {
                "admitted": False,
                "duplicate": False,
                "reason": reason,
                "pool_size": self.count(),
            }

        chunks = _extract_anonymized_chunks(track, recorded_year)
        if not chunks:
            return {
                "admitted": False,
                "duplicate": False,
                "reason": "no_contiguous_chunks",
                "pool_size": self.count(),
            }

        sigs = compute_track_signatures(track)
        summary = track.get("summary") or {}
        bb = summary.get("bbox") or {}
        if not all(k in bb for k in ("min_lat", "max_lat", "min_lon", "max_lon")):
            all_pts = [p for ch in chunks for p in ch]
            bb = {
                "min_lat": round(min(p[0] for p in all_pts), 6),
                "max_lat": round(max(p[0] for p in all_pts), 6),
                "min_lon": round(min(p[1] for p in all_pts), 6),
                "max_lon": round(max(p[1] for p in all_pts), 6),
            }

        with self._lock:
            for existing in self._entries.values():
                if existing.get("geometry_sig") == sigs["geometry_sig"]:
                    return {
                        "admitted": False,
                        "duplicate": True,
                        "reason": "duplicate_geometry",
                        "track_id": existing["track_id"],
                        "recorded_date": existing.get("recorded_date"),
                        "pool_size": len(self._entries),
                    }
                if sigs["activity_key"] and existing.get("activity_key") == sigs["activity_key"]:
                    return {
                        "admitted": False,
                        "duplicate": True,
                        "reason": "duplicate_activity",
                        "track_id": existing["track_id"],
                        "recorded_date": existing.get("recorded_date"),
                        "pool_size": len(self._entries),
                    }

            track_id = "utrk_" + uuid.uuid4().hex[:14]
            total_pts = sum(len(ch) for ch in chunks)
            meta = {
                "track_id": track_id,
                "geometry_sig": sigs["geometry_sig"],
                "activity_key": sigs["activity_key"],
                "route_fingerprint": sigs["route_fingerprint"],
                "recorded_date": recorded_date,
                "recorded_year": recorded_year,
                "total_km": round(float(summary.get("total_km") or 0.0), 2),
                "point_count": total_pts,
                "chunk_count": len(chunks),
                "bbox": {
                    "min_lat": round(float(bb["min_lat"]), 6),
                    "max_lat": round(float(bb["max_lat"]), 6),
                    "min_lon": round(float(bb["min_lon"]), 6),
                    "max_lon": round(float(bb["max_lon"]), 6),
                },
                "origin_report_id": report_id,
                "ingested_at": _now_iso(),
            }
            geom_payload = {
                "schema": USER_TRACK_POOL_SCHEMA,
                "track_id": track_id,
                "recorded_date": recorded_date,
                "recorded_year": recorded_year,
                "chunks": chunks,
            }
            write_json_gz(self.tracks_dir / f"{track_id}.json.gz", geom_payload)
            self._entries[track_id] = meta
            self._cache_put_locked(track_id, chunks)
            self._persist_locked()
            pool_size = len(self._entries)

        return {
            "admitted": True,
            "duplicate": False,
            "reason": "admitted",
            "track_id": track_id,
            "recorded_date": recorded_date,
            "recorded_year": recorded_year,
            "total_km": meta["total_km"],
            "point_count": total_pts,
            "pool_size": pool_size,
        }

    def query_traces_for_track(
        self,
        track: Dict[str, Any],
        *,
        pad_deg: float = 0.006,
    ) -> Tuple[List[Dict[str, Any]], int]:
        """Return candidate user-uploaded trace chunks overlapping track's bbox (excluding self)."""
        bb = (track.get("summary") or {}).get("bbox")
        if not isinstance(bb, dict) or not all(k in bb for k in ("min_lat", "max_lat", "min_lon", "max_lon")):
            return [], self.count()

        sigs = compute_track_signatures(track)
        with self._lock:
            pool_total = len(self._entries)
            candidates: List[Dict[str, Any]] = []
            for meta in self._entries.values():
                if meta.get("geometry_sig") == sigs["geometry_sig"]:
                    continue
                if sigs["activity_key"] and meta.get("activity_key") == sigs["activity_key"]:
                    continue
                m_bb = meta.get("bbox")
                if not isinstance(m_bb, dict):
                    continue
                if _bbox_intersects_dict(m_bb, bb, pad_deg=pad_deg):
                    candidates.append(dict(meta))

        traces: List[Dict[str, Any]] = []
        for meta in candidates:
            tid = meta["track_id"]
            chunks: Optional[List[List[List[Any]]]] = None
            with self._lock:
                cached = self._chunk_cache.get(tid)
                if cached is not None:
                    self._chunk_cache.move_to_end(tid)
                    self._cache_hits += 1
                    chunks = cached

            if chunks is None:
                geom_path = resolve_json_path(self.tracks_dir, tid)
                if geom_path is None:
                    continue
                try:
                    geom = read_json_auto(geom_path)
                except (OSError, json.JSONDecodeError):
                    continue
                raw_chunks = geom.get("chunks") or []
                if not isinstance(raw_chunks, list):
                    continue
                chunks = raw_chunks
                with self._lock:
                    self._cache_misses += 1
                    self._cache_put_locked(tid, chunks)

            yr = meta.get("recorded_year")
            rec_date = meta.get("recorded_date")
            for c_idx, pts in enumerate(chunks):
                if not isinstance(pts, list) or len(pts) < 3:
                    continue
                traces.append({
                    "id": f"{tid}_c{c_idx}",
                    "parent_id": tid,
                    "source": "user_upload",
                    "name": tid,
                    "years": [yr] if isinstance(yr, int) else [],
                    "recorded_date": rec_date,
                    "pts": pts,
                })
        return traces, pool_total

    def backfill_from_uploads(
        self,
        uploads_dir: Path,
        cfg: EngineConfig = CANDIDATE_CONFIG,
    ) -> Dict[str, Any]:
        """Scan an existing runtime/uploads directory (plain or .gz) and ingest eligible real tracks."""
        uploads_dir = Path(uploads_dir)
        stats = {
            "scanned": 0,
            "admitted": 0,
            "duplicates": 0,
            "rejected": 0,
            "errors": 0,
            "rejected_reasons": {},
        }
        if not uploads_dir.is_dir():
            return stats

        for path in sorted(uploads_dir.iterdir()):
            if not path.is_file():
                continue
            if path.name.startswith(".") or path.name.endswith(".tmp"):
                continue
            logical_name = strip_gz_suffix(path.name)
            name_lower = logical_name.lower()
            if not (name_lower.endswith(".compact.json") or name_lower.endswith(".gpx") or name_lower.endswith(".kml")):
                continue
            stats["scanned"] += 1
            try:
                raw = read_text_auto(path)
                if name_lower.endswith(".compact.json"):
                    track = parse_and_analyze_compact_route(json.loads(raw), cfg)
                else:
                    track = parse_and_analyze_route_content(raw, logical_name, cfg)
                res = self.ingest_track(track)
                if res["admitted"]:
                    stats["admitted"] += 1
                elif res["duplicate"]:
                    stats["duplicates"] += 1
                else:
                    stats["rejected"] += 1
                    r = res.get("reason") or "unknown"
                    stats["rejected_reasons"][r] = stats["rejected_reasons"].get(r, 0) + 1
            except Exception:
                stats["errors"] += 1
        stats["pool_size"] = self.count()
        return stats
