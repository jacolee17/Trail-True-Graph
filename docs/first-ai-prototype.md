# First AI-Connected Prototype

## Run

The prototype requires Python 3.9 or newer and no third-party packages.

Set the API key only in the current shell:

```bash
read -s DEEPSEEK_API_KEY
export DEEPSEEK_API_KEY
./scripts/start-prototype.sh
```

For Doubao Seed 2.1 Pro:

```bash
read -s ARK_API_KEY
export ARK_API_KEY
./scripts/start-prototype.sh
```

Open:

```text
http://127.0.0.1:4180/
```

The key is never returned to the browser or written by the application.

## Flow

```text
Browser uploads GPX/KML XML
-> POST /api/analyze
-> normalization and 25 m elevation resampling
-> 100 m centered-window slope metrics and 200 m analysis grid
-> private track-library matching
-> route-level geographic anchors and search queries
-> selected AI provider searches route-level candidates and downloadable files
-> public download discovery and private-library import
-> backend source validation and candidate GPX/KML geometry matching
-> AI editorial risk scoring over web facts and deterministic terrain metrics
-> report JSON with separate risk inference and traversal evidence
-> browser polls job and renders report
```

The original GPX/KML is never sent to an AI provider. The search model receives route
metadata, geographic anchors, generated queries, and a route-level bounding
box. It cannot assign candidates to 5 km segments or provide overlap
kilometers. A candidate counts as traversal evidence only when the backend can
download its GPX/KML and independently match it to the 200 m analysis grid.
Web pages without geometry remain route-level clues.

The editorial model receives route totals, deterministic 5 km terrain
statistics, traversal-evidence status, and validated page text or labeled
search excerpts. It may produce approximate segment risk and four 0-10 scores,
but cannot alter `route_status`, track counts, coverage, or geometry.

Product ascent/descent uses elevation interpolated every 25 m. Product slope
uses a centered 100 m horizontal window. Raw point-to-point ascent/descent is
retained for audit, together with an elevation-balance residual and method
versions in report provenance.

If the DeepSeek Responses API explicitly rejects V4 Pro web search, the
adapter retries with V4 Flash and records the actual model in
`provenance.model`.

If no API key is configured, geometry analysis still succeeds. The report
states that AI evidence was not searched and never inserts simulated counts.

## Supported Input

- GPX Track (`trk/trkseg/trkpt`)
- GPX Route (`rte/rtept`)
- KML `coordinates`
- KML `gx:Track/gx:coord`
- UTF-8 XML up to 8 MB
- Up to 50,000 route points

KMZ is not supported in this version.

## Runtime Data

Runtime data is private and Git-ignored:

```text
.runtime/uploads/
.runtime/reports/
.runtime/audit/
.runtime/track-library/index.json
.runtime/track-library/files/
.runtime/search-cache/
```

Audit files include the requested and actual model, search packages,
normalized model result, and raw provider response. They do not contain the
API key.

## API

```text
GET  /api/health
POST /api/analyze
GET  /api/jobs/{job_id}
GET  /api/jobs/{job_id}/logs?after={event_id}
GET  /api/reports/{report_id}
POST /api/library/tracks
GET  /api/library/tracks
```

Create a job:

```json
{
  "file_name": "route.gpx",
  "content": "<gpx>...</gpx>",
  "model": "deepseek-v4-pro"
}
```

Supported request model values:

```text
deepseek-v4-pro
doubao-seed-2.1-pro
```

The browser polls until `succeeded` or `failed`. Completed reports can be
restored directly:

```text
/?report={report_id}#report
```

AI interpretation runs in two isolated stages:

```text
web evidence
-> place_node_mapping
-> deterministic segment_ledger
-> editorial_risk
```

`place_node_mapping` records named nodes, approximate target mileage ranges,
source routes, mapping confidence, and one evidence-strength row per 5 km
segment. The risk stage receives this validated ledger instead of raw page text
and cannot remap sources. Final scores preserve the provider's `model_scores`
and add deterministic `score_calibration` from the ledger and route geometry.
Neither stage can modify route-file coverage or `route_status`.

Import a private history track:

```json
{
  "file_name": "history.gpx",
  "content": "<gpx>...</gpx>",
  "activity_date": "2026-08-01",
  "source_url": "https://example.com/route/1",
  "source_entity_id": "example:1"
}
```

`activity_date` is inferred from the first GPX timestamp when available.
Undated tracks are stored and geometrically matched but do not enter admitted
or recent-track counts. The HTML prototype also supports multi-file import
through `导入轨迹`.

## Test

Run unit tests:

```bash
python3 -m unittest discover -s tests -p 'test_*.py' -v
```

Run the deterministic end-to-end mode without spending model tokens:

```bash
TRAIL_AI_MODE=mock ./scripts/start-prototype.sh
```

Mock evidence uses local source pages and downloadable GPX files but passes
through the same URL, excerpt, geometry matching, deduplication, rule, report,
and frontend pipeline.
