# Experiment Plan: exp-001-three-tracks (Track Risk MVP Validation)

## 1. Objective & Strategy
Validate whether a **zero-scraping, multi-layer geospatial + search-corroboration pipeline** can reliably evaluate outdoor GPX route risk across three contrasting real-world Chinese tracks — without downloading proprietary 2bulu GPX files or relying on filename guessing.

## 2. Test Scenarios (Real Live GPX Inputs)
1. **Remote Multi-day Trek (Anonymous Filename)**: `伊犁哈萨克自治州徒步20260610094727.gpx` (58,316 pts, COROS watch recording with timestamps & HR, 3-day span in Ili, Xinjiang). Tests: coordinate-based place discovery without filename hints, multi-day & high-altitude fatigue, remote OSM sparsity handling, real-recording provenance detection.
2. **Urban-Adjacent Classic Baseline**: `北京香山sn线.gpx` (4,960 pts, COROS planned route, 0 timestamps, 2 waypoints). Tests: positive control for high OSM path coverage, low bailout distance, low trail risk, planned-vs-recorded detection.
3. **Suburban Trail-Running Benchmark**: `鹏越野-麻田岭-东甸子梁越野B队.gpx` (5,838 pts, COROS planned route, 0 timestamps, 15 numbered waypoints). Tests: direct structural benchmark against ChatGPT's Team A review, waypoint clustering diagnosis, and whether spatial OSM + DEM cross-slope exposes real segment risk instead of guessing "front=safe, back=wild".

## 3. Baseline vs Candidate
- **Baseline (`baseline_gpx_only`)**: Pure GPX geometry & elevation grade proxy (similar to ChatGPT's Python math layer without DEM cross-slope, OSM road matching, coordinate POI anchoring, or web corroboration).
- **Candidate (`candidate_multilayer_v1`)**:
  - Layer 1: GPX provenance audit + 25m resampled 100m-window slope + smoothed gain/loss + peak/trough detection + waypoint km projection.
  - Layer 2: Copernicus DEM (via Open-Meteo) elevation verification + perpendicular ±60m cross-slope (true contour density proxy).
  - Layer 3: OpenStreetMap (Overpass) spatial trail/road match per 500m unit + drivable road bailout distance + waterway crossings + peak/village km anchors.
  - Layer 4: Nominatim coordinate reverse geocoding + segmented Level-1 web corroboration evidence (strictly separated from spatial GPX overlap).

## 4. Falsifiable Hypotheses & Metrics
- **H1 (No Filename Cheating)**: Coordinate POI + Nominatim anchoring identifies the real mountain/valley/area for the anonymous Ili GPX and anchors segments to real km positions on all 3 tracks.
- **H2 (Spatial Separation)**: OSM trail match ratio + bailout distance cleanly separates urban classic (`北京香山sn线`, expected high match & short bailout) from wild/mountain segments (`麻田岭B队` & `伊犁`, expected lower match & longer bailout), without assuming "early km = safe".
- **H3 (DEM Cross-Slope Value)**: Copernicus DEM cross-slope detects steep ridge/ravine side-slopes even where along-track grade looks moderate, and flags any GPX-vs-DEM elevation bias.
- **H4 (Honest Evidence Boundaries)**: In remote Xinjiang where OSM is sparse, missing OSM ways must NOT blindly assert "no trail exists"; evidence confidence must remain visibly separated from confirmed road closure.

## 5. Hard Constraints
- Zero 2bulu WAF/CAPTCHA scraping or unauthorized downloads.
- Zero external pip dependencies (pure Python 3 standard library).
- All external API calls cached locally and logged to `events.jsonl` with explicit validity flags (never fabricate missing API data).
