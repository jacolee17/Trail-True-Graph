# Route Similarity and Track Evidence Design

## Goal

Build the first Route Similarity Engine for Trail True Graph. The engine finds
candidate routes from geographic anchors, acquires publicly downloadable
GPX/KML files, compares them with the uploaded route, and reports factual
segment coverage without treating web-page similarity as geometric evidence.

## Evidence Levels

### L1: Web Clue

Input:

- Public route or activity page
- Route title and named places
- Page date, distance, ascent, and description when present
- Source URL and matching excerpt

L1 proves only that an activity or route is associated with the named area.
It does not increase traversed-track counts or establish spatial overlap.

### L2: Track File Evidence

Input:

- Publicly downloadable GPX or KML
- A stable source identity
- An activity date
- A verified source page and excerpt

The backend parses the file and compares its geometry with the uploaded route.
Only backend-computed overlap can become admitted track evidence.

### L3: Historical Track Library

Input:

- Multiple independent L2 tracks
- Dates and stable track identities
- Per-track spatial matches

L3 supports independent-track counts, latest activity date, cross-year
repetition, and continuous traversal statistics. Absence of records in an
incomplete library never proves that nobody traversed a segment.

## Architecture

```text
Uploaded GPX/KML
  -> deterministic parser and normalization
  -> route metadata and 200 m analysis units
  -> geographic anchor extraction
  -> anchor-pair search queries
  -> AI web search for candidate pages
  -> public download discovery
  -> candidate GPX/KML acquisition
  -> private track library
  -> Route Similarity Engine
  -> evidence admission and report
```

The original uploaded route remains private to the backend. AI receives only
route metadata, geographic anchors, 5 km search packages, and generated search
queries.

## Geographic Anchors

The first version extracts anchors from route metadata:

- Split route names on `-`, `—`, `/`, `>`, arrows, commas, and whitespace.
- Remove generic tokens such as `路线`, `轨迹`, `越野`, `徒步`, `环线`, team
  labels, and file extensions.
- Keep ordered, unique place-like tokens with two or more CJK characters.
- Preserve the original route name as a low-priority search phrase.

Given:

```text
鹏越野-麻田岭-东甸子梁-利华尖-安全沟梁
```

the engine produces anchors such as:

```text
麻田岭
东甸子梁
利华尖
安全沟梁
```

and queries such as:

```text
麻田岭 东甸子梁 GPX
东甸子梁 利华尖 轨迹下载
利华尖 安全沟梁 KML
麻田岭 东甸子梁 两步路
```

Queries are factual search inputs, not evidence.

## Candidate Download Discovery

For each L1 candidate page:

1. Use `route_file_url` returned by the model when it is a public direct file.
2. Otherwise fetch the public page and inspect links and embedded structured
   data for GPX/KML URLs.
3. Follow only public HTTP(S) redirects.
4. Reject private, loopback, link-local, reserved, credential-bearing, or
   non-HTTP(S) targets.
5. Reject responses over 8 MB or content that cannot be parsed as GPX/KML.

The connector does not bypass login, CAPTCHA, WAF, paywalls, app-only flows, or
platform permissions. A visible download button without an obtainable file
remains L1.

## Private Track Library

Runtime layout:

```text
.runtime/track-library/
  index.json
  files/{sha256}.{gpx|kml}
```

Each record contains:

```json
{
  "track_id": "trk_<stable-id>",
  "sha256": "<file hash>",
  "name": "candidate route name",
  "activity_date": "2025-08-20",
  "source_url": "https://example.com/route/1",
  "source_provider": "public_web",
  "source_entity_id": "example:1",
  "visibility": "private",
  "point_count": 1200,
  "distance_km": 19.8,
  "bbox": [114.0, 39.0, 114.5, 39.5],
  "stored_at": "ISO-8601"
}
```

Files are deduplicated by SHA-256. Source identities are retained separately
so mirrors do not inflate independent-track counts. Runtime library files are
Git-ignored and are not exposed as static files.

## Import API

```text
POST /api/library/tracks
GET  /api/library/tracks
```

Import request:

```json
{
  "file_name": "history.gpx",
  "content": "<gpx>...</gpx>",
  "activity_date": "2025-08-20",
  "source_url": "https://example.com/route/1",
  "source_entity_id": "example:1"
}
```

The import endpoint validates and stores only GPX/KML. It does not start an AI
search. Imported tracks are private to the local prototype.

## Spatial Matching

The uploaded route is represented as ordered 200 m units. Each candidate track
is represented as a normalized LineString.

