# Real-Track UI Baseline V2

## Identity

- Date: `2026-08-15`
- Source commit: `37b2f240916f117e00150175f689c3aa0ea29c73`
- Git tag: `real-track-ui-baseline-2026-08-15-v2`
- Backup file: `core-mobile-flow.html`
- SHA-256:
  `76040b56aa419bc664437a048d496fcdc9847ad7d02710436ac4e65afbbe945f`

This snapshot includes the corrected evidence-sheet close-button alignment.

## Verify

```bash
shasum -a 256 backups/real-track-ui-baseline-2026-08-15-v2/core-mobile-flow.html
```

## Restore

```bash
cp backups/real-track-ui-baseline-2026-08-15-v2/core-mobile-flow.html \
  prototype/core-mobile-flow.html
```

## GPX / KML Readiness Audit

### Present in the Taro codebase

- WeChat file selection through `Taro.chooseMessageFile`
- UTF-8 file reading through `Taro.getFileSystemManager`
- GPX track parsing for `trk / trkseg / trkpt`
- KML coordinate parsing for standard `coordinates` blocks
- Latitude and longitude validation
- Optional elevation and GPX timestamp parsing
- Haversine distance calculation
- Ascent, descent, maximum slope, and 5 km segment calculation
- Imported-report generation and Zustand report-state update

### Not connected to the HTML prototype

The HTML prototype only validates the `.gpx` or `.kml` extension and then
shows fixed sample analysis and report data. It does not read or parse the
selected file.

### Blocking gaps before broad real-file testing

- No GPX `rte / rtept` support
- No KML `gx:Track / gx:coord` support
- No KMZ support
- Multiple GPX segments are flattened without preserving gaps
- Multiple KML geometries can be concatenated into false connecting lines
- No duplicate-point, GPS-jump, or elevation-spike filtering
- Up to 50,000 parsed point objects are stored synchronously in one local
  storage value, which is unsafe for WeChat storage limits
- An 8 MB file is read and parsed synchronously on the UI thread
- Historical-track database and contour evidence are not connected
- The latest HTML report design has not been migrated to the Taro report page
- H5 import is explicitly disabled in `routeImport.ts`
- `project.config.json` still uses `touristappid`; real-device testing needs a
  valid Mini Program AppID
- The repository has no dependency lockfile, installed `node_modules`, or
  generated `dist` build

### Verification limitation

Static source inspection was completed. Runtime TypeScript and WeChat builds
could not be executed because this workspace currently has no accessible
Node.js, npm, or installed project binaries.

## Readiness Decision

The Taro project is ready for a constrained engineering test using small,
standard GPX Track and KML LineString files. It is not ready for unrestricted
user-file ingestion or production conclusions about route existence.
