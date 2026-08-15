# Cross-Platform AI Evidence Backend and Skill Design

## Goal

Build a provider-independent backend that accepts route files, calculates
deterministic route geometry, asks a selected AI model to search public web
sources for historical route evidence, validates every cited claim, and
returns one stable report protocol to Mini Program, App, Widget, and Watch
clients.

The first integration supports standard GPX Track and KML LineString input.
GPX Route, KML `gx:Track`, and KMZ remain format-adapter work and do not block
the core backend flow.

## Product Rules

The product answers these questions in order:

1. Is there evidence that the target route exists and has been traversed?
2. Where is route-existence evidence insufficient?
3. Where does insufficient evidence overlap difficult terrain?
4. What deterministic physical load does the route contain?

Risk display priority is fixed:

```text
No route evidence plus difficult terrain
> No route evidence
> Traversed route with high physical load
```

The report states facts and evidence. It does not return risk scores,
confidence percentages, or action advice.

## System Boundary

```text
Mini Program / App
  -> upload route file
  -> create analysis job
  -> poll job state
  -> render trail-report/1.x

Independent API
  -> authenticate client
  -> issue object-storage upload
  -> manage analysis job
  -> serve full report and compact summary

Worker
  -> parse route
  -> calculate geometry
  -> build global route package
  -> build segment search packages
  -> call primary AI model
  -> validate citations
  -> trigger focused review model when required
  -> admit or reject evidence
  -> build report with deterministic rules
```

Client applications never hold model credentials and never interpret raw
model responses.

## Deterministic Route Layer

The backend, not AI, owns:

- Coordinates and route order
- Distance
- Elevation profile
- Ascent and descent
- Maximum slope
- Continuous climb and descent
- Segment boundaries
- GPX timestamps
- Start, finish, and checkpoint markers
- Profile downsampling

AI-produced geometry may be retained for auditing but cannot overwrite backend
geometry. Differences above configured tolerances trigger review.

## AI Input

Every primary-model request receives two complementary inputs.

### Segment Search Package

```json
{
  "schema_version": "trail-search-package/1.0",
  "route_id": "route_01",
  "segment_id": "seg_04",
  "start_km": 20,
  "end_km": 25,
  "start": { "latitude": 30.1, "longitude": 120.1 },
  "end": { "latitude": 30.2, "longitude": 120.2 },
  "bbox": [120.0, 30.0, 120.3, 30.3],
  "sampled_points": [
    { "latitude": 30.1, "longitude": 120.1, "distance_m": 20000 }
  ],
  "place_names": ["麻田岭", "东甸子梁"],
  "terrain": {
    "max_slope_percent": 43,
    "ascent_m": 180,
    "descent_m": 620
  }
}
```

The backend generates place names from route metadata, reverse geocoding, and
known waypoint labels. The model may propose additional place-name clues but
must mark them as unverified.

### Original Route File

The primary model also receives the original GPX or KML when its API supports
file input. Otherwise it receives a short-lived, private read tool scoped to
the analysis job.

Original-file analysis is used for global review and omission detection. It is
not the source of distance, elevation, slope, or segment metrics.

## Model Adapters

```text
ModelAdapter
|- OpenAIWebSearchAdapter
|- GeminiGroundingAdapter
|- DeepSeekWebSearchAdapter
```

All adapters expose:

```ts
interface ModelAdapter {
  searchEvidence(input: SearchRequest): Promise<NormalizedModelResult>
  reviewEvidence(input: ReviewRequest): Promise<NormalizedReviewResult>
}
```

Provider-specific citation data is retained in a private audit record and
normalized before validation.

- OpenAI uses Responses API Web Search and URL citation annotations.
- Gemini uses Google Search grounding metadata. Required Google source and
  search-suggestion presentation metadata is preserved.
- DeepSeek uses Responses API with server-side `web_search`, not ordinary Chat
  Completions.

References:

- https://developers.openai.com/api/docs/guides/tools-web-search
- https://firebase.google.com/docs/ai-logic/grounding-google-search?api=dev
- https://api-docs.deepseek.com/guides/responses_api/

## Primary and Review Models

The user selects OpenAI, Gemini, or DeepSeek as the primary model. A second,
different provider is called only for focused review.

