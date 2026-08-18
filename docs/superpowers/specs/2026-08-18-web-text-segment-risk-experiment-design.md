# Web Text Segment Risk Experiment

Date: 2026-08-18

## Goal

Add an experimental DeepSeek analysis that classifies target cumulative
distance segments using public web-page text or search-returned excerpts.

The inference compares route names, named waypoints, total mileage, source
mileage ranges, and activity descriptions. It never becomes formal track
geometry evidence.

## Input

The backend uses sources in this order:

1. Actual page body with a matched excerpt.
2. Search-returned excerpt when the page body cannot be verified.

Each model input includes its verification status. The backend also sends:

- target route name;
- geographic anchors extracted from the route name;
- target total mileage;
- target cumulative distance segments such as 0-5 and 5-10 km.

The model receives no raw GPX, coordinates, elevation, slope, or target route
shape. Full page bodies remain in memory and are not written into the report.

## Model

The public evidence search continues to use `deepseek-v4-pro`. The text-only
classification uses `deepseek-v4-flash` with low reasoning effort and no web
search tools.

The model first segments each source by:

- named nodes explicitly present in a source;
- mileage ranges explicitly present in a source;
- a whole route described by one source.

It then returns zero or more existing target `segment_id` values with a written
mapping basis. It cannot combine different sources into a continuous route.
The backend removes invented segment IDs and source URLs, limits output size,
and removes advice clauses.

## Report Contract

The report adds `web_text_risk`:

```json
{
  "status": "completed",
  "model": "deepseek-v4-flash",
  "scope": "web_text_to_cumulative_segments",
  "input_source_count": 8,
  "input_verified_source_count": 2,
  "input_search_excerpt_count": 6,
  "overall_level": "moderate",
  "overall_summary": "...",
  "segments": [
    {
      "mapping_status": "approximate_target_segments",
      "target_segment_ids": ["seg_03", "seg_04"],
      "mapping_basis": "..."
    }
  ],
  "conflicts": [],
  "limitations": []
}
```

Failure or absence of sources produces `not_available` or `failed`. It does not
fail the route analysis job.

Mapped target segments receive a `text_inference` object. Formal
`route_status` remains unchanged. Track geometry always takes precedence.

## Prototype

The frontend is restored exactly to commit `51d0293`. No new panel, control,
or style is added. Existing segment conclusions may show `网页文本推断：中等风险`
or `网页文本推断：较高风险`. Their summaries state that the mapping is
approximate and is not track geometry overlap.

The report adds a presentation adapter for the existing backed-up UI:

- track traversal and geometry overlap keep their established visual states;
- web-text risk may raise visual emphasis without changing route evidence;
- high deterministic terrain uses the existing terrain emphasis color;
- ordinary terrain with insufficient information stays neutral.

The adapter supplies `segment.presentation.priority`,
`segment.presentation.level`, and `overall.presentation_priority`. The
frontend reads these fields through the existing color palette and layout.

## Verification

- Unit tests cover source filtering, no-GPX model input, low-reasoning model
  configuration, URL and segment allowlisting, geometry-evidence precedence,
  and advice removal.
- A real upload must complete even when pages are blocked.
- Git comparison must show no frontend difference from `51d0293`.
- Mobile verification uses the unchanged frontend at 393 x 852.
