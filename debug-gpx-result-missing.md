# Debug Session: gpx-result-missing
- **Status**: [OPEN]
- **Issue**: Uploading a GPX file from Downloads does not display the analysis result.
- **Debug Server**: `http://127.0.0.1:7777/event`
- **Log File**: `.dbg/trae-debug-log-gpx-result-missing.ndjson`

## Reproduction Steps
1. Open the local Trail True Graph HTML prototype.
2. Choose a `.gpx` file from Downloads.
3. Wait for analysis.
4. Observe that no report result is displayed.

## Hypotheses & Verification
| ID | Hypothesis | Likelihood | Effort | Evidence |
|----|------------|------------|--------|----------|
| A | GPX structure or namespace is not covered by the parser | High | Low | Rejected: 37,320 points parsed |
| B | File size, point count, or encoding exceeds backend limits | Medium | Low | Rejected: 47.8 km and 10 segments generated |
| C | DeepSeek times out or returns invalid structured JSON | High | Medium | Confirmed: completed response has no message/output text |
| D | Backend report succeeds but frontend polling or navigation stops | Medium | Medium | Rejected: backend job failed before report creation |
| E | Report data triggers a frontend render exception | Medium | Medium | Rejected: no report reached frontend rendering |
| F | First waypoint name is mistaken for route name | High | Low | Confirmed: `wpt=终点`, `trk=鹏越野-麻田岭-东甸子梁越野A队` |
| G | Frontend labels admitted evidence as all analyzed tracks | High | Low | Confirmed: UI binds `admitted_count` to “已分析” |
| H | AI candidates are discarded because segment IDs do not match search packages | High | Low | Confirmed: AI returned `pengyueye-mtyl-ddl-yueye-a`, backend expects `seg_01`–`seg_10` |
| I | Live profile rendering changed the afternoon baseline hierarchy | High | Medium | Confirmed: dynamic renderer rebuilds SVG, segment controls, colors, and initial focus |

## Log Evidence
- Existing task `job_4806508002ea42e2`: failed with `DeepSeek 未返回可解析的 JSON`.
- Existing task `job_bad969d688c045be`: failed with the same error.
- Uploaded GPX is valid UTF-8, 2,911,823 bytes, 111,984 lines.
- Instrumentation added for parser output, DeepSeek request start, response
  structure, extracted text shape, and terminal job failure.
- Pre-fix line 1: parser produced 37,320 points, 47.8 km, 10 segments.
- Pre-fix line 3: DeepSeek returned `status=completed`, 33 output items, and
  16 web-search calls, but no message and no `output_text`.
- Pre-fix line 4: extracted text length was zero.
- Pre-fix line 5: job failed in `evidence_searching`.
- Post-fix line 4: empty output triggered the synthesis retry.
- Post-fix line 5: synthesis returned 2,208 characters of valid JSON.
- Post-fix task `job_a4d4dc5d9b1d4371` succeeded and created
  `rpt_b363fa6cd1b4411d`.
- Route-name regression suite passed: 9/9 tests.
- Direct parsing of the uploaded file now selects
  `鹏越野-麻田岭-东甸子梁越野A队` from `trk/name` instead of the waypoint
  name `终点`.
- Post-fix HTTP upload task `job_91a18689f87b4343` succeeded and created
  `rpt_30483f948fba4b89` with 47.8 km, 10 segments, and the correct route
  name.
- Browser verification loaded the new report successfully with no console
  errors and no document-level horizontal overflow.
- User verification result: symptoms changed. The report renders, but shows
  zero analyzed tracks, the route title is `终点`, the profile differs from
  the afternoon UI baseline, and the copy is too technical.
- Latest report `rpt_76aab970ec784961` contains two AI candidates, but both
  lack dates and overlap ranges. They are clues under Rule A, not admitted
  traversal evidence.
- The same AI result used a route-level slug as `segment_id`; the backend
  rejected the entire AI segment before counting its two candidates.
- The frontend displays `evidence_summary.admitted_count` as “已分析 N 条轨迹”.
  This confuses searched candidates with admitted evidence.
- The active 4180 process still runs the parser loaded before the route-name
  patch, explaining why the latest report still contains `终点`.
- Symptom-change fix separates `candidate_count`, `clue_count`, and
  `admitted_count`. Rule A now keeps candidates without a date or explicit
  overlap range as clues instead of traversal evidence.
