# Report Evidence Visual Hierarchy Design

## Goal

Make the selected segment conclusion the primary visual focus while keeping
terrain metrics readable but clearly secondary.

The primary reading sequence is:

1. `20–25 km`
2. `可能没路`
3. `最高风险`
4. `路线真实性不足与陡峭下降叠加，属于全程最高优先级风险。`
5. Maximum slope, ascent, and descent metrics

## Global Rule Audit

The report page must preserve the existing global system.

### Font Sizes

Only these four font sizes are allowed:

- `10px`: labels and assistance
- `12px`: body text and compact values
- `18px`: section conclusions and selected segment headings
- `40px`: display values

The report page currently renders only `10px`, `12px`, and `18px`, which is
valid because it does not require a display value.

### Neutral Grays

Only these three neutral gray tokens are allowed:

- `--gray-900: #171a18`
- `--gray-500: #626a64`
- `--gray-200: #d9d5cc`

Functional forest, danger, amber, and route colors remain outside the neutral
gray count.

## Selected Segment Hierarchy

### Distance

The selected segment distance uses:

- `18px`
- Weight `700`
- `--ink`

Do not render the distance in muted gray. It is part of the selected segment
conclusion, not metadata.

### Conclusion

The selected segment conclusion uses:

- `18px`
- Weight `700`
- `--ink`

Keep its existing serif typeface and spacing below the distance.

### Risk Level

The risk level uses:

- `10px`
- Weight `800`
- Current segment risk color

It remains a compact semantic signal. It must not grow into a competing title.

### Summary

The selected segment summary uses:

- `12px`
- Weight `500`
- `--ink-2`
- Existing body line height

This promotes the explanation above the terrain metrics without creating a
third heading.

## Terrain Metrics

Maximum slope, ascent, and descent remain in one horizontal row.

### Labels

- `10px`
- Weight `400`
- `--gray-500`

### Values

- `12px`
- Weight `500`
- `--gray-500`

Metric values must not use `--ink` or weight `700`.

### Icons

- Keep the existing icon geometry and `13px` size.
- Change stroke from forest green to `--gray-500`.
- Do not use segment risk colors.

### Dividers

- Keep the current row structure.
- Use a lighter neutral divider derived from `--gray-200`.
- Dividers must be less prominent than the segment card border and summary
  text.

## Preserved Behavior

- Segment selection and horizontal profile navigation remain unchanged.
- Highest-risk automatic positioning remains unchanged.
- Segment metrics continue to update for all six segments.
- Critical evidence rows remain visible only for the highest-risk segment.
- Profile, minimap, CP, endpoint, interruption, and distance labels remain
  unchanged.
- Fibonacci spacing tokens remain `8 / 13 / 21 / 34px`.

## Acceptance

- The report page contains no font size outside `10 / 12 / 18 / 40px`.
- Neutral gray tokens remain exactly the existing three.
- Selected distance and conclusion are both visibly stronger than metric
  values.
- The summary is more prominent than metric labels and values.
- Metric icons, labels, and values use neutral gray.
- Metric values use weight `500`, not `700`.
- Risk level remains the only colored text in the segment heading.
- All six segments preserve their metric data and interaction.
- The report page has no horizontal page overflow at `393px`.
