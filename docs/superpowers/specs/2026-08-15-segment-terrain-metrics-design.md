# Segment Terrain Metrics Design

## Goal

Make the selected segment distance prominent and show the same three terrain
facts for every route segment:

- Maximum slope
- Elevation gain
- Elevation loss

These are prototype estimates derived from the current example elevation
profile. They do not represent imported GPX calculations.

## Segment Data

| Segment | Maximum slope | Gain | Loss |
| --- | ---: | ---: | ---: |
| 0-10 km | 24% | 780 m | 260 m |
| 10-15 km | 31% | 620 m | 310 m |
| 15-20 km | 36% | 540 m | 480 m |
| 20-25 km | 43% | 180 m | 620 m |
| 25-30 km | 34% | 560 m | 730 m |
| 30-32.6 km | 18% | 160 m | 460 m |

The six elevation-gain values total `2,840 m`, matching the route summary.

## Evidence Header

Display the selected distance, such as `20-25 km`, at `18px`.

The distance and conclusion use the same type size but remain separate lines:

1. Segment distance
2. Segment conclusion

Use `8px` between the distance and conclusion. Keep the risk level aligned to
the top-right of the heading block.

## Terrain Metrics

Insert one metrics row between the segment summary and detailed route evidence.

The row contains three equal columns:

1. Maximum slope
2. Gain
3. Loss

Each column contains:

- A compact semantic icon
- A `10px` label
- A `12px` value

Use the existing four-size type system. Do not introduce another font size.

Use restrained vertical separators between columns. Do not place the metrics
inside three cards.

## Icons

- Maximum slope: inclined terrain line
- Gain: upward arrow
- Loss: downward arrow

Icons use the existing neutral or forest color and must not imply another risk
score. They align to the first line of their corresponding label and value
group.

## Spacing

Continue using the Fibonacci spacing system:

- `8px`: icon-to-copy and tight text relationships
- `13px`: summary-to-metrics and metrics-to-evidence
- `21px`: evidence panel padding

The three metrics must fit on one row at the iPhone 14 Pro width.

## Data Flow

Add `maxSlope`, `gain`, and `loss` to every entry in `riskSegmentData`.

When a segment becomes active through:

- Clicking the main profile
- Horizontal profile scrolling
- Keyboard navigation
- Minimap navigation

update the distance, conclusion, level, summary, and all three terrain metrics
from the same segment object.

Terrain metrics remain visible for all six segments. Detailed route evidence
continues to appear only for the highest-risk segment.

## Constraints

- Do not change route-risk classifications or existing copy.
- Do not add advice, scores, or another page.
- Preserve the `184px` profile coordinate system.
- Preserve automatic positioning on the highest-risk segment.
- Preserve the four font sizes and four spacing tokens.
- Preserve the current horizontal profile and minimap interactions.

## Acceptance

- Selected segment distance renders at `18px`.
- Every segment shows maximum slope, gain, and loss.
- Values switch correctly with all existing segment-selection interactions.
- The metrics use one row with three equal columns and no nested cards.
- The six gain values total `2,840 m`.
- Metrics do not overflow or wrap at `393px` viewport width.
- Existing highest-risk evidence remains visible only for `20-25 km`.
- Report page has no horizontal page overflow.