- The DeepSeek JSON Schema now restricts segment IDs to the exact IDs in the
  backend search packages.
- Replaying the real DeepSeek audit produced two related clues, zero admitted
  tracks, and the correct route title. The selected terrain segment is
  `seg_07`.
- Browser verification on the updated 4180 service confirmed the plain-language
  copy, neutral unknown state, hidden unsupported interruption marker, stable
  initial report position, no document overflow, and no console errors.
- Regression suite passed: 12/12 tests.
- Added an in-page `AI LIVE LOG` panel beside the phone prototype. New jobs
  expose sanitized incremental events at `/api/jobs/{job_id}/logs?after=N`.
- The live stream includes parsing, geometry, AI request, raw response,
  synthesis, normalized JSON, evidence admission, completion, and errors.
- API keys, prompts, raw route content, and authorization fields are redacted.
  Individual strings and event payloads are capped to protect the browser.
- Mock end-to-end verification confirmed cursor-based incremental delivery.
  Desktop layout renders phone and log panel side by side; under 1000 px the
  panel is hidden without changing the mobile layout.
- Regression suite passed: 13/13 tests.
- Replaced direct GPX-to-model input with `trail-search-package/2.0`.
  The real 37,320-point GPX now produces a 14 KB model prompt containing
  route metadata, 5 km summaries, bbox values, and sampled coordinates only.
  The prompt and audit response contain no `<trkpt>` XML.
- Added deterministic normalization (duplicate removal, isolated spike
  removal, break detection) while preserving the original distance and
  elevation baseline: 47.8 km, +444 m, -316 m.
- Added 239 backend-only 200 m analysis units. AI cannot return overlap
  kilometers. It may return `route_file_url`; the backend downloads the
  candidate GPX/KML and computes contiguous overlap within an 80 m tolerance.
- Candidates without a downloadable route file, date, verified excerpt, or
  backend geometry overlap remain clues and do not increase track counts.
- Real DeepSeek regression `job_54c306284f4c47e2` completed successfully:
  19 candidate observations, zero admitted tracks, and
  `raw_gpx_sent=false`. The absence of admitted tracks is expected because no
  candidate exposed a direct GPX/KML download.
- Regression suite passed: 17/17 tests.
- Implemented Route Similarity Engine v1:
  - ordered geographic-anchor extraction and adjacent-anchor queries;
  - private content-addressed GPX/KML library with SHA-256 deduplication;
  - `POST/GET /api/library/tracks`;
  - public GPX/KML link discovery from candidate pages;
  - automatic storage of downloadable public candidates;
  - 200 m unit matching with an 80 m tolerance;
  - union coverage and longest continuous run per independent track;
  - explicit GPX `trkseg` break preservation, preventing false continuity;
  - library matching before and after AI search;
  - facts-only report fields and live anchor/library logs;
  - multi-file history-track import in the HTML prototype.
- Real route anchors are now `麻田岭` and `东甸子梁`.
- Real DeepSeek regression `job_63b5a8b9361a4f5d` completed with 10
  deduplicated L1 clues, zero downloadable public route files, and zero
  admitted tracks. The private library remained empty, as required.
- Isolated three-track end-to-end validation imported two overlapping tracks
  and one far track. The engine reported two matched independent tracks,
  100% first-segment coverage, a 5 km longest continuous run, and ignored the
  far track.
- Regression suite passed: 29/29 tests.
- Superseded the `+444 m / -316 m` elevation baseline after proving that the
  old `<3 m` delta filter violated elevation balance. Of 4,554 non-zero
  elevation changes, 4,438 were incorrectly discarded.
- Geometry engine v3 now uses 25 m distance resampling and a centered 100 m
  slope window. The real route produces:
  - 47.8 km;
  - standardized `+2,337 m / -2,825 m`;
  - raw audit values `+2,397 m / -2,885 m`;
  - zero elevation-balance residual;
  - P95 absolute grade 33.0%;
  - maximum 100 m-window grade 68.2%.
- DeepSeek now returns route-level `candidates[]`; it cannot assign web pages
  to 5 km segments. Legacy segmented responses are flattened before
  admission.
- Real v3 regression `job_6b6716502b774089` returned five route-level clues,
  zero admitted tracks, and no segment IDs in the normalized AI result. The
  audit file contained no `<trkpt>` data.
