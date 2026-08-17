"""Private GPX/KML library with content-addressed storage."""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

try:
    from route_engine import parse_route_geometry, parse_route_xml
except ModuleNotFoundError:
    from .route_engine import parse_route_geometry, parse_route_xml


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _valid_date(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError as error:
        raise ValueError("activity_date 必须是 YYYY-MM-DD") from error
    if parsed > datetime.now(timezone.utc).date():
        raise ValueError("activity_date 不能是未来日期")
    return parsed.isoformat()


class TrackLibrary:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.files = root / "files"
        self.index_path = root / "index.json"
        self.lock = threading.RLock()

    def _read_index(self) -> Dict:
        if not self.index_path.exists():
            return {"schema_version": "track-library/1.0", "tracks": []}
        try:
            value = json.loads(self.index_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"schema_version": "track-library/1.0", "tracks": []}
        if not isinstance(value, dict) or not isinstance(value.get("tracks"), list):
            return {"schema_version": "track-library/1.0", "tracks": []}
        return value

    def _write_index(self, value: Dict) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        temporary = self.index_path.with_suffix(".json.tmp")
        temporary.write_text(
            json.dumps(value, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        temporary.replace(self.index_path)

    def import_track(
        self,
        content: str,
        file_name: str,
        activity_date: Optional[str] = None,
        source_url: Optional[str] = None,
        source_entity_id: Optional[str] = None,
        source_provider: str = "private_import",
    ) -> Dict:
        if not file_name.lower().endswith((".gpx", ".kml")):
            raise ValueError("轨迹库仅支持 GPX 或 KML")
        identified_name, _ = parse_route_xml(content, file_name)
        source_format, route_name = identified_name.split(":", 1)
        points = parse_route_geometry(content, file_name)
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
        inferred_date = next(
            (
                point.timestamp[:10]
                for point in points
                if point.timestamp and len(point.timestamp) >= 10
            ),
            None,
        )
        normalized_date = _valid_date(activity_date or inferred_date)

        with self.lock:
            index = self._read_index()
            existing = next(
                (item for item in index["tracks"] if item.get("sha256") == digest),
                None,
            )
            if existing:
                return {**existing, "duplicate": True}

            self.files.mkdir(parents=True, exist_ok=True)
            extension = ".kml" if source_format == "kml" else ".gpx"
            stored_name = digest + extension
            stored_path = self.files / stored_name
            stored_path.write_text(content, encoding="utf-8")
            latitudes = [point.latitude for point in points]
            longitudes = [point.longitude for point in points]
            record = {
                "track_id": "trk_" + digest[:16],
                "sha256": digest,
                "name": route_name or Path(file_name).stem,
                "activity_date": normalized_date,
                "source_url": str(source_url or "").strip() or None,
                "source_provider": source_provider,
                "source_entity_id": str(source_entity_id or "").strip() or None,
                "visibility": "private",
                "source_format": source_format,
                "stored_file": stored_name,
                "point_count": len(points),
                "distance_km": round(points[-1].cumulative_distance_m / 1000, 2),
                "bbox": [
                    round(min(longitudes), 6),
                    round(min(latitudes), 6),
                    round(max(longitudes), 6),
                    round(max(latitudes), 6),
                ],
                "stored_at": _now(),
            }
            index["tracks"].append(record)
            self._write_index(index)
            return {**record, "duplicate": False}

    def list_tracks(self) -> List[Dict]:
        with self.lock:
            return [dict(item) for item in self._read_index()["tracks"]]

    def load_points(self, record: Dict):
        stored_file = str(record.get("stored_file") or "")
        path = (self.files / stored_file).resolve()
        try:
            path.relative_to(self.files.resolve())
        except ValueError as error:
            raise ValueError("轨迹库文件路径无效") from error
        if not path.is_file():
            raise FileNotFoundError(stored_file)
        return parse_route_geometry(path.read_text(encoding="utf-8"), path.name)
