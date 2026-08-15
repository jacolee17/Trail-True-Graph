# Cross-Platform AI Evidence Roadmap

> **For agentic workers:** REQUIRED SUB-SKILL: Use
> `superpowers:executing-plans` to execute each phase in order. Do not run
> phases in parallel because later phases consume contracts from earlier ones.

**Goal:** Deliver a cross-platform route-analysis service whose deterministic
geometry, AI evidence research, evidence admission, and client rendering are
independently testable.

**Architecture:** The implementation is split into four plans. Phase 1 freezes
schemas and the evidence-research Skill. Phase 2 builds upload, parsing,
geometry, jobs, storage, and deterministic reports without real AI. Phase 3
adds provider adapters, citation validation, evidence admission, and focused
review. Phase 4 connects the Taro client and migrates the approved HTML report
experience.

**Tech Stack:** TypeScript, Zod, Vitest, Fastify, PostgreSQL, Drizzle ORM,
Redis, BullMQ, S3-compatible object storage, OpenAI Responses API, Gemini
Grounding with Google Search, DeepSeek Responses API, Taro React, Zustand.

---

## Phase Order

### Phase 1: Contracts and Evidence Research Skill

Plan:
`docs/superpowers/plans/2026-08-15-phase-1-contracts-and-evidence-skill.md`

Delivers:

- Versioned search-package Schema
- Versioned evidence-candidate Schema
- Versioned admitted-evidence Schema
- Versioned report Schema
- Route-existence policy Schema
- JSON fixtures and contract tests
- `.trae/skills/trail-evidence-research/SKILL.md`
- Provider-neutral prompt and strict output rules

Exit gate:

```text
All valid fixtures parse.
All hallucinated, uncited, vague, or malformed fixtures fail.
The Skill contains no authority to calculate geometry or decide final status.
```

### Phase 2: Deterministic Backend and Job Backbone

Plan path created after the Phase 1 exit gate:
`docs/superpowers/plans/2026-08-15-phase-2-route-jobs-and-geometry.md`

Delivers:

- Authentication boundary
- Presigned route upload
- Analysis-job API and state machine
- Object-storage adapter
- PostgreSQL persistence
- Redis/BullMQ worker
- GPX Track and KML LineString parser
- Geometry and profile computation
- Segment search-package generation
- Deterministic mock evidence adapter
- Report API and summary API

Exit gate:

```text
A standard GPX/KML file produces a complete report through the asynchronous
job flow without calling an external model.
```

### Phase 3: Web-Grounded AI Evidence

Plan path created after the Phase 2 exit gate:
`docs/superpowers/plans/2026-08-15-phase-3-ai-evidence-admission.md`

Delivers:

- OpenAI Web Search adapter
- Gemini Google Search grounding adapter
- DeepSeek Web Search adapter
- Raw-response audit persistence
- Citation normalization
- URL retrieval and excerpt matching
- Source and activity deduplication
- Geometry-supported overlap validation
- Evidence admission policy
- Focused cross-provider review
- Cost, timeout, retry, and circuit-breaker controls

Exit gate:

```text
Uncited claims never enter report counts.
Each displayed evidence item reopens its source.
Highest-priority and possible-no-route segments receive focused review.
```

### Phase 4: Taro Client Integration

Plan path created after the Phase 3 exit gate:
`docs/superpowers/plans/2026-08-15-phase-4-taro-report-integration.md`

Delivers:

- Direct object-storage upload
- Job creation and polling
- Failure and cancellation states
- Versioned report decoder
- Zustand API report state
- Migration of the approved HTML report layout
- Evidence sheet with source links
- Facts-only overall conclusion
- Cross-device responsive verification

Exit gate:

```text
The Mini Program uploads a real route, follows the job state, and renders
every report profile, segment, metric, and admitted-evidence field.
```

## Global Constraints

- The old external Skill file remains unchanged as historical input.
- API keys stay server-side.
- Raw model responses stay in private audit storage.
- No client renders unvalidated model output.
- Search-result absence never proves that a route does not exist.
- No scores, AI confidence percentages, or action advice enter the client
  protocol.
- GPX Route, KML `gx:Track`, and KMZ remain outside the first delivery.
- Each phase ends in a deployable, testable commit before the next starts.
