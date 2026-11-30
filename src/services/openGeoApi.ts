import Taro from '@tarojs/taro'
import type { RiskReport } from '@/types/route'

const wait = (ms: number): Promise<void> =>
  new Promise((resolve) => {
    setTimeout(resolve, ms)
  })

const resolveApiBase = (): string => {
  const configured =
    typeof process !== 'undefined' && process.env?.TARO_APP_API_BASE
      ? String(process.env.TARO_APP_API_BASE).trim()
      : ''
  if (configured) return configured.replace(/\/$/, '')
  if (process.env.TARO_ENV === 'h5' && typeof window !== 'undefined' && window.location?.origin) {
    return window.location.origin
  }
  return ''
}

export const isOpenGeoBackendAvailable = (): boolean => Boolean(resolveApiBase())

export const analyzeRouteWithOpenGeo = async (
  fileName: string,
  content: string,
  onProgress?: (percent: number, message: string) => void
): Promise<RiskReport> => {
  const baseUrl = resolveApiBase()
  if (!baseUrl) {
    throw new Error('未配置 Open-Geo 后端地址')
  }

  const startRes = await Taro.request({
    url: `${baseUrl}/api/analyze`,
    method: 'POST',
    header: { 'Content-Type': 'application/json' },
    data: {
      file_name: fileName,
      content,
      model: 'open-geo-v7'
    }
  })

  if (startRes.statusCode < 200 || startRes.statusCode >= 300) {
    throw new Error(startRes.data?.error?.message || '提交 Open-Geo v7 分析任务失败')
  }

  const jobId: string | undefined = startRes.data?.job_id
  if (!jobId) {
    throw new Error('后端未返回有效的分析任务 ID')
  }

  for (let attempt = 0; attempt < 90; attempt += 1) {
    await wait(800)
    const pollRes = await Taro.request({
      url: `${baseUrl}/api/jobs/${encodeURIComponent(jobId)}`,
      method: 'GET'
    })
    const job = pollRes.data || {}
    if (job.progress?.percent && onProgress) {
      onProgress(job.progress.percent, job.progress.message || '正在分析')
    }
    if (job.status === 'failed') {
      throw new Error(job.error?.message || 'Open-Geo v7 路线分析失败')
    }
    if (job.status === 'succeeded' && job.report_id) {
      const reportRes = await Taro.request({
        url: `${baseUrl}/api/reports/${encodeURIComponent(job.report_id)}?format=miniapp`,
        method: 'GET'
      })
      if (reportRes.statusCode >= 200 && reportRes.statusCode < 300 && reportRes.data?.routeName) {
        return reportRes.data as RiskReport
      }
      throw new Error('读取结构化体检报告失败')
    }
  }

  throw new Error('Open-Geo v7 路线分析超时')
}
