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
const UPLOAD_TIMEOUT_MS = 60000
const MAX_POLL_ATTEMPTS = 250
const POLL_INTERVAL_MS = 1200
const MAX_CONSECUTIVE_POLL_ERRORS = 6
const MAX_REPORT_FETCH_ATTEMPTS = 3

// 注意：必须直接写 bare `process.env.TARO_APP_*`，禁止加 `typeof process` 或可选链 `?.`，
// 否则 Webpack DefinePlugin 只替换局部后会在微信小程序（运行时无 process 全局对象）恒返回空字符串。
const CONFIGURED_API_BASE = (process.env.TARO_APP_API_BASE || '').trim()
// 个人主体小程序与纯 HTTP 测试包不支持 <web-view> 业务域名，默认关闭，自动走「浏览器临时链接上传」；
// 企业/个体主体配置好微信业务域名后，可通过 TARO_APP_ENABLE_WEBVIEW_UPLOAD=true 显式开启内嵌 WebView。
const CONFIGURED_WEBVIEW_UPLOAD = (process.env.TARO_APP_ENABLE_WEBVIEW_UPLOAD || 'false')
  .trim()
  .toLowerCase()

const isTransientHttpStatus = (statusCode: number): boolean =>
  statusCode === 0 || statusCode === 408 || statusCode === 429 || statusCode >= 500

export const getOpenGeoApiBase = (): string => {
  if (CONFIGURED_API_BASE) return CONFIGURED_API_BASE.replace(/\/$/, '')
  if (process.env.TARO_ENV === 'h5' && typeof window !== 'undefined' && window.location?.origin) {
    return window.location.origin
  }
  return ''
}

export const isOpenGeoBackendAvailable = (): boolean => Boolean(getOpenGeoApiBase())