- Terrain focus and route-evidence focus are now independent. With no admitted
  negative evidence, the real report selects 30–35 km only as the strongest
  deterministic terrain segment.
- Regression suite passed: 33/33 tests.
- Added public-page validation with a strict fallback chain:
  - direct HTTP body extraction first;
  - isolated headless Chrome rendering when the body is missing or the claimed
    excerpt does not match;
  - explicit `verified`, `unverified`, and `blocked` outcomes;
  - no login, CAPTCHA, WAF challenge, or user Chrome profile reuse.
- Page validation now records the final public URL, retrieval method,
  timestamp, normalized-body SHA-256, excerpt result, and metadata-only
  snapshot. Full page text is not written into reports, logs, or snapshots.
- Rendered DOM, source HTML, common download fields, and Chrome's temporary
  network log are scanned for public GPX/KML/KMZ/GeoJSON URLs. Only GPX/KML
  currently enter deterministic parsing and 200 m geometry matching.
- The evidence summary and phone UI now separate:
  - verified web clues;
  - blocked or search-result-only candidates;
  - discovered route files;
  - geometrically admitted tracks.
- Real DeepSeek candidate replay against report `rpt_c4a6d01652944d67`
  produced six verified page bodies and two unverified browser-rendered
  candidates. No public GPX/KML URL was exposed, so no segment evidence was
  created from those pages.
- Mock end-to-end report `rpt_c5cb8a60c18b43a1` analyzed the real 47.8 km GPX,
  verified four web pages, downloaded four GPX files, and completed 200 m
  matching. Candidate identity counting remains four rather than double
  counting web and track evidence.
- iPhone 14 Pro browser verification found no horizontal overflow. The
  evidence drawer independently scrolls and displays separate verified-page,
  pending-result, and matched-track counts.
- Regression suite passed: 41/41 tests.
- Added an experimental `web_text_risk` report layer:
  - DeepSeek Pro still performs public evidence search;
  - DeepSeek Flash classifies only page text or search-returned excerpts;
  - the second call has web search disabled and receives no target GPX,
    coordinates, elevation, slope, geometry package, or 5 km segment data;
  - verified page bodies and search excerpts are counted separately;
  - every AI segment is forced to `cannot_map_to_target_5km`;
  - invented source URLs and advice clauses are removed by the backend.
- Real report `rpt_357b9f727a5041e0` used two verified page bodies and six
  search excerpts. DeepSeek produced eleven source-defined segments with an
  overall moderate text-only level. No segment was mapped to target geometry.
- iPhone 14 Pro verification confirmed eleven rendered text segments, source
  links, the fixed mapping boundary, no horizontal overflow, no console errors,
  and the original geometry profile below the experiment.
- Replaced the separate frontend experiment with cumulative-distance mapping:
  - restored `prototype/core-mobile-flow.html` exactly to commit `51d0293`;
  - DeepSeek now receives route name, anchors, total mileage, and target
    cumulative distance segments, but no raw GPX, coordinates, elevation,
    slope, or route shape;
  - route names, named waypoints, source mileage, total mileage, and activity
    descriptions may produce `approximate_target_segments`;
  - backend allowlists target segment IDs and keeps geometry evidence above
    text inference;
  - unknown risk remains unknown instead of being guessed.
- Real report `rpt_3202f314c17f4aeb` inferred that a 30+ km source route sharing
  麻田岭 and 东甸子梁 approximately covered `seg_01` through `seg_07`. The
  source contained no terrain or difficulty facts, so its risk stayed unknown.
- Added a report presentation adapter after finding that all
  `insufficient_evidence` segments were rendered with the same neutral style.
  The adapter keeps route evidence, web-text risk, and deterministic terrain
  separate, then maps them into the backed-up UI's existing color vocabulary.
  The example now restores the emphasized decision panel, multi-level profile
  colors, and the 30-35 km focus without claiming the route is missing.

## Verification Conclusion
Confirmed root cause: DeepSeek completed its web-search tool sequence without
emitting a final message. The adapter treated the empty final text as fatal,
and the API failed the whole job instead of returning the already-computed
geometry report.

The secondary title defect was caused by selecting the first arbitrary GPX
`name` element. The parser now prioritizes `trk/name` or `rte/name`, then
`metadata/name`.

