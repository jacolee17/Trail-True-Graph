# Report Risk Profile Merge Design

## Goal

Simplify the report into a direct evidence flow:

1. Route identity and scale
2. One concise action conclusion
3. One combined risk and elevation profile

The report should explain where the route is dangerous and why without
requiring the user to compare separate widgets.

## Report Header

Keep the route name and sample-data badge.

Show the following metadata directly below the route name in 10px assist text:

- Total distance: `32.6 km`
- Cumulative ascent: `2,840 m`

Render them on one line:

`32.6 km · 累计爬升 2,840 m`

Remove maximum slope from the report summary.

## Decision Panel

Keep the title:

`不建议按原路线直接通过`

Replace the current summary, divider, and route/terrain list with one paragraph:

`20–25 km 缺少连续通过记录，轨迹多次集中终止；同时连续陡降 620 m、撤退困难，无路证据与恶劣地形叠加，应优先调整该段路线。`

The panel contains no divider and no label/value list. The paragraph remains
10px assist text with comfortable line height.

## Combined Risk Profile

Rename the section to:

`风险路线剖面`

Remove the separate risk color band and the standalone elevation section.
Use one framed profile containing:

- An elevation area chart
- Background risk zones aligned to route distance
- An elevation line colored with the same risk segmentation
- One shared distance axis
- The existing high-risk segment callout

Risk zones cover the same horizontal distance intervals as the line:

| Distance | Risk color |
| --- | --- |
| 0–10 km | Green |
| 10–15 km | Amber |
| 15–20 km | Orange |
| 20–25 km | Red |
| 25–30 km | Amber |
| 30–32.6 km | Green |

Background zones use low opacity so the elevation remains readable. The line
uses the full risk colors to preserve fast scanning.

The `20–25 km` red segment remains clickable and opens the existing detail
screen. The callout below the chart also keeps the same interaction.

## Constraints

- Preserve the iPhone 14 Pro prototype size: `393 × 852px`.
- Preserve the four font sizes: `10 / 12 / 18 / 40px`.
- Preserve the four spacing levels: `8 / 13 / 21 / 34px`.
- Do not introduce horizontal overflow.
- Do not change the detail screen or route-analysis logic.

## Acceptance Checks

- The decision panel has one paragraph and no internal divider or list.
- Distance and cumulative ascent appear below the route name.
- Maximum slope is absent from the report screen.
- Only one combined risk/elevation section remains.
- Risk background zones and elevation line colors share the same distance
  boundaries.
- Clicking the `20–25 km` risk area opens `#detail`.
- Report width matches its viewport width on the iPhone 14 Pro frame.
