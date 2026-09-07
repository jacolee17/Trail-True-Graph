# Place Node Mileage Ledger Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a validated place-name-to-target-mileage mapping stage and make its per-segment evidence ledger the sole route-context input to editorial risk inference.

**Architecture:** A new `place_node_mapper.py` module normalizes AI mapping output and deterministically aggregates one ledger row per target segment. `DeepSeekClient` gains a mapping request before editorial risk; the latter consumes only the validated ledger and normalized source routes. `app.py` orchestrates mapping failure independently from geometry and risk output.

**Tech Stack:** Python 3 standard library, Volcengine/DeepSeek Responses APIs, `unittest`, existing JSON report protocol.

---

### Task 1: Deterministic Mapping Normalizer

**Files:**
- Create: `server/place_node_mapper.py`
- Test: `tests/test_backend.py`

- [ ] **Step 1: Write failing normalization tests**

Add tests that pass model-produced nodes and source routes containing invented
URLs, invalid segment IDs, duplicate URLs, brand-only matches, and mixed
confidence. Assert that:

```python
result = normalize_place_node_mapping(
    report,
    model_result,
    sources,
    provider="doubao",
    model="doubao-seed-2-1-pro-260628",
)
self.assertEqual(result["segment_ledger"][0]["evidence_strength"], "core_route")
self.assertEqual(result["segment_ledger"][1]["evidence_strength"], "peripheral")
self.assertEqual(result["segment_ledger"][2]["evidence_strength"], "none")
self.assertNotIn("https://invented.example", json.dumps(result))
```

- [ ] **Step 2: Run the focused tests and confirm failure**

Run:

```bash
python3 -m unittest tests.test_backend.PlaceNodeMappingTests
```

Expected: import or symbol failure because `place_node_mapper.py` does not
exist.

- [ ] **Step 3: Implement normalized mapping and ledger aggregation**

Create:

```python
def normalize_place_node_mapping(
    report: Dict,
    model_result: Dict,
    sources: List[Dict],
    provider: str,
    model: str,
) -> Dict:
    ...
```

The function allowlists source URLs and target segment IDs, removes
`brand_only` and `mismatched` support, deduplicates by canonical URL, derives
node mileage bounds from target segment boundaries, and emits exactly one
ledger row for every report segment.

- [ ] **Step 4: Run focused tests**

Run:

```bash
python3 -m unittest tests.test_backend.PlaceNodeMappingTests
```

Expected: all mapping tests pass.

### Task 2: Mapping Model Contract

**Files:**
- Modify: `server/deepseek_client.py`
- Test: `tests/test_backend.py`

- [ ] **Step 1: Write failing prompt and schema tests**

Assert that `infer_place_node_mapping()`:

```python
result = client.infer_place_node_mapping(report, pages)
self.assertIn('"segment_id": "seg_01"', request.call_args.args[0]["input"])
self.assertIn("ordered_nodes", request.call_args.args[0]["input"])
self.assertNotIn("<gpx", request.call_args.args[0]["input"].lower())
self.assertEqual(result["status"], "completed")
```

Also assert invented URLs and segment IDs are removed by the normalizer.

- [ ] **Step 2: Run focused tests and confirm failure**

Run:

```bash
python3 -m unittest tests.test_backend.PlaceNodeMappingClientTests
```

Expected: `DeepSeekClient` has no `infer_place_node_mapping`.

- [ ] **Step 3: Add mapping schema, prompt, and client method**

Implement a strict JSON schema containing:

```text
nodes[]
source_routes[]
conflicts[]
limitations[]
```

The prompt permits ordered-node and source-mileage approximation, requires
`core`, `peripheral`, `weak`, or `mismatch` corridor roles, and prohibits
terrain or risk scoring. The client method gathers verified page text and
search excerpts, calls the configured provider with web search disabled, and
passes the response through `normalize_place_node_mapping()`.

- [ ] **Step 4: Run focused tests**

Run:

```bash
python3 -m unittest tests.test_backend.PlaceNodeMappingClientTests
```

Expected: all client contract tests pass.

### Task 3: Risk Contract Uses the Ledger

**Files:**
- Modify: `server/deepseek_client.py`
- Modify: `server/report_semantics.py`
- Test: `tests/test_backend.py`

- [ ] **Step 1: Write failing editorial input tests**

