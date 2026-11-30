# Debug Session: evidence-mapping-drift
- **Status**: [OPEN]
- **Issue**: Evidence source mileage and place nodes can expand across unsupported target segments; calibrated levels can diverge from narrative text; evidence identity can be bypassed across layers; Git/runtime writes fail in the project directory.
- **Debug Server**: http://127.0.0.1:7778/event
- **Log File**: `/tmp/ttg-debug/trae-debug-log-evidence-mapping-drift.ndjson`

## Reproduction Steps
1. Analyze the 47.8 km reference GPX with Doubao.
2. Inspect `place_node_mapping.source_routes`, `nodes`, and `segment_ledger`.
3. Compare source distance with mapped target span.
4. Compare calibrated segment levels with conclusion wording.
5. Replay duplicate search candidates through cache and report admission.
6. Attempt writes in `.git`, `.runtime`, the project root, and `/tmp`.

## Hypotheses & Verification
| ID | Hypothesis | Likelihood | Effort | Evidence |
|----|------------|------------|--------|----------|
| A | Source mileage is advisory only and does not cap mapped target span. | High | Low | Confirmed: 19 km source retained segments 01-09 (about 45 km). |
| B | Node uncertainty ranges are incorrectly reused as source coverage. | High | Low | Confirmed: 麻田岭 retained 0-47.8 km; 东甸子梁 retained 20-47.8 km. |
| C | Calibration mutates levels without regenerating narrative text. | High | Low | Confirmed: seg_07 changed high to critical while conclusion remained “综合风险高”. |
| D | URL identity is implemented in multiple layers and can be bypassed. | Medium | Medium | Current fix verified: two URL variants merge to one page and two observations. |
| E | macOS ACL/xattr controls block writes despite normal Unix permissions. | High | Low | Confirmed: root, `.git`, and `.runtime` return EPERM while `/tmp` is writable. |

## Log Evidence
- Lines 1-2: source and node spans survive normalization without a mileage cap.
- Lines 3-4: calibration changes `seg_07` to critical but preserves stale text.
- Lines 5-6: canonical URL identity produces one page and two observations.
- Line 7: project paths are blocked while `/tmp` is writable.

## Verification Conclusion
Confirmed root causes A, B, C, and E. D is enforced through the shared
canonical URL function.

Post-fix run:

- A 19 km source was reduced from 9 segments to 5 with a 24 km cap.
- An 8.5 km source was reduced from 5 segments to 3 with a 13.5 km cap.
- Unknown-distance sources were downgraded to weak/low and limited to two
  adjacent segments.
- 麻田岭 was reduced from 0-47.8 km to 0-10 km; 东甸子梁 was reduced from
  20-47.8 km to one source-supported segment.
- Low-confidence core labels now contribute at most weak evidence instead of
  disappearing or becoming `core_route`.
- Segments 07 and 09 are both deterministically calibrated to `critical`.
- Every final conclusion starts with the label for its calibrated level, while
  the model text remains in `model_conclusion`.
- Duplicate URL variants produce one webpage candidate and retain two search
  observations.
- Runtime resolution selected a writable fallback after the project-local
  write probe failed.
- Fresh Doubao job `job_02989b6f4d2f42c5` produced report
  `rpt_833fcbfb7a7f4d7d` with `integrity.status=passed`, 6 unique webpages,
  0 admitted tracks, and unchanged `insufficient_evidence` route status.
- Historical example delivery is re-normalized and validated before the API
  returns it; it now exposes 5 unique webpages and segments 07/09 as critical.
- Full backend regression passed: 80/80 tests, including temporary runtime
  fallback and structured HTTP 500 upload-write failure.

The application-level write failure is closed by runtime fallback and
structured upload errors. Repository metadata remains protected by macOS:
removing the confirmed root `com.apple.macl` attribute returns `EPERM`, so Git
cannot create `.git/index.lock` from this process.
