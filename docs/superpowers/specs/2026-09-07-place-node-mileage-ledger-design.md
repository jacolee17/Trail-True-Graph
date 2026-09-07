# Place Node to Mileage Evidence Ledger

Date: 2026-09-07

## Goal

Add a structured editorial stage between web evidence collection and risk
inference:

```text
web route evidence
-> named-node extraction and target-mileage mapping
-> deterministic per-segment evidence ledger
-> editorial risk inference
```

The risk model must consume this ledger and must not independently remap place
names to target segments.

## Boundaries

This feature does not claim exact geographic placement unless coordinates are
available. Every node placement records one of these methods:

1. `route_waypoint_projection`: a named GPX/KML waypoint is projected onto the
   uploaded route geometry.
2. `matched_track_projection`: a named point from an admitted downloaded track
   is projected onto the uploaded route geometry.
3. `editorial_approximation`: web route names, ordered nodes, source mileage,
   and target route metadata support an approximate target segment range.
4. `unmapped`: the available evidence cannot support a target mileage range.

Only the first two methods are geometric. Editorial approximation must retain
its confidence and source URLs and cannot alter `route_status`,
`route_existence`, matched-track counts, or coverage.

## Report Protocol

Add a top-level `place_node_mapping` object:

```json
{
  "status": "completed",
  "method": "structured_editorial_mapping",
  "provider": "doubao",
  "model": "doubao-seed-2-1-pro-260628",
  "nodes": [
    {
      "name": "东甸子梁",
      "aliases": [],
      "target_km_min": 5.0,
      "target_km_max": 15.0,
      "target_segment_ids": ["seg_02", "seg_03"],
      "placement_method": "editorial_approximation",
      "confidence": "medium",
      "basis": "目标路线名称以麻田岭到东甸子梁为前段，相关来源路线为13至20公里。",
      "source_urls": []
    }
  ],
  "source_routes": [
    {
      "label": "麻田岭—东甸子梁—草沟堡",
      "ordered_nodes": ["麻田岭", "东甸子梁", "草沟堡"],
      "distance_km": 15.87,
      "activity_date": "2023-06-24",
      "evidence_kind": "route_page",
      "target_segment_ids": ["seg_01", "seg_02", "seg_03"],
      "mapping_confidence": "medium",
      "facts": [],
      "source_urls": []
    }
  ],
  "segment_ledger": [
    {
      "segment_id": "seg_01",
      "evidence_strength": "core_route",
      "mapping_confidence": "medium",
      "supporting_route_count": 3,
      "latest_activity_date": "2025-06-22",
      "support_types": ["route_page", "activity_page"],
      "node_names": ["麻田岭", "东甸子梁"],
      "facts": [],
      "source_urls": []
    }
  ],
  "conflicts": [],
  "limitations": []
}
```

Allowed evidence strengths:

- `core_route`: repeated sources cover the same core node chain.
- `peripheral`: one or more sources support an outer or connecting corridor.
- `weak`: only a broad regional, brand, or partial-name relationship exists.
- `none`: no mapped source supports the segment.

The backend recomputes `supporting_route_count`, dates, URLs, node names, and
segment membership from normalized source-route mappings. The model may
classify mapping confidence and evidence kind, but cannot supply arbitrary
segment IDs or URLs outside the request allowlists.

## Mapping Stage

The mapping model receives:

- route name, total distance, and ordered route-name anchors;
- target 5 km segment IDs and boundaries;
- normalized source title, URL, date, excerpt, and verification status;
- exact waypoint projections when present.

It does not receive the original GPX XML or the full coordinate sequence.

The model performs only editorial organization:

1. Extract ordered place nodes stated in each source.
2. Separate direct route pages, activity pages, regional references, and
   irrelevant brand-only matches.
3. Map each source to zero or more target segments using route order, shared
   nodes, and source mileage.
4. State the mapping basis and confidence.

It does not score terrain, endurance, road condition, or overall risk.

## Deterministic Ledger

The backend validates all model output:

- only input URLs and target segment IDs survive;
- duplicate source URLs count once;
- brand-only or explicitly mismatched routes cannot support a segment;
- `core_route` requires at least two independent mapped sources;
- one mapped source produces at most `peripheral`;
- unassigned sources do not enter segment evidence;
- `route_status` and geometry fields remain untouched.

Each target segment receives exactly one ledger row, including `none` rows.
This makes missing evidence explicit without translating it to “no path.”

## Editorial Risk Stage

The risk model receives:

- deterministic route totals and terrain metrics;
- the validated `segment_ledger`;
- normalized source-route facts for citation.

It no longer receives raw page text for remapping. For every segment it
returns separate:

- `road_condition_level`;
- `terrain_level`;
- `endurance_level`;
- `overall_level`;
- conclusion, rationale, factual basis, and citations.

The backend validates that road-condition wording follows ledger semantics:

- `core_route`: route uncertainty cannot be `high` without explicit negative
  evidence.
- `peripheral`: usually `moderate`; may be `high` where continuity is missing.
- `weak` or `none`: uncertainty may be `high`, but may not be called a proven
  closure or absent path.

Overall risk may still become `critical` when high route uncertainty overlaps
high terrain or late-stage endurance load.

## Failure Handling

If mapping inference fails, geometry analysis and route-file evidence remain
available. The report records `place_node_mapping.status = failed`, and
editorial risk either uses a ledger containing `none` rows with an explicit
limitation or remains unavailable. It must not fall back to free-form remapping.

## Verification

- Node and URL allowlist tests.
- Deterministic ledger aggregation and deduplication tests.
- Brand-only mismatch rejection tests.
- Evidence-strength threshold tests.
- Risk prompt test proving raw page text is absent and ledger data is present.
- Route-status immutability tests.
- Reference-route regression checking:
  - 0-15 km has stronger support than 25-35 km;
  - 30-35 km and 40-45 km remain the top coupled-risk segments;
  - 35-40 km and 45-47.8 km preserve peripheral support;
  - no segment is called a proven missing path.
- Full backend and browser regression with unchanged frontend dimensions.
