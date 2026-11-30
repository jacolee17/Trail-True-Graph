# Debug Session: flash-risk-incomplete

- Status: [OPEN]
- Issue: Flash search completes but place mapping returns response.incomplete,
  preventing complete editorial risk inference.
- Collection: local JSONL only, no debug listener.
- Reproduction: original Downloads GPX through scripts/run_flash_analysis.py.

## Hypotheses

| ID | Hypothesis | Signal |
| --- | --- | --- |
| A | Ark incomplete reason differs from the expected nested field | Terminal metadata contains an alternate error/reason field |
| B | Mapping exhausts output budget | Token usage reaches budget or terminal reason explicitly reports length |
| C | Provider produces unstable structured output | Completion has malformed final JSON despite sufficient budget |

## Evidence

Pre-fix: `/tmp/flash-risk-pre.jsonl`, line 2:
`incomplete_details.reason=length`, `output_tokens=12000`,
`reasoning_tokens=12000`, `max_output_tokens=12000`, output only reasoning.
Job `job_37d4e1a154c64e1f` failed mapping after 117.9 seconds.

A and B confirmed: Ark uses the alternate length enum; the existing retry only
recognized max_output_tokens. The entire budget was consumed before final JSON.
C remains unproven. Normalize the length enum to activate the existing bounded
larger-budget retry. Do not guess JSON or suppress integrity validation.

Post-fix: `/tmp/flash-risk-post.jsonl`, lines 2-3:
first mapping attempt exhausted 12000 tokens; the retry completed with
16468 output tokens (13460 reasoning) under the 24000 budget.
Job `job_38849cf3045a427f` produced eight normalized source routes and a
ten-row segment ledger, then entered editorial inference at 177.5 seconds.

## Verification

Require a fresh complete search, completed mapping, ten risk segments, four
numeric scores, and passed report integrity. Partial reports do not qualify.

Post-fix run completed in 231.6 seconds:

- Job: `job_38849cf3045a427f`.
- Report: `rpt_b6a03a5c1e2b4431`.
- Analysis, mapping, and editorial risk: completed.
- Ten segment results; integrity passed with no violations.
- Calibrated scores: road 8.0, terrain 8.4, endurance 8.5, overall 8.3.
- Eight distinct webpage clues, four verified bodies, zero admitted tracks.
- Editorial response completed with 12688 output tokens (8900 reasoning)
  under a 16000-token budget.
- 119 automated tests passed; independent `complete_risk_report` gate passed.

Report location:
`/var/folders/gl/0c1wldp127q7pj95bkgxjbyr0000gn/T/trail-flash-v41-q88m7v1y/reports/rpt_b6a03a5c1e2b4431.json`

The successful process preceded the runner's new automatic verification
summary; the complete-report gate was executed independently afterward.
Persistent archive writes were denied; the original temporary artifacts
remain available. No new listener or preview server was started.

Retain [OPEN] and terminal-metadata diagnostics pending user confirmation.
Do not remove unrelated existing debug records.