export const isWebViewUploadEnabled = (): boolean => {
  const baseUrl = getOpenGeoApiBase()
  if (!baseUrl || !/^https:\/\//i.test(baseUrl)) return false
  return CONFIGURED_WEBVIEW_UPLOAD === 'true' || CONFIGURED_WEBVIEW_UPLOAD === '1'
}

export const fetchOpenGeoReportById = async (reportId: string): Promise<RiskReport> => {
  const baseUrl = getOpenGeoApiBase()
  if (!baseUrl) {
    throw new Error('未配置 Open-Geo 后端地址')
  }
  let lastError: unknown = null
  for (let attempt = 0; attempt < MAX_REPORT_FETCH_ATTEMPTS; attempt += 1) {
    if (attempt > 0) {
      await wait(800 * attempt)
    }
    try {
      const reportRes = await Taro.request({
        url: `${baseUrl}/api/reports/${encodeURIComponent(reportId)}?format=miniapp`,
        method: 'GET',
        timeout: REQUEST_TIMEOUT_MS
      })
      if (reportRes.statusCode >= 200 && reportRes.statusCode < 300 && reportRes.data?.routeName) {
        return reportRes.data as RiskReport
      }
      if (!isTransientHttpStatus(reportRes.statusCode)) {
        break
      }
      lastError = new Error(`读取结构化体检报告失败（HTTP ${reportRes.statusCode}）`)
    } catch (err) {
      lastError = err
    }
  }
  throw lastError instanceof Error ? lastError : new Error('读取结构化体检报告失败')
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

  let consecutiveErrors = 0

  for (let attempt = 0; attempt < MAX_POLL_ATTEMPTS; attempt += 1) {
    if (shouldCancel?.()) {
      throw new Error('分析已取消')
    }
    if (attempt > 0) {
      const delayMs =
        consecutiveErrors > 0
          ? Math.min(3500, POLL_INTERVAL_MS + consecutiveErrors * 500)
          : POLL_INTERVAL_MS
      await wait(delayMs)
      if (shouldCancel?.()) {
        throw new Error('分析已取消')
      }
    }

    let pollRes: Taro.request.SuccessCallbackResult<any>
    try {
      pollRes = await Taro.request({
        url: `${baseUrl}/api/jobs/${encodeURIComponent(jobId)}`,
        method: 'GET',
        timeout: REQUEST_TIMEOUT_MS
      })
    } catch (err) {
      if (shouldCancel?.()) {
        throw new Error('分析已取消')
      }
      consecutiveErrors += 1
      console.warn('[OpenGeoApi] transient poll request error, retrying', {
        jobId,
        consecutiveErrors,
        err
      })
      if (consecutiveErrors >= MAX_CONSECUTIVE_POLL_ERRORS) {
        throw err instanceof Error ? err : new Error('查询分析进度超时，请检查网络后重试')
      }
      continue
    }

    if (shouldCancel?.()) {
      throw new Error('分析已取消')
    }
    if (pollRes.statusCode < 200 || pollRes.statusCode >= 300) {
      if (isTransientHttpStatus(pollRes.statusCode)) {
        consecutiveErrors += 1
        console.warn('[OpenGeoApi] transient poll HTTP status, retrying', {
          jobId,
          statusCode: pollRes.statusCode,
          consecutiveErrors
        })
        if (consecutiveErrors < MAX_CONSECUTIVE_POLL_ERRORS) {
          continue
        }
      }
      throw new Error(
        pollRes.data?.error?.message || `查询分析进度失败（HTTP ${pollRes.statusCode}）`
      )
    }
    consecutiveErrors = 0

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
        timeout: UPLOAD_TIMEOUT_MS,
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
    timeout: UPLOAD_TIMEOUT_MS,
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

export interface BrowserUploadSession {
  token: string
  status: 'waiting' | 'uploading' | 'uploaded' | 'expired' | 'cancelled'
  uploadPath: string
  uploadUrl: string
  expiresIn: number
  expiresAt?: string
  fileName?: string | null
  jobId?: string | null
  jobStatus?: string | null
  reportId?: string | null
  progress?: { percent?: number; message?: string } | null
  error?: { code?: string; message?: string } | null
}

const normalizeBrowserUploadSession = (
  raw: Record<string, unknown>,
  baseUrl: string
): BrowserUploadSession => {
  const token = String(raw.token || '')
  const uploadPath = String(raw.upload_path || (token ? `/u/${token}` : ''))
  const serverUrl = String(raw.upload_url || '')
  // 优先拼接客户端已知的 baseUrl，确保代理/容器内网 Host 不会污染给手机浏览器的外网链接
  const uploadUrl =
    baseUrl && uploadPath
      ? `${baseUrl.replace(/\/$/, '')}${uploadPath.startsWith('/') ? uploadPath : `/${uploadPath}`}`
      : serverUrl
  const rawStatus = String(raw.status || 'waiting')
  const status: BrowserUploadSession['status'] =
    rawStatus === 'uploading' ||
    rawStatus === 'uploaded' ||
    rawStatus === 'expired' ||
    rawStatus === 'cancelled'
      ? rawStatus
      : 'waiting'
  return {
    token,
    status,
    uploadPath,
    uploadUrl,
    expiresIn: typeof raw.expires_in === 'number' ? raw.expires_in : 0,
    expiresAt: typeof raw.expires_at === 'string' ? raw.expires_at : undefined,
    fileName: typeof raw.file_name === 'string' ? raw.file_name : null,
    jobId: typeof raw.job_id === 'string' ? raw.job_id : null,
    jobStatus: typeof raw.job_status === 'string' ? raw.job_status : null,
    reportId: typeof raw.report_id === 'string' ? raw.report_id : null,
    progress:
      raw.progress && typeof raw.progress === 'object'
        ? (raw.progress as { percent?: number; message?: string })
        : null,
    error:
      raw.error && typeof raw.error === 'object'
        ? (raw.error as { code?: string; message?: string })
        : null
  }
}

export const createBrowserUploadSession = async (): Promise<BrowserUploadSession> => {
  const baseUrl = getOpenGeoApiBase()
  if (!baseUrl) {
    throw new Error('未配置 Open-Geo 后端地址')
  }
  const res = await Taro.request({
    url: `${baseUrl}/api/upload-sessions`,
    method: 'POST',
    header: { 'Content-Type': 'application/json' },
    data: {},
    timeout: 12000
  })
  if (res.statusCode === 404) {
    throw new Error('后端尚未更新临时上传接口（HTTP 404），请先在服务器运行 deploy.sh')
  }
  if (res.statusCode < 200 || res.statusCode >= 300 || !res.data?.token) {
    throw new Error(
      res.data?.error?.message || `生成临时上传链接失败（HTTP ${res.statusCode}）`
    )
  }
  return normalizeBrowserUploadSession(res.data as Record<string, unknown>, baseUrl)
}

export const fetchBrowserUploadSession = async (
  token: string
): Promise<BrowserUploadSession> => {
  const baseUrl = getOpenGeoApiBase()
  if (!baseUrl) {
    throw new Error('未配置 Open-Geo 后端地址')
  }
  const res = await Taro.request({
    url: `${baseUrl}/api/upload-sessions/${encodeURIComponent(token)}`,
    method: 'GET',
    timeout: 10000
  })
  if (res.statusCode === 404) {
    return {
      token,
      status: 'expired',
      uploadPath: `/u/${token}`,
      uploadUrl: `${baseUrl}/u/${token}`,
      expiresIn: 0
    }
  }
  if (res.statusCode < 200 || res.statusCode >= 300 || !res.data?.token) {
    throw new Error(res.data?.error?.message || '查询临时上传状态失败')
  }
  return normalizeBrowserUploadSession(res.data as Record<string, unknown>, baseUrl)
}

export const cancelBrowserUploadSession = async (token: string): Promise<void> => {
  const baseUrl = getOpenGeoApiBase()
  if (!baseUrl || !token) return
  try {
    await Taro.request({
      url: `${baseUrl}/api/upload-sessions/${encodeURIComponent(token)}/cancel`,
      method: 'POST',
      header: { 'Content-Type': 'application/json' },
      data: {},
      timeout: 5000
    })
  } catch {
    // 取消会话失败不阻塞前端关闭
  }
}

export const fetchMiniappReportById = fetchOpenGeoReportById
