# Profile Segment Boundaries Design

## Goal

Show every route-segment boundary directly in the elevation profile and replace
the existing text-based route-termination annotation with an icon.

## Boundary Labels

Render seven deduplicated boundary labels:

- `0 km`
- `10 km`
- `15 km`
- `20 km`
- `25 km`
- `30 km`
- `32.6 km`

Adjacent segments share one label at their common boundary. Do not render
separate end and start labels at the same coordinate.

## Position

Place all boundary labels on one fixed horizontal line near the top of the
`184px` profile.

The label line uses the same vertical position previously occupied by the
`21.2 km 轨迹终止` text. Every label has the same height.

Keep the labels inside the profile frame. The first and last labels must remain
fully visible within the `21px` route inset.

## Style

Use the same visual language as the existing distance capsules:

- `10px` text
- Neutral muted text color
- Paper-colored capsule background
- Neutral border
- Pill-shaped radius
- `21px` fixed height
- `8px` horizontal padding

Labels must stay on one line.

## Existing Bottom Axis

Remove the current bottom distance capsules:

- `10 km`
- `20 km`
- `30 km`

The start and finish endpoint labels remain available when their endpoint is
visible:

- `起点 · 0 km`
- `终点 · 32.6 km`

The new top labels provide the complete segment-boundary scale.

## Route Interruption

Remove the text:

`21.2 km 轨迹终止`

At the same route coordinate, render one circular route-interruption icon:

- `21px` circular neutral paper background
- Danger-colored broken-line glyph
- Accessible label: `21.2 公里轨迹中断`
- No visible text

Retain a short danger-colored dashed line beneath the icon. The dashed line
indicates the exact interruption coordinate without competing with the
elevation line.

## Layering

Use this visual order:

1. Risk-zone backgrounds
2. Elevation fill and line
3. Selected-segment frame
4. Boundary capsules
5. CP, endpoint, and interruption icons

Boundary labels and markers must remain readable while the selected segment
frame is active.

## Interaction

Boundary labels and the interruption icon are informational only:

- No click action
- No focus stop
- No change to segment selection
- No change to profile dragging or minimap navigation

## Constraints

- Preserve the `184px` profile coordinate system.
- Preserve automatic positioning on the highest-risk segment.
- Preserve current CP and endpoint markers.
- Preserve the four font sizes and Fibonacci spacing tokens.
- Do not change segment distances, risk levels, or terrain metrics.

## Acceptance

- Exactly seven deduplicated boundary capsules render.
- Capsules read `0 / 10 / 15 / 20 / 25 / 30 / 32.6 km`.
- All capsules share one fixed top position and `21px` height.
- First and last capsules remain fully inside the profile.
- Existing bottom `10 / 20 / 30 km` capsules are removed.
- Visible interruption text is removed.
- A circular interruption icon remains at `21.2 km`.
- The interruption icon has the accessible label `21.2 公里轨迹中断`.
- Profile dragging, segment selection, minimap navigation, and automatic
  highest-risk positioning continue to work.
- The report page has no horizontal page overflow.
