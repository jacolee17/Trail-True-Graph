# DeepSeek V4.1 Flash Implementation Plan

**Goal:** Add Ark Flash as a separately named model and run a fresh reference analysis.

**Architecture:** Keep the shared analysis pipeline. Add a Flash client that
prepares streaming requests, and an isolated Responses SSE reader that returns
only a validated terminal response. Existing providers remain non-streaming.

**Tech Stack:** Python standard library, unittest, existing HTML prototype.

## Tasks

- [x] Add `tests/test_flash_client.py`: terminal response output is not duplicated
  by deltas; multiline SSE, CRLF, errors, incomplete response and premature EOF
  are covered. Capture actual outgoing Flash payloads with mocked urlopen and
  assert model, stream, search options, reasoning, and input immutability.
- [x] Add `server/responses_stream.py` and wire the reader into
  `server/deepseek_client.py`. Add `ArkFlashClient` with independent model
  configuration and search-only `max_keyword=3`.
- [x] Register the public alias and exact model ID in `server/app.py`, include
  the alias in health responses, and select Flash initially in
  `prototype/core-mobile-flow.html` without changing layout.
- [x] Run `python3 -m unittest discover -s tests`,
  `python3 -m compileall -q server tests`, and `git diff --check`.
- [x] Run the original Downloads GPX through `server.app._process_job` in an
  isolated runtime with the latest supplied Ark key passed only in memory.
  Enforce an overall timeout, avoid listeners, and record sanitized local JSON.
- [x] Inspect actual model/stage outcomes, evidence counts, scores, integrity,
  timing, and the precise reasons for any degradation. Update verification notes.

## Execution Notes

The user approved implementation already. Execute inline; the separately named
superpowers execution skills are not installed. Preserve the existing dirty
worktree and do not include unrelated modifications in a commit.

Outcome: integration and full risk inference verified; 119 tests pass.
Normalize Ark's `length` incomplete reason to activate one bounded output-budget
retry. Fresh job `job_38849cf3045a427f` completed in 231.6 seconds with ten
risk segments, four valid scores, and passed integrity. The resulting report
also passed the independent complete-report gate. Eight webpage clues do not
constitute geometric passage evidence: admitted tracks remain zero.
Artifacts remain in temporary storage because persistent archive writes were
denied. See `docs/flash-v41-verification.md` for paths and evidence.
