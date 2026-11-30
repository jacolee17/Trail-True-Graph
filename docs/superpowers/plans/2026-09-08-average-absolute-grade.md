# Average Absolute Grade Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace maximum-grade presentation and risk coupling with average absolute 100 m window grade.

**Architecture:** Geometry emits `grade_abs_mean_percent` beside percentile and continuous-steep metrics. Risk calibration and report semantics consume mean, P95, and continuous spans; `max_slope_percent` remains serialized only for old-report compatibility. The phone report renders the mean field and never labels an extreme value as average.

**Tech Stack:** Python 3, deterministic GPX/KML geometry analysis, vanilla HTML/JavaScript, `unittest`.

---

### Task 1: Geometry Metric

**Files:**
- Modify: `server/route_engine.py`
- Modify: `tests/test_backend.py`

- [x] Add a failing route-engine assertion for `grade_abs_mean_percent`.
- [x] Compute the arithmetic mean of absolute centered-window grades selected for each route or display segment.
- [x] Keep `max_slope_percent` in the payload for backward compatibility.
- [x] Run the focused route-engine tests.

### Task 2: Risk and Semantics

**Files:**
- Modify: `server/editorial_scoring.py`
- Modify: `server/report_semantics.py`
- Modify: `server/deepseek_client.py`
- Modify: `tests/test_backend.py`

- [x] Replace maximum-grade score terms and thresholds with average grade, P95, and continuous steep distance.
- [x] Replace maximum-grade facts and terrain ranking tie-breakers with average grade.
- [x] Ensure the editorial prompt contains `grade_abs_mean_percent` and no longer instructs the model to use maximum grade.
- [x] Add regression tests proving maximum grade alone cannot raise risk.

### Task 3: Phone Report

**Files:**
- Modify: `prototype/core-mobile-flow.html`
- Modify: `tests/test_backend.py`

- [x] Rename the metric to `平均坡度`.
- [x] Bind it to `segment.terrain.grade_abs_mean_percent`.
- [x] Rename JavaScript state and element identifiers from max slope to average grade.
- [x] Verify no user-facing `最大坡度` remains.

### Task 4: Verification

**Files:**
- Modify: `debug-gpx-result-missing.md`

- [x] Run the complete backend suite and compile checks.
- [x] Run `git diff --check`.
- [x] Analyze the route fixture and verify mean grade is present per segment.
- [x] Record the metric definition and compatibility boundary.
