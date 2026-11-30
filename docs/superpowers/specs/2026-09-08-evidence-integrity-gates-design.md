# Evidence Integrity Gates

Date: 2026-09-08

## Goal

Prevent AI-produced place mappings, evidence counts, and narratives from
violating deterministic report facts.

The report pipeline must reject or downgrade unsupported inference before it
reaches risk scoring or the frontend.

## Root Causes

Runtime evidence confirmed four independent defects:

1. A source's published distance is stored but does not limit its mapped target
   span. A 19 km source survived normalization across about 45 km.
2. Editorial node ranges are treated like corridor coverage. `麻田岭` survived
   as a 0-47.8 km range and `东甸子梁` as a 20-47.8 km range.
3. Deterministic calibration changes risk levels without regenerating the
   corresponding conclusion, leaving `critical` segments described as merely
   “high.”
4. Runtime and Git writes can fail with `EPERM` even when Unix mode bits appear
   writable. The server assumes the project-local `.runtime` directory is
   usable and crashes during upload.

Canonical URL identity is already being fixed and must become a shared
cross-layer invariant.

## Source Coverage Gate

Every normalized source route receives a deterministic maximum coverage span.

For a source with `distance_km`:

```text
max_target_span_km = min(
    route_distance_km,
    distance_km + max(5 km, distance_km * 0.25)
)
```

The 25% allowance accounts for approximate source mileage and segment
boundaries. The absolute 5 km allowance permits one boundary segment.

The backend selects one continuous model-proposed run, then truncates it to the
maximum number of 5 km segments implied by `max_target_span_km`. If the run
starts at the target route origin, it keeps the prefix. Otherwise, it keeps
the continuous run centered on explicitly mapped shared nodes where possible,
or the earliest valid run when no deterministic center exists.

For a source without `distance_km`:

- `core` is downgraded to `weak`;
- it may support at most two adjacent target segments;
- it cannot contribute to `core_route`;
- its `mapping_confidence` is at most `low`.

`brand_only`, `mismatched`, and empty mappings continue to support no segment.

Every normalized source route records:

```json
{
  "model_target_segment_ids": ["seg_01", "seg_02", "seg_03"],
  "target_segment_ids": ["seg_01", "seg_02"],
  "coverage_cap_km": 15.0,
  "coverage_truncated": true
}
```

This preserves model output for audit while making the accepted coverage
explicit.

## Node Position Gate

Nodes and source routes have separate semantics:

- `nodes[]` describes possible point positions.
- `source_routes[]` describes corridor coverage.
- `segment_ledger[]` is derived only from normalized source routes.

Editorial nodes do not contribute route count, support type, facts, or
evidence strength.

Exact GPX/KML waypoint projections remain single-position anchors.

Editorial nodes:

- may cover at most two adjacent 5 km segments;
- are downgraded to `low` confidence when two segments are retained;
- retain only one source URL;
- cannot override an exact waypoint with the same normalized name;
- record the original model segment list for audit.

A node proposed across disjoint or wider ranges is reduced to the earliest
continuous two-segment run supported by one of its cited normalized source
routes. Without such support, it becomes `unmapped` and is excluded from the
accepted node list.

## Ledger Strength Gate

`core_route` requires:

- at least two distinct canonical source URLs;
- each source has `corridor_role = core`;
- each source has `mapping_confidence` of `medium` or `high`;
- each source's accepted target range includes the segment after the coverage
  gate.

One qualifying core source yields `peripheral`.

Low-confidence, unknown-distance, or regional sources yield at most `weak`.

The ledger records:

```json
{
  "qualifying_core_route_count": 2,
  "supporting_route_count": 3,
  "evidence_strength": "core_route"
}
```

This prevents quantity from hiding low mapping quality.

## Narrative Consistency Gate

Risk levels are calibrated deterministically. The user-facing conclusion is
also generated deterministically after calibration.

For each segment, the backend builds a concise conclusion from:

- accepted ledger strength;
- calibrated road-condition level;
- calibrated terrain level;
- calibrated endurance level;
- calibrated overall level.

Allowed final labels:

```text
low -> 低风险
moderate -> 中等风险
high -> 高风险
critical -> 最高风险
```

The conclusion cannot contain a lower or higher overall label than
`overall_level`. The original model conclusion is preserved as
`model_conclusion`.

The report validator rejects publication if:

- `risk_level != overall_level`;
- a level is outside the allowed enum;
- the final conclusion does not include the expected overall label;
- a segment is missing a ledger row;
- a source route exceeds its deterministic coverage cap;
- duplicate canonical evidence URLs survive.

Validation failures are recorded in:

```json
{
  "integrity": {
    "status": "failed",
    "violations": []
  }
}
```

The task fails before writing a report with invalid public semantics.

## Reference Route Regression

The reference fixture is not calibrated by copying the Markdown's scores or
segment labels. It supplies a fixed evidence mapping fixture representing the
same source facts.

Required structural assertions:

- sources of 8.5, 9, and 19 km cannot cover more than their capped spans;
- 0-15 km has stronger evidence than 20-35 km;
- 20-35 km contains no `core_route` rows;
- 40-45 km is not promoted by a short core-route source;
- 30-35 km and 40-45 km become the two highest coupled-risk segments when
  their ledger is weak/none and their terrain is critical;
- all final conclusions match calibrated levels;
- `route_status` and admitted geometry counts remain unchanged.

## Shared Evidence Identity

`canonical_source_url()` is the only webpage identity function.

All of these must use it:

- search cache merge;
- candidate admission;
- clue aggregation;
- validation-status sets;
- place-mapping source allowlist;
- report integrity validation.

`candidate_observation_count` remains the sum of raw observations.
All webpage evidence counts remain unique canonical URL counts.

## Runtime Directory Resilience

Server startup resolves its runtime root in this order:

1. explicit `TRAIL_RUNTIME`;
2. project-local `.runtime` when a create/write/delete probe succeeds;
3. user state directory:
   `~/Library/Application Support/Trail True Graph/runtime` on macOS;
4. system temporary directory as the final development fallback.

The probe runs before constructing cache and library objects. It creates and
deletes a random probe file and never relies only on permission bits.

Health output includes:

```json
{
  "runtime": {
    "path": "...",
    "source": "project|environment|user_state|temporary",
    "writable": true
  }
}
```

Upload failures return structured HTTP 500 JSON rather than closing the
connection.

Git metadata is not modified by application code. The repository's current
macOS access-control failure is reported separately. Recovery may remove the
project directory's `com.apple.macl` attribute only after verifying the
attribute is the blocking control and preserving user data.

## Verification

- Unit tests for mileage caps at segment boundaries.
- Unit tests for unknown-distance and low-confidence downgrades.
- Node-position tests proving broad ranges cannot survive.
- Ledger qualification tests using canonical URLs.
- Narrative consistency tests for every risk level.
- Integrity validator failure tests.
- Runtime fallback and structured upload-error tests.
- Existing route-status immutability tests.
- Pre-fix/post-fix debugger log comparison.
- Full backend, real Doubao, and 393 x 852 browser regression.
