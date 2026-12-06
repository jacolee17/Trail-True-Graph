"""Open geospatial multi-layer outdoor route risk engine (v7)."""

from .config import BASELINE_CONFIG, CANDIDATE_CONFIG, EngineConfig
from .geo_layers import (
    enrich_with_dem,
    enrich_with_nominatim,
    enrich_with_osm,
    enrich_with_osm_traces,
    load_web_evidence,
)
from .gpx_parser import (
    MAX_COMPACT_ROUTE_POINTS,
    compact_route_to_gpx,
    haversine_m,
    parse_and_analyze_compact_route,
    parse_and_analyze_gpx,
    parse_and_analyze_route_content,
)
from .map_overlay import ReportGeoIndex, build_map_overlay
from .report_adapter import (
    OPEN_GEO_ENGINE_VERSION,
    build_backend_report,
    build_miniapp_report,
    run_open_geo_pipeline,
)
from .scorer import (
    evaluate_track,
    relative_physical_badge,
    render_report_md,
    risk_badge,
    risk_level_name,
)

__all__ = [
    "BASELINE_CONFIG",
    "CANDIDATE_CONFIG",
    "EngineConfig",
    "MAX_COMPACT_ROUTE_POINTS",
    "OPEN_GEO_ENGINE_VERSION",
    "ReportGeoIndex",
    "build_backend_report",
    "build_map_overlay",
    "build_miniapp_report",
    "compact_route_to_gpx",
    "enrich_with_dem",
    "enrich_with_nominatim",
    "enrich_with_osm",
    "enrich_with_osm_traces",
    "evaluate_track",
    "haversine_m",
    "load_web_evidence",
    "parse_and_analyze_compact_route",
    "parse_and_analyze_gpx",
    "parse_and_analyze_route_content",
    "relative_physical_badge",
    "render_report_md",
    "risk_badge",
    "risk_level_name",
    "run_open_geo_pipeline",
]
