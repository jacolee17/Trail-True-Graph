export type DataStatus = 'available' | 'sample' | 'unknown'

export type EvidenceType = 'direct' | 'partial' | 'indirect' | 'negative'

export type EvidenceCategory = '记录' | '路况' | '路网'

export type RiskTone = 'safe' | 'caution' | 'uncertain' | 'critical' | 'unknown'

export interface RoutePoint {
  latitude: number
  longitude: number
  elevation?: number
  timestamp?: number
  cumulativeDistanceM: number
}

export interface EvidenceItem {
  id: string
  type: EvidenceType
  category?: EvidenceCategory
  status: DataStatus
  summary: string
  source?: string
}

export interface RiskAxis {
  status: DataStatus
  score?: number
  level: string
  tone: RiskTone
  reasons: string[]
}

export interface RelativePhysicalInfo {
  emoji: string
  color: 'red' | 'yellow' | 'blue' | 'green'
  tier: string
  role: 'warning' | 'advice'
  ratio: number
  maxSubRatio?: number
  effortSharePct: number
  shortTip: string
  advisoryText?: string
}

export interface GeoSummary {
  osmMatchPct?: number
  osmSparse?: boolean
  maxBailoutKm?: number | null
  demMaeM?: number | null
  demCrossMaxPct?: number | null
  traceCoveragePct?: number
  matchedDistinctTraces?: number
  recent3yTraceCount?: number
  recent3yCoveragePct?: number
  latestVerifiedYear?: number | null
}

export interface WebEvidenceSummaryItem {
  title: string
  date?: string
  anchor?: string
  fact: string
}

export interface RouteSegment {
  id: string
  zoneKey?: string
  label: string
  anchorTitle?: string
  startKm: number
  endKm: number
  ascentM?: number
  descentM?: number
  maxSlopePercent?: number
  forward50mMaxPct?: number
  osmMatchPct?: number | null
  bailoutKm?: number | null
  hazardBadge?: string
  hazardScore?: number
  hazardQuadrant?: string
  coupledDanger?: boolean
  traceSummary?: string
  recentTraceDiscount?: number
  relativePhysical?: RelativePhysicalInfo
  seasonalWarnings?: string[]
  continuousClimbM?: number
  continuousDescentM?: number
  road: RiskAxis
  terrain: RiskAxis
  fitness: RiskAxis
  evidence: EvidenceItem[]
  priority: number
  conclusion: string
  advice: string
}

export interface ProfilePoint {
  distanceKm: number
  elevationM?: number
}

export interface RiskReport {
  id: string
  engineVersion?: string
  routeName: string
  fileName?: string
  identifiedName?: string
  dataStatus: DataStatus
  dataNotice: string
  distanceKm: number
  ascentM?: number
  descentM?: number
  eleMinM?: number
  eleMaxM?: number
  road: RiskAxis
  terrain: RiskAxis
  fitness: RiskAxis
  physicalReferenceScore?: number
  physicalReferenceBadge?: string
  overallScore?: number
  overallBadge?: string
  overallLevel: string
  overallTone: RiskTone
  conclusion: string
  hardAlerts?: string[]
  provenanceFlags?: string[]
  viewAZones?: RouteSegment[]
  fixedDistanceSegments: RouteSegment[]
  riskSegments: RouteSegment[]
  profilePoints?: ProfilePoint[]
  webEvidenceItems?: WebEvidenceSummaryItem[]
  geoSummary?: GeoSummary
  pointCount: number
  generatedAt: number
}

export interface ParsedRoute {
  name: string
  points: RoutePoint[]
}

export interface SegmentMetrics {
  startKm: number
  endKm: number
  ascentM?: number
  descentM?: number
  maxSlopePercent?: number
  continuousClimbM?: number
  continuousDescentM?: number
}