Review is mandatory when any of these conditions is true:

- The segment is the highest-priority segment.
- The proposed status is `insufficient_evidence` or `possible_no_route`.
- Sources disagree about dates, counts, identity, or continuity.
- A model claim conflicts with deterministic geometry.
- Only one distinct source supports a conclusion.
- A cited page cannot be fetched again.
- Original-file model output differs from backend geometry above tolerance.
- The candidate would change route-existence status.

Provider agreement is not evidence by itself. Two models citing the same
unsupported page still produce one source, not two.

## Evidence Lifecycle

```text
candidate
  -> validated
  -> admitted

candidate
  -> clue_only
  -> rejected
```

### Admission Requirements

An item can become `admitted` only when it has:

- A retrievable source URL
- A source title
- A stable page `entity_id`; `track_id` may be null when the source exposes no
  track-specific identifier
- An activity date, or an explicit `date_unknown`
- A target segment
- A source excerpt
- A successful excerpt-to-page match
- No contradiction with backend geometry
- A supported overlap method

### Clue-Only Rules

Uncited or incompletely cited model statements become `clue_only`.

They do not:

- Increase analyzed-track count
- Increase recent-track count
- Establish a latest year
- Establish repeated traversal
- Establish continuity
- Change route-existence status
- Appear in the default user report

### Source Independence

Evidence is deduplicated by canonical URL, provider track ID, activity identity,
date, and geometry fingerprint. Search-result mirrors and multiple models
citing the same route page count once.

## Overlap Methods

Every candidate declares one overlap method:

```text
geometry_verified
place_and_geometry_supported
textual_only
```

- `geometry_verified`: source geometry was retrieved and compared by backend.
- `place_and_geometry_supported`: source text and known geometry jointly
  support the target segment.
- `textual_only`: text names a place or route but geometry is unavailable.

Only `geometry_verified` and `place_and_geometry_supported` evidence can count
toward overlap statistics. `textual_only` remains contextual evidence.

## Candidate Evidence Protocol

The Skill returns a result envelope. Empty and clue-only outcomes do not create
malformed candidate objects.

```json
{
  "schema_version": "trail-evidence-search-result/1.0",
  "status": "candidate_found",
  "candidates": [],
  "clues": [],
  "queries": ["site:2bulu.com 东甸子梁 麻田岭 徒步轨迹"]
}
```

Allowed envelope statuses:

```text
candidate_found
not_found
source_unavailable
clue_only
invalid_input
```

`not_found`, `source_unavailable`, and `invalid_input` require an empty
`candidates` array. `clue_only` requires an empty `candidates` array and may
include uncited search terms or place-name clues in `clues`.

Each item in `candidates` follows:

```json
{
  "schema_version": "trail-evidence-candidate/1.0",
  "candidate_id": "cand_01",
  "segment_id": "seg_04",
  "type": "partial_overlap",
  "source": {
    "provider": "liangbulu",
    "url": "https://example.com/track/12345",
    "title": "东甸子梁徒步轨迹",
    "entity_id": "liangbulu:track:12345",
    "track_id": "12345",
    "retrieved_at": "2026-08-15T09:22:00Z"
  },
  "activity": {
    "date": "2026-07-18",
    "date_status": "known",
    "direction": "same"
  },
  "overlap": {
    "start_km": 20.1,
    "end_km": 21.0,
    "length_km": 0.9,
    "method": "place_and_geometry_supported"
  },
  "excerpt": "网页中可核验的原始事实片段",
  "claims": [
    {
      "field": "activity.date",
      "value": "2026-07-18",
      "citation_url": "https://example.com/track/12345"
    }
  ],
  "search": {
    "provider": "openai",
    "query": "site:2bulu.com 东甸子梁 麻田岭 徒步轨迹"
  }
}
```

Unknown values use `null` plus an explicit status. Models must not substitute
words such as "recent", "multiple", or "few" for missing values.

## Admitted Evidence Protocol