## Editorial Risk and Provider Follow-up

- Added a separate `editorial_risk` layer that can approximately map named
  places and source mileage to target 5 km segments, combine web context with
  deterministic terrain and endurance metrics, and return four 0-10 scores.
- Kept `route_status`, matched-track count, coverage, continuous passage, and
  page-verification state independent from editorial inference. Missing
  geometry evidence is described as uncertainty, not proof that no route
  exists.
- Calibrated road-condition scoring so regional route clues without a target
  geometry loop normally score 6-8. Scores above 8 require stronger evidence
  such as closures, repeated termination, or broken connections.
- Added the Doubao Seed 2.1 Pro provider through the Volcengine Ark Responses
  API. Live authentication and structured-output requests both pass.
- A live run showed that enabled deep thinking consumed the structured-output
  budget and produced truncated JSON after more than 200 seconds. Low-reasoning
  classification calls now disable Doubao thinking, while search calls retain
  it. The provider timeout is 300 seconds and raw socket timeouts are normalized
  into readable provider errors.
- The corrected live Doubao run returned all 10 segments in about 57 seconds:
  road condition 7.3, terrain 8.4, endurance 8.3, and overall risk 8.1. It
  preserved the independent conclusion that target-line geometry evidence was
  still insufficient.
- Added a versioned 30-day evidence-search cache and canonical candidate
  merging. Sparse searches trigger one supplement pass, and invalid supplement
  JSON no longer discards valid first-pass candidates.
- Changed route-file admission order so an explicit public GPX/KML URL can be
  downloaded and geometry-matched even when its surrounding web page cannot be
  text-verified. The two verification states remain separately reported.
- Real DeepSeek calibration produced road condition 7.0, terrain 8.5,
  endurance 8.5, and overall risk 8.3, close to the reference editorial report
  while preserving the zero-admitted-track evidence result.
- The backed-up phone layout remains unchanged apart from the Doubao model
  option. Browser verification at 393 x 852 retained the 184 px profile,
  focused 30-35 km, and showed no horizontal overflow.
- Regression suite passed: 55/55 tests.

## Structured Place-to-Mileage Mapping

- Split editorial inference into two model stages:
  - extract ordered place nodes and map each source to one approximate,
    contiguous target-mileage interval;
  - score risk from the validated per-segment ledger without seeing raw page
    text or remapping place names.
- Added backend allowlists for source URLs and segment IDs, canonical
  source-level deduplication, mismatch and brand-only rejection, and one
  explicit ledger row for every target segment.
- Added a continuity guard after a live model mapped one source to disjoint
  segments 01-02 and 06-08. A source can now support only one continuous target
  interval; when the interval includes the route start, only its continuous
  prefix survives.
- Added deterministic score calibration while preserving `model_scores`:
  road condition derives from ledger strength and geometry-evidence state;
  terrain derives from P95, maximum grade, and continuous steep distance;
  endurance derives from distance and cumulative ascent/descent.
- Live end-to-end Doubao job `job_937099cb82a848ed` produced:
  - 0-20 km `core_route`;
  - 20-35 km `peripheral`;
  - 35-47.8 km `weak`;
  - no admitted geometry tracks in any segment.
- The calibrated reference result is road condition 7.5, terrain 8.5,
  endurance 8.5, and overall 8.2. The coupled critical segments are 30-35 km
  and 40-45 km; 35-40 km remains high rather than critical.
- Regression suite passed: 62/62 tests. Browser verification retained a
  393 x 852 phone, 184 px profile, 64.5 px decision panel, 30-35 km initial
  focus, no horizontal overflow, and no console errors.

## Evidence Count Accuracy

- Search candidates and webpage clues now use canonical source URL identity.
  Different AI-generated entity IDs, fragments, trailing slashes, and tracking
  parameters cannot make one public page count more than once.
- `candidate_observation_count` preserves repeated search/cache observations;
  `candidate_count` and webpage clue counts represent distinct pages.
- Replaying report `rpt_f9821bc526044d4d` changed the misleading 9-page count
  to 9 observations and 5 distinct evidence pages.
- Fresh Doubao job `job_65b25db9d15c4295` completed with 5 observations,
  4 distinct pages, 1 verified webpage clue, 3 search-only clues, and 0
  admitted route files. The phone report displayed those exact counts.
