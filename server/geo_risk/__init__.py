"""Open geospatial multi-layer outdoor route risk engine (v7)."""

from .config import BASELINE_CONFIG, CANDIDATE_CONFIG, EngineConfig
from .feedback_index import FeedbackIndex
from .geo_layers import (
    enrich_with_dem,
    enrich_with_nominatim,
    enrich_with_osm,
    enrich_with_osm_traces,
    get_geo_proxy_status,
    get_reverse_geocode_status,
    load_web_evidence,
    match_user_traces,
    merge_l3_traces,
    strip_internal_trace_fields,
)
from .gpx_parser import (
    MAX_COMPACT_ROUTE_POINTS,
    compact_route_to_gpx,
    haversine_m,
    parse_and_analyze_compact_route,
    parse_and_analyze_gpx,
    parse_and_analyze_route_content,
)
from .l1_extractor import get_l1_flash_status
from .map_overlay import ReportGeoIndex, build_map_overlay
from .report_adapter import (
    OPEN_GEO_ENGINE_VERSION,
    build_backend_report,
    build_miniapp_report,
    build_user_track_ab_comparison,
    run_open_geo_pipeline,
)
from .scorer import (
    evaluate_track,
    relative_physical_badge,
    render_report_md,
    risk_badge,
    risk_level_name,
)
from .storage_codec import (
    read_bytes_auto,
    read_json_auto,
    read_text_auto,
    resolve_any_path,
    resolve_json_path,
    strip_gz_suffix,
    write_json_gz,
    write_text_gz,
)
from .user_tracks import (
    UserTrackPool,
    compute_track_signatures,
    evaluate_track_admission,
)

__all__ = [
    "BASELINE_CONFIG",
    "CANDIDATE_CONFIG",
    "EngineConfig",
    "FeedbackIndex",
    "MAX_COMPACT_ROUTE_POINTS",
    "OPEN_GEO_ENGINE_VERSION",
    "ReportGeoIndex",
    "UserTrackPool",
    "build_backend_report",
    "build_map_overlay",
    "build_miniapp_report",
    "build_user_track_ab_comparison",
    "compact_route_to_gpx",
    "compute_track_signatures",
    "enrich_with_dem",
    "enrich_with_nominatim",
    "enrich_with_osm",
    "enrich_with_osm_traces",
    "evaluate_track",
    "evaluate_track_admission",
    "get_geo_proxy_status",
    "get_l1_flash_status",
    "get_reverse_geocode_status",
    "haversine_m",
    "load_web_evidence",
    "match_user_traces",
    "merge_l3_traces",
    "parse_and_analyze_compact_route",
    "parse_and_analyze_gpx",
    "parse_and_analyze_route_content",
    "read_bytes_auto",
    "read_json_auto",
    "read_text_auto",
    "relative_physical_badge",
    "render_report_md",
    "resolve_any_path",
    "resolve_json_path",
    "risk_badge",
    "risk_level_name",
    "run_open_geo_pipeline",
    "strip_gz_suffix",
    "strip_internal_trace_fields",
    "write_json_gz",
    "write_text_gz",
]
