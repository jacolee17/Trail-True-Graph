# Segment Evidence Facts-Only Design

## Goal

Make the selected route-segment panel report facts rather than prescribe an
action.

## Segment Heading

Split the current combined title into two lines:

- Distance eyebrow: `20–25 km`
- Main conclusion: `可能没路`

The distance uses 10px assist text.

The main conclusion uses the same 18px serif title styling as:

`不建议按原路线直接通过`

The conclusion must always begin on a new line and must not share a row with
the distance.

Lower-risk segments follow the same structure:

- `0–10 km`
- `有重复通过记录`

The risk-level label remains right aligned in 10px.

## Remove Advice

Remove:

`不要按原轨迹直接进入该路段。出发前核验替代线路、最近通过记录、天气和撤退点；现场证据不足时，以撤退为默认方案。`

Do not replace it with another recommendation.

## Remove Score

Remove the `路况风险 9.2` metric and its layout slot.

No synthetic or composite risk score remains in the segment panel.

## Physical Load Summary

Replace the separate:

- `最大坡度 43%`
- `连续下降 620 m`

with one factual summary:

`最大坡度 43%，连续下降 620 m`

Place a heart-rate waveform icon on the left.

Icon requirements:

- Familiar ECG/heart-rate waveform shape
- 21px circular pale background
- Forest-colored waveform
- Accessible label: `体能负荷`

This summary appears alongside the other evidence summaries rather than in a
separate metric grid.

## Evidence Order

For the critical segment, show:

1. Segment summary
2. Physical-load summary with heart-rate icon
3. Track termination evidence
4. No complete passage in the last three years
5. Nearby routes do not prove the target connection

No action recommendation follows the evidence.

Lower-risk segments continue to show only their concise summary unless factual
evidence exists.

## Profile Distance Labels

Move all distance labels inside the main profile at its bottom edge:

- `起点 · 0 km`
- `10 km`
- `20 km`
- `30 km`
- `终点 · 32.6 km`

Each label uses:

- 10px text
- Compact capsule background
- Paper-colored fill with enough opacity over risk backgrounds
- Thin neutral border
- Horizontal padding

Keep all labels tied to their route-distance coordinates. Endpoint capsules
open inward and remain fully visible.

## Constraints

- Preserve the plain report background.
- Preserve the horizontal profile and minimap.
- Preserve CP and endpoint markers.
- Preserve automatic critical-segment centering.
- Preserve font sizes `10 / 12 / 18 / 40px`.
- Do not add advice, scores, new pages, or drawers.

## Acceptance

- `可能没路` begins on a new line under `20–25 km`.
- Its computed font size is 18px.
- The long action recommendation is absent.
- `路况风险` and `9.2` are absent from the segment panel.
- One heart-rate summary displays `最大坡度 43%，连续下降 620 m`.
- Existing evidence items remain.
- All five distance labels sit inside the profile bottom.
- Every distance label has a capsule background.
- Report width remains equal to viewport width.
