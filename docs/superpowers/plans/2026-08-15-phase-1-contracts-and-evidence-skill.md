# Phase 1 Contracts and Evidence Skill Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use
> `superpowers:executing-plans` to implement this plan task-by-task. Steps use
> checkbox (`- [ ]`) syntax for tracking.

**Goal:** Create tested, versioned TypeScript contracts and a reusable evidence
research Skill that force every AI provider to return cited candidates without
granting AI authority over geometry or final route status.

**Architecture:** Add a small workspace package for Zod contracts and a
separate pure policy package for route-existence status rules. Generate JSON
Schema from the same Zod definitions used at runtime. Create a workspace Skill
that consumes the search-package contract and returns the search-result
envelope. Keep backend transport, databases, external model calls, and Taro UI
changes outside this phase.

**Tech Stack:** Node.js 20+, pnpm, TypeScript 5.1, Zod 3.23.8,
zod-to-json-schema 3.23.5, Vitest 2.1.9.

---

## Scope and File Map

Create:

```text
pnpm-workspace.yaml
packages/contracts/
  package.json
  tsconfig.json
  src/index.ts
  src/search-package.ts
  src/evidence.ts
  src/report.ts
  src/json-schema.ts
  tests/search-package.test.ts
  tests/evidence.test.ts
  tests/report.test.ts
packages/evidence-policy/
  package.json
  tsconfig.json
  src/index.ts
  src/evaluate-route-status.ts
  tests/evaluate-route-status.test.ts
.trae/skills/trail-evidence-research/
  SKILL.md
  references/input-contract.md
  references/output-contract.md
  references/search-and-citation-rules.md
```

Modify:

```text
package.json
```

Responsibilities:

- `packages/contracts`: wire-format validation only; no network or business
  decisions.
- `packages/evidence-policy`: deterministic status decisions only; no model or
  transport dependencies.
- `.trae/skills/trail-evidence-research`: search behavior and strict output
  instructions only; no final report authority.

## Task 1: Establish the Contract Workspace

**Files:**

- Create: `pnpm-workspace.yaml`
- Modify: `package.json`
- Create: `packages/contracts/package.json`
- Create: `packages/contracts/tsconfig.json`
- Create: `packages/contracts/src/index.ts`
- Create: `packages/evidence-policy/package.json`
- Create: `packages/evidence-policy/tsconfig.json`
- Create: `packages/evidence-policy/src/index.ts`

- [ ] **Step 1: Verify the required runtime**

Run:

```bash
node --version
corepack pnpm --version
```

Expected:

```text
Node prints v20.x or newer.
pnpm prints 9.x or newer.
```

If `node` is unavailable, stop execution and mark the phase blocked. Do not
edit dependency files without a runtime capable of generating the lockfile.

- [ ] **Step 2: Create the workspace declaration**

Create `pnpm-workspace.yaml`:

```yaml
packages:
  - packages/*
```

- [ ] **Step 3: Add root contract commands**

Add these fields to the existing root `package.json` without changing Taro
dependency versions:

```json
{
  "packageManager": "pnpm@9.15.4",
  "scripts": {
    "contracts:test": "pnpm --filter @trail/contracts test && pnpm --filter @trail/evidence-policy test",
    "contracts:check": "pnpm --filter @trail/contracts check && pnpm --filter @trail/evidence-policy check",
    "contracts:schemas": "pnpm --filter @trail/contracts schemas"
  }
}
```

Preserve all existing scripts.

- [ ] **Step 4: Create the contracts package**

Create `packages/contracts/package.json`:

```json
{
  "name": "@trail/contracts",
  "version": "0.1.0",
  "private": true,
  "type": "module",
  "main": "./src/index.ts",
  "types": "./src/index.ts",
  "scripts": {
    "test": "vitest run",
    "check": "tsc --noEmit",
    "schemas": "tsx src/json-schema.ts"
  },
  "dependencies": {
    "zod": "3.23.8"
  },
  "devDependencies": {
    "tsx": "4.19.2",
    "typescript": "5.1.6",
    "vitest": "2.1.9",
    "zod-to-json-schema": "3.23.5"
  }
}
```

Create `packages/contracts/tsconfig.json`:

```json
{
  "compilerOptions": {
    "target": "ES2022",
    "module": "ESNext",
    "moduleResolution": "Bundler",
    "strict": true,
    "noUncheckedIndexedAccess": true,
    "skipLibCheck": true,
    "types": ["vitest/globals"]
  },
  "include": ["src", "tests"]
}
```

Create `packages/contracts/src/index.ts`:

```ts
export * from './search-package'
export * from './evidence'
export * from './report'
```

- [ ] **Step 5: Create the evidence-policy package**

Create `packages/evidence-policy/package.json`:

```json
{
  "name": "@trail/evidence-policy",
  "version": "0.1.0",
  "private": true,
  "type": "module",
  "main": "./src/index.ts",
  "types": "./src/index.ts",
  "scripts": {
    "test": "vitest run",
    "check": "tsc --noEmit"
  },
  "dependencies": {
    "@trail/contracts": "workspace:*"
  },
  "devDependencies": {
    "typescript": "5.1.6",
    "vitest": "2.1.9"
  }
}
```

Create `packages/evidence-policy/tsconfig.json`:

```json
{
  "compilerOptions": {
    "target": "ES2022",
    "module": "ESNext",
    "moduleResolution": "Bundler",
    "strict": true,
    "noUncheckedIndexedAccess": true,
    "skipLibCheck": true,
    "types": ["vitest/globals"]
  },
  "include": ["src", "tests"]
}
```

Create `packages/evidence-policy/src/index.ts`:

```ts
export * from './evaluate-route-status'
```

- [ ] **Step 6: Install and lock dependencies**

Run:

```bash
corepack pnpm install
```

Expected:

```text
pnpm-lock.yaml is created.
Both @trail/contracts and @trail/evidence-policy are linked.
```

- [ ] **Step 7: Commit the workspace**

