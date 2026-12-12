import Taro from '@tarojs/taro'
import type {
  CompactRoutePayload,
  NearbyReportCardItem,
  RiskReport,
  RouteMapOverlay
} from '@/types/route'
import { prepareGzipJsonUpload } from '@/utils/gzipUpload'

const wait = (ms: number): Promise<void> =>
  new Promise((resolve) => {
    setTimeout(resolve, ms)
  })

const REQUEST_TIMEOUT_MS = 30000
const MAX_POLL_ATTEMPTS = 250
const POLL_INTERVAL_MS = 1200

// 注意：必须直接写 bare `process.env.TARO_APP_*`，禁止加 `typeof process` 或可选链 `?.`，
// 否则 Webpack DefinePlugin 只替换局部后会在微信小程序（运行时无 process 全局对象）恒返回空字符串。
const CONFIGURED_API_BASE = (process.env.TARO_APP_API_BASE || '').trim()
const CONFIGURED_WEBVIEW_UPLOAD = (process.env.TARO_APP_ENABLE_WEBVIEW_UPLOAD || 'true')
  .trim()
  .toLowerCase()

export const getOpenGeoApiBase = (): string => {
  if (CONFIGURED_API_BASE) return CONFIGURED_API_BASE.replace(/\/$/, '')
  if (process.env.TARO_ENV === 'h5' && typeof window !== 'undefined' && window.location?.origin) {
    return window.location.origin
  }
  return ''
}

export const isOpenGeoBackendAvailable = (): boolean => Boolean(getOpenGeoApiBase())

export const isWebViewUploadEnabled = (): boolean => {
  if (!isOpenGeoBackendAvailable()) return false
  return CONFIGURED_WEBVIEW_UPLOAD !== 'false' && CONFIGURED_WEBVIEW_UPLOAD !== '0'
}

export const fetchOpenGeoReportById = async (reportId: string): Promise<RiskReport> => {
  const baseUrl = getOpenGeoApiBase()
  if (!baseUrl) {
    throw new Error('未配置 Open-Geo 后端地址')
  }
  const reportRes = await Taro.request({
    url: `${baseUrl}/api/reports/${encodeURIComponent(reportId)}?format=miniapp`,
    method: 'GET',
    timeout: REQUEST_TIMEOUT_MS
  })
  if (reportRes.statusCode >= 200 && reportRes.statusCode < 300 && reportRes.data?.routeName) {
    return reportRes.data as RiskReport
  }
  throw new Error('读取结构化体检报告失败')
}

export const pollOpenGeoJob = async (
  jobId: string,
  onProgress?: (percent: number, message: string) => void,
  shouldCancel?: () => boolean
): Promise<RiskReport> => {
  const baseUrl = getOpenGeoApiBase()
  if (!baseUrl) {
    throw new Error('未配置 Open-Geo 后端地址')
  }

  for (let attempt = 0; attempt < MAX_POLL_ATTEMPTS; attempt += 1) {
    if (shouldCancel?.()) {
      throw new Error('分析已取消')
    }
    if (attempt > 0) {
      await wait(POLL_INTERVAL_MS)
      if (shouldCancel?.()) {
        throw new Error('分析已取消')
      }
    }
    const pollRes = await Taro.request({
      url: `${baseUrl}/api/jobs/${encodeURIComponent(jobId)}`,
      method: 'GET',
      timeout: REQUEST_TIMEOUT_MS
    })
    if (shouldCancel?.()) {
      throw new Error('分析已取消')
    }
    if (pollRes.statusCode < 200 || pollRes.statusCode >= 300) {
      throw new Error(
        pollRes.data?.error?.message || `查询分析进度失败（HTTP ${pollRes.statusCode}）`
      )
    }
    const job = pollRes.data || {}
    if (job.status === 'failed') {
      const failPercent = job.progress?.percent
      if (
        typeof failPercent === 'number' &&
        failPercent > 0 &&
        failPercent < 100 &&
        onProgress
      ) {
        onProgress(failPercent, job.progress.message || '分析失败')
      }
      throw new Error(job.error?.message || 'Open-Geo v7 路线分析失败')
    }
    if (typeof job.progress?.percent === 'number' && job.progress.percent > 0 && onProgress) {
      onProgress(job.progress.percent, job.progress.message || '正在分析')
    }
    if (job.status === 'succeeded' && job.report_id) {
      if (onProgress) {
        onProgress(95, '生成通险报告')
      }
      const report = await fetchOpenGeoReportById(job.report_id)
      if (shouldCancel?.()) {
        throw new Error('分析已取消')
      }
      return report
    }
  }

  throw new Error('Open-Geo v7 路线分析超时，请稍后重试')
}

