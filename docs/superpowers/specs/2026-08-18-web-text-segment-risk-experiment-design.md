# Web Text Segment Risk Experiment

Date: 2026-08-18

## Goal

Add an experimental DeepSeek analysis to the HTML prototype that classifies
risk segments using only public web-page text or search-returned excerpts.

This analysis is independent from target-route geometry and track evidence.
It must not change the formal 5 km segment status.

## Input

The backend uses sources in this order:

1. Actual page body with a matched excerpt.
2. Search-returned excerpt when the page body cannot be verified.

Each model input includes its verification status. The model receives no target
GPX, coordinates, elevation, slope, geometry package, or 5 km segment data.
Full page bodies remain in memory and are not written into the report.

## Model

The public evidence search continues to use `deepseek-v4-pro`. The text-only
classification uses `deepseek-v4-flash` with low reasoning effort and no web
search tools.

The model may segment only by:

- named nodes explicitly present in a source;
- mileage ranges explicitly present in a source;
- a whole route described by one source.

It cannot combine different sources into a continuous route. The backend
forces every returned segment to `cannot_map_to_target_5km`, removes invented
source URLs, limits output size, and removes advice clauses.

## Report Contract

The report adds `web_text_risk`:

```json
{
  "status": "completed",
  "model": "deepseek-v4-flash",
  "scope": "web_text_only",
  "input_source_count": 8,
  "input_verified_source_count": 2,
  "input_search_excerpt_count": 6,
  "overall_level": "moderate",
  "overall_summary": "...",
  "segments": [],
  "conflicts": [],
  "limitations": []
}
```

Failure or absence of sources produces `not_available` or `failed`. It does not
fail the route analysis job.

## Prototype

The report page shows an unframed `AI 网页文本分段` section between the formal
route conclusion and geometry profile. It displays:

- the model and source-type counts;
- the text-only overall level;
- source-defined segments and factual basis;
- source links;
- the fixed boundary `无法对应目标 5 km 段`.

The geometry profile and formal track-evidence drawer remain unchanged.

## Verification

- Unit tests cover source filtering, no-GPX model input, low-reasoning model
  configuration, URL allowlisting, forced no-5km mapping, and advice removal.
- A real upload must complete even when pages are blocked.
- Mobile verification uses a 393 x 852 viewport and checks overflow, segment
  rendering, source links, and continued geometry-profile presence.
