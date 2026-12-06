import Taro from '@tarojs/taro'
import type { CompactRoutePayload, RiskReport } from '@/types/route'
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
  onProgress?: (percent: number, message: string) => void
): Promise<RiskReport> => {
  const baseUrl = getOpenGeoApiBase()
  if (!baseUrl) {
    throw new Error('未配置 Open-Geo 后端地址')
  }

  for (let attempt = 0; attempt < MAX_POLL_ATTEMPTS; attempt += 1) {
    if (attempt > 0) {
      await wait(POLL_INTERVAL_MS)
    }
    const pollRes = await Taro.request({
      url: `${baseUrl}/api/jobs/${encodeURIComponent(jobId)}`,
      method: 'GET',
      timeout: REQUEST_TIMEOUT_MS
    })
    const job = pollRes.data || {}
    if (job.progress?.percent && onProgress) {
      onProgress(job.progress.percent, job.progress.message || '正在分析')
    }
    if (job.status === 'failed') {
      throw new Error(job.error?.message || 'Open-Geo v7 路线分析失败')
    }
    if (job.status === 'succeeded' && job.report_id) {
      return fetchOpenGeoReportById(job.report_id)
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
  onProgress?: (percent: number, message: string) => void
): Promise<RiskReport> => {
  const baseUrl = getOpenGeoApiBase()
  if (!baseUrl) {
    throw new Error('未配置 Open-Geo 后端地址')
  }

  const startRes = await postAnalyzePayload(baseUrl, body)

  if (startRes.statusCode < 200 || startRes.statusCode >= 300) {
    throw new Error(startRes.data?.error?.message || '提交 Open-Geo v7 分析任务失败')
  }

  const jobId: string | undefined = startRes.data?.job_id
  if (!jobId) {
    throw new Error('后端未返回有效的分析任务 ID')
  }

  return pollOpenGeoJob(jobId, onProgress)
}

export const analyzeCompactRouteWithOpenGeo = async (
  compactRoute: CompactRoutePayload,
  onProgress?: (percent: number, message: string) => void
): Promise<RiskReport> =>
  submitAndPollOpenGeo(
    {
      file_name: compactRoute.file_name,
      compact_route: compactRoute,
      model: 'open-geo-v7'
    },
    onProgress
  )

export const analyzeRouteWithOpenGeo = async (
  fileName: string,
  content: string,
  onProgress?: (percent: number, message: string) => void
): Promise<RiskReport> =>
  submitAndPollOpenGeo(
    {
      file_name: fileName,
      content,
      model: 'open-geo-v7'
    },
    onProgress
  )
