# Selected Segment Boundary Labels Design

## Goal

Restore the original bottom distance scale and limit the top boundary labels to
the currently selected route segment.

## Bottom Distance Scale

Restore these bottom capsules:

- `起点 · 0 km`
- `10 km`
- `20 km`
- `30 km`
- `终点 · 32.6 km`

Use the existing bottom-axis position, capsule style, and complete-visibility
rule. A bottom label appears only when the entire capsule is inside the
horizontal viewport.

## Top Selected-Segment Labels

Keep the seven route boundary elements in the DOM so the segment coordinates
remain explicit:

- `0 km`
- `10 km`
- `15 km`
- `20 km`
- `25 km`
- `30 km`
- `32.6 km`

Only labels belonging to the selected segment may become visible.

Use this visibility table:

| Selected segment | Visible top labels |
| --- | --- |
| `0-10 km` | `10 km` |
| `10-15 km` | `10 km`, `15 km` |
| `15-20 km` | `15 km`, `20 km` |
| `20-25 km` | `20 km`, `25 km` |
| `25-30 km` | `25 km`, `30 km` |
| `30-32.6 km` | `30 km` |

Never show `0 km` or `32.6 km` in the top label row. Start and finish are
already represented by the bottom endpoint capsules.

## Selection Source

Top-label visibility follows `activeRiskSegment`.

Update it whenever selection changes through:

- Clicking a profile segment
- Horizontal profile scrolling and nearest-segment selection
- Keyboard navigation
- Minimap navigation
- Initial highest-risk positioning

Do not derive top-label visibility from viewport intersection alone.

## Complete Visibility

A selected-segment top label still appears only when its full capsule is inside
the horizontal viewport. This prevents clipped labels at the viewport edges.

Selection determines eligibility; viewport bounds determine whether an
eligible capsule is currently rendered.

## Route Interruption

Keep the circular interruption icon and short dashed locator at `21.2 km`.

Do not restore the visible `21.2 km 轨迹终止` text.

## Style

Preserve the existing top and bottom capsule style:

- `10px` text
- `21px` height
- `8px` horizontal padding
- Neutral border and paper background
- Pill-shaped radius

Do not change the `184px` profile height.

## Constraints

- Preserve CP and endpoint markers.
- Preserve segment risk, terrain metrics, and evidence content.
- Preserve automatic highest-risk positioning.
- Preserve profile dragging and minimap interactions.
- Preserve the four font sizes and Fibonacci spacing tokens.

## Acceptance

- Bottom labels render as `起点 / 10 / 20 / 30 / 终点`.
- At most two top labels are visible.
- Top labels match the selected segment according to the visibility table.
- `0 km` and `32.6 km` never appear in the top row.
- First selected segment shows only `10 km`.
- Last selected segment shows only `30 km`.
- No partial top or bottom capsule appears at a viewport edge.
- The `21.2 km` interruption icon remains unchanged.
- Initial load selects `20-25 km` and shows `20 km`, `25 km`.
- Profile dragging, clicking, keyboard navigation, and minimap navigation
  update top labels correctly.
- The report page has no horizontal page overflow.