```json
{
  "id": "ev_01",
  "candidate_id": "cand_01",
  "segment_id": "seg_04",
  "type": "partial_overlap",
  "status": "admitted",
  "source": {
    "provider": "liangbulu",
    "url": "https://example.com/track/12345",
    "title": "东甸子梁徒步轨迹",
    "entity_id": "liangbulu:track:12345",
    "track_id": "12345",
    "retrieved_at": "2026-08-15T09:22:00Z"
  },
  "activity": {
    "date": "2026-07-18",
    "direction": "same"
  },
  "overlap": {
    "start_km": 20.1,
    "end_km": 21.0,
    "length_km": 0.9,
    "method": "place_and_geometry_supported"
  },
  "excerpt": "网页中可核验的原始事实片段",
  "validation": {
    "url_retrieved": true,
    "excerpt_matched": true,
    "identity_deduplicated": true,
    "geometry_conflict": false
  },
  "models": {
    "primary": "openai",
    "reviewer": "gemini",
    "agreement": "confirmed"
  }
}
```

## Report Protocol

The client consumes `trail-report/1.0`.

```json
{
  "schema_version": "trail-report/1.0",
  "report_id": "rpt_01",
  "job_id": "job_01",
  "route": {},
  "overall": {},
  "profile": {},
  "segments": [],
  "evidence_summary": {},
  "evidence": [],
  "provenance": {}
}
```

### Route

```json
{
  "route": {
    "name": "高山穿越路线",
    "source_format": "gpx",
    "point_count": 1842,
    "distance_km": 32.6,
    "ascent_m": 2840,
    "descent_m": 2790,
    "has_elevation": true,
    "started_at": "2026-08-10T01:20:00Z"
  }
}
```

### Overall

```json
{
  "overall": {
    "conclusion": "路线真实性不足与陡峭下降叠加",
    "summary": "20–25 km 的连续通过证据不足，同时包含 620 m 下降。",
    "priority_segment_id": "seg_04"
  }
}
```

The conclusion is selected by deterministic report rules from admitted
evidence and terrain facts. Model prose may supply candidate wording but
cannot change the status.

The current frontend banner `不建议按原路线直接通过` is replaced during Taro
migration by the factual `overall.conclusion`. This resolves the conflict
between the existing prototype and the facts-only product rule.

### Route-Existence Status Rules

The rule engine uses these statuses:

```text
confirmed_traversed
partially_supported
insufficient_evidence
possible_no_route
```

For the first policy version:

- `confirmed_traversed` requires at least two independent admitted activities,
  at least one activity within the trailing three years, admitted geometry
  covering at least 90% of the segment, and no uncovered gap longer than
  200 m.
- `partially_supported` means admitted evidence exists but does not satisfy all
  confirmed-traversal requirements.
- `insufficient_evidence` means no admitted overlap evidence exists, or only
  textual evidence exists.
- `possible_no_route` requires `insufficient_evidence` plus admitted negative
  evidence such as repeated termination near the same location, an explicit
  closure or disappearance statement, or source geometry consistently ending
  before the target connection.

Absence of search results alone never produces `possible_no_route`.

The thresholds are stored in a versioned policy document. Every report records
its policy version.

### Segment

```json
{
  "id": "seg_04",
  "start_km": 20,
  "end_km": 25,
  "route_status": "possible_no_route",
  "conclusion": "可能没路",
  "priority": "highest",
  "summary": "路线真实性不足与陡峭下降叠加。",
  "terrain": {
    "max_slope_percent": 43,
    "ascent_m": 180,
    "descent_m": 620
  },
  "route_existence": {
    "admitted_track_count": 8,
    "recent_track_count": 2,
    "latest_activity_date": "2026-07-18",
    "continuous_traversal_status": "insufficient_evidence"
  },
  "evidence_ids": ["ev_01", "ev_02"]
}
```

### Evidence Summary

All counts use deduplicated, admitted evidence only:

```json
{
  "evidence_summary": {
    "admitted_count": 128,
    "recent_count": 17,
    "priority_segment_admitted_count": 8,
    "clue_count": 23,
    "rejected_count": 11
  }
}
```

`clue_count` and `rejected_count` are audit fields and are hidden from the
default client view. `recent_count` means activities dated within the trailing
365 days at report-generation time.

## Frontend Mapping

