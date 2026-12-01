import type { RouteSegment, RiskReport } from '@/types/route'
import { createAxis, createEvidence } from '@/utils/riskEngine'

const segment = (
  id: string,
  startKm: number,
  endKm: number,
  level: string,
  priority: number,
  roadScore: number,
  terrainScore: number,
  fitnessScore: number,
  conclusion: string,
  evidence: RouteSegment['evidence']
): RouteSegment => ({
  id,
  label: `${startKm}–${endKm} km`,
  startKm,
  endKm,
  ascentM: Math.round(260 + startKm * 8),
  descentM: Math.round(140 + endKm * 9),
  maxSlopePercent: Math.round(18 + priority * 5),
  continuousClimbM: Math.round(180 + priority * 42),
  continuousDescentM: Math.round(160 + priority * 115),
  road: createAxis(
    roadScore,
    level,
    roadScore >= 8 ? 'critical' : roadScore >= 5 ? 'uncertain' : 'safe',
    [level, roadScore >= 8 ? '存在连续通过缺口' : '有重复通过记录']
  ),
  terrain: createAxis(
    terrainScore,
    terrainScore >= 8 ? '恶劣' : terrainScore >= 5 ? '复杂' : '可控',
    terrainScore >= 8 ? 'critical' : terrainScore >= 5 ? 'caution' : 'safe',
    [`最大坡度 ${Math.round(18 + priority * 5)}%`, '等高线复杂度已核验']
  ),
  fitness: createAxis(
    fitnessScore,
    fitnessScore >= 7 ? '高压力' : fitnessScore >= 4 ? '中等压力' : '可控',
    fitnessScore >= 7 ? 'critical' : fitnessScore >= 4 ? 'caution' : 'safe',
    ['后程负荷已计入', `路段长度 ${(endKm - startKm).toFixed(1)} km`]
  ),
  evidence,
  priority,
  conclusion,
  advice:
    priority >= 4
      ? '不建议按原路线直接通过。先核验替代线路、天气和撤退点。'
      : '按计划通过，并持续确认现场路迹与天气变化。'
})

const commonDirect = createEvidence('direct-2024', 'direct', '2024 年 2 条完整重合轨迹', '结构化示例', '记录')
const commonPartial = createEvidence('partial-node', 'partial', '关键山口有到达记录', '结构化示例', '路况')

export const sampleSegments: RouteSegment[] = [
  segment('sample-0-5', 0, 5, '成熟', 1, 2.1, 3.2, 3.6, '有连续通过证据，地形与体能压力可控。', [
    commonDirect
  ]),
  segment('sample-5-10', 5, 10, '基本可通', 2, 3.8, 5.2, 4.8, '路况基本明确，局部坡度需要谨慎。', [
    commonDirect,
    commonPartial
  ]),
  segment('sample-10-15', 10, 15, '状态不确定', 3, 6.2, 5.8, 5.6, '轨迹年份偏旧，需要补充近期证据。', [
    commonPartial,
    createEvidence('negative-old', 'negative', '最近两年没有完整通过记录', '结构化示例', '记录')
  ]),
  segment('sample-15-20', 15, 20, '路线不确定', 4, 8.1, 6.9, 6.4, '路线连续性不足，迷路风险高。', [
    createEvidence('negative-break', 'negative', '18.4 km 附近出现轨迹断点', '结构化示例', '记录'),
    commonPartial
  ]),
  segment('sample-20-25', 20, 25, '重点未知', 5, 9.2, 9.1, 7.1, '无路证据与恶劣地形叠加，是全程最高优先级风险。', [
    createEvidence('negative-stop', 'negative', '轨迹在 21.2 km 集中终止', '结构化示例', '记录'),
    createEvidence('negative-years', 'negative', '最近三年无连续通过', '结构化示例', '路况'),
    createEvidence('indirect-nearby', 'indirect', '附近山脊存在其他路线，但不验证目标连接段', '结构化示例', '路网')
  ]),
  segment('sample-25-30', 25, 30, '基本可通', 2, 4.2, 6.1, 7.6, '路迹重新出现，但后程下降和疲劳压力偏高。', [
    commonDirect
  ]),
  segment('sample-30-32', 30, 32.6, '成熟', 1, 2.5, 3.4, 6.2, '出口方向明确，注意后程疲劳。', [
    commonDirect
  ])
]

const sampleProfilePoints = [
  [0, 1420], [1.7, 1780], [3.3, 1620], [5.3, 2190], [7.1, 1980],
  [8.8, 2610], [10.4, 2320], [12.6, 2820], [14.6, 2390], [16.5, 2580],
  [18.4, 1950], [20.4, 2290], [21.2, 2680], [22.6, 2890], [24.6, 1710],
  [26.6, 2290], [28.6, 1880], [30.6, 2190], [32.6, 1810]
].map(([distanceKm, elevationM]) => ({ distanceKm, elevationM }))

export const sampleReport: RiskReport = {
  id: 'sample-aotai',
  routeName: '高山穿越示例路线',
  dataStatus: 'sample',
  dataNotice: '本报告为结构化示例，用于展示完整产品能力，不代表真实路线现状。',
  distanceKm: 32.6,
  ascentM: 2840,
  descentM: 2690,
  road: createAxis(8.6, '高风险', 'critical', ['20–25 km 无连续通过证据', '存在集中终止点']),
  terrain: createAxis(7.4, '复杂', 'critical', ['最大坡度 43%', '重点未知段等高线密集']),
  fitness: createAxis(6.3, '中高压力', 'caution', ['累计爬升 2840 m', '后程仍有多峰负荷']),
  overallScore: 7.8,
  overallLevel: '高风险',
  overallTone: 'critical',
  conclusion: '20–25 km 出现“无路且恶劣地形”叠加风险，不建议按原路线直接通过。',
  fixedDistanceSegments: sampleSegments,
  riskSegments: [...sampleSegments].sort((a, b) => b.priority - a.priority),
  profilePoints: sampleProfilePoints,
  pointCount: 1842,
  generatedAt: Date.now()
}
