# First AI-Connected Prototype

## Run

The prototype requires Python 3.9 or newer and no third-party packages.

Set the API key only in the current shell:

```bash
read -s DEEPSEEK_API_KEY
export DEEPSEEK_API_KEY
./scripts/start-prototype.sh
```

Open:

```text
http://127.0.0.1:4180/
```

The key is never returned to the browser or written by the application.

## Flow

```text
Browser uploads GPX/KML XML
-> POST /api/analyze
-> background route parser and geometry analysis
-> DeepSeek V4 Pro Responses API with Web Search
-> source retrieval and excerpt validation
-> facts-only report JSON
-> browser polls job and renders report
```

If the DeepSeek Responses API explicitly rejects V4 Pro web search, the
adapter retries with V4 Flash and records the actual model in
`provenance.model`.

If no API key is configured, geometry analysis still succeeds. The report
states that AI evidence was not searched and never inserts simulated counts.

## Supported Input

- GPX Track (`trk/trkseg/trkpt`)
- GPX Route (`rte/rtept`)
- KML `coordinates`
- KML `gx:Track/gx:coord`
- UTF-8 XML up to 8 MB
- Up to 50,000 route points

KMZ is not supported in this version.

## Runtime Data

Runtime data is private and Git-ignored:

```text
.runtime/uploads/
.runtime/reports/
.runtime/audit/
```

Audit files include the requested and actual model, search packages,
normalized model result, and raw provider response. They do not contain the
API key.

## API

```text
GET  /api/health
POST /api/analyze
GET  /api/jobs/{job_id}
GET  /api/reports/{report_id}
```

Create a job:

```json
{
  "file_name": "route.gpx",
  "content": "<gpx>...</gpx>",
  "model": "deepseek-v4-pro"
}
```

The browser polls until `succeeded` or `failed`. Completed reports can be
restored directly:

```text
/?report={report_id}#report
```

## Test

Run unit tests:

```bash
python3 -m unittest discover -s tests -p 'test_*.py' -v
```

Run the deterministic end-to-end mode without spending model tokens:

```bash
TRAIL_AI_MODE=mock ./scripts/start-prototype.sh
```

Mock evidence uses local source pages but passes through the same URL,
excerpt, deduplication, rule, report, and frontend pipeline.
