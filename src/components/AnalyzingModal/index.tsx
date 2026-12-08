import React, { useEffect, useRef, useState } from 'react'
import { Text, View } from '@tarojs/components'
import Taro from '@tarojs/taro'
import type { ImportedRouteFile } from '@/services/routeImport'
import {
  clearPendingImportedRoute,
  getPendingCompactRoute,
  getPendingRawRouteContent
} from '@/services/routeImport'
import {
  analyzeCompactRouteWithOpenGeo,
  analyzeRouteWithOpenGeo,
  isOpenGeoBackendAvailable,
  pollOpenGeoJob
} from '@/services/openGeoApi'
import type { RiskReport } from '@/types/route'
import { analyzeRoute } from '@/utils/routeAnalyzer'
import { buildImportedReport } from '@/utils/riskEngine'
import styles from './index.module.scss'

// 固定步骤文案（与 Open-Geo v7 后端阶段进度映射对齐）
export const ANALYSIS_STEPS = [
  { label: '解析轨迹与断崖扫描', percent: 12 },
  { label: 'Copernicus DEM 地形核验', percent: 28 },
  { label: 'OSM 路网匹配', percent: 48 },
  { label: 'OSM 真人历史近 3 年验证', percent: 72 },
  { label: '生成通险报告', percent: 100 }
] as const

// 每个步骤内的渐进上限，保证百分比实时变化且不越界提前完成真实后端步骤
const STEP_PROGRESS_CEILINGS = [24, 44, 64, 87, 99] as const

const FIXED_ERROR_TITLE = '分析未完成'
const FIXED_ERROR_MESSAGE = '轨迹文件无法解析，请重新选择。'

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

interface AnalyzingModalProps {
  visible: boolean
  importedRoute: ImportedRouteFile | null
  externalJobId?: string | null
  initialError?: boolean
  onCancel: () => void
  onComplete: (report: RiskReport) => void
}