```bash
git add package.json pnpm-workspace.yaml pnpm-lock.yaml packages
git commit -m "build: add contract workspace"
```

## Task 2: Define the Segment Search Package

**Files:**

- Create: `packages/contracts/src/search-package.ts`
- Test: `packages/contracts/tests/search-package.test.ts`

- [ ] **Step 1: Write the failing search-package tests**

Create `packages/contracts/tests/search-package.test.ts`:

```ts
import { describe, expect, it } from 'vitest'
import { TrailSearchPackageSchema } from '../src/search-package'

const validPackage = {
  schema_version: 'trail-search-package/1.0',
  route_id: 'route_01',
  segment_id: 'seg_04',
  start_km: 20,
  end_km: 25,
  start: { latitude: 30.1, longitude: 120.1 },
  end: { latitude: 30.2, longitude: 120.2 },
  bbox: [120, 30, 120.3, 30.3],
  sampled_points: [
    { latitude: 30.1, longitude: 120.1, distance_m: 20000 }
  ],
  place_names: ['麻田岭', '东甸子梁'],
  terrain: {
    max_slope_percent: 43,
    ascent_m: 180,
    descent_m: 620
  }
}

describe('TrailSearchPackageSchema', () => {
  it('accepts a valid segment package', () => {
    expect(TrailSearchPackageSchema.parse(validPackage).segment_id).toBe('seg_04')
  })

  it('rejects reversed segment distance', () => {
    expect(() =>
      TrailSearchPackageSchema.parse({
        ...validPackage,
        start_km: 25,
        end_km: 20
      })
    ).toThrow('end_km must be greater than start_km')
  })

  it('rejects invalid coordinates', () => {
    expect(() =>
      TrailSearchPackageSchema.parse({
        ...validPackage,
        start: { latitude: 120, longitude: 30 }
      })
    ).toThrow()
  })

  it('rejects a bbox that does not contain both endpoints', () => {
    expect(() =>
      TrailSearchPackageSchema.parse({
        ...validPackage,
        bbox: [121, 31, 122, 32]
      })
    ).toThrow('bbox must contain segment endpoints')
  })
})
```

- [ ] **Step 2: Run the test and verify failure**

Run:

```bash
corepack pnpm --filter @trail/contracts test -- search-package.test.ts
```

Expected:

```text
FAIL because ../src/search-package does not exist.
```

- [ ] **Step 3: Implement the search-package contract**

Create `packages/contracts/src/search-package.ts`:

```ts
import { z } from 'zod'

export const CoordinateSchema = z.object({
  latitude: z.number().min(-90).max(90),
  longitude: z.number().min(-180).max(180)
})

export const SampledRoutePointSchema = CoordinateSchema.extend({
  distance_m: z.number().nonnegative()
})

export const SegmentTerrainSchema = z.object({
  max_slope_percent: z.number().nonnegative().nullable(),
  ascent_m: z.number().nonnegative().nullable(),
  descent_m: z.number().nonnegative().nullable()
})

export const TrailSearchPackageSchema = z
  .object({
    schema_version: z.literal('trail-search-package/1.0'),
    route_id: z.string().min(1),
    segment_id: z.string().min(1),
    start_km: z.number().nonnegative(),
    end_km: z.number().positive(),
    start: CoordinateSchema,
    end: CoordinateSchema,
    bbox: z.tuple([
      z.number().min(-180).max(180),
      z.number().min(-90).max(90),
      z.number().min(-180).max(180),
      z.number().min(-90).max(90)
    ]),
    sampled_points: z.array(SampledRoutePointSchema).min(1).max(200),
    place_names: z.array(z.string().min(1)).max(30),
    terrain: SegmentTerrainSchema
  })
  .superRefine((value, context) => {
    if (value.end_km <= value.start_km) {
      context.addIssue({
        code: z.ZodIssueCode.custom,
        message: 'end_km must be greater than start_km'
      })
    }
    const [west, south, east, north] = value.bbox
    const contains = (point: z.infer<typeof CoordinateSchema>) =>
      point.longitude >= west &&
      point.longitude <= east &&
      point.latitude >= south &&
      point.latitude <= north
    if (west > east || south > north || !contains(value.start) || !contains(value.end)) {
      context.addIssue({
        code: z.ZodIssueCode.custom,
        message: 'bbox must contain segment endpoints'
      })
    }
  })

export type TrailSearchPackage = z.infer<typeof TrailSearchPackageSchema>
```

- [ ] **Step 4: Run the test and type check**

Run:

```bash
corepack pnpm --filter @trail/contracts test -- search-package.test.ts
corepack pnpm --filter @trail/contracts check
```

Expected:

```text
4 tests pass.
TypeScript reports no errors.
```

- [ ] **Step 5: Commit the search-package contract**

```bash
git add packages/contracts/src/search-package.ts packages/contracts/tests/search-package.test.ts
git commit -m "feat: define trail search package contract"
```

## Task 3: Define Candidate and Search-Result Contracts

**Files:**

- Create: `packages/contracts/src/evidence.ts`
- Test: `packages/contracts/tests/evidence.test.ts`

- [ ] **Step 1: Write failing evidence tests**

Create `packages/contracts/tests/evidence.test.ts`:

```ts
import { describe, expect, it } from 'vitest'
import {
  EvidenceSearchResultSchema,
  EvidenceCandidateSchema
} from '../src/evidence'

const candidate = {
  schema_version: 'trail-evidence-candidate/1.0',
  candidate_id: 'cand_01',
  segment_id: 'seg_04',
  type: 'partial_overlap',
  source: {
    provider: 'liangbulu',
    url: 'https://example.com/track/12345',
    title: '东甸子梁徒步轨迹',
    entity_id: 'liangbulu:track:12345',
    track_id: '12345',
    retrieved_at: '2026-08-15T09:22:00.000Z'
  },
  activity: {
    date: '2026-07-18',
    date_status: 'known',
    direction: 'same'
  },
  overlap: {
    start_km: 20.1,
    end_km: 21,
    length_km: 0.9,
    method: 'place_and_geometry_supported'
  },
  excerpt: '网页中可核验的原始事实片段',
  claims: [
    {
      field: 'activity.date',
      value: '2026-07-18',
      citation_url: 'https://example.com/track/12345'
    }
  ],
  search: {
    provider: 'openai',
    query: 'site:2bulu.com 东甸子梁 麻田岭 徒步轨迹'
  }
}

describe('EvidenceCandidateSchema', () => {
  it('accepts a fully cited candidate', () => {
    expect(EvidenceCandidateSchema.parse(candidate).source.entity_id).toBe(
      'liangbulu:track:12345'
    )
  })

  it('rejects a candidate without a URL', () => {
    const source = { ...candidate.source, url: '' }
    expect(() => EvidenceCandidateSchema.parse({ ...candidate, source })).toThrow()
  })

  it('rejects vague activity dates', () => {
    const activity = { ...candidate.activity, date: 'recent' }
    expect(() => EvidenceCandidateSchema.parse({ ...candidate, activity })).toThrow()
  })

  it('rejects overlap length inconsistent with endpoints', () => {
    const overlap = { ...candidate.overlap, length_km: 4.5 }
    expect(() => EvidenceCandidateSchema.parse({ ...candidate, overlap })).toThrow(
      'overlap length must match overlap endpoints'
    )
  })
})

describe('EvidenceSearchResultSchema', () => {
  it('accepts candidate_found with candidates', () => {
    expect(
      EvidenceSearchResultSchema.parse({
        schema_version: 'trail-evidence-search-result/1.0',
        status: 'candidate_found',
        candidates: [candidate],
        clues: [],
        queries: ['site:2bulu.com 东甸子梁']
      }).candidates
    ).toHaveLength(1)
  })

  it('rejects candidate_found without candidates', () => {
    expect(() =>
      EvidenceSearchResultSchema.parse({
        schema_version: 'trail-evidence-search-result/1.0',
        status: 'candidate_found',
        candidates: [],
        clues: [],
        queries: ['东甸子梁']
      })
    ).toThrow('candidate_found requires candidates')
  })

  it('rejects not_found with fabricated candidates', () => {
    expect(() =>
      EvidenceSearchResultSchema.parse({
        schema_version: 'trail-evidence-search-result/1.0',
        status: 'not_found',
        candidates: [candidate],
        clues: [],
        queries: ['东甸子梁']
      })
    ).toThrow('not_found cannot contain candidates')
  })

  it('accepts clue_only without evidence counts', () => {
    const parsed = EvidenceSearchResultSchema.parse({
      schema_version: 'trail-evidence-search-result/1.0',
      status: 'clue_only',
      candidates: [],
      clues: [
        {
          text: '可能相关地名：东甸子梁北坡',
          source_url: null
        }
      ],
      queries: ['东甸子梁 北坡']
    })
    expect(parsed.status).toBe('clue_only')
  })
})
```

- [ ] **Step 2: Run tests and verify failure**

Run:

```bash
corepack pnpm --filter @trail/contracts test -- evidence.test.ts
```

Expected:

```text
FAIL because ../src/evidence does not exist.
```

- [ ] **Step 3: Implement evidence contracts**

Create `packages/contracts/src/evidence.ts`:

```ts
import { z } from 'zod'

const IsoDateSchema = z.string().regex(/^\d{4}-\d{2}-\d{2}$/)
const IsoDateTimeSchema = z.string().datetime()

export const EvidenceTypeSchema = z.enum([
  'direct_overlap',
  'partial_overlap',
  'node_support',
  'explicit_closure',
  'repeated_termination',
  'connection_missing'
])

export const OverlapMethodSchema = z.enum([
  'geometry_verified',
  'place_and_geometry_supported',
  'textual_only'
])

export const EvidenceCandidateSchema = z
  .object({
    schema_version: z.literal('trail-evidence-candidate/1.0'),
    candidate_id: z.string().min(1),
    segment_id: z.string().min(1),
    type: EvidenceTypeSchema,
    source: z.object({
      provider: z.string().min(1),
      url: z.string().url(),
      title: z.string().min(1),
      entity_id: z.string().min(1),
      track_id: z.string().min(1).nullable(),
      retrieved_at: IsoDateTimeSchema
    }),
    activity: z
      .object({
        date: IsoDateSchema.nullable(),
        date_status: z.enum(['known', 'date_unknown']),
        direction: z.enum(['same', 'reverse', 'unknown'])
      })
      .superRefine((value, context) => {
        if (value.date_status === 'known' && value.date === null) {
          context.addIssue({
            code: z.ZodIssueCode.custom,
            message: 'known date requires a value'
          })
        }
        if (value.date_status === 'date_unknown' && value.date !== null) {
          context.addIssue({
            code: z.ZodIssueCode.custom,
            message: 'date_unknown requires null date'
          })
        }
      }),
    overlap: z
      .object({
        start_km: z.number().nonnegative().nullable(),
        end_km: z.number().nonnegative().nullable(),
        length_km: z.number().nonnegative().nullable(),
        method: OverlapMethodSchema
      })
      .superRefine((value, context) => {
        if (value.method === 'textual_only') return
        if (
          value.start_km === null ||
          value.end_km === null ||
          value.length_km === null
        ) {
          context.addIssue({
            code: z.ZodIssueCode.custom,
            message: 'geometry-supported overlap requires distances'
          })
          return
        }
        const expectedLength = value.end_km - value.start_km
        if (expectedLength < 0 || Math.abs(expectedLength - value.length_km) > 0.05) {
          context.addIssue({
            code: z.ZodIssueCode.custom,
            message: 'overlap length must match overlap endpoints'
          })
        }
      }),
    excerpt: z.string().min(1),
    claims: z
      .array(
        z.object({
          field: z.string().min(1),
          value: z.union([z.string(), z.number(), z.boolean(), z.null()]),
          citation_url: z.string().url()
        })
      )
      .min(1),
    search: z.object({
      provider: z.enum(['openai', 'gemini', 'deepseek']),
      query: z.string().min(1)
    })
  })
  .superRefine((value, context) => {
    let sourceUrl: string
    try {
      sourceUrl = new URL(value.source.url).toString()
    } catch {
      return
    }
    const hasForeignCitation = value.claims.some((claim) => {
      try {
        return new URL(claim.citation_url).toString() !== sourceUrl
      } catch {
        return true
      }
    })
    if (hasForeignCitation) {
      context.addIssue({
        code: z.ZodIssueCode.custom,
        message: 'candidate claims must cite the candidate source'
      })
    }
  })

export const EvidenceClueSchema = z.object({
  text: z.string().min(1),
  source_url: z.string().url().nullable()
})

export const EvidenceSearchResultSchema = z
  .object({
    schema_version: z.literal('trail-evidence-search-result/1.0'),
    status: z.enum([
      'candidate_found',
      'not_found',
      'source_unavailable',
      'clue_only',
      'invalid_input'
    ]),
    candidates: z.array(EvidenceCandidateSchema),
    clues: z.array(EvidenceClueSchema),
    queries: z.array(z.string().min(1)).min(1)
  })
  .superRefine((value, context) => {
    if (value.status === 'candidate_found' && value.candidates.length === 0) {
      context.addIssue({
        code: z.ZodIssueCode.custom,
        message: 'candidate_found requires candidates'
      })
    }
    if (value.status !== 'candidate_found' && value.candidates.length > 0) {
      context.addIssue({
        code: z.ZodIssueCode.custom,
        message: `${value.status} cannot contain candidates`
      })
    }
    if (value.status === 'clue_only' && value.clues.length === 0) {
      context.addIssue({
        code: z.ZodIssueCode.custom,
        message: 'clue_only requires clues'
      })
    }
  })

export type EvidenceCandidate = z.infer<typeof EvidenceCandidateSchema>
export type EvidenceSearchResult = z.infer<typeof EvidenceSearchResultSchema>
```

