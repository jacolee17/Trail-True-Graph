import Taro from '@tarojs/taro'
import type { ProfilePoint, RiskReport, RiskTone } from '@/types/route'

const HISTORY_INDEX_KEY = 'trail_history_index_v1'
const HISTORY_REPORT_PREFIX = 'trail_history_report_v1_'
const MAX_STORED_REPORTS = 40
const MAX_STORED_PROFILE_POINTS = 240

export interface HistoryReportEntry {
  id: string
  date: string
  name: string
  meta: string
  result: string
  tone: RiskTone
  generatedAt: number
}

export type TimelineBucketKey =
  | 'today'
  | 'yesterday'
  | 'day_before'
  | 'this_week'
  | 'month_earlier'
  | 'prev_1'
  | 'prev_2'

export interface TimelineGroup {
  key: TimelineBucketKey
  label: string
  items: HistoryReportEntry[]
}

const VALID_TONES = new Set<RiskTone>([
  'safe',
  'caution',
  'uncertain',
  'critical',
  'extreme',
  'unknown'
])

export const formatMonthDay = (timestamp: number): string => {
  const date = new Date(timestamp)
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  return `${month}/${day}`
}

export const formatNumberWithCommas = (value: number): string => {
  const rounded = Math.round(value)
  return String(rounded).replace(/\B(?=(\d{3})+(?!\d))/g, ',')
}

/**
 * 本地时间某天 00:00:00.000（dayOffset = 0 为今天，-1 为昨天，-2 为前天）
 */
export const getDayStartTimestamp = (now: Date = new Date(), dayOffset = 0): number =>
  new Date(
    now.getFullYear(),
    now.getMonth(),
    now.getDate() + dayOffset,
    0,
    0,
    0,
    0
  ).getTime()

/**
 * 本周起点：本地时间周一 00:00:00.000
 */
export const getWeekStartTimestamp = (now: Date = new Date()): number => {
  const day = now.getDay() // 0 = Sun, 1 = Mon, ..., 6 = Sat
  const diffToMonday = day === 0 ? 6 : day - 1
  return new Date(
    now.getFullYear(),
    now.getMonth(),
    now.getDate() - diffToMonday,
    0,
    0,
    0,
    0
  ).getTime()
}

export const getMonthStartTimestamp = (now: Date, monthOffset: number): number =>
  new Date(now.getFullYear(), now.getMonth() + monthOffset, 1, 0, 0, 0, 0).getTime()

export const getMonthNumber = (now: Date, monthOffset: number): number =>
  new Date(now.getFullYear(), now.getMonth() + monthOffset, 1).getMonth() + 1

/**
 * 只保留 3 个月内的报告：保留当前月（x 月）及前两个自然月（x-1 月、x-2 月），
 * 即 x-2 月 1 日 00:00:00.000 起的全部报告。
 */
export const getThreeMonthCutoffTimestamp = (now: Date = new Date()): number =>
  getMonthStartTimestamp(now, -2)

export const isWithinThreeMonths = (
  generatedAt: number,
  now: Date = new Date()
): boolean => Number.isFinite(generatedAt) && generatedAt >= getThreeMonthCutoffTimestamp(now)

