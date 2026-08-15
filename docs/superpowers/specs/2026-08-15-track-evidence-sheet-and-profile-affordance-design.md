# Track Evidence Sheet and Profile Affordance Design

## Goal

Strengthen the connection between the report conclusion and its source tracks
without adding a subjective confidence score or disrupting the report reading
order.

The report adds:

1. Faceted labels for the selected segment boundaries.
2. A taller route minimap and navigation window.
3. A lightweight track-evidence entry above the route title.
4. A bottom sheet containing evidence totals and individual track facts.

## Evidence Entry

Place a button immediately above the route name:

```text
已分析 128 条轨迹 ›
```

Use:

- `10px`
- Weight `700`
- `--gray-500`
- A thin underline in `--gray-500`
- No filled background or surrounding card
- `8px` space before the route title

The entry must remain visually secondary to the `18px` route title.

## Selected Segment Boundary Labels

Only the dynamic labels above the profile use the new faceted shape.

- Size: `44px × 23px`
- Text: `10px`, `--gray-500`
- Background: existing paper/white translucent surface
- Border: `--gray-200`
- Shape: horizontally faceted hexagonal lozenge with `7px` pointed ends
- Position and selected-segment visibility rules remain unchanged

The fixed full-route labels at the bottom of the profile retain their existing
rounded capsule shape. This distinguishes selected boundaries from the global
distance scale.

## Minimap Affordance

Increase the route minimap height:

- Minimap: `68px`
- Navigation window: `60px`
- Window top offset: `3px`
- Existing `2px --gray-500` window border remains
- Existing route colors, CP markers, pointer drag, click navigation, and
  keyboard navigation remain

Do not add visible instructional text. The taller framed window supplies the
drag affordance.

## Track Evidence Bottom Sheet

Clicking the evidence entry opens a modal bottom sheet over the report.

### Presentation

- Initial height: `55%` of the phone viewport
- Top corners: `13px`
- Surface: existing light paper/white
- Background scrim: `rgba(23, 26, 24, .20)`
- Top drag handle: `34px × 4px`
- Header: `轨迹证据`, `18px`
- Close control: icon-only `×`, accessible name `关闭轨迹证据`

The report remains visible behind the sheet to preserve context.

### States and Interaction

- Closed: no scrim or sheet interaction.
- Half: default open state at `55%`.
- Expanded: upward drag expands the sheet to the available phone height.
- Downward drag from the half state closes the sheet.
- Clicking the scrim closes the sheet.
- Clicking the close control closes the sheet.
- Pressing `Escape` closes the sheet.
- While open, focus stays within the sheet and returns to the evidence entry
  after close.
- Reduced-motion mode removes animated transitions.

### Evidence Summary

Show three factual counts in a horizontal row:

| Field | Example |
|---|---:|
| All analyzed tracks | `128 条` |
| Tracks from the last year | `17 条` |
| Tracks overlapping the selected `20–25 km` segment | `6 条` |

The selected segment reference updates when a different profile segment is
selected.

### Evidence Records

List records that overlap the selected segment. Each record contains:

- Date
- Activity type
- Overlap start and end distance
- Overlap length
- Direction: same or reverse

Example:

```text
2026.07.18 · 徒步
重合 18.7–21.2 km · 2.5 km
同向
```

Do not display:

- Confidence or risk scores
- Recommendations
- Claims that nearby tracks prove the entire target segment is passable

## Data

The HTML prototype uses deterministic sample evidence:

- Total analyzed tracks: `128`
- Last-year tracks: `17`
- Per-segment overlap totals and records are stored in a JavaScript data
  structure keyed by the six existing segment indexes.
- The evidence entry count remains the route-level total.
- The sheet overlap count and record list update with `activeRiskSegment`.

## Preserved System Rules

- Font sizes remain limited to `10 / 12 / 18 / 40px`.
- Fibonacci spacing remains `8 / 13 / 21 / 34px`, with `4px` and `7px` used
  only for control geometry and optical shaping.
- Neutral grays remain `--gray-900 / --gray-500 / --gray-200`.
- The profile height remains `184px`.
- Highest-risk automatic positioning remains `20–25 km`.
- Existing six-segment metrics, CP markers, interruption marker, endpoints,
  minimap navigation, and fixed bottom distance scale remain functional.

## Acceptance

- The evidence entry appears above the route title and opens the sheet.
- The route title remains visually stronger than the evidence entry.
- Selected segment boundary labels render as faceted lozenges.
- Fixed bottom distance labels remain rounded capsules.
- The minimap is `68px` high and its window is `60px` high.
- Mouse, touch, keyboard, close button, scrim, and `Escape` provide coherent
  sheet behavior.
- Sheet summary and records update when the selected segment changes.
- The evidence UI contains facts only and no score or recommendation.
- The report retains its four font sizes, three neutral grays, and no page
  horizontal overflow at `393px`.
- Default report load still selects and centers `20–25 km`.
- Browser console contains no errors.
