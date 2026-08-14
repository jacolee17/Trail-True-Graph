# Risk Profile Minimap and CP Design

## Goal

Refine the horizontal risk workbench so route position is easier to understand
and navigate without adding another title or conventional scrollbar.

## Heading

Remove the visible `风险路线剖面` heading and its reserved spacing.

Keep the workbench directly below the red decision panel with the existing
21px section spacing.

## Main Profile Insets

The main route profile remains `820px` wide and horizontally scrollable.

Reserve `21px` of internal horizontal space at both ends of the track. The
elevation path, risk backgrounds, hit areas, distance positions, CP markers,
termination marker, start marker, and finish marker all use the same inset
route coordinate system.

Route position conversion:

`x = 21 + distance / 32.6 × 778`

This prevents endpoint labels and icons from touching or clipping against the
track edges.

## Start and Finish

Replace the plain edge labels with semantic endpoint markers:

- Start: circular start icon with `起点 · 0 km`
- Finish: flag icon with `终点 · 32.6 km`

The icon and text share one centered anchor at their route coordinate.

Intermediate labels remain:

- `10 km`
- `20 km`
- `30 km`

Each label is positioned by route distance instead of distributed with
`space-between`.

## CP Markers

Render CP markers only when route data contains CP points.

The example route contains:

| CP | Distance |
| --- | --- |
| CP 1 | 8 km |
| CP 2 | 18 km |

Main profile:

- Use one consistent small flag/pin icon.
- Show only the icon.
- Give each marker an accessible label such as `CP 1，8公里`.
- Do not add visible text or interaction.

Minimap:

- Show a smaller solid marker at the same route position.
- Keep markers non-interactive.

If the CP array is empty, no CP DOM nodes are rendered and no space is
reserved.

## Minimap Navigator

Replace the current custom red scrollbar with a route minimap.

The minimap:

- Shows the complete elevation route using the same risk colors as the main
  profile.
- Includes the two example CP markers.
- Uses a restrained height suitable for navigation rather than inspection.
- Has 21px horizontal margins aligned with report content.

A translucent viewport window overlays the minimap:

- Window width equals `main viewport width / main track width`.
- Window position equals `main scrollLeft / maximum main scrollLeft`.
- It updates continuously while the main profile scrolls.

## Minimap Interaction

Clicking or pressing on the minimap moves the main profile so the selected
route position is centered where possible.

Dragging the viewport window moves the main profile continuously.

Interaction requirements:

- Mouse and pointer drag
- Touch drag
- Click-to-jump
- Respect reduced-motion preferences
- Keep the existing main-profile touch, mouse, wheel, and keyboard navigation

Dragging the minimap must not trigger segment selection until scrolling
settles. The active segment remains determined by the main viewport center.

## Accessibility

- Minimap receives `role="scrollbar"`.
- Use horizontal orientation.
- `aria-valuemin="0"`.
- `aria-valuemax="100"`.
- `aria-valuenow` reflects scroll percentage.
- `aria-label="路线缩略导航"`.
- Main start, finish, and CP SVG markers include accessible names through
  adjacent semantic elements or SVG title text.

## Constraints

- Preserve iPhone 14 Pro prototype size: `393 × 852px`.
- Preserve font sizes: `10 / 12 / 18 / 40px`.
- Preserve spacing levels: `8 / 13 / 21 / 34px`.
- Preserve the existing risk segmentation and evidence panel.
- Do not introduce page-level horizontal overflow.
- Do not restore the removed detail screen.

## Acceptance Checks

- `风险路线剖面` is not visibly rendered.
- Main route content has 21px inset at both endpoints.
- Start and finish icons and labels are fully visible and centered on their
  route positions.
- Intermediate distance labels align with route distance.
- Two CP icons appear at 8 km and 18 km in the example main profile.
- Two corresponding compact CP markers appear in the minimap.
- Empty CP data produces no CP markers.
- The old red line scrollbar is absent.
- The minimap shows the whole route.
- Its viewport window accurately represents main-profile visibility.
- Clicking and dragging the minimap scrolls the main profile.
- Main-profile scrolling updates the minimap window.
- Highest-risk initialization still centers the 20–25 km segment.
- Report page width equals its viewport width.