For each route unit:

- Measure the unit center to the candidate LineString.
- Mark it covered when the distance is at most 80 m.
- Group adjacent covered units into continuous runs.
- Record total covered length and the longest continuous run.

Per track and display segment:

```json
{
  "coverage_ratio": 0.84,
  "covered_length_km": 4.2,
  "longest_continuous_km": 3.6,
  "continuous_start_km": 10.4,
  "continuous_end_km": 14.0,
  "method": "backend_geometry_v2"
}
```

The engine may later move to a spatial database, but the first version uses
the existing deterministic Python geometry code and bounding-box pruning.

## Continuous Traversal

Continuous traversal is calculated per independent track. Coverage from
different tracks is never stitched together to claim that one track completed
a connection.

A track continuously supports a 5 km display segment when:

- Its longest continuous run covers at least 80% of that segment.
- The covered units are adjacent in route order.
- Candidate geometry contains no break across that run.

Segment status:

- `confirmed_traversed`: at least two independent tracks continuously support
  the segment and at least one is within the recent window.
- `partially_supported`: at least one track geometrically overlaps but the
  repeated-continuous rule is not met.
- `insufficient_evidence`: no admitted geometric overlap exists.

No negative route-existence conclusion is derived from missing search results.

## Aggregation

The report distinguishes:

- Candidate observations: model hits across search queries and segments.
- Independent web clues: deduplicated L1 sources.
- Admitted tracks: deduplicated L2/L3 track identities.
- Recent tracks: admitted tracks within the configured one-year window.
- Per-segment track count.
- Per-segment latest activity date.
- Per-segment union coverage.
- Per-segment longest continuous coverage by one track.

Union coverage describes how much of a segment is represented somewhere in
the library. It does not replace the single-track continuity metric.

## Report Additions

`trail-report/1.0` gains:

```json
{
  "route_library": {
    "track_count": 12,
    "matched_track_count": 4,
    "latest_activity_date": "2026-06-01"
  },
  "segments": [
    {
      "route_existence": {
        "admitted_track_count": 3,
        "recent_track_count": 1,
        "latest_activity_date": "2026-06-01",
        "coverage_ratio": 0.82,
        "longest_continuous_km": 4.1,
        "continuous_track_count": 2,
        "continuous_traversal_status": "confirmed_traversed"
      }
    }
  ]
}
```

The client displays facts only. It does not expose confidence percentages,
risk scores, or recommendations.

## Processing Order

Analysis jobs execute:

1. Parse and normalize the uploaded route.
2. Generate anchors and search queries.
3. Match all existing private-library tracks.
4. Search public web candidates.
5. Discover and download public GPX/KML files.
6. Add valid files to the private library.
7. Match newly acquired tracks.
8. Merge L1 clues and L2/L3 geometric evidence.
9. Build the report.

Library matching remains available when AI search fails or no API key is
configured.

## Logging

The live log panel adds:

- Extracted geographic anchors
- Generated query list
- Library track count
- Candidate download attempts
- Download rejection reasons
- Per-track matched segment count
- Coverage and longest-continuous summaries

Raw GPX/KML contents, API keys, and private file paths are not logged.

## Error Handling

- One failed candidate download does not fail the analysis job.
- A corrupt library record is skipped and logged.
- Duplicate files return the existing track identity.
- Missing dates allow storage as a private track but prevent recent-track
  statistics and evidence admission until a date is supplied.
- AI failure leaves deterministic library matching intact.

## Testing

Unit coverage includes:

- Anchor extraction and ordered query generation
- Generic-token removal
- SHA-256 deduplication
- Private library persistence and reload
- Public URL and redirect safety
- Direct GPX/KML discovery
- Non-track download rejection
- 80 m match and non-match boundaries
- Longest contiguous run calculation
- No stitching across different tracks
- Independent-track deduplication
- Missing-date behavior

End-to-end coverage imports two overlapping tracks and one non-overlapping
track, analyzes a route, and verifies:

- Two admitted independent tracks
- Correct per-segment coverage
- Correct longest continuous run
- Correct latest date
- No original route XML in AI requests or live logs

## Acceptance Criteria

- The system analyzes private-library tracks without AI.
- AI never receives the original uploaded GPX/KML.
- A web page without downloadable geometry remains L1.
- All admitted overlap is computed by the backend.
- Different tracks cannot be stitched into a continuous traversal claim.
- Counts are deduplicated by track identity, not segment observations.
- The existing 47.8 km geometry baseline remains unchanged.
- Existing report UI remains compatible with added facts.