- [ ] **Step 4: Run tests and type check**

Run:

```bash
corepack pnpm --filter @trail/contracts test -- evidence.test.ts
corepack pnpm --filter @trail/contracts check
```

Expected:

```text
8 tests pass.
TypeScript reports no errors.
```

- [ ] **Step 5: Commit evidence contracts**

```bash
git add packages/contracts/src/evidence.ts packages/contracts/tests/evidence.test.ts
git commit -m "feat: define cited evidence contracts"
```

## Task 4: Define Admitted Evidence and Report Contracts

**Files:**

- Create: `packages/contracts/src/report.ts`
- Test: `packages/contracts/tests/report.test.ts`

- [ ] **Step 1: Write failing report tests**

Create `packages/contracts/tests/report.test.ts`:

```ts
import { describe, expect, it } from 'vitest'
import { TrailReportSchema } from '../src/report'

const report = {
  schema_version: 'trail-report/1.0',
  report_id: 'rpt_01',
  job_id: 'job_01',
  route: {
    name: '高山穿越路线',
    source_format: 'gpx',
    point_count: 1842,
    distance_km: 32.6,
    ascent_m: 2840,
    descent_m: 2790,
    has_elevation: true,
    started_at: '2026-08-10T01:20:00.000Z'
  },
  overall: {
    conclusion: '路线真实性不足与陡峭下降叠加',
    summary: '20–25 km 的连续通过证据不足，同时包含 620 m 下降。',
    priority_segment_id: 'seg_04'
  },
  profile: {
    sample_interval_m: 50,
    points: [
      { distance_m: 0, elevation_m: 840 },
      { distance_m: 50, elevation_m: 846 }
    ],
    markers: [
      { type: 'start', label: '起点', distance_m: 0 }
    ]
  },
  segments: [
    {
      id: 'seg_04',
      start_km: 20,
      end_km: 25,
      route_status: 'possible_no_route',
      conclusion: '可能没路',
      priority: 'highest',
      summary: '路线真实性不足与陡峭下降叠加。',
      terrain: {
        max_slope_percent: 43,
        ascent_m: 180,
        descent_m: 620
      },
      route_existence: {
        admitted_track_count: 0,
        recent_track_count: 0,
        latest_activity_date: null,
        continuous_traversal_status: 'insufficient_evidence'
      },
      evidence_ids: ['ev_negative_01']
    }
  ],
  evidence_summary: {
    admitted_count: 1,
    recent_count: 0,
    priority_segment_admitted_count: 1,
    clue_count: 4,
    rejected_count: 2
  },
  evidence: [
    {
      schema_version: 'trail-admitted-evidence/1.0',
      id: 'ev_negative_01',
      candidate_id: 'cand_negative_01',
      segment_id: 'seg_04',
      type: 'repeated_termination',
      status: 'admitted',
      source: {
        provider: 'liangbulu',
        url: 'https://example.com/track/12345',
        title: '东甸子梁徒步轨迹',
        entity_id: 'liangbulu:track:12345',
        track_id: '12345',
        retrieved_at: '2026-08-15T09:22:00.000Z'
      },
      activity: {
        date: '2026-07-18',
        direction: 'same'
      },
      overlap: {
        start_km: 20.1,
        end_km: 21,
        length_km: 0.9,
        method: 'geometry_verified'
      },
      excerpt: '轨迹在连接段前终止。',
      validation: {
        url_retrieved: true,
        excerpt_matched: true,
        identity_deduplicated: true,
        geometry_conflict: false
      },
      models: {
        primary: 'openai',
        reviewer: 'gemini',
        agreement: 'confirmed'
      }
    }
  ],
  provenance: {
    geometry_engine_version: 'geometry/1.0',
    evidence_policy_version: 'route-existence/1.0',
    generated_at: '2026-08-15T09:25:00.000Z'
  }
}

describe('TrailReportSchema', () => {
  it('accepts a facts-only report', () => {
    expect(TrailReportSchema.parse(report).segments).toHaveLength(1)
  })

  it('rejects an unknown priority segment', () => {
    expect(() =>
      TrailReportSchema.parse({
        ...report,
        overall: { ...report.overall, priority_segment_id: 'missing' }
      })
    ).toThrow('priority segment must exist')
  })

  it('rejects evidence references missing from the evidence array', () => {
    expect(() =>
      TrailReportSchema.parse({
        ...report,
        evidence: []
      })
    ).toThrow('segment evidence_ids must exist')
  })

  it('rejects recommendation fields', () => {
    expect(() =>
      TrailReportSchema.parse({
        ...report,
        overall: { ...report.overall, advice: '建议绕行' }
      })
    ).toThrow()
  })
})
```