Assert the editorial request contains:

```python
self.assertIn('"evidence_strength": "core_route"', prompt)
self.assertNotIn("网页正文或搜索摘录", prompt)
self.assertNotIn("page_text", prompt)
```

Assert each normalized risk segment contains:

```text
road_condition_level
terrain_level
endurance_level
overall_level
```

- [ ] **Step 2: Run focused tests and confirm failure**

Run:

```bash
python3 -m unittest tests.test_backend.EditorialLedgerTests
```

Expected: editorial prompt still includes raw source text and lacks the three
additional level fields.

- [ ] **Step 3: Update editorial schema and prompt**

Replace free-form remapping input with:

```python
"place_node_mapping": {
    "nodes": mapping["nodes"],
    "source_routes": mapping["source_routes"],
    "segment_ledger": mapping["segment_ledger"],
}
```

Add separate terrain, endurance, and overall levels to every segment. Enforce
ledger semantics in normalization: a `core_route` row cannot become high road
uncertainty unless its ledger facts include explicit negative evidence.

- [ ] **Step 4: Run focused tests**

Run:

```bash
python3 -m unittest tests.test_backend.EditorialLedgerTests
```

Expected: all editorial ledger tests pass.

### Task 4: Pipeline and Report Protocol

**Files:**
- Modify: `server/route_engine.py`
- Modify: `server/app.py`
- Test: `tests/test_backend.py`

- [ ] **Step 1: Write failing pipeline tests**

Mock provider methods and assert invocation order:

```text
search
infer_place_node_mapping
infer_editorial_risk
```

Assert mapping failure leaves geometry untouched and prevents free-form
editorial remapping.

- [ ] **Step 2: Run focused tests and confirm failure**

Run:

```bash
python3 -m unittest tests.test_backend.PlaceNodePipelineTests
```

Expected: report has no `place_node_mapping` protocol and pipeline skips the
mapping call.

- [ ] **Step 3: Add initial protocol and pipeline orchestration**

Initialize:

```python
"place_node_mapping": {
    "status": "pending",
    "method": "structured_editorial_mapping",
    "nodes": [],
    "source_routes": [],
    "segment_ledger": [],
    "conflicts": [],
    "limitations": [],
}
```

Call mapping after page and route-file admission, then call editorial risk
only with the updated report. On mapping failure, create one `none` ledger row
per segment and preserve all geometry fields.

- [ ] **Step 4: Run focused tests**

Run:

```bash
python3 -m unittest tests.test_backend.PlaceNodePipelineTests
```

Expected: pipeline and failure isolation tests pass.

### Task 5: Reference and Full Regression

**Files:**
- Modify: `server/examples/example.json`
- Modify: `debug-gpx-result-missing.md`
- Test: `tests/test_backend.py`

- [ ] **Step 1: Add reference-route structural assertions**

Use a fixed normalized mapping fixture and assert:

```python
self.assertEqual(strengths[:3], ["core_route"] * 3)
self.assertEqual(strengths[6], "peripheral")
self.assertEqual(strengths[7], "peripheral")
self.assertEqual(strengths[8], "none")
self.assertEqual(strengths[9], "peripheral")
```

Assert 30-35 km and 40-45 km rank above the supported core corridor after
terrain and endurance coupling.

- [ ] **Step 2: Run full automated verification**

Run:

```bash
python3 -m unittest tests.test_backend
python3 -m py_compile server/*.py
python3 -m json.tool server/examples/example.json >/dev/null
git diff --check
```

Expected: all tests pass, compilation succeeds, JSON is valid, and no
whitespace errors are reported.

- [ ] **Step 3: Run real provider regression**

Using a process-only `ARK_API_KEY`, run the reference report through Doubao and
record:

```text
mapping node count
source route count
segment evidence strengths
four overall scores
top risk segments
```

The key must not be written to source, logs, docs, or Git.

- [ ] **Step 4: Verify the phone report**

Open the example at 393 x 852 and confirm:

```text
profile height = 184 px
no horizontal overflow
decision panel uses editorial overall score
evidence drawer retains independent track counts
```

- [ ] **Step 5: Commit implementation**

```bash
git add server tests server/examples/example.json debug-gpx-result-missing.md
git commit -m "feat: add place-node mileage evidence ledger"
```
