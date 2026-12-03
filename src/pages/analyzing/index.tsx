import React, { useEffect, useState } from 'react'
import { Text, View } from '@tarojs/components'
import Taro, { useRouter } from '@tarojs/taro'
import { ANALYSIS_STEPS } from '@/components/AnalyzingModal'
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

const mapPercentToStep = (percent: number): number => {
  if (percent < 25) return 0
  if (percent < 45) return 1
  if (percent < 65) return 2
  if (percent < 88) return 3
  return 4
}

const wait = (duration: number): Promise<void> =>
  new Promise((resolve) => {
    setTimeout(resolve, duration)
  })

const AnalyzingPage: React.FC = () => {
  const router = useRouter()
  const [activeStep, setActiveStep] = useState(0)
  const [progressPercent, setProgressPercent] = useState<number>(ANALYSIS_STEPS[0].percent)
  const [errorMessage, setErrorMessage] = useState('')
  const setReport = useReportStore((state) => state.setReport)

  useEffect(() => {
    let isCancelled = false

    const advanceTo = (stepIndex: number, percent?: number) => {
      if (isCancelled) return
      setActiveStep(stepIndex)
      setProgressPercent(percent ?? ANALYSIS_STEPS[stepIndex].percent)
    }

    const run = async () => {
      try {
        const externalJobId = router.params?.jobId ? decodeURIComponent(router.params.jobId) : ''

        if (externalJobId) {
          const report = await pollOpenGeoJob(externalJobId, (percent) => {
            if (isCancelled) return
            const clamped = Math.max(ANALYSIS_STEPS[0].percent, Math.min(99, Math.round(percent)))
            advanceTo(mapPercentToStep(clamped), clamped)
          })
          if (isCancelled) return
          advanceTo(4, 100)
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

        const rawContent = getPendingRawRouteContent()
        if (rawContent && isOpenGeoBackendAvailable()) {
          try {
            const report = await analyzeRouteWithOpenGeo(
              imported.name,
              rawContent,
              (percent) => {
                if (isCancelled) return
                const clamped = Math.max(
                  ANALYSIS_STEPS[0].percent,
                  Math.min(99, Math.round(percent))
                )
                advanceTo(mapPercentToStep(clamped), clamped)
              }
            )
            if (isCancelled) return
            advanceTo(4, 100)
            setReport(report)
            Taro.removeStorageSync('pendingRoute')
            clearPendingImportedRoute()
            await wait(320)
            if (!isCancelled) {
              await Taro.redirectTo({ url: '/pages/report/index' })
            }
            return
          } catch (backendError) {
            console.warn(
              '[AnalyzingPage] open-geo backend unavailable, falling back to local geometry',
              { backendError }
            )
          }
        }

        advanceTo(0)
        await wait(320)
        if (isCancelled) return

        advanceTo(1)
        const analysis = analyzeRoute(imported.route)
        await wait(340)
        if (isCancelled) return

        advanceTo(2)
        await wait(360)
        if (isCancelled) return

        advanceTo(3)
        await wait(420)
        if (isCancelled) return

        advanceTo(4, 96)
        const report = buildImportedReport(imported.route, analysis)
        setReport(report)
        Taro.removeStorageSync('pendingRoute')
        clearPendingImportedRoute()
        advanceTo(4, 100)
        await wait(380)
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
  }, [router.params?.jobId, setReport])

  const goBack = () => {
    clearPendingImportedRoute()
    Taro.navigateBack()
  }

  return (
    <View className={styles.page}>
      <View className={styles.header}>
        <View className={styles.titleRow}>
          <Text className={styles.title}>{errorMessage ? '分析未完成' : '分析路线中...'}</Text>
          {!errorMessage && <Text className={styles.percent}>{progressPercent}%</Text>}
        </View>
        {errorMessage && <Text className={styles.errorSummary}>{errorMessage}</Text>}
      </View>

      {!errorMessage && (
        <>
          <View className={styles.steps}>
            {ANALYSIS_STEPS.map((step, index) => {
              const isDone =
                index < activeStep || (index === activeStep && progressPercent >= 100)
              const isActive = index === activeStep && progressPercent < 100
              return (
                <View key={step.label} className={styles.step}>
                  <View className={styles.stepSlot}>
                    {isDone ? (
                      <Text className={styles.stepCheck}>✓</Text>
                    ) : isActive ? (
                      <View className={styles.spinner} />
                    ) : (
                      <Text className={styles.stepNum}>{index + 1}</Text>
                    )}
                  </View>
                  <Text
                    className={
                      isDone
                        ? styles.stepTextDone
                        : isActive
                          ? styles.stepTextActive
                          : styles.stepText
                    }
                  >
                    {step.label}
                  </Text>
                </View>
              )
            })}
          </View>

          <View className={styles.disclaimerBlock}>
            <Text className={styles.disclaimer}>
              * 数据不足时会明确标记“未知”，不会生成虚假轨迹证据。
            </Text>
            <Text className={styles.disclaimer}>
              * 本报告不能替代当地向导、实时天气、封路公告和个人现场决策。
            </Text>
            <Text className={styles.disclaimer}>
              * 分析时长与网络环境有关，请等待
            </Text>
          </View>

          <View className={styles.cancelRow} onClick={goBack}>
            <Text className={styles.cancelText}>取消分析</Text>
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
