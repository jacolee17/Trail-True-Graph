# Editorial Risk and Doubao Provider

Date: 2026-09-07

## Goal

Add a controlled editorial risk layer modeled on the reference Markdown while
keeping route traversal evidence independent. Add Doubao Seed 2.1 Pro as a
selectable provider and fix evidence-search stability and route-file admission.

## Report Boundaries

The report has two independent conclusions:

1. `editorial_risk` is the primary user-facing risk conclusion. The model may
   map named web routes to target 5 km segments, combine web route context with
   deterministic terrain and endurance facts, and return road-condition,
   terrain, endurance, and overall scores from 0 to 10.
2. `route_status` remains geometry-owned. AI scores never alter track counts,
   coverage, continuous traversal, or route-file evidence.

Every editorial score includes cited input facts, source URLs, a mapping basis,
and an explicit `editorial_inference` method. Missing route evidence may raise
road-condition uncertainty, but may not be stated as proof that no path exists.

The model receives normalized route totals and per-segment terrain statistics.
It never receives the original GPX document or full coordinate geometry.

## Providers

Both providers implement the same search and editorial-risk interface:

- DeepSeek: existing Responses API and web search.
- Doubao Seed 2.1 Pro: Volcengine Ark Responses API at
  `https://ark.cn-beijing.volces.com/api/v3/responses`, model
  `doubao-seed-2-1-pro-260628`, configured by `ARK_API_KEY`,
  `ARK_API_URL`, and `DOUBAO_MODEL`.

The request model selected by the client is persisted on the job. Unsupported
or unconfigured models fail with a clear warning and preserve geometry output.

## Search Stability

Search results are cached by provider, model, normalized route name, anchors,
and prompt version. A fresh successful cache entry is merged with new results,
not blindly replaced. Candidate identity uses normalized canonical URL plus a
provider track ID when available.

Sparse results trigger a focused second search. The merged candidate set is
stable-sorted and capped only after deduplication.

## Route Files

An explicit public GPX/KML `route_file_url` is downloaded and parsed before
page-body excerpt admission. Page verification and route-file verification are
separate facts. A blocked or mismatched source page cannot prevent a directly
addressed public route file from entering deterministic geometry matching.

## Frontend

The existing backed-up layout stays intact.

- Add `doubao-seed-2.1-pro` to the model selector.
- The decision panel shows the editorial overall score and conclusion.
- The evidence entry continues to show matched tracks, verified pages, and
  pending search results.
- Segment cards show editorial segment risk while retaining route evidence in
  the evidence drawer.

## Verification

- Provider selection and Ark request contract tests.
- Editorial schema, score bounds, citation allowlisting, and route-status
  immutability tests.
- Search-cache merge and sparse-result retry tests.
- Route-file download despite failed page verification test.
- Existing backend suite and 393 x 852 browser regression.
