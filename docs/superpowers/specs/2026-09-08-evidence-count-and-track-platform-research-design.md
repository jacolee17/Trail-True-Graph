# Evidence Count Accuracy and Track Platform Research

Date: 2026-09-08

## Scope

This change fixes evidence-count semantics. It does not add an authenticated
scraper or alter place-to-mileage mapping.

Research covers the current feasibility of obtaining route files from Two
Steps (`2bulu.com`) and Six Feet (`foooooot.com`) and records the remaining
differences from the reference GPT Markdown report.

## Evidence Identity

The report distinguishes three quantities:

1. `candidate_observation_count`: every candidate object returned by search,
   including duplicates across retries and cache generations.
2. `candidate_count`: distinct public evidence pages by canonical source URL.
3. `discovered_route_file_count`: distinct GPX/KML file URLs found on those
   pages.

`clue_count`, `verified_web_clue_count`, `search_result_only_count`, and
`blocked_web_clue_count` also count distinct canonical source URLs.

Track admission remains separate:

- `admitted_count` counts distinct downloaded route artifacts after parsing.
- Segment track counts continue to use admitted geometry evidence.
- A page and its downloaded GPX/KML are not counted as two webpage candidates.

## Canonical URL Rules

Canonicalization:

- lowercases scheme and host;
- removes fragments;
- removes a trailing slash except for the root path;
- sorts query parameters;
- drops common tracking parameters (`utm_*`, `from`, `spm`, `source`,
  `share_*`);
- retains identity-bearing parameters such as `id`, `trackId`, and page path
  tokens.

Search cache merging uses canonical source URL as its key. `entity_id` and
`track_id` remain metadata and cannot turn one page into multiple candidates.
When duplicate observations differ, the merged candidate keeps the richer
non-empty fields and the most explicit route-file URL.

## Pipeline Changes

`search_cache.merge_candidates()` normalizes all search and cached candidates
before `merge_ai_result()`.

`merge_ai_result()` independently applies the same canonical URL helper so
direct callers and legacy cached payloads cannot reintroduce duplicate counts.
Clue maps and web-validation status sets use canonical URL identity.

`similarity_engine` must not raise `candidate_count` from raw `clue_count`.
It may only ensure `candidate_count >= admitted_count`, because admitted route
files can exist when a legacy report lacks candidate metadata.

## Two Steps Research

Verified findings:

- Official and current third-party instructions show that the mobile app can
  export a selected route as GPX; older official instructions document KML
  export.
- Export requires an authenticated app session for personal or imported
  routes.
- Public web route URLs exist in both `track_detail.htm?trackId=...` and
  `/track/t-....htm` forms.
- Current automated access receives HTTP 468 and a Chaitin challenge before
  the route page or download controls load.
- No stable, documented public API was found. Unofficial API descriptions
  require signatures, cookies, or anti-bot behavior and are unsuitable for
  production integration.

Decision:

- Do not add a Two Steps server-side scraper.
- Support user-authorized manual GPX/KML export and upload through the existing
  importer.
- A future native/mobile integration may use user-mediated share/export, but
  must not store passwords, SMS codes, or copied session cookies.

## Six Feet Research

Verified findings:

- Public trip URLs use `/trip/{numeric_id}/`.
- Historical public pages exposed coordinate JSON at
  `/trip/{numeric_id}/trackjson/`.
- Current documentation shows the app can export another user's route as a GPX
  file.
- During this research, the website, trip pages, search pages, and
  `trackjson` endpoints all returned HTTP 504.

Decision:

- Do not add Six Feet to the production evidence pipeline while availability
  cannot be verified.
- Retain the documented endpoint as a research candidate only.
- Before future integration, require successful live checks for content type,
  coordinate schema, route ownership/visibility, rate limits, and terms.

## Reference Markdown Gap

The latest live report has five unique webpage sources and no Two Steps track
detail pages. The reference Markdown used:

- seven Two Steps route pages spanning core and peripheral corridors;
- three activity-level sources;
- explicit evidence such as “完整轨迹没有”;
- manual node-to-mileage editorial placement.

The remaining differences are structural:

1. A 19 km source is currently allowed to cover target segments 01–09
   (approximately 45 km).
2. The node `麻田岭` is mapped to 0–47.8 km and `东甸子梁` to 20–47.8 km,
   which are ranges rather than credible node locations.
3. The live ledger consequently marks 0–25 km `core_route` and 25–45 km
   `peripheral`; the Markdown transitions after 15 km and has unsupported
   zones at 20–35 km and 40–45 km.
4. The live report produces only segment 07 as `critical`; the Markdown also
   treats segment 09 as a top coupled-risk segment.
5. Deterministic level calibration can leave generated conclusion text stale,
   for example `overall_level=critical` with wording that says only “high.”

These issues require a separate mapping-span and narrative-consistency design.
They are documented here but deliberately excluded from the count fix.

## Tests

- Same URL with different entity IDs counts once.
- Trailing slash, fragment, and tracking-query variants count once.
- Distinct identity query parameters remain distinct.
- Observation count retains all raw candidate objects.
- Clue and web-status counts use canonical URL identity.
- Similarity-library application does not inflate candidate count from clues.
- Existing admitted-track and route-status tests remain unchanged.
