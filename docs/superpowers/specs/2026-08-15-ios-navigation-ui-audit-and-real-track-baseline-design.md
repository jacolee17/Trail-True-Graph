# iOS Navigation, UI Audit, and Real-Track Baseline Design

## Goal

Stabilize the transition from the home history list to the report, complete a
global UI-system audit, harden the prototype for different phone sizes and
mini-program migration, then create a verifiable baseline before real-track
integration.

## iOS Push Navigation

Use an explicit transition state machine rather than combining `active`,
`visibility`, and stale exit classes in one frame.

### Forward

- Destination report starts at `translateX(100%)`.
- Destination moves to `translateX(0)`.
- Source home moves from `translateX(0)` to `translateX(-24%)`.
- Duration: `380ms`.
- Easing: `cubic-bezier(.32,.72,0,1)`.
- Destination remains above source throughout the transition.

### Back

- Report moves from `translateX(0)` to `translateX(100%)`.
- Home moves from `translateX(-24%)` to `translateX(0)`.
- Duration and easing match the forward transition.

### State Rules

- Use dedicated `enter-from-right`, `active`, `exit-to-left`, and
  `exit-to-right` classes.
- Establish the initial state before transitions with two animation frames.
- Ignore navigation requests while a transition is running.
- Finalize state on `transitionend`, with a timeout fallback.
- Initialize report profile positioning before the report becomes visible.
- Reduced-motion mode switches screens immediately.
- Hash and flow-indicator state update only once per completed navigation.

## Global UI Audit

Preserve:

- Font sizes: `10 / 12 / 18 / 40px`
- Primary spacing: `8 / 13 / 21 / 34px`
- Neutral grays: `--gray-900 / --gray-500 / --gray-200`

Audit and normalize:

- Replace repeated neutral colors with existing tokens.
- Keep functional green, amber, danger, route-segment, and iOS selection colors.
- Keep optical geometry values only for icons, borders, and alignment.
- Ensure controls have a minimum `44px` touch target where they trigger a
  command.
- Ensure text wraps or truncates without changing fixed control dimensions.
- Preserve factual presentation without scores or recommendations.

## Phone and Mini-Program Adaptation

The prototype must work at viewport widths `320 / 375 / 393 / 430px`.

- Use `width: 100%` within the mobile breakpoint.
- Use `100svh` as fallback and `100dvh` as the final dynamic height.
- Define safe-area variables from `env(safe-area-inset-*)`.
- Apply top safe-area padding to status and screen content.
- Apply bottom safe-area padding to report content, toast, and evidence sheet.
- Keep the internal profile canvas at `820px` and horizontally scrollable.
- Prevent page-level horizontal overflow.
- Keep evidence-sheet records vertically scrollable.
- Keep minimap, segment metrics, and report text within their containers.

The HTML remains framework-neutral. State, data, and view updates must stay
separable enough to map to Taro state and components later.

## Baseline Backup

After implementation and verification:

1. Commit the final prototype and audit changes.
2. Copy the final HTML to:

   `backups/real-track-baseline-2026-08-15/core-mobile-flow.html`

3. Write `BASELINE.md` containing:
   - Source commit hash
   - Backup file SHA-256
   - Validation viewport list
   - Purpose and restore instructions
4. Commit the backup artifacts.
5. Create annotated Git tag:

   `real-track-baseline-2026-08-15`

The tag must point to the commit containing both the implementation and backup.

## Acceptance

- Clicking a home history card produces a continuous iOS push animation.
- No intermediate blank frame, flash, or final-position jump occurs.
- Back navigation runs the inverse animation.
- Repeated clicks during transition do not corrupt screen state.
- Reduced-motion mode switches screens without animation.
- Font sizes remain limited to `10 / 12 / 18 / 40px`.
- Neutral gray variables remain exactly three.
- No page-level horizontal overflow at `320 / 375 / 393 / 430px`.
- Safe-area and dynamic-height CSS are present.
- Default report selection remains `20–25 km`.
- Evidence sheet, minimap, markers, and six-segment data remain functional.
- Console contains no errors.
- Backup HTML hash matches the hash recorded in `BASELINE.md`.
- Git tag `real-track-baseline-2026-08-15` points to the backup commit.
