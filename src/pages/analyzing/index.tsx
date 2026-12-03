import React, { useEffect, useState } from 'react'
import { Text, View } from '@tarojs/components'
import Taro from '@tarojs/taro'
import type { ImportedRouteFile } from '@/services/routeImport'
import { analyzeRoute } from '@/utils/routeAnalyzer'
import { buildImportedReport } from '@/utils/riskEngine'
import { useReportStore } from '@/store/reportStore'
import styles from './index.module.scss'

// 固定步骤文案（与后端阶段进度映射对齐）
const ANALYSIS_STEPS = [
  { label: '解析路线与海拔', percent: 16 },
  { label: '计算坡度与累计升降', percent: 32 },
  { label: '按通行风险切段', percent: 56 },
  { label: '匹配路线证据', percent: 82 },
  { label: '生成风险结论', percent: 100 }
] as const

const wait = (duration: number): Promise<void> =>
  new Promise((resolve) => {
    setTimeout(resolve, duration)
  })

const AnalyzingPage: React.FC = () => {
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
        const imported = Taro.getStorageSync<ImportedRouteFile>('pendingRoute')
        if (!imported?.route?.points?.length) throw new Error('没有待分析的路线，请返回重新选择')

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
  }, [setReport])

  const goBack = () => {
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
              const isDone = index < activeStep || (index === activeStep && progressPercent >= 100)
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
