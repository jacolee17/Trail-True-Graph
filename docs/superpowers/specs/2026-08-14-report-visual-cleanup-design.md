# Report Visual Cleanup Design

## Scope

Polish the report screen without adding a new evidence page or analysis-count
entry.

## Top Navigation

- Keep the back button.
- Remove `重新评估`.
- Do not add `已分析 xx 条轨迹` yet.
- Keep the right side empty.

## Route Header

- Keep the route name.
- Keep `32.6 km · 累计爬升 2,840 m`.
- Remove the `示例数据` badge.

## Background

The report screen uses a plain `--paper` background.

Remove the contour/ripple pattern from this screen only. Input and analysis
screens keep their existing backgrounds.

## Minimap Window

Keep the minimap route risk colors.

Change the movable viewport window from danger red to neutral styling:

- Border: `--gray-500`
- Fill: low-opacity `--gray-500`

The window must still remain visible over every route color.

## Segment Conclusion

Display the selected segment conclusion as 18px title text.

Example:

`0–10 km · 有重复通过记录`

Keep the risk-level label as 10px assist text. Supporting evidence remains
10px.

## Route Markers

Start, finish, and CP markers receive distinct circular backgrounds.

- Start: circular target symbol inside a pale circular badge.
- Finish: flag symbol inside a pale circular badge.
- CP: checkpoint flag/pin inside a pale circular badge.
- Badge diameter: 21px.
- Use forest color for icon and border.
- Keep all marker positions tied to route distance.

The two example CP markers remain at 8 km and 18 km.

## Distance Baseline

Place all distance labels inside the main profile along one shared bottom
baseline:

- `起点 · 0 km`
- `10 km`
- `20 km`
- `30 km`
- `终点 · 32.6 km`

Intermediate labels use their route-distance coordinates. Endpoint text opens
toward the inside of the track so it cannot clip.

## Footer

Remove `结束查看并重新评估` and its separator.

The segment evidence panel becomes the final report content.

## Constraints

- Preserve the horizontal profile and minimap interactions.
- Preserve automatic critical-segment centering.
- Preserve iPhone 14 Pro size.
- Preserve font sizes `10 / 12 / 18 / 40px`.
- Preserve report width with no page-level horizontal overflow.
- Do not add another screen or drawer.

## Acceptance

- Report background has no ripple pattern.
- Top right has no action or count text.
- `示例数据` is absent.
- Minimap viewport uses neutral gray.
- Selected segment conclusion is 18px.
- Start, finish, and two CP markers have circular backgrounds.
- All five distance labels share one baseline inside the profile.
- Footer action is absent.
- Existing scrolling, minimap navigation, and evidence updates still work.
