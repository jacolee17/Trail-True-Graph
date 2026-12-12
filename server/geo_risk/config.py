"""Configuration presets and tunable thresholds for the open-geo risk engine (v7)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Dict


@dataclass(frozen=True)
class EngineConfig:
    config_id: str
    mode: str  # "baseline_gpx_only" or "candidate_recent3y_discount_v7"
    enable_dem: bool = True
    enable_osm: bool = True
    enable_osm_traces: bool = True
    enable_user_traces: bool = True
    enable_nominatim: bool = True
    enable_web_evidence: bool = True

    # Geometry & elevation parameters
    resample_step_m: float = 25.0
    slope_window_m: float = 100.0
    forward_cliff_window_m: float = 50.0
    forward_steep_threshold_pct: float = 45.0
    forward_cliff_threshold_pct: float = 65.0
    ele_smooth_deadband_m: float = 3.0
    jump_threshold_m: float = 400.0
    peak_min_spacing_m: float = 2000.0
    peak_min_prominence_m: float = 40.0

    # DEM sampling & terrain weighting (focus on forward cliff; de-weight lateral cross-slope)
    dem_sample_step_m: float = 200.0
    dem_max_center_samples: int = 280
    dem_cross_offset_m: float = 60.0
    dem_cross_weight: float = 0.12
    forward_cliff_weight: float = 0.48
    along_sustained_weight: float = 0.40

    # OSM matching & public GPS traces parameters
    osm_bbox_pad_deg: float = 0.012
    osm_match_radius_m: float = 45.0
    osm_waterway_radius_m: float = 35.0
    osm_cliff_radius_m: float = 350.0
    osm_poi_radius_m: float = 2500.0
    osm_sparse_ways_per_km2: float = 0.8
    osm_trace_radius_m: float = 50.0
    osm_trace_max_pages_per_tile: int = 6
    osm_trace_tile_deg: float = 0.22
    osm_trace_max_age_years: int = 3
    osm_trace_recent_min_year: int = 2024  # Strictly <= 3 years relative to 2026-11
    osm_trace_min_recent_count: int = 2    # "多条" -> at least 2 distinct recent tracks
    osm_trace_min_recent_coverage: float = 0.35
    osm_trace_max_hazard_discount: float = 2.0

    # Adaptive atomic scoring grain (fine resolution so risk-zone boundaries track real terrain/road
    # transitions instead of artificial 5 km multiples; consolidated into hazard zones in scorer.py)
    short_track_threshold_km: float = 25.0
    mid_track_threshold_km: float = 60.0
    short_segment_km: float = 1.0
    mid_segment_km: float = 1.5
    long_segment_km: float = 2.5
    fine_unit_m: float = 500.0

    # Coupling thresholds
    couple_trail_threshold: float = 6.0
    couple_terrain_threshold: float = 6.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


BASELINE_CONFIG = EngineConfig(
    config_id="baseline-gpx-only-v2",
    mode="baseline_gpx_only",
    enable_dem=False,
    enable_osm=False,
    enable_osm_traces=False,
    enable_user_traces=False,
    enable_nominatim=False,
    enable_web_evidence=False,
)

CANDIDATE_CONFIG = EngineConfig(
    config_id="candidate-recent3y-discount-v7",
    mode="candidate_recent3y_discount_v7",
    enable_dem=True,
    enable_osm=True,
    enable_osm_traces=True,
    enable_user_traces=True,
    enable_nominatim=True,
    enable_web_evidence=True,
)
