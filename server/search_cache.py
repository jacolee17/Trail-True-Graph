"""Persistent candidate cache for stable repeated route searches."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


CACHE_VERSION = "evidence-search/1.0"
DEFAULT_MAX_AGE_DAYS = 30


TRACKING_QUERY_KEYS = {
    "from",
    "source",
    "spm",
}


def canonical_source_url(value: str) -> str:
    parts = urlsplit(str(value or "").strip())
    if not parts.scheme or not parts.netloc:
        return ""
    query = []
    for key, item_value in parse_qsl(parts.query, keep_blank_values=True):
        lowered = key.casefold()
        if (
            lowered in TRACKING_QUERY_KEYS
            or lowered.startswith("utm_")
            or lowered.startswith("share_")
            or lowered.startswith("spm_")
            or lowered.startswith("from_")
        ):
            continue
        query.append((key, item_value))
    query.sort(key=lambda item: (item[0].casefold(), item[1]))
    return urlunsplit(
        (
            parts.scheme.lower(),
            parts.netloc.lower(),
            parts.path.rstrip("/") or "/",
            urlencode(query, doseq=True),
            "",
        )
    )


def merge_candidates(*candidate_groups: Iterable[Dict]) -> List[Dict]:
    # #region debug-point D:candidate-identity-input
    try:
        import urllib.request as _du; _dp = {"sessionId": "evidence-mapping-drift", "runId": __import__("os").environ.get("TRAIL_DEBUG_RUN_ID", "pre-fix"), "hypothesisId": "D", "location": "search_cache.merge_candidates:input", "msg": "[DEBUG] Candidate groups before canonical merge", "data": {"groups": [[{"url": item.get("source_url"), "entity_id": item.get("entity_id"), "observations": item.get("_observation_count", 1)} for item in (group or []) if isinstance(item, dict)] for group in candidate_groups]}}; _du.urlopen(_du.Request("http://127.0.0.1:7778/event", data=json.dumps(_dp).encode(), headers={"Content-Type": "application/json"}), timeout=1).read()
    except Exception:
        pass
    # #endregion
    merged: Dict[str, Dict] = {}
    order: List[str] = []
    for group in candidate_groups:
        for candidate in group or []:
            if not isinstance(candidate, dict):
                continue
            identity = canonical_source_url(
                candidate.get("source_url", ""),
            )
            if not identity:
                continue
            observation_count = max(
                1,
                int(candidate.get("_observation_count") or 1),
            )
            if identity not in merged:
                order.append(identity)
                merged[identity] = {
                    **candidate,
                    "source_url": identity,
                    "_observation_count": observation_count,
                }
                continue
            existing = merged[identity]
            for key, value in candidate.items():
                if key != "_observation_count" and value not in (None, "", []):
                    existing[key] = value
            existing["source_url"] = identity
            existing["_observation_count"] = (
                int(existing.get("_observation_count") or 1)
                + observation_count
            )
    result = [merged[identity] for identity in order]
    # #region debug-point D:candidate-identity-output
    try:
        import urllib.request as _du; _dp = {"sessionId": "evidence-mapping-drift", "runId": __import__("os").environ.get("TRAIL_DEBUG_RUN_ID", "pre-fix"), "hypothesisId": "D", "location": "search_cache.merge_candidates:output", "msg": "[DEBUG] Candidates after canonical merge", "data": {"candidates": [{"url": item.get("source_url"), "entity_id": item.get("entity_id"), "observations": item.get("_observation_count", 1)} for item in result]}}; _du.urlopen(_du.Request("http://127.0.0.1:7778/event", data=json.dumps(_dp).encode(), headers={"Content-Type": "application/json"}), timeout=1).read()
    except Exception:
        pass
    # #endregion
    return result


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
