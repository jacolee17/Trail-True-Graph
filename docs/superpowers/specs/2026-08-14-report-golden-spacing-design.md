# Report Golden Spacing Design

## Goal

Apply one Fibonacci-based spacing rhythm across the complete report screen and
visually align summary icons with their text.

## Spacing Scale

Use only the existing spacing tokens for structural layout:

| Token | Value | Purpose |
| --- | ---: | --- |
| `--space-1` | 8px | Icon-to-text and tight inline spacing |
| `--space-2` | 13px | Internal hierarchy inside a component |
| `--space-3` | 21px | Spacing between sibling components |
| `--space-4` | 34px | Spacing between major report sections |

Values between 1px and 5px remain allowed only for optical correction,
borders, line thickness, and SVG geometry. They must not control structural
spacing between text or components.

## Report Vertical Rhythm

Use the following major spacing:

- Top navigation to route header: `21px`
- Route name to route metadata: `8px`
- Route header to decision panel: `21px`
- Decision panel internal padding: `21px`
- Decision panel to route workbench: `34px`
- Main profile to minimap: `13px`
- Minimap to segment evidence panel: `21px`
- Bottom report padding: `34px`

## Segment Evidence Card

Use:

- Card padding: `21px`
- Distance to conclusion: `8px`
- Heading block to summary: `13px`
- Summary to evidence list: `13px`
- Evidence item gap: `13px`
- Icon to text: `8px`

The risk-level label remains aligned to the top of the heading block.

## Summary Icon Alignment

All evidence rows use a stable `21px` icon column.

Each row:

- Uses a two-column grid: `21px 1fr`
- Has an `8px` horizontal gap
- Aligns items at the start
- Uses a minimum line height of 21px for its text wrapper

The first text line and icon should appear vertically centered relative to one
another. For multi-line text, only later lines extend downward.

The heart-rate waveform remains inside a 21px circular background.

The direct-negative and indirect-evidence icons are also normalized to 21px so
every row shares one visual axis.

## Profile And Minimap

Use:

- Profile workbench top section spacing: `34px`
- Main profile to minimap: `13px`
- Minimap to evidence card: `21px`
- Minimap horizontal margin: `21px`

Distance capsules retain compact internal padding of `8px`.

## Profile Height Alignment

Use the selected segment frame as the single source of truth for main-profile
height.

- Main profile track height: `184px`
- Elevation SVG height: `184px`
- Risk-zone backgrounds: full `184px` coordinate system
- Segment hit areas and selected frame: `184px`

Scale the elevation line, fill, route-termination marker, CP markers, start
marker, and finish marker into the same vertical coordinate system.

Distance capsules remain overlaid inside the bottom of this 184px frame. They
must not create extra height below the selected frame.

The selected frame, risk background, and profile track must share identical top
and bottom edges.

## Route Header

The route name and metadata form one block:

- Name to metadata: `8px`
- Block to decision panel: `21px`

No invisible placeholder or removed badge may affect the header width or
spacing.

## Constraints

- Do not change copy, data, risk colors, or interactions.
- Preserve the horizontal profile, minimap, CP markers, endpoint markers, and
  automatic highest-risk positioning.
- Preserve font sizes `10 / 12 / 18 / 40px`.
- Preserve page width without horizontal overflow.

## Acceptance

- Structural report spacing resolves to only `8 / 13 / 21 / 34px`.
- Decision panel is 34px above the route workbench.
- Main profile, minimap, and evidence card use `13px` then `21px` spacing.
- Profile SVG, risk backgrounds, and selected segment frame share the same
  `184px` height.
- Distance capsules remain inside the selected frame.
- Evidence card padding is 21px.
- Distance, conclusion, summary, and evidence list follow the specified
  hierarchy.
- All evidence icons use a 21px column and align with the first text line.
- Heart-rate icon and physical-load text are visually centered.
- Report interactions remain functional.