const AnalyzingModal: React.FC<AnalyzingModalProps> = ({
  visible,
  importedRoute,
  externalJobId,
  initialError = false,
  onCancel,
  onComplete
}) => {
  const [activeStep, setActiveStep] = useState(0)
  const [progressPercent, setProgressPercent] = useState<number>(ANALYSIS_STEPS[0].percent)
  const [hasError, setHasError] = useState(false)
  const cancelledRef = useRef(false)
  const targetStepRef = useRef(0)
  const backendPercentRef = useRef<number>(ANALYSIS_STEPS[0].percent)
  const displayPercentRef = useRef<number>(ANALYSIS_STEPS[0].percent)
  const lastTickAtRef = useRef<number>(0)
  const tickerRef = useRef<ReturnType<typeof setInterval> | null>(null)

  const stopTicker = () => {
    if (tickerRef.current !== null) {
      clearInterval(tickerRef.current)
      tickerRef.current = null
    }
  }

  useEffect(() => {
    if (!visible) {
      stopTicker()
      return
    }

    if (initialError) {
      stopTicker()
      setHasError(true)
      return
    }

    if (!importedRoute && !externalJobId) return

    cancelledRef.current = false
    const initialPercent = ANALYSIS_STEPS[0].percent
    targetStepRef.current = 0
    backendPercentRef.current = initialPercent
    displayPercentRef.current = initialPercent
    lastTickAtRef.current = Date.now()
    setActiveStep(0)
    setProgressPercent(initialPercent)
    setHasError(false)

    const startTicker = () => {
      stopTicker()
      lastTickAtRef.current = Date.now()
      tickerRef.current = setInterval(() => {
        if (cancelledRef.current) {
          stopTicker()
          return
        }
        const cur = displayPercentRef.current
        if (cur >= 100) {
          stopTicker()
          return
        }
        const backendPct = backendPercentRef.current
        const stepIdx = targetStepRef.current
        const ceiling = STEP_PROGRESS_CEILINGS[stepIdx] ?? 99
        const now = Date.now()

        if (cur < backendPct) {
          const delta = Math.max(1, Math.ceil((backendPct - cur) * 0.42))
          const next = Math.min(backendPct, cur + delta)
          displayPercentRef.current = next
          lastTickAtRef.current = now
          setProgressPercent(next)
          return
        }

        if (cur < ceiling) {
          const remaining = ceiling - cur
          const minIntervalMs =
            remaining >= 10 ? 520 : remaining >= 6 ? 880 : remaining >= 3 ? 1350 : 2200
          if (now - lastTickAtRef.current >= minIntervalMs) {
            const next = Math.min(ceiling, cur + 1)
            displayPercentRef.current = next
            lastTickAtRef.current = now
            setProgressPercent(next)
          }
        }
      }, 220)
    }

    const advanceTo = (stepIndex: number, percent?: number) => {
      if (cancelledRef.current) return
      const nextStep = Math.max(
        targetStepRef.current,
        Math.min(ANALYSIS_STEPS.length - 1, stepIndex)
      )
      targetStepRef.current = nextStep
      setActiveStep(nextStep)

      const rawTarget = percent ?? ANALYSIS_STEPS[nextStep].percent
      if (rawTarget >= 100) {
        stopTicker()
        backendPercentRef.current = 100
        displayPercentRef.current = 100
        setProgressPercent(100)
        return
      }
      const nextBackendPct = Math.max(
        backendPercentRef.current,
        Math.min(99, Math.round(rawTarget))
      )
      backendPercentRef.current = nextBackendPct
    }

    startTicker()

    const run = async () => {
      try {
        if (externalJobId) {
          const report = await pollOpenGeoJob(externalJobId, (percent) => {
            if (cancelledRef.current) return
            const clamped = Math.max(ANALYSIS_STEPS[0].percent, Math.min(99, Math.round(percent)))
            advanceTo(mapPercentToStep(clamped), clamped)
          })
          if (cancelledRef.current) return
          advanceTo(4, 100)
          clearPendingImportedRoute()
          await wait(320)
          if (!cancelledRef.current) {
            onComplete(report)
          }
          return
        }

        if (!importedRoute?.route?.points?.length) {
          throw new Error('路线轨迹点为空')
        }

        const compactRoute = importedRoute.compactRoute || getPendingCompactRoute()
        const rawContent = getPendingRawRouteContent()
        if ((compactRoute || rawContent) && isOpenGeoBackendAvailable()) {
          try {
            const onBackendProgress = (percent: number) => {
              if (cancelledRef.current) return
              const clamped = Math.max(
                ANALYSIS_STEPS[0].percent,
                Math.min(99, Math.round(percent))
              )
              advanceTo(mapPercentToStep(clamped), clamped)
            }
            const report = compactRoute
              ? await analyzeCompactRouteWithOpenGeo(compactRoute, onBackendProgress)
              : await analyzeRouteWithOpenGeo(importedRoute.name, rawContent, onBackendProgress)
            if (cancelledRef.current) return
            advanceTo(4, 100)
            Taro.removeStorageSync('pendingRoute')
            clearPendingImportedRoute()
            await wait(320)
            if (!cancelledRef.current) {
              onComplete(report)
            }
            return
          } catch (backendError) {
            if (cancelledRef.current) return
            console.warn(
              '[AnalyzingModal] open-geo backend unavailable, falling back to local geometry',
              { backendError }
            )
          }
        }

        advanceTo(0)
        await wait(320)
        if (cancelledRef.current) return

        advanceTo(1)
        const analysis = analyzeRoute(importedRoute.route)
        await wait(340)
        if (cancelledRef.current) return

        advanceTo(2)
        await wait(360)
        if (cancelledRef.current) return

        advanceTo(3)
        await wait(420)
        if (cancelledRef.current) return

        advanceTo(4, 96)
        const report = buildImportedReport(importedRoute.route, analysis)
        Taro.removeStorageSync('pendingRoute')
        clearPendingImportedRoute()
        advanceTo(4, 100)
        await wait(320)
        if (!cancelledRef.current) {
          onComplete(report)
        }
      } catch (error) {
        if (cancelledRef.current) return
        stopTicker()
        console.error('[AnalyzingModal] analysis failed', { error })
        setHasError(true)
      }
    }

    run()
    return () => {
      cancelledRef.current = true
      stopTicker()
    }
  }, [visible, importedRoute, externalJobId, initialError, onComplete])

  const handleCancel = () => {
    cancelledRef.current = true
    stopTicker()
    Taro.removeStorageSync('pendingRoute')
    clearPendingImportedRoute()
    onCancel()
  }

  if (!visible) return null

  return (
    <View className={styles.overlay} catchMove>
      <View className={styles.scrim} />
      <View className={styles.dialog}>
        <View className={styles.header}>
          <View className={styles.titleRow}>
            <Text className={styles.title}>{hasError ? FIXED_ERROR_TITLE : '分析路线中...'}</Text>
            {!hasError && <Text className={styles.percent}>{progressPercent}%</Text>}
          </View>
          {hasError && <Text className={styles.errorSummary}>{FIXED_ERROR_MESSAGE}</Text>}
        </View>

        {!hasError && (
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
                * 分析时长与文件大小、网络环境有关，请等待。
              </Text>
            </View>
          </>
        )}

        <View className={styles.cancelRow} onClick={handleCancel}>
          <Text className={styles.cancelText}>{hasError ? '关闭' : '取消分析'}</Text>
        </View>
      </View>
    </View>
  )
}

export default AnalyzingModal
