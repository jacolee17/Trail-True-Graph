# Browser Web Validation and Route File Evidence

Date: 2026-08-18

## Goal

Add two evidence paths without weakening the existing evidence rules:

1. Validate public web clues by reading the actual page body, using direct HTTP
   first and a rendered browser only when needed.
2. Discover public route files from validated pages, download them, and let the
   existing geometry engine decide which 200m and 5km segments they support.

Web text remains route-level or place-level context. Only downloaded geometry
may create segment evidence.

## Architecture

### Page extraction

Create a focused page extraction module with one result contract:

```json
{
  "status": "verified|unverified|blocked",
  "method": "direct_http|browser_rendered|search_result_only",
  "retrieved_at": "ISO-8601",
  "requested_url": "https://...",
  "final_url": "https://...",
  "title": "...",
  "text": "...",
  "content_hash": "sha256:...",
  "excerpt_matched": true,
  "route_file_urls": ["https://.../route.gpx"],
  "snapshot_path": null,
  "block_reason": null
}
```

The extractor runs in this order:

1. Reject non-public URLs with the existing SSRF policy.
2. Fetch by direct HTTP.
3. Parse title, canonical URL, visible text, metadata, and route-file links.
4. If the response is blocked, contains challenge/login text, has too little
   useful body text, or does not contain the claimed excerpt, run the browser
   adapter.
5. The browser adapter reads rendered public DOM text and public links. It does
   not click login controls, solve CAPTCHA, answer WAF challenges, or import
   user browser credentials.
6. Hash the normalized extracted text. Snapshot files are optional and remain
   under the runtime audit directory.

The browser adapter is replaceable. The first implementation uses a local
headless browser command when available and degrades to `search_result_only`
when unavailable. Browser failure never fails route geometry analysis.

### Evidence admission

`merge_ai_result` receives a page extractor rather than separately fetching
the same page for excerpt validation and route-file discovery.

Candidate states:

| State | Meaning | Segment assignment |
| --- | --- | --- |
| `verified_web_clue` | Actual page body contains the claimed excerpt | Never |
| `search_result_only` | Search returned a candidate, but page body was not verified | Never |
| `blocked_web_clue` | Public page hit login, CAPTCHA, WAF, or access control | Never |
| `track_evidence` | A public route file was parsed and geometrically matched | Geometry engine only |

Missing date prevents a downloaded track from contributing to recency counts,
but the web page remains a verified clue. A route file with no geometric
overlap remains a verified web clue with `geometry_no_overlap`.

Canonical identity is:

```text
provider + canonical/final URL + provider route/track ID when available
```

The model-generated `entity_id` remains audit metadata, not the sole identity.

### Route-file discovery and download

Extract route candidates from:

- rendered and source links ending in GPX, KML, KMZ, or GeoJSON;
- download attributes and common JSON fields;
- public network/resource URLs exposed by the rendered page.

The first release admits GPX and KML into the current parser. KMZ and GeoJSON
are recorded as discovered but unsupported until their deterministic parsers
exist. Encoded polylines and provider IDs are recorded as metadata and do not
become evidence without decoded coordinates.

Downloaded files keep the current safeguards:

- public-address validation across redirects;
- response-size limit;
- deterministic format validation;
- SHA-256 deduplication in the private track library;
- no raw target GPX sent to the model;
- no matching across separate tracks or `trkseg` components.

Every parsed candidate is matched against all 200m search units. The existing
similarity engine aggregates those results into the 5km display segments.

## API and UI

Add these summary counts:

```json
{
  "verified_web_clue_count": 4,
  "search_result_only_count": 4,
  "blocked_web_clue_count": 0,
  "discovered_route_file_count": 1,
  "admitted_count": 0
}
```

Each clue includes `web_validation` and `route_file_discovery`. The phone report
shows separate factual counts:

```text
4 条已核验网页旁证
4 条待核实搜索结果
0 条可逐段比对轨迹
```

The evidence drawer states the extraction method, verification time, and
whether a downloadable track was found. It does not imply that a web clue
proves any 5km segment.

Live logs add:

- direct page fetch started/completed;
- browser fallback started/completed;
- excerpt match result;
- route-file links discovered;
- route-file download/parse result;
- geometry match result.

Logs and snapshots use the existing redaction and size limits.

## Failure Handling

- Direct HTTP failure starts browser fallback.
- Browser unavailable or timed out produces `search_result_only`.
- Login, CAPTCHA, challenge, or access control produces `blocked_web_clue`.
- Route-file download or parse failure preserves the verified web clue.
- Geometry mismatch preserves the verified web clue and creates no segment
  evidence.
- Any page-extraction failure is isolated per candidate.

## Tests

Backend tests cover:

1. Direct HTTP success does not start a browser.
2. Dynamic or incomplete HTTP content starts browser fallback.
3. Rendered body excerpt match creates `verified_web_clue`.
4. Search text alone never upgrades a clue.
5. Login, CAPTCHA, and WAF pages are not bypassed.
6. API keys and raw target GPX are absent from logs and snapshots.
7. Web clues never receive a `segment_id`.
8. A discovered GPX/KML enters deterministic geometry matching.
9. A page without a route file remains web-only evidence.
10. Summary counts and phone copy separate all evidence levels.

Regression runs include the existing 33 backend tests, the real GPX analysis,
and an iPhone 14 Pro browser check for overflow and evidence-drawer scrolling.
