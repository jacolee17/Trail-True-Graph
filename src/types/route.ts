export type DataStatus = 'available' | 'sample' | 'unknown'

export type EvidenceType = 'direct' | 'partial' | 'indirect' | 'negative'

export type EvidenceCategory = '记录' | '路况' | '路网'

export type RiskTone = 'safe' | 'caution' | 'uncertain' | 'critical' | 'extreme' | 'unknown'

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

export interface RouteSegment {
  id: string
  zoneKey?: string
  label: string
  startKm: number
  endKm: number
  ascentM?: number
  descentM?: number
  maxSlopePercent?: number
  continuousClimbM?: number
  continuousDescentM?: number
  coupledDanger?: boolean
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
  routeName: string
  dataStatus: DataStatus
  dataNotice: string
  distanceKm: number
  ascentM?: number
  descentM?: number
  road: RiskAxis
  terrain: RiskAxis
  fitness: RiskAxis
  overallScore?: number
  overallLevel: string
  overallTone: RiskTone
  conclusion: string
  viewAZones?: RouteSegment[]
  fixedDistanceSegments: RouteSegment[]
  riskSegments: RouteSegment[]
  profilePoints?: ProfilePoint[]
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
