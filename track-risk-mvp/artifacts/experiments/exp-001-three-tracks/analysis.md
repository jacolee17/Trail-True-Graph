# Experiment Analysis: exp-001-three-tracks

## 1. Executive Summary
Across three contrasting real-world Chinese GPX tracks (`run-001-geo-only` -> `run-002-full-v2` -> `run-003-calibrated`), our zero-dependency, zero-scraping multi-layer prototype (**GPX Provenance + Copernicus DEM ±60m Cross-Slope + OpenStreetMap Spatial Road/Bailout/POI + Nominatim Anchoring + Segmented L1 Web Corroboration**) successfully separated urban classic trails, deep-wilderness multi-day treks, and partially off-trail suburban endurance routes — without downloading a single 2bulu GPX file or relying on filenames.

## 2. Hypothesis Verification Table

| Hypothesis | Outcome | Hard Evidence | Caveats / Unresolved Limits |
|---|---|---|---|
| **H1 (No Filename Cheating)** | **SUPPORTED** | Anonymous `伊犁哈萨克自治州徒步20260610094727.gpx` was anchored via OSM (`2730营地 42.15km`, `河谷营地 32.85km`, `赛里木湖-果子沟大桥同框 42.45km`) + Nominatim (`巴彦岱镇 -> 萨尔布拉克镇 -> 博乐市`) -> accurately identified as **托赛线 / 伊赛牧道** and retrieved 2026 closure/control alerts. | Remote regions with zero OSM camp/peak tags still rely on township-level Nominatim names (coarser search queries). |
| **H2 (Spatial OSM Separation)** | **SUPPORTED** | `北京香山sn线`: 100% OSM match, max bailout `0.41km`. `麻田岭B队`: 0–25km `77%–100%` match, then plunges at 25–39km to `42% / 23% / 21%` — independently cross-validated by the route creator's own 14 hand-placed numbered waypoints (`1..12, 22..23`) clustered at `24.18–35.62km`! | OSM cannot tell if a mapped dirt track was recently washed out or fenced off; requires L1 web news + future user check-in flywheel. |
| **H3 (DEM Cross-Slope Value)** | **SUPPORTED** | Copernicus DEM ±60m cross-slope exposed steep canyon/ridge side-slopes invisible in along-track grade alone: Ili (`42%` along vs `128.3%` cross), Xiangshan (`42%` along vs `101.7%` cross near 北斗崖/断崖), Matianling B (`66%` along vs `115.0%` cross). Also quantified GPX-vs-DEM elevation MAE (`13.1m`, `20.5m`, `39.6m`). | Open-Meteo serves 30m/90m Copernicus DEM; small cliffs (<15m) can still smooth out. Production should self-host 30m COG tiles. |
| **H4 (Honest Sparse-OSM Handling)** | **SUPPORTED (with calibration)** | Ili had bbox density `0.22 ways/km²` (sparse), yet `89.8%` of the actual route matched mapped OSM trails. Distinguishing "trail exists on OSM" from "16.1km wilderness isolation + seasonal winter snow closure" prevented false "no road" claims while preserving a high `7.49 🔴` + dual hard-alert warning. | Need an automated seasonal-mismatch rule comparing GPX recording month (June) against query date (November) + elevation/latitude climate bands. |

## 3. Baseline vs Candidate Quantitative Comparison (`run-003-calibrated`)

| Track | Length / Smooth Gain | Source Provenance | Baseline (GPX-only) | Candidate (Multi-Layer) | Key Gain Over Baseline & ChatGPT |
|---|---|---|---|---|---|
| `北京香山sn线.gpx` | 16.15km / ↑990m | Planned (0 timestamps) | `6.23 🟠` (Trail: N/A) | **`4.01 🟡`** (Trail `0.0 🟢`, Terrain `8.58 🔴🔴`) | Correctly demotes urban classic from 🟠 to 🟡 due to 100% OSM road + 410m bailout, while flagging 0–2km 北斗崖/断崖 42% grade. |
| `伊犁哈萨克自治州徒步20260610094727.gpx` | 55.76km / ↑3245m | Real COROS 3-day recording + HR | `7.97 🔴` (Trail: N/A) | **`7.49 🔴`** + 🚨双硬预警 (Trail `3.34 🟢`, Terrain `8.66 🔴🔴`, Phys `8.28 🔴🔴`) | Unmasks anonymous file as **托赛线**, flags **16.1km bailout isolation** + **128.3% DEM side-slope** + **winter snow closure / 2026 control**. |
| `鹏越野-麻田岭-东甸子梁越野B队.gpx` | 38.94km / ↑2397m | Planned (0 timestamps, 15 wpts) | `8.00 🔴` (Trail: N/A, 0 coupled) | **`8.00 🔴`** (`1` coupled `🔴🔴` zone at 30–39km) | Spatially proves 0–25km is mature (77–100% OSM) & 25–39km drops to 21–42% OSM — corroborated by creator's 14 waypoints at 24.2–35.6km! |

## 4. Bugs Caught & Fixed During Iteration
1. **Overpass timeout (`run-001` initial)**: `pad=0.03` + `out body;>;out skel qt;` pulled huge urban street graphs and timed out at 98s. Switching to `pad=0.012` + `out geom;` cut query latency to **4–11s** (and `<0.4s` cached).
2. **JSON cache key mismatch (`run-001` -> `run-002`)**: JSON serialized integer segment IDs as strings (`"0"`), causing cached DEM cross-slope not to bind to segments. Fixed dual int/str lookup + regression tested.
3. **Total vs segment smooth gain discrepancy (`run-001` -> `run-002`)**: Computing total gain on raw GPS vs 25m resampled segments caused a `3196m vs 2396m` gap on Matianling B. Unified onto 25m resampled elevation array + regression tested.
4. **Web segment boundary bleed & non-compensatory safety (`run-002` -> `run-003`)**: Fixed `>=` boundary overlap at 25.0km / 40.0km to strict maximum positive overlap, and added non-compensatory dominant-axis scaling + hard closure/isolation alerts so Ili (16.1km isolation + 3265m + winter closure) isn't diluted to `🟠`.

## 5. Remaining Production Gaps (Next Iteration)
- **Live Search API integration**: Replace static `web_evidence/*.json` files with an automated Bing/Serper/Bocha Search API call + LLM structured extractor keyed by each segment's Nominatim/OSM anchors.
- **Automated Seasonal Mismatch Detector**: Compare GPX recording month (when timestamps exist) vs current month + max elevation/latitude to auto-flag "Summer track queried in Winter".
- **Self-hosted Geo Data**: For WeChat Mini Program concurrency, replace public Open-Meteo/Overpass/Nominatim calls with self-hosted China Copernicus 30m COG + PostGIS China OSM PBF + Tencent/Tianditu API (compliant GCJ-02/CGCS2000).