- Regression suite passed: 66/66 tests.

## Track Platform Research

- Two Steps currently returns HTTP 468 with a Chaitin browser challenge before
  public track details load. The official app supports user-driven GPX/KML
  export, but no stable documented server API was found. An authenticated
  scraper is therefore not added to the production pipeline.
- Six Feet historically exposed public coordinate JSON at
  `/trip/{id}/trackjson/`, and current app instructions describe GPX export.
  During verification, its website, search, trip, and JSON endpoints all
  returned HTTP 504, so availability and current schema could not be validated.
- The reference GPT Markdown contains seven Two Steps route pages and three
  activity sources. The latest live report has only four to five distinct
  pages and no Two Steps track detail page, so it still lacks the reference
  report's direct core/peripheral route coverage.
- The current place mapper can overextend a 19 km source across roughly 45 km
  of the target and can assign place nodes broad ranges instead of positions.
  This remains a separate mapping-span defect; evidence count correction does
  not disguise or compensate for it.

## Evidence Integrity Gates

- The mapping-span defect is fixed by deterministic source-distance caps.
  The 19 km and 8.5 km reference sources now cover at most five and three
  5 km segments respectively.
- Unknown-distance sources are weak/low and cover at most two adjacent
  segments. Editorial place nodes are position hints only and no longer
  inflate the segment ledger.
- `core_route` requires two distinct medium/high-confidence core sources.
  Low-confidence core labels contribute at most weak evidence.
- Risk calibration now preserves model wording under `model_conclusion` and
  generates the displayed conclusion from the final calibrated levels.
- A publication gate rejects level mismatch, stale narrative labels,
  over-cap source coverage, missing ledger rows, and duplicate evidence URLs.
- Runtime selection performs a real create/write/delete probe and falls back
  away from an unwritable project `.runtime`. Upload write failures return a
  structured `RUNTIME_WRITE_FAILED` response.
- Fresh Doubao report `rpt_833fcbfb7a7f4d7d` passed all integrity checks,
  identified segments 07 and 09 as critical, retained zero admitted tracks,
  and kept all route statuses as `insufficient_evidence`.
- Full regression suite passed: 80/80 tests. Browser verification retained the
  184 px profile, selected segment 07, displayed six unique search results,
  had no horizontal overflow, and emitted no console errors.

## Doubao Medium Reasoning

- `DoubaoClient` now overrides the shared low-cost hint, so every search,
  supplemental search, web-text risk, place mapping, editorial risk, and JSON
  synthesis request keeps deep thinking enabled with medium effort.
- The live Ark Responses endpoint rejects the top-level
  `reasoning_effort` field with HTTP 400. Its accepted Responses API shape is
  `thinking.type=enabled` plus `reasoning.effort=medium`.
- A focused pipeline regression captured 10 request payloads across all
  inference and synthesis paths. None disabled thinking or used a non-medium
  effort.
- Live Ark responses echoed enabled thinking and medium effort for initial
  search, supplemental search, and editorial risk.
- Fresh end-to-end job `job_0e1ebd5f473d4427` produced report
  `rpt_fed915f0c83d41ba` with `integrity.status=passed`, 6 observations,
  3 unique webpages, 0 admitted tracks, and critical segments 07 and 09.
  Every route segment remained `insufficient_evidence`.
- Full backend regression passed: 81/81 tests.

## Average Absolute Grade

- Added `grade_abs_mean_percent`, calculated as the arithmetic mean of the
  absolute centered-window 100 m grade samples used by the existing terrain
  pipeline.
- The phone report now displays `平均坡度`; it no longer binds or labels
  `max_slope_percent`.
- Editorial prompts omit `max_slope_percent`. Deterministic terrain
  calibration now uses average grade, P95 grade, and continuous steep
  distance.
- `max_slope_percent` remains serialized only for compatibility with stored
  reports and is not used for scoring or user-facing copy.
- The reference route average is 10.3%; its segment means range from 5.6% to
  14.7%. The integrity-gated historical example still identifies segments 07
  and 09 as critical.
- Live DeepSeek report `rpt_7cb40fdc88664dec` passed integrity checks with
  route mean 5.6% and segment means 5.7% and 5.4%. Its displayed summaries
  contain average grade and P95 only.
- Full backend regression passed: 84/84 tests.
