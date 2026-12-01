import React, { useEffect, useState } from 'react'
import { Text, View } from '@tarojs/components'
import Taro, { useRouter } from '@tarojs/taro'
import type { ImportedRouteFile } from '@/services/routeImport'
import {
  clearPendingImportedRoute,
  getPendingImportedRoute,
  getPendingRawRouteContent
} from '@/services/routeImport'
import {
  analyzeRouteWithOpenGeo,
  isOpenGeoBackendAvailable,
  pollOpenGeoJob
} from '@/services/openGeoApi'
import { analyzeRoute } from '@/utils/routeAnalyzer'
import { buildImportedReport } from '@/utils/riskEngine'
import { useReportStore } from '@/store/reportStore'
import styles from './index.module.scss'

const steps = [
  '解析轨迹与 50m 前向断崖扫描',
  'Copernicus DEM ±60m 地形核验',
  'OSM 空间路网与下撤公路匹配',
  'OSM 真人历史 GPS (L3) 近3年验证',
  '生成三层解耦通险体检报告'
]

const wait = (duration: number): Promise<void> =>
  new Promise((resolve) => {
    setTimeout(resolve, duration)
  })

const AnalyzingPage: React.FC = () => {
  const router = useRouter()
  const [activeStep, setActiveStep] = useState(0)
  const [fileSummary, setFileSummary] = useState('正在读取路线')
  const [errorMessage, setErrorMessage] = useState('')
  const setReport = useReportStore((state) => state.setReport)

  useEffect(() => {
    let isCancelled = false

    const run = async () => {
      try {
        const externalJobId = router.params?.jobId ? decodeURIComponent(router.params.jobId) : ''
        const externalFileName = router.params?.fileName
          ? decodeURIComponent(router.params.fileName)
          : '已上传轨迹'

        if (externalJobId) {
          setFileSummary(`${externalFileName} · 云端 Open-Geo v7 分析中`)
          const report = await pollOpenGeoJob(externalJobId, (percent) => {
            if (isCancelled) return
            const idx = percent < 25 ? 0 : percent < 45 ? 1 : percent < 65 ? 2 : percent < 85 ? 3 : 4
            setActiveStep(idx)
          })
          if (isCancelled) return
          setActiveStep(4)
          setReport(report)
          clearPendingImportedRoute()
          await wait(320)
          if (!isCancelled) {
            await Taro.redirectTo({ url: '/pages/report/index' })
          }
          return
        }

        const imported =
          getPendingImportedRoute() || Taro.getStorageSync<ImportedRouteFile>('pendingRoute')
        if (!imported?.route?.points?.length) throw new Error('没有待分析的路线，请返回重新选择')
        setFileSummary(`${imported.name} · ${imported.route.points.length} 个轨迹点`)

        const rawContent = getPendingRawRouteContent()
        if (rawContent && isOpenGeoBackendAvailable()) {
          try {
            const report = await analyzeRouteWithOpenGeo(
              imported.name,
              rawContent,
              (percent) => {
                if (isCancelled) return
                const idx = percent < 25 ? 0 : percent < 45 ? 1 : percent < 65 ? 2 : percent < 85 ? 3 : 4
                setActiveStep(idx)
              }
            )
            if (isCancelled) return
            setActiveStep(4)
            setReport(report)
            Taro.removeStorageSync('pendingRoute')
            clearPendingImportedRoute()
            await wait(320)
            if (!isCancelled) {
              await Taro.redirectTo({ url: '/pages/report/index' })
            }
            return
          } catch (backendError) {
            console.warn('[AnalyzingPage] open-geo backend unavailable, falling back to local geometry', {
              backendError
            })
          }
        }

        for (let index = 0; index < 3; index += 1) {
          if (isCancelled) return
          setActiveStep(index)
          await wait(360)
        }

        const analysis = analyzeRoute(imported.route)
        setActiveStep(3)
        await wait(420)
        if (isCancelled) return

        setActiveStep(4)
        const report = buildImportedReport(imported.route, analysis)
        setReport(report)
        Taro.removeStorageSync('pendingRoute')
        clearPendingImportedRoute()
        await wait(520)
        if (!isCancelled) {
          await Taro.redirectTo({ url: '/pages/report/index' })
        }
      } catch (error) {
        const message = error instanceof Error ? error.message : '路线分析失败'
        console.error('[AnalyzingPage] analysis failed', { error })
        setErrorMessage(message)
      }
    }

    run()
    return () => {
      isCancelled = true
    }
  }, [router.params?.fileName, router.params?.jobId, setReport])

  const goBack = () => {
    Taro.navigateBack()
  }

  return (
    <View className={styles.page}>
      <View className={styles.header}>
        <Text className={styles.eyebrow}>ROUTE ANALYSIS</Text>
        <Text className={styles.title}>{errorMessage ? '分析未完成' : '正在建立路线风险画像'}</Text>
        <Text className={styles.summary}>{errorMessage || fileSummary}</Text>
      </View>

      {!errorMessage && (
        <>
          <View className={styles.progress}>
            <View className={styles.progressFill} style={{ width: `${(activeStep + 1) * 20}%` }} />
          </View>
          <View className={styles.steps}>
            {steps.map((step, index) => {
              const isDone = index < activeStep
              const isActive = index === activeStep
              return (
                <View key={step} className={styles.step}>
                  <View className={isDone || isActive ? styles.stepDotActive : styles.stepDot}>
                    <Text className={styles.stepDotText}>{isDone ? '✓' : index + 1}</Text>
                  </View>
                  <Text className={isDone || isActive ? styles.stepTextActive : styles.stepText}>
                    {step}
                  </Text>
                  {isActive && <Text className={styles.stepState}>处理中</Text>}
                </View>
              )
            })}
          </View>
          <View className={styles.notice}>
            <Text className={styles.noticeTitle}>不猜测，不补全</Text>
            <Text className={styles.noticeText}>数据不足时会明确标记“未知”，不会生成虚假轨迹证据。</Text>
          </View>
        </>
      )}

      {errorMessage && (
        <View className={styles.errorCard} onClick={goBack}>
          <Text className={styles.errorAction}>返回重新选择文件</Text>
        </View>
      )}
    </View>
  )
}

export default AnalyzingPage
