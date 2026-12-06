import type {
  DataStatus,
  EvidenceItem,
  ParsedRoute,
  RiskAxis,
  RiskReport,
  RouteSegment,
  SegmentMetrics
} from '@/types/route'
import type { RouteAnalysis } from '@/utils/routeAnalyzer'
import { buildLocalMapOverlay } from '@/utils/geoMap'

const unknownAxis = (label: string): RiskAxis => ({
  status: 'unknown',
  level: '待核验',
  tone: 'unknown',
  reasons: [`${label}数据未接入`]
})

const scoreFitness = (distanceKm: number, ascentM?: number, isLateSegment = false): RiskAxis => {
  if (ascentM === undefined) return unknownAxis('海拔与体能')
  const score = Math.min(
    10,
    Number((distanceKm / 8 + ascentM / 700 + (isLateSegment ? ascentM / 1200 : 0)).toFixed(1))
  )
  return {
    status: 'available',
    score,
    level: score >= 7 ? '高压力' : score >= 4 ? '中等压力' : '可控',
    tone: score >= 7 ? 'critical' : score >= 4 ? 'caution' : 'safe',
    reasons: [`${distanceKm.toFixed(1)} km`, `累计爬升 ${Math.round(ascentM)} m`]
  }
}

const scoreGeometryTerrain = (metrics: SegmentMetrics): RiskAxis => {
  if (metrics.maxSlopePercent === undefined) return unknownAxis('海拔与地形')
  const slopeScore = metrics.maxSlopePercent / 6
  const descentScore = (metrics.continuousDescentM ?? 0) / 180
  const score = Math.min(10, Number((slopeScore + descentScore).toFixed(1)))
  return {
    status: 'available',
    score,
    level: score >= 7 ? '陡峭' : score >= 4 ? '需谨慎' : '相对平缓',
    tone: score >= 7 ? 'critical' : score >= 4 ? 'caution' : 'safe',
    reasons: [
      `最大坡度 ${metrics.maxSlopePercent}%`,
      `连续下降 ${metrics.continuousDescentM ?? 0} m`,
      '等高线与横切坡未接入'
    ]
  }
}

const createImportedSegment = (
  metrics: SegmentMetrics,
  totalDistanceKm: number
): RouteSegment => {
  const distanceKm = Math.max(0, metrics.endKm - metrics.startKm)
  const terrain = scoreGeometryTerrain(metrics)
  const fitness = scoreFitness(
    distanceKm,
    metrics.ascentM,
    metrics.startKm >= totalDistanceKm * 0.6
  )
  const road = unknownAxis('历史轨迹')
  return {
    id: `segment-${metrics.startKm}-${metrics.endKm}`,
    label: `${metrics.startKm.toFixed(0)}–${metrics.endKm.toFixed(1)} km`,
    ...metrics,
    road,
    terrain,
    fitness,
    evidence: [],
    priority: terrain.score && terrain.score >= 7 ? 2 : 1,
    conclusion: '路线几何已计算，是否真实可通仍待轨迹证据核验。',
    advice:
      metrics.maxSlopePercent && metrics.maxSlopePercent >= 30
        ? '该段坡度较大，出发前核验路况、撤退点与天气。'
        : '出发前补充历史通过记录和当地路况信息。'
  }
}

export const buildImportedReport = (route: ParsedRoute, analysis: RouteAnalysis): RiskReport => {
  const segments = analysis.fixedDistanceSegments.map((metrics) =>
    createImportedSegment(metrics, analysis.distanceKm)
  )
  const terrainScores = segments
    .map((segment) => segment.terrain.score)
    .filter((score): score is number => score !== undefined)
  const terrainScore = terrainScores.length ? Math.max(...terrainScores) : undefined
  const terrain: RiskAxis =
    terrainScore === undefined
      ? unknownAxis('海拔与地形')
      : {
          status: 'available',
          score: terrainScore,
          level: terrainScore >= 7 ? '局部陡峭' : terrainScore >= 4 ? '需谨慎' : '相对平缓',
          tone: terrainScore >= 7 ? 'critical' : terrainScore >= 4 ? 'caution' : 'safe',
          reasons: [`路线最大坡度 ${analysis.maxSlopePercent ?? 0}%`, '等高线复杂度未接入']
        }
  const fitness = scoreFitness(analysis.distanceKm, analysis.ascentM)
  const report: RiskReport = {
    id: `import-${Date.now()}`,
    routeName: route.name,
    dataStatus: 'unknown',
    dataNotice: '几何指标来自文件；历史轨迹与等高线证据未接入。',
    distanceKm: Number(analysis.distanceKm.toFixed(1)),
    ascentM: analysis.ascentM,
    descentM: analysis.descentM,
    road: unknownAxis('历史轨迹'),
    terrain,
    fitness,
    overallLevel: '部分评估 · 路况待核验',
    overallTone: terrain.tone === 'critical' ? 'uncertain' : 'unknown',
    conclusion: '当前只能确认路线几何难度，不能确认路线真实存在或连续可通。',
    fixedDistanceSegments: segments,
    riskSegments: [...segments].sort((a, b) => b.priority - a.priority),
    profilePoints: analysis.profilePoints,
    mapOverlay: buildLocalMapOverlay(route, segments),
    pointCount: route.points.length,
    generatedAt: Date.now()
  }
  console.info('[RiskEngine] imported report built', {
    routeName: report.routeName,
    segmentCount: report.fixedDistanceSegments.length,
    dataStatus: report.dataStatus
  })
  return report
}

export const createAxis = (
  score: number,
  level: string,
  tone: RiskAxis['tone'],
  reasons: string[],
  status: DataStatus = 'sample'
): RiskAxis => ({ status, score, level, tone, reasons })

export const getEvidenceCategory = (
  item: Pick<EvidenceItem, 'category' | 'type' | 'summary'>
): NonNullable<EvidenceItem['category']> => {
  if (item.category) return item.category
  if (item.type === 'indirect' || /路网|附近|周边|山脊/.test(item.summary)) return '路网'
  if (item.type === 'partial' || /路况|山口|塌方|积雪|三年|两年|旧轨迹/.test(item.summary)) return '路况'
  return '记录'
}

export const createEvidence = (
  id: string,
  type: EvidenceItem['type'],
  summary: string,
  source: string,
  category?: EvidenceItem['category']
): EvidenceItem => ({ id, type, category, summary, source, status: 'sample' })