const postAnalyzePayload = async (baseUrl: string, body: Record<string, unknown>) => {
  const prepared = prepareGzipJsonUpload(body)
  if (prepared.compressed) {
    try {
      console.info('[OpenGeoApi] uploading gzipped payload', {
        rawBytes: prepared.rawByteLength,
        wireBytes: prepared.wireByteLength
      })
      const gzRes = await Taro.request({
        url: `${baseUrl}/api/analyze`,
        method: 'POST',
        timeout: REQUEST_TIMEOUT_MS,
        header: {
          'Content-Type': 'application/json',
          'Content-Encoding': 'gzip'
        },
        data: prepared.data
      })
      const errCode = String(gzRes.data?.error?.code || '')
      const shouldFallbackPlain =
        gzRes.statusCode === 415 ||
        gzRes.statusCode === 501 ||
        (gzRes.statusCode === 400 && (errCode === 'INVALID_GZIP' || errCode === 'INVALID_JSON'))
      if (!shouldFallbackPlain) {
        return gzRes
      }
      console.warn('[OpenGeoApi] gzip upload rejected by gateway/server, retrying plain JSON', {
        statusCode: gzRes.statusCode,
        errCode
      })
    } catch (gzError) {
      const errMsg =
        typeof gzError === 'object' && gzError !== null && 'errMsg' in gzError
          ? String((gzError as { errMsg?: string }).errMsg || '')
          : gzError instanceof Error
            ? gzError.message
            : ''
      if (errMsg.toLowerCase().includes('timeout')) {
        throw gzError
      }
      console.warn('[OpenGeoApi] gzip upload transport failed, retrying plain JSON', { gzError })
    }
  }

  return Taro.request({
    url: `${baseUrl}/api/analyze`,
    method: 'POST',
    header: { 'Content-Type': 'application/json' },
    timeout: REQUEST_TIMEOUT_MS,
    data: body
  })
}

const submitAndPollOpenGeo = async (
  body: Record<string, unknown>,
  onProgress?: (percent: number, message: string) => void,
  shouldCancel?: () => boolean
): Promise<RiskReport> => {
  const baseUrl = getOpenGeoApiBase()
  if (!baseUrl) {
    throw new Error('未配置 Open-Geo 后端地址')
  }

  if (shouldCancel?.()) {
    throw new Error('分析已取消')
  }

  const startRes = await postAnalyzePayload(baseUrl, body)

  if (shouldCancel?.()) {
    throw new Error('分析已取消')
  }

  if (startRes.statusCode < 200 || startRes.statusCode >= 300) {
    throw new Error(startRes.data?.error?.message || '提交 Open-Geo v7 分析任务失败')
  }

  const jobId: string | undefined = startRes.data?.job_id
  if (!jobId) {
    throw new Error('后端未返回有效的分析任务 ID')
  }

  return pollOpenGeoJob(jobId, onProgress, shouldCancel)
}

export interface AnalyzeOpenGeoOptions {
  useUserTraces?: boolean
  ingestUserTrack?: boolean
}

export const analyzeCompactRouteWithOpenGeo = async (
  compactRoute: CompactRoutePayload,
  onProgress?: (percent: number, message: string) => void,
  shouldCancel?: () => boolean,
  options?: AnalyzeOpenGeoOptions
): Promise<RiskReport> =>
  submitAndPollOpenGeo(
    {
      file_name: compactRoute.file_name,
      compact_route: compactRoute,
      model: 'open-geo-v7',
      ...(typeof options?.useUserTraces === 'boolean'
        ? { use_user_traces: options.useUserTraces }
        : {}),
      ...(typeof options?.ingestUserTrack === 'boolean'
        ? { ingest_user_track: options.ingestUserTrack }
        : {})
    },
    onProgress,
    shouldCancel
  )