export const groupHistoryByTimeline = (
  entries: HistoryReportEntry[],
  now: Date = new Date()
): TimelineGroup[] => {
  const todayStart = getDayStartTimestamp(now, 0)
  const yesterdayStart = getDayStartTimestamp(now, -1)
  const dayBeforeStart = getDayStartTimestamp(now, -2)
  const weekStart = getWeekStartTimestamp(now)
  const currMonthStart = getMonthStartTimestamp(now, 0)
  const prev1MonthStart = getMonthStartTimestamp(now, -1)
  const prev2MonthStart = getMonthStartTimestamp(now, -2)

  const prev1MonthNum = getMonthNumber(now, -1)
  const prev2MonthNum = getMonthNumber(now, -2)

  const buckets: Record<TimelineBucketKey, HistoryReportEntry[]> = {
    today: [],
    yesterday: [],
    day_before: [],
    this_week: [],
    month_earlier: [],
    prev_1: [],
    prev_2: []
  }

  const validSorted = entries
    .filter((entry) => isWithinThreeMonths(entry.generatedAt, now))
    .slice()
    .sort((a, b) => b.generatedAt - a.generatedAt)

  for (const entry of validSorted) {
    const ts = entry.generatedAt
    if (ts >= todayStart) {
      buckets.today.push(entry)
    } else if (ts >= yesterdayStart) {
      buckets.yesterday.push(entry)
    } else if (ts >= dayBeforeStart) {
      buckets.day_before.push(entry)
    } else if (ts >= weekStart) {
      buckets.this_week.push(entry)
    } else if (ts >= currMonthStart) {
      buckets.month_earlier.push(entry)
    } else if (ts >= prev1MonthStart) {
      buckets.prev_1.push(entry)
    } else if (ts >= prev2MonthStart) {
      buckets.prev_2.push(entry)
    }
  }

  const orderedDefs: Array<{ key: TimelineBucketKey; label: string }> = [
    { key: 'today', label: '今天' },
    { key: 'yesterday', label: '昨天' },
    { key: 'day_before', label: '前天' },
    { key: 'this_week', label: '本周' },
    { key: 'month_earlier', label: '本月较早' },
    { key: 'prev_1', label: `${prev1MonthNum}月` },
    { key: 'prev_2', label: `${prev2MonthNum}月` }
  ]

  return orderedDefs
    .filter((def) => buckets[def.key].length > 0)
    .map((def) => ({
      key: def.key,
      label: def.label,
      items: buckets[def.key]
    }))
}

export const buildHistoryEntry = (report: RiskReport): HistoryReportEntry => {
  const generatedAt =
    Number.isFinite(report.generatedAt) && report.generatedAt > 0
      ? report.generatedAt
      : Date.now()
  const id =
    report.id && report.id.trim().length > 0
      ? report.id.trim()
      : `report-${generatedAt}`
  const extra = report as RiskReport & {
    identifiedName?: string
    fileName?: string
  }
  const name =
    report.routeName || extra.identifiedName || extra.fileName || '未命名路线'
  const distanceKm = Number.isFinite(report.distanceKm) ? report.distanceKm : 0
  const distanceText = `${distanceKm.toFixed(1)} km`
  const meta =
    typeof report.ascentM === 'number' && Number.isFinite(report.ascentM)
      ? `${distanceText} · 爬升 ${formatNumberWithCommas(report.ascentM)} m`
      : distanceText
  const tone: RiskTone = VALID_TONES.has(report.overallTone)
    ? report.overallTone
    : 'unknown'

  return {
    id,
    date: formatMonthDay(generatedAt),
    name,
    meta,
    result: report.overallLevel || '待核验',
    tone,
    generatedAt
  }
}

const downsampleProfilePoints = (
  points: ProfilePoint[] | undefined,
  maxPoints: number
): ProfilePoint[] | undefined => {
  if (!Array.isArray(points) || points.length <= maxPoints) return points
  const sampled: ProfilePoint[] = []
  const step = (points.length - 1) / (maxPoints - 1)
  for (let i = 0; i < maxPoints; i += 1) {
    sampled.push(points[Math.round(i * step)])
  }
  return sampled
}

const compactReportForStorage = (
  report: RiskReport,
  entry: HistoryReportEntry
): RiskReport => ({
  ...report,
  id: entry.id,
  generatedAt: entry.generatedAt,
  profilePoints: downsampleProfilePoints(
    report.profilePoints,
    MAX_STORED_PROFILE_POINTS
  )
})