- [ ] **Step 2: Run tests and verify failure**

Run:

```bash
corepack pnpm --filter @trail/contracts test -- report.test.ts
```

Expected:

```text
FAIL because ../src/report does not exist.
```

- [ ] **Step 3: Implement admitted evidence and report schemas**

Create `packages/contracts/src/report.ts`:

```ts
import { z } from 'zod'
import { EvidenceTypeSchema, OverlapMethodSchema } from './evidence'
import { SegmentTerrainSchema } from './search-package'

const IsoDateSchema = z.string().regex(/^\d{4}-\d{2}-\d{2}$/)
const IsoDateTimeSchema = z.string().datetime()
const ProviderSchema = z.enum(['openai', 'gemini', 'deepseek'])

export const AdmittedEvidenceSchema = z.object({
  schema_version: z.literal('trail-admitted-evidence/1.0'),
  id: z.string().min(1),
  candidate_id: z.string().min(1),
  segment_id: z.string().min(1),
  type: EvidenceTypeSchema,
  status: z.literal('admitted'),
  source: z.object({
    provider: z.string().min(1),
    url: z.string().url(),
    title: z.string().min(1),
    entity_id: z.string().min(1),
    track_id: z.string().min(1).nullable(),
    retrieved_at: IsoDateTimeSchema
  }),
  activity: z.object({
    date: IsoDateSchema.nullable(),
    direction: z.enum(['same', 'reverse', 'unknown'])
  }),
  overlap: z.object({
    start_km: z.number().nonnegative().nullable(),
    end_km: z.number().nonnegative().nullable(),
    length_km: z.number().nonnegative().nullable(),
    method: OverlapMethodSchema
  }),
  excerpt: z.string().min(1),
  validation: z.object({
    url_retrieved: z.literal(true),
    excerpt_matched: z.literal(true),
    identity_deduplicated: z.literal(true),
    geometry_conflict: z.literal(false)
  }),
  models: z.object({
    primary: ProviderSchema,
    reviewer: ProviderSchema.nullable(),
    agreement: z.enum(['not_reviewed', 'confirmed', 'disputed'])
  })
}).strict()

export const RouteStatusSchema = z.enum([
  'confirmed_traversed',
  'partially_supported',
  'insufficient_evidence',
  'possible_no_route'
])

const SegmentSchema = z.object({
  id: z.string().min(1),
  start_km: z.number().nonnegative(),
  end_km: z.number().positive(),
  route_status: RouteStatusSchema,
  conclusion: z.string().min(1),
  priority: z.enum(['normal', 'elevated', 'high', 'highest']),
  summary: z.string().min(1),
  terrain: SegmentTerrainSchema,
  route_existence: z.object({
    admitted_track_count: z.number().int().nonnegative(),
    recent_track_count: z.number().int().nonnegative(),
    latest_activity_date: IsoDateSchema.nullable(),
    continuous_traversal_status: RouteStatusSchema
  }),
  evidence_ids: z.array(z.string().min(1))
}).strict()

export const TrailReportSchema = z
  .object({
    schema_version: z.literal('trail-report/1.0'),
    report_id: z.string().min(1),
    job_id: z.string().min(1),
    route: z.object({
      name: z.string().min(1),
      source_format: z.enum(['gpx', 'kml']),
      point_count: z.number().int().min(2),
      distance_km: z.number().positive(),
      ascent_m: z.number().nonnegative().nullable(),
      descent_m: z.number().nonnegative().nullable(),
      has_elevation: z.boolean(),
      started_at: IsoDateTimeSchema.nullable()
    }).strict(),
    overall: z.object({
      conclusion: z.string().min(1),
      summary: z.string().min(1),
      priority_segment_id: z.string().min(1)
    }).strict(),
    profile: z.object({
      sample_interval_m: z.number().positive(),
      points: z.array(
        z.object({
          distance_m: z.number().nonnegative(),
          elevation_m: z.number().nullable()
        })
      ).min(2),
      markers: z.array(
        z.object({
          type: z.enum(['start', 'finish', 'checkpoint', 'track_break']),
          label: z.string().min(1),
          distance_m: z.number().nonnegative()
        })
      )
    }).strict(),
    segments: z.array(SegmentSchema).min(1),
    evidence_summary: z.object({
      admitted_count: z.number().int().nonnegative(),
      recent_count: z.number().int().nonnegative(),
      priority_segment_admitted_count: z.number().int().nonnegative(),
      clue_count: z.number().int().nonnegative(),
      rejected_count: z.number().int().nonnegative()
    }).strict(),
    evidence: z.array(AdmittedEvidenceSchema),
    provenance: z.object({
      geometry_engine_version: z.string().min(1),
      evidence_policy_version: z.string().min(1),
      generated_at: IsoDateTimeSchema
    }).strict()
  })
  .strict()
  .superRefine((value, context) => {
    const segmentIds = new Set(value.segments.map((segment) => segment.id))
    if (!segmentIds.has(value.overall.priority_segment_id)) {
      context.addIssue({
        code: z.ZodIssueCode.custom,
        message: 'priority segment must exist'
      })
    }
    const evidenceIds = new Set(value.evidence.map((item) => item.id))
    if (
      value.segments.some((segment) =>
        segment.evidence_ids.some((id) => !evidenceIds.has(id))
      )
    ) {
      context.addIssue({
        code: z.ZodIssueCode.custom,
        message: 'segment evidence_ids must exist'
      })
    }
  })

export type AdmittedEvidence = z.infer<typeof AdmittedEvidenceSchema>
export type TrailReport = z.infer<typeof TrailReportSchema>
export type RouteStatus = z.infer<typeof RouteStatusSchema>
```