export const analyzeRouteWithOpenGeo = async (
  fileName: string,
  content: string,
  onProgress?: (percent: number, message: string) => void,
  shouldCancel?: () => boolean,
  options?: AnalyzeOpenGeoOptions
): Promise<RiskReport> =>
  submitAndPollOpenGeo(
    {
      file_name: fileName,
      content,
      model: 'open-geo-v7',
      ...(typeof options?.useUserTraces === 'boolean'
        ? { use_user_traces: options.useUserTraces }
        : {}),
      ...(typeof options?.ingestUserTrack === 'boolean'
        ? { ingest_user_track: options.ingestUserTrack }
        : {})
    },
    onProgress,
    shouldCancel
  )

export interface NearbyReportsApiResponse {
  items: NearbyReportCardItem[]
  matchedCount: number
  totalIndexed: number
  radiusKm: number
  fallback?: 'nearest' | 'catalog' | null
}

const overlayMemoryCache = new Map<string, RouteMapOverlay>()

export const fetchNearbyReports = async (params: {
  lat?: number | null
  lon?: number | null
  radiusKm?: number
  limit?: number
  bbox?: [number, number, number, number] | null
  includeOverlay?: boolean
}): Promise<NearbyReportsApiResponse> => {
  const baseUrl = getOpenGeoApiBase()
  if (!baseUrl) {
    throw new Error('未配置 Open-Geo 后端地址')
  }

  const queryParts: string[] = []
  if (typeof params.lat === 'number' && Number.isFinite(params.lat)) {
    queryParts.push(`lat=${encodeURIComponent(params.lat.toFixed(6))}`)
  }
  if (typeof params.lon === 'number' && Number.isFinite(params.lon)) {
    queryParts.push(`lon=${encodeURIComponent(params.lon.toFixed(6))}`)
  }
  if (params.radiusKm) {
    queryParts.push(`radius_km=${encodeURIComponent(String(params.radiusKm))}`)
  }
  if (params.limit) {
    queryParts.push(`limit=${encodeURIComponent(String(params.limit))}`)
  }
  if (params.bbox && params.bbox.length === 4) {
    queryParts.push(`bbox=${encodeURIComponent(params.bbox.map((v) => v.toFixed(6)).join(','))}`)
  }
  if (params.includeOverlay) {
    queryParts.push('include_overlay=1')
  }

  const qs = queryParts.length ? `?${queryParts.join('&')}` : ''
  const res = await Taro.request({
    url: `${baseUrl}/api/reports/nearby${qs}`,
    method: 'GET',
    timeout: 12000
  })
  if (res.statusCode < 200 || res.statusCode >= 300 || !Array.isArray(res.data?.items)) {
    throw new Error(res.data?.error?.message || '获取附近路线报告失败')
  }

  const data = res.data as NearbyReportsApiResponse
  for (const item of data.items) {
    if (item.mapOverlay) {
      overlayMemoryCache.set(item.reportId, item.mapOverlay)
    }
  }
  return data
}

export const fetchReportMapOverlay = async (reportId: string): Promise<RouteMapOverlay> => {
  const cached = overlayMemoryCache.get(reportId)
  if (cached) return cached

  const baseUrl = getOpenGeoApiBase()
  if (!baseUrl) {
    throw new Error('未配置 Open-Geo 后端地址')
  }

  const res = await Taro.request({
    url: `${baseUrl}/api/reports/${encodeURIComponent(reportId)}/map-overlay`,
    method: 'GET',
    timeout: 12000
  })
  if (res.statusCode < 200 || res.statusCode >= 300 || !Array.isArray(res.data?.zones)) {
    throw new Error(res.data?.error?.message || '读取路线地图叠加层失败')
  }
  const overlay = res.data as RouteMapOverlay
  overlayMemoryCache.set(reportId, overlay)
  return overlay
}

export const fetchMiniappReportById = fetchOpenGeoReportById
