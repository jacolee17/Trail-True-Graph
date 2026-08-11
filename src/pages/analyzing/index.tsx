import React, { useEffect, useState } from 'react'
import { Text, View } from '@tarojs/components'
import Taro from '@tarojs/taro'
import type { ImportedRouteFile } from '@/services/routeImport'
import { analyzeRoute } from '@/utils/routeAnalyzer'
import { buildImportedReport } from '@/utils/riskEngine'
import { useReportStore } from '@/store/reportStore'
import styles from './index.module.scss'

const steps = [
  '解析路线与海拔',
  '计算坡度与累计升降',
  '按每 5 km 切段',
  '匹配路线证据',
  '生成风险结论'
]

const wait = (duration: number): Promise<void> =>
  new Promise((resolve) => {
    setTimeout(resolve, duration)
  })

const AnalyzingPage: React.FC = () => {
  const [activeStep, setActiveStep] = useState(0)
  const [fileSummary, setFileSummary] = useState('正在读取路线')
  const [errorMessage, setErrorMessage] = useState('')
  const setReport = useReportStore((state) => state.setReport)

  useEffect(() => {
    let isCancelled = false

    const run = async () => {
      try {
        const imported = Taro.getStorageSync<ImportedRouteFile>('pendingRoute')
        if (!imported?.route?.points?.length) throw new Error('没有待分析的路线，请返回重新选择')
        setFileSummary(`${imported.name} · ${imported.route.points.length} 个轨迹点`)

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
  }, [setReport])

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
