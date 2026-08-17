# Terrain Metrics and Evidence Flow Correction

## Goal

Correct deterministic elevation metrics, remove false segment precision from
AI web clues, and separate terrain facts from route-existence evidence.

## 1. Elevation Model

### Inputs

- Parsed route points with cumulative horizontal distance.
- GPX/KML elevation values when present.
- Track-segment breaks retained by the parser.

### Resampling

Each continuous track segment is resampled at 25 m intervals. Interpolation
must never cross a GPX `trkseg`, KML geometry break, or detected route break.

The report retains:

- Raw point-to-point ascent and descent for audit only.
- Standardized ascent and descent from the 25 m resampled series.
- Start elevation, finish elevation, minimum elevation, and maximum elevation.
- An elevation-balance residual:

```text
standardized_ascent - standardized_descent
  - (finish_elevation - start_elevation)
```

The residual must be within 1 m per continuous component after rounding.

The standardized 25 m series is the product-facing ascent/descent source.
The old rule that drops every elevation delta below 3 m is removed.

### Slope

Slope at each 25 m sample uses the elevation difference across a centered
100 m horizontal window:

```text
grade = (elevation(x + 50 m) - elevation(x - 50 m))
        / horizontal_window_length
```

Windows are clipped at route and component boundaries. No window crosses a
break.

Route and 5 km segment facts include:

- `grade_abs_p50_percent`
- `grade_abs_p75_percent`
- `grade_abs_p90_percent`
- `grade_abs_p95_percent`
- `grade_abs_p99_percent`
- `max_slope_percent`
- Longest continuous distance at or above 15%, 20%, 25%, and 30%

For each threshold, continuity resets at a route break or when the grade drops
below the threshold.

### Versioning

Geometry provenance changes to:

```text
geometry_engine_version: python-stdlib/3.0
elevation_method: distance-resample-25m/1.0
slope_method: centered-window-100m/1.0
```

## 2. AI Candidate Protocol

AI searches public web sources but does not assign candidates to display
segments.

The response changes from:

```text
segments[] -> evidence[]
```

to:

```json
{
  "summary": "route-level search summary",
  "candidates": [
    {
      "source_url": "https://...",
      "source_title": "...",
      "entity_id": "...",
      "track_id": null,
      "route_file_url": null,
      "activity_date": "2025-06-01",
      "excerpt": "...",
      "matched_anchors": ["麻田岭", "东甸子梁"]
    }
  ]
}
```

Prompt rules:

- Search using route name, ordered geographic anchors, and generated queries.
- Return route-level candidate pages and direct GPX/KML links.
- Never claim a 5 km segment, overlap interval, direction, continuity, route
  existence, difficulty, risk, or recommendation.
- A page mentioning two anchors does not prove the connection between them.
- Missing search results do not prove absence of a route.
- Do not calculate or rewrite backend geometry.

The original GPX/KML is never sent to AI.

## 3. Evidence Admission

### L1 Web Clues

A candidate without downloadable geometry remains route-level:

```json
{
  "segment_id": null,
  "segment_ids": [],
  "status": "clue"
}
```

It may state only that the public page is related to the named area or route.
It cannot modify any segment conclusion or priority.

### L2/L3 Track Evidence

When a candidate exposes GPX/KML:

1. Download and validate the route file.
2. Store it in the private SHA-256 track library.
3. Match the complete candidate geometry against all 200 m target units.
4. Assign evidence to every geometrically matched 5 km segment.
5. Calculate overlap and continuity only in the backend.

AI-provided segment identity, direction, overlap, and evidence type are not
accepted.

Legacy responses using `segments[]` remain readable for stored reports and
tests during migration. Their web candidates are flattened to route-level
clues before admission. No legacy segment assignment survives without
geometry.

## 4. Report Semantics

Each segment contains two independent dimensions:

```json
{
  "terrain_focus": {
    "level": "normal|notable|high",
    "facts": ["P95坡度33%", "连续≥20%约650m"]
  },
  "route_existence": {
    "continuous_traversal_status": "confirmed_traversed|partially_supported|insufficient_evidence|possible_no_route"
  }
}
```

Rules:

- Terrain metrics do not change route-existence status.
- Web clues do not change route-existence status.
- `insufficient_evidence` is neutral and is never renamed to a risk level.
- `possible_no_route` requires admitted negative geometry or explicit closure
  evidence tied to the target segment.
- A combined high-priority fact exists only when admitted route evidence and
  high terrain facts overlap on the same segment.

## 5. Overall Report

The report exposes two pointers:

- `terrain_focus_segment_id`: segment with the strongest deterministic terrain
  load.
- `evidence_focus_segment_id`: segment with admitted negative or conflicting
  route evidence; null when none exists.

`priority_segment_id` remains as a compatibility alias:

1. Use `evidence_focus_segment_id` when non-null.
2. Otherwise use `terrain_focus_segment_id`.

Overall copy states facts:

- With no admitted tracks: `暂时没有能与目标路线逐段比对的轨迹文件`
- With web clues: `找到 N 条相关网页线索，尚不能确认具体重合路段`
- Terrain focus: `30–35 km 的确定性地形指标最突出`

No score, confidence percentage, recommendation, `成熟路线`, `大概率可通`,
or `危险未知路线` is generated.

## 6. Client

The existing mobile UI layout remains unchanged.

Updates:

- Route metadata uses standardized ascent.
- Segment metrics use windowed slope and standardized ascent/descent.
- The initial selected segment uses `priority_segment_id`.
- The conclusion and summary clearly distinguish track-file evidence from web
  clues.
- The evidence drawer lists route-level clues without pretending that they
  belong to the selected 5 km segment.

## 7. Tests

### Deterministic Geometry

- Real 37,320-point GPX remains 47.77 km.
- Standardized ascent/descent preserve start-to-finish elevation balance.
- No interpolation or grade window crosses a route break.
- Synthetic constant-grade routes produce expected ascent and slope.
- A dense route with repeated 1 m rises is not reduced to zero ascent.
- A one-point elevation spike does not create a short-distance 200%+ product
  slope.
- Segment ascent/descent totals reconcile with route totals within rounding
  tolerance.
- Percentiles and continuous-threshold spans are deterministic.

### AI and Evidence

- New schema contains route-level `candidates[]` and no `segment_id`.
- Prompt contains no raw GPX and forbids segment attribution.
- Web-only candidates remain route-level clues.
- A downloaded track is matched across all segments by backend geometry.
- Legacy segmented web responses lose their unverified segment assignment.
- Missing results never produce `possible_no_route`.

### End to End

For the real route:

- Correct route name.
- 47.8 km display distance.
- Product ascent/descent use the standardized method.
- Terrain focus and evidence focus remain separate.
- Existing public pages show as route-level clues.
- No console errors or horizontal overflow at 393 px.

## Acceptance Criteria

- The old `<3 m` elevation-delta filter is no longer used.
- Product slope values are based on the centered 100 m window.
- AI cannot assign an L1 clue to a 5 km segment.
- Only backend geometry creates per-segment overlap evidence.
- Evidence absence remains neutral.
- The report contains no subjective score or recommendation.
