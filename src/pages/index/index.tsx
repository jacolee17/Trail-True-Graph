import React, { useCallback, useEffect, useRef, useState } from 'react'
import { ScrollView, Text, View } from '@tarojs/components'
import Taro, { useDidShow } from '@tarojs/taro'
import AnalyzingModal from '@/components/AnalyzingModal'
import { chooseAndParseRoute, type ImportedRouteFile } from '@/services/routeImport'
import type { RiskReport } from '@/types/route'
import { sampleReport } from '@/data/sampleReport'
import { useReportStore } from '@/store/reportStore'
import styles from './index.module.scss'

const isIndexTabActive = (): boolean => {
  try {
    const pages = Taro.getCurrentPages?.() || []
    const top = pages[pages.length - 1]
    const route = String(top?.route || '').replace(/^\//, '')
    return !route || route === 'pages/index/index'
  } catch {
    return true
  }
}

const syncTabBarVisibility = (visible: boolean, animation: boolean): void => {
  if (!isIndexTabActive()) return
  try {
    const call = visible
      ? Taro.showTabBar({ animation, fail: () => {} })
      : Taro.hideTabBar({ animation, fail: () => {} })
    if (call && typeof (call as Promise<unknown>).catch === 'function') {
      ;(call as Promise<unknown>).catch(() => {})
    }
  } catch {
    // H5 或非 TabBar 环境忽略
  }
}

interface HistoryRouteItem {
  id: string
  date: string
  name: string
  meta: string
  result: string
  tone: 'critical' | 'caution' | 'safe'
}

const HISTORY_ITEMS: HistoryRouteItem[] = [
  {
    id: 'matianling',
    date: '08/16',
    name: '麻田岭—东甸子梁越野A队',
    meta: '47.8 km · 爬升 2,337 m',
    result: '高风险',
    tone: 'critical'
  },
  {
    id: 'east-ridge',
    date: '08/09',
    name: '东脊环线',
    meta: '18.4 km · 爬升 1,120 m',
    result: '中风险',
    tone: 'caution'
  },
  {
    id: 'north-slope',
    date: '07/28',
    name: '北坡营地线',
    meta: '12.8 km · 爬升 760 m',
    result: '低风险',
    tone: 'safe'
  }
]

const IndexPage: React.FC = () => {
  const [isImporting, setIsImporting] = useState(false)
  const [analyzingRoute, setAnalyzingRoute] = useState<ImportedRouteFile | null>(null)
  const [importErrorOpen, setImportErrorOpen] = useState(false)
  const navigatingAwayRef = useRef(false)
  const setReport = useReportStore((state) => state.setReport)

  const isModalOpen = analyzingRoute !== null || importErrorOpen

  useEffect(() => {
    if (isModalOpen) {
      syncTabBarVisibility(false, true)
    } else if (!navigatingAwayRef.current) {
      syncTabBarVisibility(true, true)
    }
    return () => {
      if (!navigatingAwayRef.current) {
        syncTabBarVisibility(true, false)
      }
    }
  }, [isModalOpen])

  useDidShow(() => {
    navigatingAwayRef.current = false
    if (!isModalOpen) {
      syncTabBarVisibility(true, false)
    }
  })

  const handleImport = async (source: 'wechat' | 'file') => {
    if (isImporting || isModalOpen) return
    setIsImporting(true)
    try {
      const imported = await chooseAndParseRoute()
      console.info('[IndexPage] route ready for modal analysis', {
        source,
        fileName: imported.name,
        pointCount: imported.route.points.length
      })
      setImportErrorOpen(false)
      setAnalyzingRoute(imported)
    } catch (error) {
      const message = error instanceof Error ? error.message : '路线导入失败'
      console.error('[IndexPage] import failed', { source, error })
      if (!/cancel|未选择/i.test(message)) {
        setAnalyzingRoute(null)
        setImportErrorOpen(true)
      }
    } finally {
      setIsImporting(false)
    }
  }

  const handleCancelAnalysis = useCallback(() => {
    setAnalyzingRoute(null)
    setImportErrorOpen(false)
  }, [])

  const handleCompleteAnalysis = useCallback(
    async (report: RiskReport) => {
      navigatingAwayRef.current = true
      setReport(report)
      setAnalyzingRoute(null)
      setImportErrorOpen(false)
      await Taro.navigateTo({ url: '/pages/report/index' })
    },
    [setReport]
  )

  const handleOpenHistory = async () => {
    setReport(sampleReport)
    await Taro.navigateTo({ url: '/pages/report/index' })
  }

  const handleViewAllExamples = async () => {
    await Taro.switchTab({ url: '/pages/examples/index' })
  }

  return (
    <View className={styles.pageWrap}>
      <View className={styles.page}>
        <View className={styles.hero}>
          <Text className={styles.title}>
            你的轨迹靠不靠谱？{'\n'}能不能走通？{'\n'}
            {isImporting ? '正在读取轨迹...' : '上传路线开始分析'}
          </Text>
          <View className={styles.subtitleBlock}>
            <Text className={styles.subtitle}>
              用真实等高线、路网、实走记录分析轨迹有没有坑。
            </Text>
            <View className={styles.formatRow}>
              <Text className={styles.formatLabel}>支持</Text>
              <View className={styles.formatTag}>
                <Text className={styles.formatTagText}>.kml</Text>
              </View>
              <Text className={styles.formatLabel}>和</Text>
              <View className={styles.formatTag}>
                <Text className={styles.formatTagText}>.gpx</Text>
              </View>
            </View>
          </View>
        </View>

        <View className={styles.uploadActions}>
          <View
            className={styles.uploadBtnPrimary}
            onClick={() => handleImport('wechat')}
          >
            <View className={styles.uploadBtnCopy}>
              <Text className={styles.uploadBtnTitlePrimary}>从微信聊天记录上传</Text>
            </View>
            <Text className={styles.uploadBtnArrowPrimary}>›</Text>
          </View>

          <View
            className={styles.uploadBtnSecondary}
            onClick={() => handleImport('file')}
          >
            <View className={styles.uploadBtnCopy}>
              <Text className={styles.uploadBtnTitleSecondary}>从手机上传</Text>
            </View>
            <Text className={styles.uploadBtnArrowSecondary}>›</Text>
          </View>
        </View>

        <View className={styles.historySection}>
          <View className={styles.historyHead}>
            <Text className={styles.historyTitle}>历史查询</Text>
            <View className={styles.historyActions}>
              <Text className={styles.historyActionBtn} onClick={handleViewAllExamples}>
                查看全部
              </Text>
            </View>
          </View>

          <ScrollView scrollX className={styles.historyScroll} showScrollbar={false}>
            <View className={styles.historyTrack}>
              {HISTORY_ITEMS.map((item) => (
                <View
                  key={item.id}
                  className={styles.historyCard}
                  onClick={handleOpenHistory}
                >
                  <Text className={styles.historyDate}>{item.date}</Text>
                  <Text className={styles.historyName}>{item.name}</Text>
                  <Text className={styles.historyMeta}>{item.meta}</Text>
                  <View className={`${styles.historyResult} ${styles[`pill_${item.tone}`]}`}>
                    <Text className={styles.historyResultText}>{item.result}</Text>
                  </View>
                </View>
              ))}
            </View>
          </ScrollView>
        </View>
      </View>

      <AnalyzingModal
        visible={isModalOpen}
        importedRoute={analyzingRoute}
        initialError={importErrorOpen}
        onCancel={handleCancelAnalysis}
        onComplete={handleCompleteAnalysis}
      />
    </View>
  )
}

export default IndexPage
