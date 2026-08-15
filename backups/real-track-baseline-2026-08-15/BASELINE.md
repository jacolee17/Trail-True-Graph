# Real-Track Integration Baseline

## Identity

- Date: `2026-08-15`
- Source implementation commit:
  `735b692715c8c447b83b096bfb1383771bc515fd`
- Git tag: `real-track-baseline-2026-08-15`
- Backup file: `core-mobile-flow.html`
- SHA-256:
  `14a4cf57d5569dc97d0d510524608dfb3f533e6852ccc2f0a9a8901b5b9c54a2`

## Purpose

This is the last verified single-file prototype before real GPX/KML track data
is connected. It preserves the mock data, iOS-style screen navigation, report
workbench, track-evidence sheet, and responsive mobile behavior.

## Validation

- Mobile widths: `320 / 375 / 393 / 430px`
- No page-level horizontal overflow
- iOS forward and back transitions sampled at `0 / 40 / 190 / 390 / 500ms`
- Default report segment: `20–25 km`
- Evidence sheet: 8 records with independent vertical scrolling
- Font sizes: `10 / 12 / 18 / 40px`
- Primary spacing: `8 / 13 / 21 / 34px`
- Neutral grays: `#171A18 / #626A64 / #D9D5CC`
- Minimum command touch target: `44px`
- Browser console: no errors

## Verify

```bash
shasum -a 256 backups/real-track-baseline-2026-08-15/core-mobile-flow.html
```

The output must match the SHA-256 above.

## Restore

Restore only when intentionally returning to the pre-real-data baseline:

```bash
cp backups/real-track-baseline-2026-08-15/core-mobile-flow.html \
  prototype/core-mobile-flow.html
```

The backup is also available from the annotated Git tag:

```bash
git show real-track-baseline-2026-08-15
```