const safeGetStorage = <T>(key: string): T | null => {
  try {
    const raw = Taro.getStorageSync(key)
    if (raw === '' || raw === null || raw === undefined) return null
    return raw as T
  } catch {
    return null
  }
}

const safeSetStorage = (key: string, value: unknown): boolean => {
  try {
    Taro.setStorageSync(key, value)
    return true
  } catch {
    return false
  }
}

const safeRemoveStorage = (key: string): void => {
  try {
    Taro.removeStorageSync(key)
  } catch {
    // 忽略不存在或环境不支持的清理错误
  }
}

const isValidStoredEntry = (value: unknown): value is HistoryReportEntry => {
  if (!value || typeof value !== 'object') return false
  const candidate = value as Partial<HistoryReportEntry>
  return (
    typeof candidate.id === 'string' &&
    candidate.id.length > 0 &&
    typeof candidate.name === 'string' &&
    typeof candidate.generatedAt === 'number' &&
    Number.isFinite(candidate.generatedAt)
  )
}

export const loadHistoryEntries = (now: Date = new Date()): HistoryReportEntry[] => {
  const raw = safeGetStorage<unknown>(HISTORY_INDEX_KEY)
  if (!Array.isArray(raw)) return []

  const valid: HistoryReportEntry[] = []
  const expiredIds: string[] = []
  let needsRewrite = false

  for (const item of raw) {
    if (!isValidStoredEntry(item)) {
      needsRewrite = true
      continue
    }
    if (isWithinThreeMonths(item.generatedAt, now)) {
      valid.push({
        ...item,
        date: item.date || formatMonthDay(item.generatedAt),
        tone: VALID_TONES.has(item.tone) ? item.tone : 'unknown'
      })
    } else {
      expiredIds.push(item.id)
      needsRewrite = true
    }
  }

  valid.sort((a, b) => b.generatedAt - a.generatedAt)

  if (needsRewrite) {
    for (const id of expiredIds) {
      safeRemoveStorage(`${HISTORY_REPORT_PREFIX}${id}`)
    }
    safeSetStorage(HISTORY_INDEX_KEY, valid)
  }

  return valid
}

export const saveReportToHistory = (
  report: RiskReport,
  now: Date = new Date()
): HistoryReportEntry[] => {
  const entry = buildHistoryEntry(report)
  const existing = loadHistoryEntries(now).filter((item) => item.id !== entry.id)

  if (!isWithinThreeMonths(entry.generatedAt, now)) {
    return existing
  }

  const nextEntries = [entry, ...existing]
  while (nextEntries.length > MAX_STORED_REPORTS) {
    const removed = nextEntries.pop()
    if (removed) {
      safeRemoveStorage(`${HISTORY_REPORT_PREFIX}${removed.id}`)
    }
  }

  const compacted = compactReportForStorage(report, entry)
  const reportKey = `${HISTORY_REPORT_PREFIX}${entry.id}`

  let saved = safeSetStorage(reportKey, compacted)
  let evictGuard = 0
  while (!saved && nextEntries.length > 1 && evictGuard < 8) {
    evictGuard += 1
    const oldest = nextEntries.pop()
    if (oldest) {
      safeRemoveStorage(`${HISTORY_REPORT_PREFIX}${oldest.id}`)
    }
    saved = safeSetStorage(reportKey, compacted)
  }

  if (!saved) {
    return loadHistoryEntries(now)
  }

  safeSetStorage(HISTORY_INDEX_KEY, nextEntries)
  return nextEntries
}

export const loadHistoryReportById = (
  id: string,
  now: Date = new Date()
): RiskReport | null => {
  if (!id) return null
  const stored = safeGetStorage<RiskReport>(`${HISTORY_REPORT_PREFIX}${id}`)
  if (!stored || typeof stored !== 'object') return null
  if (!isWithinThreeMonths(stored.generatedAt, now)) {
    safeRemoveStorage(`${HISTORY_REPORT_PREFIX}${id}`)
    return null
  }
  return stored
}
