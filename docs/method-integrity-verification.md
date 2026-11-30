# Analysis Method Integrity Verification

Date: 2026-09-09

## Scope and Results

All eleven findings from the method review have fixes and regression coverage.
The previously approved mapping-failure fallback has also changed: technical
failure preserves geometry but does not become a completed risk assessment.

| Finding | Implemented boundary |
| --- | --- |
| Disconnected coverage counted as traversal | Only continuous admitted evidence counts, with recent evidence from the continuous set |
| Road facts overwritten by corridor class | Negative facts and admitted geometry precede corridor classes; private matches enter inference inputs |
| Verified/blocked clue mismatch | Canonical `verified`, `blocked`, `search_result_only` states throughout production and delivery |
| Missing altitude becomes low risk | Split valid elevation runs, expose covered distance ratio, use unknown axes and null aggregate scores |
| KML points and lines mixed | Point remains a waypoint, each LineString/Track is a separate component |
| Missing/duplicate editorial segments | Exact target/assessment bijection checked at inference and publication |
| Weak regional evidence promoted | Preserve verification state, cap regional and unverified sources at weak, deduplicate identical verified bodies |
| Descents excluded from critical coupling | Road and terrain coupling does not depend on climb direction |
| Clipping drops shared anchors | Candidate windows must contain shared route-waypoint anchors; contradictions stay unmapped; clipped confidence is low |
| Lost model rationale and original scores | Preserve model snapshots, retain source-grounded explanations, annotate calibration, make repeated calibration idempotent |
| Old passed reports bypass migration | Version delivery and calibration; preserve legacy assessment without treating calibrated scores as raw model output |

The mapping client now retries malformed or incomplete JSON once with compact
structured-output instructions. A second failure propagates to the explicit
unavailable state; no JSON fragments or missing assessments are guessed.

## Automated Verification

Commands:

```sh
python3 -m unittest discover -s tests
python3 -m compileall -q server tests
git diff --check
```

- 102 tests pass (84 existing tests, 18 new counterexample/integration tests).
- Python compilation and diff whitespace checks pass.
- An HTTP 500 printed by the suite belongs to the intentional upload-write-error
  test; that test verifies the structured error response.
- Node is unavailable on PATH, so the standalone Node syntax check could not
  run. Actual inline JavaScript executed successfully in the browser.

## Reference Geometry

Source: the user's original reference GPX in Downloads.

- Average absolute centered-window grade: 10.3%.
- Absolute P95 grade: 33.0%.
- Raw ascent: 2397 m.
- All ten segments have elevation coverage ratio 1.
- Elevation conservation residual: 0 m.

The mean is the arithmetic mean of absolute 100 m centered-window grade
samples, not net height difference divided by length. Missing sections are not
interpolated across or treated as zero grade.

## Live Verification

Provider: Ark-hosted `deepseek-v4-pro-ga-260813`.

1. Job `job_372da2338670481e` performed a real search and page retrieval.
   Eight unique search excerpts remained from eleven observations; zero page
   bodies and zero GPX/KML tracks were admitted. Malformed mapping JSON resulted
   in `not_available` editorial risk with empty scores, while report
   `rpt_cd78f8709e184c2c` retained geometry and passed integrity validation.
2. Replayed those eight recorded excerpts with fresh reference geometry through
   live mapping and editorial inference, without repeating the web search.
   Report `rpt_69a633e923b746bb` completed both stages and passed integrity.
   Model scores were 7.5 / 8.2 / 8.0 / 7.9; calibrated scores were
   8.0 / 8.2 / 8.5 / 8.2 (road / terrain / endurance / overall).
3. The successful mapping response did not locate the sources within target
   mileage. Sources remain weak and segment ledger rows remain `none`.
   No search excerpt was promoted to geometric traversal evidence.

These are separate tests of successful inference and safe degradation. The
second report is explicitly tagged with `provenance.source_replay_job`; it is
not a second independent web investigation.

## Browser Verification

Both the migrated example and the successful replay render at:

- `http://127.0.0.1:4199/?report=example#report`
- `http://127.0.0.1:4199/?report=rpt_69a633e923b746bb#report`

Measured embedded phone width: 393 px; profile height: 184 px.
No document horizontal overflow or JavaScript runtime exceptions. The evidence
drawer opens and exposes the eight source links. Maximum-grade copy is absent
from rendered content. No frontend layout or styling was changed in this fix.
Switching away from the failed-job report canceled an in-flight log request
(`net::ERR_ABORTED`); it did not prevent the next report from rendering.

## Protocol Notes and Limits

- Delivery: `analysis-delivery/2.0`.
- Integrity: `report-integrity/2.0`.
- Calibration: `ledger-terrain-endurance/2.0`.
- Mapping: `evidence-ledger/2.0`.
- Geometry: `python-stdlib/4.0`; terrain: `absolute-window-mean/2.0`.
- Unknown risk axes use `unknown`; incomplete aggregate scores use JSON null.
- `model_output` is the normalized pre-calibration snapshot;
  `raw_model_output` preserves the parsed provider JSON on new inferences.
- `legacy_analysis` retains historical assessments without displaying them as
  current conclusions. Available original uploads are recomputed; unavailable
  means stay null. Historical geometry without a source is explicitly marked
  `legacy_unverified`, and the assessment requires reanalysis.

Passing engineering tests is not field validation. Numerical thresholds and
weights remain editorial policy, not calibrated accident probabilities.
The GPT Markdown lacks source URLs, reproducible spatial anchors and a numeric
scoring formula. Exact agreement with its score or named critical segments
is not an acceptance criterion. Source independence beyond identical URLs or
body hashes still requires substantive provenance verification.
