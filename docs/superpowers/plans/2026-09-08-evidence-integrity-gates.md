# Evidence Integrity Gates Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Enforce deterministic evidence-span, ledger-quality, narrative, publication, and runtime-write invariants.

**Architecture:** Extend `place_node_mapper.py` with deterministic coverage and node gates. Extend `editorial_scoring.py` with calibrated narrative generation. Add a focused `report_integrity.py` publication validator and `runtime_paths.py` writable-root resolver, then wire both into `app.py`.

**Tech Stack:** Python 3 standard library, existing Responses API adapters, `unittest`, JSON report protocol.

---

### Task 1: Source and Node Coverage Gates

**Files:**
- Modify: `server/place_node_mapper.py`
- Test: `tests/test_backend.py`

- [ ] Add tests proving 19 km maps to at most five 5 km segments, 8.5 km maps to at most three, unknown distance is weak/low and at most two, and broad nodes retain at most two source-supported adjacent segments.
- [ ] Run `python3 -m unittest tests.test_backend.PlaceNodeMappingTests` and confirm failures.
- [ ] Implement `coverage_cap_km`, `model_target_segment_ids`, deterministic truncation, unknown-distance downgrade, and node-position filtering.
- [ ] Add `qualifying_core_route_count` and require two medium/high core sources for `core_route`.
- [ ] Run focused tests and confirm all pass.

### Task 2: Calibrated Narrative and Integrity Validator

**Files:**
- Modify: `server/editorial_scoring.py`
- Create: `server/report_integrity.py`
- Test: `tests/test_backend.py`

- [ ] Add tests for all four final labels, preservation of `model_conclusion`, and critical wording after a high-to-critical calibration.
- [ ] Add validator tests for level mismatch, missing ledger rows, over-cap coverage, duplicate canonical URLs, and a valid report.
- [ ] Run focused tests and confirm failures.
- [ ] Generate final conclusions from accepted ledger strength and calibrated levels.
- [ ] Implement `validate_report_integrity(report)` returning `status` and structured violations.
- [ ] Run focused tests and confirm all pass.

### Task 3: Runtime Fallback and Structured Upload Failure

**Files:**
- Create: `server/runtime_paths.py`
- Modify: `server/app.py`
- Test: `tests/test_backend.py`

- [ ] Add tests for explicit runtime, writable project runtime, user-state fallback, temporary fallback, and write-probe cleanup.
- [ ] Add handler test proving upload write failure returns JSON 500 rather than closing the socket.
- [ ] Run focused tests and confirm failures.
- [ ] Resolve runtime before cache/library initialization and expose it in `/api/health`.
- [ ] Wrap upload persistence in structured error handling.
- [ ] Run focused tests and confirm all pass.

### Task 4: Publication Gate and Reference Regression

**Files:**
- Modify: `server/app.py`
- Modify: `server/examples/example.json`
- Modify: `debug-gpx-result-missing.md`
- Test: `tests/test_backend.py`

- [ ] Add pipeline test proving invalid reports are not written and valid reports include `integrity.status=passed`.
- [ ] Add reference assertions: no short source covers 40-45 km, 20-35 km is not core, segments 07 and 09 are critical, every conclusion matches its level, and route status remains unchanged.
- [ ] Run focused tests and confirm failures.
- [ ] Validate immediately before report persistence and fail the task on violations.
- [ ] Rebuild the example from corrected deterministic fixtures.
- [ ] Run full backend, compile, JSON, diff, real Doubao, and browser checks.

### Task 5: Debug Proof and Repository Recovery

**Files:**
- Modify: `debug-evidence-mapping-drift.md`
- Remove after user confirmation: debugger instrumentation and session artifacts

- [ ] Clear the debug log and run the same reproduction with `TRAIL_DEBUG_RUN_ID=post-fix`.
- [ ] Compare source spans, node ranges, narratives, URL identity, and runtime path logs.
- [ ] Attempt safe removal of the blocking `com.apple.macl` attribute from the project root only after confirming it is the access-control cause; do not change source files or user data.
- [ ] Verify project root, `.git`, and `.runtime` create/write/delete probes.
- [ ] Commit all pending source, tests, specs, plans, and docs while excluding `.dbg/`.
- [ ] Keep instrumentation and debug records until the user confirms the fix.
