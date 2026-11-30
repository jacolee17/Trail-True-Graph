# Evidence Count Accuracy Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make every displayed webpage evidence count equal the number of distinct canonical source URLs while preserving raw search observation counts.

**Architecture:** `search_cache.py` owns canonical URL identity and candidate merging. `deepseek_client.py` reuses that identity when building clues and summary counts. `similarity_engine.py` preserves webpage counts while independently adding admitted geometry evidence.

**Tech Stack:** Python 3 standard library, `unittest`, existing JSON report protocol.

---

### Task 1: Canonical Candidate Identity

**Files:**
- Modify: `server/search_cache.py`
- Test: `tests/test_backend.py`

- [ ] **Step 1: Add failing canonicalization tests**

Test that these observations merge into one:

```python
[
    {"source_url": "HTTPS://Example.com/route/?utm_source=x#map",
     "entity_id": "old"},
    {"source_url": "https://example.com/route?from=share",
     "entity_id": "new"},
]
```

Also test that `?id=1` and `?id=2` remain separate.

- [ ] **Step 2: Run the focused tests**

```bash
python3 -m unittest tests.test_backend.EvidenceSearchCacheTests
```

Expected: duplicate URL variants remain separate before implementation.

- [ ] **Step 3: Export canonical URL and merge by URL**

Add:

```python
def canonical_source_url(value: str) -> str:
    ...
```

Normalize host/path/query, remove tracking parameters, and use only the
canonical source URL as `merge_candidates()` identity. Preserve richer fields.

- [ ] **Step 4: Run focused tests**

```bash
python3 -m unittest tests.test_backend.EvidenceSearchCacheTests
```

Expected: all cache tests pass.

### Task 2: Accurate Report Counts

**Files:**
- Modify: `server/deepseek_client.py`
- Modify: `server/similarity_engine.py`
- Test: `tests/test_backend.py`

- [ ] **Step 1: Add failing report tests**

Pass two candidate objects with the same URL and different entity IDs. Assert:

```python
self.assertEqual(summary["candidate_observation_count"], 2)
self.assertEqual(summary["candidate_count"], 1)
self.assertEqual(summary["clue_count"], 1)
self.assertEqual(summary["search_result_only_count"], 1)
```

Add tracking-query and trailing-slash variants. Add a similarity test proving
two legacy clues do not increase `candidate_count`.

- [ ] **Step 2: Run focused tests**

```bash
python3 -m unittest tests.test_backend.EvidenceMergeTests
```

Expected: candidate and clue counts are inflated.

- [ ] **Step 3: Use canonical URL for every webpage set**

In `merge_ai_result()`:

```python
identity = canonical_source_url(candidate["source_url"])
```

Use that identity for candidates, clue maps, and web-status sets. Keep
`candidate_observation_count` incremented before deduplication.

In `similarity_engine.py`, remove `clue_count` from the maximum:

```python
evidence_summary["candidate_count"] = max(
    evidence_summary.get("candidate_count", 0),
    len(admitted_ids),
)
```

- [ ] **Step 4: Run focused tests**

```bash
python3 -m unittest tests.test_backend.EvidenceMergeTests
```

Expected: all evidence count tests pass.

### Task 3: Full and Real-Data Regression

**Files:**
- Modify: `debug-gpx-result-missing.md`

- [ ] **Step 1: Run full verification**

```bash
python3 -m unittest tests.test_backend
python3 -m py_compile server/*.py
python3 -m json.tool server/examples/example.json >/dev/null
git diff --check
```

Expected: all tests pass and no syntax or JSON errors occur.

- [ ] **Step 2: Replay the latest nine observations**

Load `.runtime/reports/rpt_f9821bc526044d4d.json` clues as candidates and
assert:

```text
candidate_observation_count = 9
candidate_count = 5
clue_count = 5
```

- [ ] **Step 3: Run a fresh provider task**

Submit the reference GPX with `doubao-seed-2.1-pro`. Verify the report displays
the distinct URL count and retains zero admitted geometry tracks.

- [ ] **Step 4: Record verification and commit**

Update the debug record with observed and distinct counts. Commit source,
tests, design, plan, and docs while excluding `.dbg/`.
