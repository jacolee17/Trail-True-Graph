# Analysis Method Integrity

Approved scope: all eleven findings from the 2026-09-09 review, in priority order,
plus separating mapping failures from evidence absence. No visual redesign.

- Continuous traversal uses continuous coverage, never total disconnected coverage.
- Negative route evidence and admitted geometry precede editorial corridor classes.
  Library facts enter the report before editorial inference.
- Web clues use one status vocabulary in production, migration and validation.
- KML points are waypoints, not route vertices. Each line/track is a component.
- Missing elevations split valid sampling runs. Coverage is explicit; unknown
  terrain cannot be represented as low risk.
- Completed editorial output contains exactly one assessment per target segment.
- Regional references remain weak. Verification status survives normalization;
  unverified or truncated mappings cannot become high-confidence core evidence.
- Source clipping respects known shared waypoint anchors. Ambiguous locations
  are downgraded; impossible anchor spans remain unmapped.
- Road uncertainty plus severe terrain can trigger critical risk on descents as
  well as climbs. Mean absolute grade remains the display metric; percentile and
  sustained-steep evidence prevent dilution.
- Preserve an immutable model snapshot and make calibration idempotent. Keep
  source-grounded rationale instead of replacing every explanation with a template.
- Version geometry, calibration, mapping and delivery checks. Old passed reports
  are not automatically current. Without original geometry, expose missing mean
  as null and mark legacy assessments as requiring reanalysis.
- Mapping failure retains geometry but does not produce normal scored risk.

Validation uses synthetic missing-data, disconnected, reverse-direction,
anchored-mapping, malformed-output and migration cases, followed by the entire
backend suite and the reference GPX. Matching GPT's exact score is not a test.
