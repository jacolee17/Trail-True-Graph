# Flash V4.1 Integration Verification

Date: 2026-09-15

## Implementation

- UI alias: `deepseek-v4.1-flash` (initial selection).
- Ark model: `deepseek-v4-1-flash-260910`.
- Endpoint: `https://ark.cn-beijing.volces.com/api/v3/responses`.
- Streaming enabled; search calls use `max_keyword=3`.
- Pro and Doubao remain separate choices and retain their existing behavior.
- Flash does not accept `json_schema`: the schema is included in the prompt,
  with existing parsing, repair, and report integrity checks retained.
- Explicit thinking prefixes and reasoning items are excluded before Flash
  output is logged or parsed.
- SSE errors, malformed completions, disconnects, and incomplete responses
  cannot become successful parsed output. Only a known token-limit incomplete
  response gets one larger-budget retry; unknown causes are not guessed.

## Automated Checks

- `python3 -m unittest discover -s tests`: 119 tests passed.
- Python compilation and `git diff --check`: passed.
- Includes ten pipeline request paths, transport isolation, multiline SSE,
  incomplete/error/EOF cases, token-budget retry, schema adaptation, Flash
  secret redaction, and frontend model-default assertions.
- No Playwright package was available; no screenshot verification claimed.
- No new preview or debug server was started. Existing server processes have
  not been restarted and are not claimed to have loaded this provider.

## Live Attempts

Every attempt used the original 47.8 km Downloads GPX and a new empty runtime
and search cache. No previous report or cached search was replayed.

| Job | Result |
| --- | --- |
| `job_ce3054cc8e64487d` | HTTP 400: model rejects json_schema; adapter corrected |
| `job_b4d4b1e0398e4cc0` | Search returned non-final text with explicit thinking delimiters; adapter corrected |
| `job_f439c8568dcd4ede` | Search and supplementary search completed: 12 distinct clues, 3 verified page bodies, 0 admitted tracks. Mapping stream incomplete; partial report |
| `job_0293c2d0f9184717` | Streaming error during search; partial geometry report |
| `job_8f8733c09486458e` | Search completed: 7 clues, 0 verified bodies, 0 admitted tracks. Mapping incomplete with unrecognized/missing reason; partial report |

Earlier attempt elapsed: 114.9 seconds.

Earlier partial report: `rpt_748afda9e4cf49a7`.

Runtime:
`/var/folders/gl/0c1wldp127q7pj95bkgxjbyr0000gn/T/trail-flash-v41-9ou89bpz`

Artifacts:
- `reports/rpt_748afda9e4cf49a7.json`
- `job.json`
- `debug.jsonl`
- `audit/` and `search-cache/`

Earlier partial state:
- Actual model: `deepseek-v4-1-flash-260910`.
- `provenance.ai_status=completed` describes evidence search, not full analysis.
- `provenance.analysis_status=partial`.
- `place_node_mapping.status=failed`.
- `editorial_risk.status=not_available`, scores empty.
- `integrity.status=passed`, no violations.

That attempt verified integration and search only. A valid partial report is
not a completed risk assessment.

## Completed End-to-End Run

The subsequent fresh run completed full risk inference in 231.6 seconds:

- Job: `job_38849cf3045a427f`.
- Report: `rpt_b6a03a5c1e2b4431`.
- Model: `deepseek-v4-1-flash-260910`, with no provider fallback.
- Analysis, place mapping, and editorial risk statuses: `completed`.
- All ten target segments have editorial risk results.
- Integrity: `report-integrity/2.0`, `passed`, no violations.
- Eight distinct webpage clues, four verified bodies, zero admitted tracks.
- Calibrated scores: road condition 8.0, terrain 8.4, endurance 8.5,
  overall 8.3. The original model road-condition score 7.8 remains preserved.

Root cause: Ark reported `incomplete_details.reason=length`, whereas the
existing bounded retry recognized only `max_output_tokens`. Mapping consumed
all 12000 output tokens on reasoning. Normalizing the length enum activates
one larger-budget retry without accepting incomplete output.

Runtime evidence in `/tmp/flash-risk-post.jsonl`:

| Stage | Budget | Output tokens | Reasoning tokens | Result |
| --- | --- | --- | --- | --- |
| Mapping first attempt | 12000 | 12000 | 12000 | incomplete: length |
| Mapping retry | 24000 | 16468 | 13460 | completed |
| Editorial risk | 16000 | 12688 | 8900 | completed |

The runner now rejects partial reports with exit code 2 and writes
`verification.json`. This successful process started before that gate was
added; its report was independently checked afterward with
`complete_risk_report`, which returned PASS.

Successful artifacts remain in:
`/var/folders/gl/0c1wldp127q7pj95bkgxjbyr0000gn/T/trail-flash-v41-q88m7v1y`

- `reports/rpt_b6a03a5c1e2b4431.json`
- `job.json`, `debug.jsonl`, `audit/`, and `search-cache/`

Attempts to archive into project `.runtime` and the user Application Support
runtime were denied by filesystem permissions. These are temporary artifacts,
not a claimed durable archive.

**Full risk inference is verified. Real-world passage is not:** zero admitted
tracks means no independent downloaded track passed geometric admission in
this run; it does not establish that there is no trail.

## Reproduction

Set `ARK_API_KEY` in the invoking environment, then run:

```sh
python3 scripts/run_flash_analysis.py \
  "/Users/bytedance/Downloads/鹏越野-麻田岭-东甸子梁越野A队.gpx" \
  --timeout 900
```

The runner uses local JSON logs, redirects legacy loopback debug events into
local JSONL, applies an overall time limit, and does not start a listener.
Credentials are not stored in source or output artifacts. Temporary artifacts
should be copied to durable storage before operating-system cleanup if needed.
