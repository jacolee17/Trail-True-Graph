# Horizontal Risk Profile Workbench Design

## Goal

Replace the separate risk-detail screen with one horizontally scrollable
evidence workbench on the report screen.

The report should let the user:

1. See the overall route decision.
2. Inspect the complete route profile spatially.
3. Focus a route segment.
4. Read that segment's evidence and action advice without leaving the report.

## Report Decision

The red decision panel contains only:

`不建议按原路线直接通过`

Remove all explanatory copy from this panel. Segment-level explanation belongs
to the risk-profile workbench.

## Full-Bleed Workbench

Rename the section:

`风险路线剖面`

The workbench extends to both screen edges while its heading remains aligned
with the report content.

The horizontal viewport uses the full phone width. Its inner route profile is
wider than the viewport and can be navigated with:

- Touch drag
- Mouse drag
- Trackpad or mouse wheel
- Keyboard left and right arrows

A persistent custom horizontal scrollbar remains below the profile because
mobile browsers may hide their native scrollbar. Its thumb position and width
stay synchronized with the profile viewport. The profile must not create
horizontal overflow on the page itself; only the workbench viewport scrolls.

## Continuous Route Profile

Use one continuous elevation profile for the complete `32.6 km` route.

The profile includes:

- Low-opacity risk-zone backgrounds
- An elevation line colored by the same risk-zone boundaries
- A distance axis
- A visual focus outline for the active segment
- A marker at `21.2 km` where recorded tracks terminate

Risk segments:

| Segment | Distance | Level |
| --- | --- | --- |
| 1 | 0–10 km | Low |
| 2 | 10–15 km | Medium |
| 3 | 15–20 km | High |
| 4 | 20–25 km | Critical |
| 5 | 25–30 km | Medium |
| 6 | 30–32.6 km | Low |

Each segment is an interactive hit area. Selecting a segment updates the
evidence panel below.

## Initial Position

When the report screen becomes active:

- Select segment 4, `20–25 km`.
- Scroll the profile so segment 4 is centered in the viewport.
- Populate the evidence panel with segment 4 data.

This initialization runs when:

- Analysis completes and opens the report.
- A history card opens the report.
- The page loads directly with `#report`.

Do not repeatedly recenter after the user starts browsing.

## Evidence Panel

The evidence panel remains below the horizontal profile and does not scroll
horizontally. It updates according to the active segment.

For the critical `20–25 km` segment, include the core information currently
stored on the detail screen:

### Segment Conclusion

`20–25 km · 可能没路`

`路线真实性不足与陡峭下降叠加，属于全程最高优先级风险。`

### Metrics

- Maximum slope: `43%`
- Continuous descent: `620 m`
- Route-condition risk: `9.2`

### Evidence

1. `21.2 km` has concentrated track termination.
2. No complete passage has been recorded in the last three years.
3. Nearby routes do not prove that the target connection exists.

### Action

`不要按原轨迹直接进入该路段。出发前核验替代线路、最近通过记录、天气和撤退点；现场证据不足时，以撤退为默认方案。`

Lower-risk segments use concise segment-specific summaries:

| Segment | Conclusion | Summary |
| --- | --- | --- |
| 0–10 km | `有重复通过记录` | Historical tracks overlap continuously and the route connection is clear. |
| 10–15 km | `需要谨慎通过` | The route exists, but slope and terrain exposure begin to increase. |
| 15–20 km | `连接段仍需核验` | Historical tracks become sparse and route continuity is less certain. |
| 25–30 km | `路线存在，体能压力较高` | The route is supported by passage evidence, but cumulative fatigue increases error risk. |
| 30–32.6 km | `出口明确` | The route converges toward a verified exit with repeated passage records. |

They do not need the same evidence depth as the critical segment. Their metrics
and action area may be omitted when no useful evidence exists.

## Detail Screen Removal

Remove:

- The complete `[data-screen="detail"]` screen
- Detail-screen-only CSS
- All `data-go="detail"` navigation
- `#detail` as a valid initial route
- Detail-specific keyboard handling
- Detail flow indicators, if any exist

After removal, the user flow is:

`input → analysis → report`

The report is the final evidence surface.

## Interaction State

Maintain one active segment index in JavaScript.

On segment selection:

1. Update active styling and accessibility state.
2. Update the fixed evidence panel.
3. Scroll the selected segment into view only when selection came from a
   click or keyboard command.

Scrolling alone may update the active segment after scrolling settles. Choose
the segment whose center is closest to the viewport center.

## Accessibility

- The profile viewport is focusable.
- Each segment is exposed as a button with distance and risk level.
- The selected segment uses `aria-pressed="true"`.
- Left and right arrow keys select adjacent segments.
- The evidence panel uses `aria-live="polite"` so changes are announced.
- Reduced-motion users receive immediate positioning without smooth scrolling.

## Constraints

- Preserve the iPhone 14 Pro prototype size: `393 × 852px`.
- Preserve font sizes: `10 / 12 / 18 / 40px`.
- Preserve spacing levels: `8 / 13 / 21 / 34px`.
- Preserve the three neutral gray levels.
- Keep the page free of horizontal overflow.
- Do not change route-analysis logic.

## Acceptance Checks

- The decision panel contains only the large conclusion.
- The workbench reaches both screen edges.
- The route profile is wider than its viewport and horizontally scrollable.
- A persistent custom scrollbar is present and synchronized with profile
  scrolling.
- The critical segment is centered automatically on initial report display.
- All critical-segment metrics, evidence, and action advice appear below the
  profile.
- Selecting another segment updates the explanation without navigation.
- Touch, mouse drag, wheel, and keyboard navigation work.
- The detail screen and all `#detail` navigation are removed.
- Direct loading of `#detail` no longer activates a removed screen.
- The report screen does not create page-level horizontal overflow.
