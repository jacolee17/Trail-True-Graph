# Evidence Sheet Stability and Marker Icons Design

## Goal

Refine the track-evidence sheet, restore the original minimap height, remove
page movement when the sheet opens, and simplify route marker semantics.

## Evidence Sheet Typography and Spacing

Preserve the four-size type system:

- Sheet title: `18px`
- Summary values and record titles: `12px`
- Summary labels, record facts, direction labels, and section labels: `10px`

Use the existing spacing rhythm:

- `8px` between the section label and record list
- `13px` vertical padding inside each record
- `8px` between the icon, record copy, and direction
- `13px` between summary and record section
- `21px` horizontal sheet padding

The sheet header and summary remain fixed. Only the record list scrolls.

## Evidence Record Scrolling

The record list must:

- Occupy all remaining sheet height with `flex: 1`
- Use `min-height: 0`
- Use `overflow-y: auto`
- Use `overscroll-behavior: contain`
- Use `-webkit-overflow-scrolling: touch`
- Accept mouse-wheel and touch scrolling
- Preserve the sheet header and summary while records move

The highest-risk segment must include at least eight prototype records so the
list overflows the half-height sheet and vertical scrolling is directly
verifiable.

## Minimap and Navigation Window

Restore the minimap itself to its original dimensions:

- Minimap height: `55px`
- SVG view box: `820 × 55`
- Original profile scale: `.34`
- Original CP marker vertical calculation

Keep the navigation window visually taller:

- Window height: `60px`
- Window top: `-3px`
- Window may overflow above and below the minimap
- The outer minimap must use `overflow: visible`
- The route artwork remains clipped inside a dedicated inner layer

This makes the frame easier to grab without changing the navigation bar's
layout height.

## Stable Sheet Opening

Opening or closing the evidence sheet must not alter:

- Report vertical scroll position
- Profile horizontal scroll position
- Selected risk segment
- Page layout dimensions

Implementation rules:

- Record the report screen's `scrollTop` before opening.
- Move focus into the sheet with `focus({ preventScroll: true })`.
- Restore the saved report `scrollTop` after opening and after closing.
- Restore focus to the evidence entry with `focus({ preventScroll: true })`.
- Keep the modal layer absolutely positioned inside the phone container.
- Do not add body scroll locking that changes scrollbar width.

## Route Marker Icons

Use one shared circular flag marker for:

- Start
- Finish

Start and finish remain distinguishable through their existing accessible
labels and route position, not separate icon geometry.

Checkpoint markers use:

- Existing `21px` circular background
- Centered text `CP`
- `10px`, weight `800`, forest color
- No flag pole or flag shape

The minimap CP dots remain unchanged.

## Acceptance

- Evidence title, summary, and record typography use only `10 / 12 / 18px`.
- Record list scrolls independently when records exceed available height.
- Sheet header and summary remain fixed during record scrolling.
- Minimap height is `55px`.
- Navigation window height is `60px` and visibly extends beyond the minimap.
- Opening and closing the sheet changes report `scrollTop` by `0px`.
- Opening the sheet preserves the selected segment and profile `scrollLeft`.
- Start and finish share the circular flag icon.
- Checkpoint markers display `CP` inside the circle.
- Default highest-risk positioning, six-segment evidence data, keyboard focus
  trapping, and close interactions remain functional.
- The page has no horizontal overflow and the browser console has no errors.