- [ ] **Step 4: Run tests and type check**

Run:

```bash
corepack pnpm --filter @trail/contracts test -- report.test.ts
corepack pnpm --filter @trail/contracts check
```

Expected:

```text
4 tests pass.
TypeScript reports no errors.
```

- [ ] **Step 5: Commit report contracts**

```bash
git add packages/contracts/src/report.ts packages/contracts/tests/report.test.ts
git commit -m "feat: define trail report contract"
```

## Task 5: Implement the Route-Existence Policy

**Files:**

- Create: `packages/evidence-policy/src/evaluate-route-status.ts`
- Test: `packages/evidence-policy/tests/evaluate-route-status.test.ts`

- [ ] **Step 1: Write failing policy tests**

Create `packages/evidence-policy/tests/evaluate-route-status.test.ts`:

```ts
import { describe, expect, it } from 'vitest'
import {
  DEFAULT_ROUTE_EXISTENCE_POLICY,
  evaluateRouteStatus
} from '../src/evaluate-route-status'

describe('evaluateRouteStatus', () => {
  it('confirms traversal only with independent, recent, continuous coverage', () => {
    expect(
      evaluateRouteStatus({
        independentActivityCount: 2,
        activityWithinThreeYears: true,
        geometryCoverageRatio: 0.93,
        longestUncoveredGapM: 120,
        admittedNegativeEvidenceCount: 0
      })
    ).toBe('confirmed_traversed')
  })

  it('returns partial support when evidence misses continuity threshold', () => {
    expect(
      evaluateRouteStatus({
        independentActivityCount: 2,
        activityWithinThreeYears: true,
        geometryCoverageRatio: 0.72,
        longestUncoveredGapM: 450,
        admittedNegativeEvidenceCount: 0
      })
    ).toBe('partially_supported')
  })

  it('does not equate no search result with no route', () => {
    expect(
      evaluateRouteStatus({
        independentActivityCount: 0,
        activityWithinThreeYears: false,
        geometryCoverageRatio: 0,
        longestUncoveredGapM: 5000,
        admittedNegativeEvidenceCount: 0
      })
    ).toBe('insufficient_evidence')
  })

  it('requires admitted negative evidence for possible_no_route', () => {
    expect(
      evaluateRouteStatus({
        independentActivityCount: 0,
        activityWithinThreeYears: false,
        geometryCoverageRatio: 0,
        longestUncoveredGapM: 5000,
        admittedNegativeEvidenceCount: 2
      })
    ).toBe('possible_no_route')
  })

  it('exports the versioned default policy', () => {
    expect(DEFAULT_ROUTE_EXISTENCE_POLICY.version).toBe('route-existence/1.0')
  })
})
```

- [ ] **Step 2: Run tests and verify failure**

Run:

```bash
corepack pnpm --filter @trail/evidence-policy test
```

Expected:

```text
FAIL because evaluate-route-status does not exist.
```

- [ ] **Step 3: Implement the policy**

Create `packages/evidence-policy/src/evaluate-route-status.ts`:

```ts
import type { RouteStatus } from '@trail/contracts'

export interface RouteExistencePolicy {
  version: 'route-existence/1.0'
  confirmedIndependentActivities: number
  confirmedCoverageRatio: number
  confirmedMaximumGapM: number
  possibleNoRouteNegativeEvidence: number
}

export const DEFAULT_ROUTE_EXISTENCE_POLICY: RouteExistencePolicy = {
  version: 'route-existence/1.0',
  confirmedIndependentActivities: 2,
  confirmedCoverageRatio: 0.9,
  confirmedMaximumGapM: 200,
  possibleNoRouteNegativeEvidence: 1
}

export interface RouteExistenceFacts {
  independentActivityCount: number
  activityWithinThreeYears: boolean
  geometryCoverageRatio: number
  longestUncoveredGapM: number
  admittedNegativeEvidenceCount: number
}

export const evaluateRouteStatus = (
  facts: RouteExistenceFacts,
  policy: RouteExistencePolicy = DEFAULT_ROUTE_EXISTENCE_POLICY
): RouteStatus => {
  const confirmed =
    facts.independentActivityCount >= policy.confirmedIndependentActivities &&
    facts.activityWithinThreeYears &&
    facts.geometryCoverageRatio >= policy.confirmedCoverageRatio &&
    facts.longestUncoveredGapM <= policy.confirmedMaximumGapM

  if (confirmed) return 'confirmed_traversed'
  if (facts.independentActivityCount > 0 && facts.geometryCoverageRatio > 0) {
    return 'partially_supported'
  }
  if (
    facts.admittedNegativeEvidenceCount >=
    policy.possibleNoRouteNegativeEvidence
  ) {
    return 'possible_no_route'
  }
  return 'insufficient_evidence'
}
```

- [ ] **Step 4: Run policy tests and checks**

Run:

```bash
corepack pnpm --filter @trail/evidence-policy test
corepack pnpm --filter @trail/evidence-policy check
```

Expected:

```text
5 tests pass.
TypeScript reports no errors.
```

- [ ] **Step 5: Commit the policy**

```bash
git add packages/evidence-policy
git commit -m "feat: add route existence policy"
```

## Task 6: Export Provider-Neutral JSON Schemas

**Files:**

- Create: `packages/contracts/src/json-schema.ts`
- Generated: `packages/contracts/schema/*.json`

- [ ] **Step 1: Create the schema generator**

Create `packages/contracts/src/json-schema.ts`:

```ts
import { mkdir, writeFile } from 'node:fs/promises'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { zodToJsonSchema } from 'zod-to-json-schema'
import { EvidenceSearchResultSchema } from './evidence'
import { TrailReportSchema } from './report'
import { TrailSearchPackageSchema } from './search-package'

const currentDirectory = dirname(fileURLToPath(import.meta.url))
const schemaDirectory = resolve(currentDirectory, '../schema')

const schemas = [
  {
    file: 'trail-search-package-1.0.json',
    name: 'TrailSearchPackage',
    schema: TrailSearchPackageSchema
  },
  {
    file: 'trail-evidence-search-result-1.0.json',
    name: 'TrailEvidenceSearchResult',
    schema: EvidenceSearchResultSchema
  },
  {
    file: 'trail-report-1.0.json',
    name: 'TrailReport',
    schema: TrailReportSchema
  }
] as const

await mkdir(schemaDirectory, { recursive: true })

for (const item of schemas) {
  const jsonSchema = zodToJsonSchema(item.schema, {
    name: item.name,
    $refStrategy: 'root'
  })
  await writeFile(
    resolve(schemaDirectory, item.file),
    `${JSON.stringify(jsonSchema, null, 2)}\n`,
    'utf8'
  )
}
```

- [ ] **Step 2: Generate schemas**

Run:

```bash
corepack pnpm contracts:schemas
```

Expected:

```text
packages/contracts/schema/trail-search-package-1.0.json
packages/contracts/schema/trail-evidence-search-result-1.0.json
packages/contracts/schema/trail-report-1.0.json
```

- [ ] **Step 3: Confirm forbidden client fields are absent**

Run:

```bash
rg '"(score|confidence|advice)"' packages/contracts/schema
```

Expected:

```text
No output and exit code 1.
```

- [ ] **Step 4: Run complete contract verification**

Run:

```bash
corepack pnpm contracts:test
corepack pnpm contracts:check
git diff --check
```

Expected:

```text
All contract and policy tests pass.
Both packages type-check.
No whitespace errors.
```

- [ ] **Step 5: Commit generated schemas**

```bash
git add packages/contracts/src/json-schema.ts packages/contracts/schema
git commit -m "feat: export route analysis JSON schemas"
```

## Task 7: Create the Trail Evidence Research Skill

**Files:**

- Create: `.trae/skills/trail-evidence-research/SKILL.md`
- Create: `.trae/skills/trail-evidence-research/references/input-contract.md`
- Create: `.trae/skills/trail-evidence-research/references/output-contract.md`
- Create: `.trae/skills/trail-evidence-research/references/search-and-citation-rules.md`

- [ ] **Step 1: Create the Skill frontmatter and workflow**

Create `.trae/skills/trail-evidence-research/SKILL.md`:

```markdown
---
name: "trail-evidence-research"
description: "Searches public web sources for cited historical trail evidence and returns strict candidate JSON. Invoke when a route segment search package needs web-grounded evidence."
---

# Trail Evidence Research

## Purpose

Receive `trail-search-package/1.0`, search public web sources autonomously,
extract cited candidate evidence, and return
`trail-evidence-search-result/1.0`.

This Skill is an evidence researcher. It is not the geometry engine, evidence
validator, route-status policy, report writer, or safety adviser.

## Required References

Read these files before research:

1. `references/input-contract.md`
2. `references/output-contract.md`
3. `references/search-and-citation-rules.md`

## Workflow

1. Validate the route and segment package.
2. Derive search queries from place names, endpoints, bounding box, and route
   aliases.
3. Search the web with the provider's native web-search tool.
4. Prioritize identifiable route or activity pages.
5. Open candidate pages when the provider supports page retrieval.
6. Extract only claims supported by a cited source.
7. Keep textual place matches separate from geometry-supported overlap.
8. Return one strict JSON result envelope and no prose outside the JSON.

## Authority Boundary

Never calculate or overwrite authoritative distance, elevation, ascent,
descent, slope, route order, or segment boundaries.

Never decide final route status or report priority.

Never output scores, confidence percentages, or action advice.

## Empty Results

Search-result absence is `not_found`, not proof that a route is absent.

Uncited but potentially useful terms are `clue_only`. They must not be placed
in `candidates`.
```

- [ ] **Step 2: Create the input reference**

Create `.trae/skills/trail-evidence-research/references/input-contract.md`:

```markdown
# Input Contract

Input must conform to:

`packages/contracts/schema/trail-search-package-1.0.json`

Use:

- `place_names` to create exact and alias searches.
- `start` and `end` to disambiguate same-name places.
- `bbox` to reject obviously unrelated regions.
- `sampled_points` only as a comparison aid.
- `terrain` only as context; never recalculate it.

An original GPX/KML attachment may accompany the package. It is for omission
review, not authoritative geometry.

If the package is malformed, return:

```json
{
  "schema_version": "trail-evidence-search-result/1.0",
  "status": "invalid_input",
  "candidates": [],
  "clues": [],
  "queries": ["input validation failed"]
}
```
```

- [ ] **Step 3: Create the output reference**

Create `.trae/skills/trail-evidence-research/references/output-contract.md`:

```markdown
# Output Contract

Output must conform to:

`packages/contracts/schema/trail-evidence-search-result-1.0.json`

Return JSON only.

For `candidate_found`, each candidate must contain:

- Retrievable source URL
- Source title
- Stable page `entity_id`
- Track ID when the source exposes one; otherwise `track_id` is null
- Known date or explicit `date_unknown`
- Target segment ID
- Verbatim source excerpt
- Claim-level citation URL
- One overlap method
- Search provider and exact query

For `not_found`, `source_unavailable`, `clue_only`, and `invalid_input`,
`candidates` must be empty.

Never replace missing values with `recent`, `multiple`, `few`, `likely`, or a
fabricated number.
```

- [ ] **Step 4: Create search and citation rules**

Create
`.trae/skills/trail-evidence-research/references/search-and-citation-rules.md`:

```markdown
# Search and Citation Rules

## Query Sequence

1. Exact route and paired place names.
2. Each endpoint plus activity terms.
3. Site-restricted searches for public route platforms.
4. Route aliases and nearby named peaks or passes.
5. Negative evidence terms such as closure, interruption, termination, or
   route disappearance.

Record every executed query.

## Evidence Rules

- A nearby route does not prove the target connection.
- Reaching two nodes does not prove the path between them.
- Multiple models citing one page still represent one source.
- Search snippets are not source excerpts unless the cited page cannot be
  opened; in that case return `source_unavailable` or `clue_only`.
- `textual_only` cannot claim a numeric overlap.
- `geometry_verified` is allowed only when source geometry was retrieved.
- Do not infer an activity date from page update time.
- Do not infer independent users from multiple mirrored pages.

## Provider Metadata

Preserve provider citation identifiers in the raw provider result. Normalize
the public candidate to the contract fields. Gemini search suggestions remain
available to the backend so clients can meet Google's display requirements.
```

- [ ] **Step 5: Validate Skill structure and forbidden language**

Run:

```bash
test -f .trae/skills/trail-evidence-research/SKILL.md
test -f .trae/skills/trail-evidence-research/references/input-contract.md
test -f .trae/skills/trail-evidence-research/references/output-contract.md
test -f .trae/skills/trail-evidence-research/references/search-and-citation-rules.md
rg -n "评分|置信度|行动建议" .trae/skills/trail-evidence-research
```

Expected:

```text
All four files exist.
Matches appear only in explicit prohibition statements.
```

- [ ] **Step 6: Commit the Skill**

```bash
git add .trae/skills/trail-evidence-research
git commit -m "feat: add trail evidence research skill"
```

## Task 8: Add Contract Fixtures and Final Verification

**Files:**

- Create: `packages/contracts/fixtures/valid/search-package.json`
- Create: `packages/contracts/fixtures/valid/evidence-search-result.json`
- Create: `packages/contracts/fixtures/valid/report.json`
- Create: `packages/contracts/fixtures/invalid/uncited-candidate.json`
- Create: `packages/contracts/fixtures/invalid/not-found-with-candidate.json`
- Create: `packages/contracts/fixtures/invalid/report-with-advice.json`
- Create: `packages/contracts/tests/fixtures.test.ts`

- [ ] **Step 1: Save valid fixtures from the passing unit-test objects**

Copy the exact valid objects from Tasks 2–4 into:

```text
packages/contracts/fixtures/valid/search-package.json
packages/contracts/fixtures/valid/evidence-search-result.json
packages/contracts/fixtures/valid/report.json
```

Each file must contain one JSON object and end with a newline.

- [ ] **Step 2: Save three invalid fixtures**

Create `packages/contracts/fixtures/invalid/uncited-candidate.json` by copying
the valid evidence result and setting:

```json
{
  "source": {
    "url": ""
  }
}
```

Create
`packages/contracts/fixtures/invalid/not-found-with-candidate.json` by copying
the valid evidence result, retaining its candidate, and setting:

```json
{
  "status": "not_found"
}
```

Create `packages/contracts/fixtures/invalid/report-with-advice.json` by copying
the valid report and adding:

```json
{
  "overall": {
    "advice": "建议绕行"
  }
}
```

- [ ] **Step 3: Write fixture validation tests**

Create `packages/contracts/tests/fixtures.test.ts`:

```ts
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import {
  EvidenceSearchResultSchema,
  TrailReportSchema,
  TrailSearchPackageSchema
} from '../src'

const testDirectory = fileURLToPath(new URL('.', import.meta.url))

const fixture = (path: string): unknown =>
  JSON.parse(
    readFileSync(resolve(testDirectory, '../fixtures', path), 'utf8')
  )

describe('contract fixtures', () => {
  it('accepts all valid fixtures', () => {
    expect(() =>
      TrailSearchPackageSchema.parse(fixture('valid/search-package.json'))
    ).not.toThrow()
    expect(() =>
      EvidenceSearchResultSchema.parse(
        fixture('valid/evidence-search-result.json')
      )
    ).not.toThrow()
    expect(() =>
      TrailReportSchema.parse(fixture('valid/report.json'))
    ).not.toThrow()
  })

  it('rejects uncited evidence', () => {
    expect(() =>
      EvidenceSearchResultSchema.parse(
        fixture('invalid/uncited-candidate.json')
      )
    ).toThrow()
  })

  it('rejects not_found with a candidate', () => {
    expect(() =>
      EvidenceSearchResultSchema.parse(
        fixture('invalid/not-found-with-candidate.json')
      )
    ).toThrow()
  })

  it('rejects client advice', () => {
    expect(() =>
      TrailReportSchema.parse(fixture('invalid/report-with-advice.json'))
    ).toThrow()
  })
})
```

- [ ] **Step 4: Run all Phase 1 checks**

Run:

```bash
corepack pnpm contracts:test
corepack pnpm contracts:check
corepack pnpm contracts:schemas
git diff --check
git status --short
```

Expected:

```text
All tests pass.
Both packages type-check.
JSON Schemas regenerate without diff.
Only intended Phase 1 files are modified.
```

- [ ] **Step 5: Compare implementation with the approved specification**

Run:

```bash
rg -n "trail-search-package/1.0|trail-evidence-search-result/1.0|trail-report/1.0|possible_no_route|clue_only" \
  packages .trae/skills/trail-evidence-research
```

Expected:

```text
Every version and status appears in contracts, tests, fixtures, and Skill
references.
```

- [ ] **Step 6: Commit Phase 1 fixtures and verification**

```bash
git add packages/contracts/fixtures packages/contracts/tests/fixtures.test.ts
git commit -m "test: add route evidence contract fixtures"
```

## Phase 1 Completion Gate

Before starting Phase 2, report:

```text
Contract test count and result
Type-check result
Generated Schema file hashes
Skill file path
Git commit range for Phase 1
Any deliberate deviation from the approved design
```

Do not begin API, database, model-provider, or Taro implementation until every
Phase 1 check passes.
