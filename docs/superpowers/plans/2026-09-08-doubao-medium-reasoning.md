# Doubao Medium Reasoning Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Force every Doubao analysis request to use enabled thinking with medium reasoning effort.

**Architecture:** Keep shared DeepSeek behavior unchanged. Override the inference policy in `DoubaoClient`, so all existing and future shared call paths receive the same provider-specific settings even when they request a low-cost pass.

**Tech Stack:** Python 3, Ark Responses API, `unittest`.

---

### Task 1: Provider Policy

**Files:**
- Modify: `server/deepseek_client.py`
- Modify: `tests/test_backend.py`

- [x] Change the existing Doubao contract test to require:

```python
{
    "thinking": {"type": "enabled"},
    "reasoning": {"effort": "medium"},
}
```

for both `_thinking_fields()` and `_thinking_fields(low=True)`.

- [x] Run the focused test and confirm it fails because medium effort is
missing and the low path disables thinking.

- [x] Override `_thinking_fields()` in `DoubaoClient` and ignore the shared
`low` hint:

```python
def _thinking_fields(self, low: bool = False) -> Dict:
    return {
        "thinking": {"type": "enabled"},
        "reasoning": {"effort": "medium"},
    }
```

The live Ark Responses endpoint rejects top-level `reasoning_effort`.
Use the Responses API request shape `reasoning.effort`.

- [x] Run the focused test and confirm it passes.

### Task 2: Pipeline Regression

**Files:**
- Modify: `tests/test_backend.py`

- [x] Capture Doubao payloads for search, place mapping, and editorial risk.
- [x] Assert every captured payload has enabled thinking and medium effort.
- [x] Assert no captured payload contains disabled thinking.
- [x] Run the complete backend suite, compile checks, JSON checks, and
`git diff --check`.

### Task 3: Real Ark Verification

**Files:**
- Modify: `debug-gpx-result-missing.md`

- [x] Restart the local service with the Ark key injected only into the
process.
- [x] Submit the reference GPX using `doubao-seed-2.1-pro`.
- [x] Confirm the Ark API accepts enabled/medium and the task succeeds.
- [x] Confirm integrity status, unique evidence counts, critical segments, and
phone layout remain correct.
- [x] Record verification without storing the API key or raw reasoning.