| Frontend element | Protocol field | Authority |
| --- | --- | --- |
| Route title | `route.name` | File/backend |
| Total distance and ascent | `route.*` | Backend |
| Overall factual conclusion | `overall.conclusion` | Rule engine |
| Profile geometry | `profile.points` | Backend |
| Colored segments | `segments[].priority` | Rule engine |
| Segment distance | `segments[].start_km/end_km` | Backend |
| "可能没路" | `segments[].route_status` | Rule engine |
| Slope, ascent, descent | `segments[].terrain` | Backend |
| "已分析 xx 条轨迹" | `evidence_summary.admitted_count` | Evidence validator |
| Recent count | `evidence_summary.recent_count` | Evidence validator |
| Evidence records | `evidence[]` | Admitted evidence |
| Start, finish, CP | `profile.markers` | File/backend |

The protocol does not expose scores, advice, AI confidence, or uncited counts.

## API Surface

```text
POST /v1/route-uploads
POST /v1/analysis-jobs
GET  /v1/analysis-jobs/{job_id}
POST /v1/analysis-jobs/{job_id}/cancel
GET  /v1/reports/{report_id}
GET  /v1/reports/{report_id}/summary
GET  /v1/reports?cursor=...&limit=20
```

The analysis job progresses through:

```text
uploading
-> queued
-> parsing
-> geometry_analyzing
-> evidence_searching
-> evidence_validating
-> evidence_reviewing
-> report_building
-> succeeded
```

Any processing state can enter `failed`. Cancelable states enter
`cancel_requested` and then `canceled`.

## Revised Skill

The old document is preserved as historical input. The new reusable Skill is
created at:

```text
.trae/skills/trail-evidence-research/SKILL.md
```

Its sole responsibility is:

```text
receive route and segment search packages
-> autonomously search public web sources
-> extract cited candidate evidence
-> return strict JSON
```

### Skill Inputs

- `trail-search-package/1.0`
- Original GPX/KML attachment or scoped file-read tool
- Allowed source domains
- Search time budget
- Required result Schema

### Skill Outputs

- `trail-evidence-search-result/1.0`
- `trail-evidence-candidate/1.0[]` inside `candidates`
- Search queries used
- Provider citation metadata
- Explicit empty-result status

### Skill Status Values

```text
candidate_found
not_found
source_unavailable
clue_only
invalid_input
```

### Skill Prohibitions

The Skill must not:

- Calculate authoritative geometry
- Produce final route status
- Produce final report prose
- Produce scores or confidence percentages
- Give action advice
- Count uncited claims
- Treat a nearby route as proof of the target connection
- Treat arrival at two nodes as proof that the connection exists
- Invent dates, counts, track IDs, overlap, or source excerpts
- Replace unknown values with vague terms such as "recent" or "multiple"

## Corrections to the Old Skill

| Old issue | Required correction |
| --- | --- |
| Says two axes but defines three | Define three factual dimensions |
| Reverses product priority | Use fixed product priority |
| Requires scores | Remove all scores |
| Lets AI assert counts | Require admitted evidence |
| Has no input Schema | Add route and segment packages |
| Has no strict output | Add candidate evidence Schema |
| Mixes facts and inference | Add authority and validation states |
| Has no failure semantics | Add explicit status values |
| Includes advice | Facts only |
| Treats nearby routes loosely | Prohibit cross-route proof |

## Persistence and Audit

Persist:

- Original upload in private object storage
- Parsed and normalized route
- Search packages
- Provider request ID, model, prompt version, and search queries
- Raw provider response in private audit storage
- Normalized candidates
- Validation results
- Review result
- Final admitted evidence
- Report Schema version

Secrets and raw model responses are never returned to clients.

## Acceptance

- A standard GPX Track or KML LineString can create an analysis job.
- Backend geometry is independent of AI.
- The chosen primary model searches the web and returns provider citations.
- OpenAI, Gemini, and DeepSeek normalize to one candidate Schema.
- An uncited model claim never changes report counts or route status.
- Duplicate pages and duplicate tracks count once.
- Highest-priority and possible-no-route segments receive cross-provider review.
- The report page can render every profile, segment, metric, and evidence
  surface from `trail-report/1.0`.
- The old recommendation banner is replaced by a factual conclusion.
- No score, advice, or AI confidence field appears in the client protocol.
- Every displayed track evidence item opens a retrievable source URL.
- Model and prompt changes do not require client changes.
- Widget and Watch clients can consume the compact summary without route files
  or raw evidence.
