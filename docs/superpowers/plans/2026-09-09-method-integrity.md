# Analysis Method Integrity Implementation Plan

> **For agentic workers:** Execute this approved plan inline, task by task.

**Goal:** Repair all reviewed correctness failures without changing phone layout.

**Architecture:** Keep deterministic geometry and evidence separate from editorial
assessments. Enforce source quality and completeness at module boundaries and
version delivery so old results cannot bypass current checks.

**Tech Stack:** Python standard library, unittest, HTML/JavaScript.

### 1. Reproduce
- [x] Add `tests/test_method_integrity.py` covering disconnected coverage,
  verified/blocked clues, KML waypoints/components, missing elevation, closed
  core routes, admitted geometry, downhill coupling, weak regional sources,
  anchor clipping, failed mapping, incomplete output and migration/idempotence.
- [x] Run `python3 -m unittest tests.test_method_integrity` and confirm failures.

### 2. Geometry and Evidence
- [x] Update `server/similarity_engine.py` continuous identity counting.
- [x] Update `server/route_engine.py` KML parsing, valid elevation runs and
  `elevation_coverage_ratio`.
- [x] Update `server/deepseek_client.py` clue states and completeness validation.

### 3. Mapping and Risk
- [x] Update `server/place_node_mapper.py` source quality and anchored clipping.
- [x] Update `server/editorial_scoring.py` unknown state, road precedence,
  downhill coupling, immutable raw snapshot and repeat-safe explanations.
- [x] Update `server/app.py` library ordering and failed-mapping bypass.
- [x] Update `server/report_semantics.py` pending/unknown presentation.

### 4. Validation and Delivery
- [x] Update `server/report_integrity.py` segment bijection, axis enums,
  counts and version fields.
- [x] Update `server/app.py` legacy delivery migration without fabricated means.
- [x] Run all backend tests, compile Python and check diff; browser JavaScript
  executed without errors (Node standalone syntax check unavailable).
- [x] Verify reference geometry, API delivery and phone report; record results
  and residual limitations in `docs/method-integrity-verification.md`.
