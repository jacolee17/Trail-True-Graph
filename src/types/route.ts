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
  userTracesEnabled?: boolean
  userPoolTotalTracks?: number
  userMatchedTraces?: number
  userRecent3yTraceCount?: number
  userLatestDate?: string | null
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
  trackMd5?: string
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
  mapOverlay?: RouteMapOverlay
  webEvidenceItems?: WebEvidenceSummaryItem[]
  geoSummary?: GeoSummary
  pointCount: number
  generatedAt: number
}

export interface MapOverlayZone {
  zoneId: string
  label: string
  anchorTitle?: string
  startKm: number
  endKm: number
  tone: RiskTone
  badge?: string
  riskLevel?: string
  hazardScore?: number | null
  coupledDanger?: boolean
  points: Array<[number, number]>
}

export interface MapOverlayMarker {
  id: string
  kind: 'start' | 'end' | 'hazard'
  label: string
  tone: RiskTone
  lat: number
  lon: number
  km?: number
  badge?: string
}

export interface RouteMapOverlay {
  schema: 'map-overlay/1.0'
  coordSystem: 'wgs84'
  /** [minLon, minLat, maxLon, maxLat] */
  bbox: [number, number, number, number]
  startPoint: [number, number]
  endPoint: [number, number]
  center: [number, number]
  pointCount: number
  zones: MapOverlayZone[]
  markers: MapOverlayMarker[]
}

export interface ZoneColorBarItem {
  startKm: number
  endKm: number
  tone: RiskTone
}

export interface NearbyReportCardItem {
  reportId: string
  trackMd5?: string | null
  source: 'public' | 'local'
  routeName: string
  identifiedName?: string | null
  distanceKm: number
  ascentM?: number
  descentM?: number
  overallScore?: number
  overallBadge?: string
  overallLevel: string
  overallTone: RiskTone
  topHazardSummary: string
  zoneColorBar?: ZoneColorBarItem[]
  bbox: [number, number, number, number]
  startPoint: [number, number]
  endPoint: [number, number]
  center: [number, number]
  distanceToTrackKm?: number | null
  distanceToStartKm?: number | null
  generatedAt: number
  mapOverlay?: RouteMapOverlay
  fullReport?: RiskReport
}

export interface CompactRouteProvenance {
  raw_point_count: number
  cleaned_point_count: number
  duplicate_points_removed: number
  has_trackpoint_timestamps: boolean
  timestamp_ratio: number
  metadata_time?: string | null
  start_time_utc?: string | null
  end_time_utc?: string | null
  elapsed_hours?: number | null
  moving_hours?: number | null
  days_spanned?: number | null
  speed_p95_kmh?: number | null
  high_speed_segments_gt25kmh: number
  has_hr: boolean
  hr_avg?: number | null
  hr_max?: number | null
  source_classification: 'real_recorded_activity' | 'planned_or_stripped_route'
}

export interface CompactRoutePayload {
  schema: 'compact-route/1.0'
  file_name: string
  track_name: string
  track_type: 'gpx' | 'kml'
  creator: string
  metadata_time?: string | null
  original_size_bytes?: number
  provenance: CompactRouteProvenance
  wpts: Array<[number, number, number | null, string]>
  pts: Array<[number, number, number | null]>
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
