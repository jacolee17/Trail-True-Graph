"""Persistent candidate cache for stable repeated route searches."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional
from urllib.parse import urlsplit, urlunsplit


CACHE_VERSION = "evidence-search/1.0"
DEFAULT_MAX_AGE_DAYS = 30


def _canonical_url(value: str) -> str:
    parts = urlsplit(str(value or "").strip())
    return urlunsplit(
        (
            parts.scheme.lower(),
            parts.netloc.lower(),
            parts.path.rstrip("/") or "/",
            parts.query,
            "",
        )
    )


def merge_candidates(*candidate_groups: Iterable[Dict]) -> List[Dict]:
    merged: Dict[tuple, Dict] = {}
    order: List[tuple] = []
    for group in candidate_groups:
        for candidate in group or []:
            if not isinstance(candidate, dict):
                continue
            identity = (
                _canonical_url(candidate.get("source_url", "")),
                str(
                    candidate.get("track_id")
                    or candidate.get("entity_id")
                    or candidate.get("source_title")
                    or ""
                ).strip(),
            )
            if not identity[0]:
                continue
            if identity not in merged:
                order.append(identity)
                merged[identity] = dict(candidate)
                continue
            existing = merged[identity]
            for key, value in candidate.items():
                if value not in (None, "", []):
                    existing[key] = value
    return [merged[identity] for identity in order]


class EvidenceSearchCache:
    def __init__(self, root: Path, max_age_days: int = DEFAULT_MAX_AGE_DAYS):
        self.root = Path(root)
        self.max_age = timedelta(days=max_age_days)

    def _key(self, provider: str, model: str, report: Dict) -> str:
        identity = {
            "version": CACHE_VERSION,
            "provider": provider,
            "model": model,
            "route_name": report.get("route", {}).get("name"),
            "anchors": report.get("search_context", {}).get(
                "geographic_anchors",
                [],
            ),
        }
        encoded = json.dumps(
            identity,
            ensure_ascii=False,
            sort_keys=True,
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def load(self, provider: str, model: str, report: Dict) -> Optional[Dict]:
        path = self.root / (self._key(provider, model, report) + ".json")
        if not path.exists():
            return None
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            saved_at = datetime.fromisoformat(value["saved_at"])
        except (KeyError, ValueError, json.JSONDecodeError):
            return None
        if datetime.now(timezone.utc) - saved_at > self.max_age:
            return None
        return value.get("result")

    def save(self, provider: str, model: str, report: Dict, result: Dict) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.root / (self._key(provider, model, report) + ".json")
        payload = {
            "version": CACHE_VERSION,
            "saved_at": datetime.now(timezone.utc).isoformat(),
            "result": result,
        }
        temporary = path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        temporary.replace(path)
