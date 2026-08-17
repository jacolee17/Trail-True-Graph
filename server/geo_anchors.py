"""Geographic anchor extraction and deterministic search-query generation."""

from __future__ import annotations

import re
from typing import Dict, List

GENERIC_TOKENS = {
    "路线",
    "轨迹",
    "越野",
    "徒步",
    "穿越",
    "环线",
    "活动",
    "比赛",
    "导航",
    "记录",
    "小队",
    "大队",
    "车队",
    "团队",
    "测试",
}
TEAM_PATTERNS = (
    re.compile(r"^[A-ZＡ-Ｚ]队$", re.I),
    re.compile(r"^第?[一二三四五六七八九十\d]+队$"),
    re.compile(r".*(?:越野|徒步|户外)(?:队|团|俱乐部)$"),
)


def _clean_token(token: str) -> str:
    value = re.sub(r"\.(?:gpx|kml|kmz)$", "", token.strip(), flags=re.I)
    value = re.sub(r"^[\d\s_]+|[\d\s_]+$", "", value)
    value = re.sub(r"^(?:鹏越野|路线|轨迹)+", "", value)
    value = re.sub(
        r"(?:越野|徒步|户外)?[A-ZＡ-Ｚ]队$",
        "",
        value,
        flags=re.I,
    )
    value = re.sub(r"(?:路线|轨迹|穿越|环线)$", "", value)
    return value.strip()


def extract_geographic_anchors(route_name: str) -> List[str]:
    """Extract ordered, unique place-like tokens from route metadata."""
    raw_tokens = re.split(r"[-—–/／>＞→,，、|\s]+", route_name or "")
    anchors: List[str] = []
    for raw in raw_tokens:
        token = _clean_token(raw)
        if (
            len(token) < 2
            or token in GENERIC_TOKENS
            or not re.search(r"[\u3400-\u9fff]", token)
            or any(pattern.fullmatch(token) for pattern in TEAM_PATTERNS)
        ):
            continue
        if token not in anchors:
            anchors.append(token)
    return anchors[:12]


def build_anchor_queries(
    route_name: str,
    anchors: List[str],
    max_queries: int = 16,
) -> List[Dict[str, str]]:
    """Build stable adjacent-anchor and route-level search queries."""
    queries: List[Dict[str, str]] = []
    seen = set()

    def add(query: str, kind: str) -> None:
        normalized = re.sub(r"\s+", " ", query).strip()
        if normalized and normalized not in seen and len(queries) < max_queries:
            seen.add(normalized)
            queries.append({"query": normalized, "kind": kind})

    for left, right in zip(anchors, anchors[1:]):
        add(f"{left} {right} GPX", "anchor_pair_gpx")
        add(f"{left} {right} 轨迹下载", "anchor_pair_track")

    if len(anchors) >= 3:
        for index in range(len(anchors) - 2):
            add(" ".join(anchors[index : index + 3]) + " 轨迹", "anchor_chain")

    if anchors:
        add(" ".join(anchors[: min(4, len(anchors))]) + " KML", "route_kml")
        add(" ".join(anchors[: min(3, len(anchors))]) + " 两步路", "provider")

    cleaned_name = re.sub(r"\.(?:gpx|kml|kmz)$", "", route_name or "", flags=re.I)
    add(cleaned_name + " GPX", "route_name")
    return queries
