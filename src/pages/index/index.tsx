import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ScrollView, Text, View } from '@tarojs/components'
import Taro, { useDidShow } from '@tarojs/taro'
import AnalyzingModal from '@/components/AnalyzingModal'
import HistoryTimelineSheet from '@/components/HistoryTimelineSheet'
import { chooseAndParseRoute, type ImportedRouteFile } from '@/services/routeImport'
import {
  groupHistoryByTimeline,
  loadHistoryEntries,
  loadHistoryReportById,
  saveReportToHistory,
  type HistoryReportEntry
} from '@/services/historyStorage'
import type { RiskReport } from '@/types/route'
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

const IndexPage: React.FC = () => {
  const [isImporting, setIsImporting] = useState(false)
  const [analyzingRoute, setAnalyzingRoute] = useState<ImportedRouteFile | null>(null)
  const [importErrorOpen, setImportErrorOpen] = useState(false)
  const [historyItems, setHistoryItems] = useState<HistoryReportEntry[]>(() =>
    loadHistoryEntries()
  )
  const [timelineOpen, setTimelineOpen] = useState(false)
  const navigatingAwayRef = useRef(false)
  const setReport = useReportStore((state) => state.setReport)

  const isAnalyzingModalOpen = analyzingRoute !== null || importErrorOpen
  const shouldHideTabBar = isAnalyzingModalOpen || timelineOpen

  const timelineGroups = useMemo(
    () => groupHistoryByTimeline(historyItems),
    [historyItems]
  )

  useEffect(() => {
    if (shouldHideTabBar) {
      navigatingAwayRef.current = false
      syncTabBarVisibility(false, true)
    } else if (!navigatingAwayRef.current) {
      syncTabBarVisibility(true, true)
    }
    return () => {
      if (!navigatingAwayRef.current) {
        syncTabBarVisibility(true, false)
      }
    }
  }, [shouldHideTabBar])

  useDidShow(() => {
    navigatingAwayRef.current = false
    setHistoryItems(loadHistoryEntries())
    if (!shouldHideTabBar) {
      syncTabBarVisibility(true, false)
    }
  })

  const handleImport = async (source: 'wechat' | 'file') => {
    if (isImporting || isAnalyzingModalOpen) return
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
    navigatingAwayRef.current = false
    setAnalyzingRoute(null)
    setImportErrorOpen(false)
  }, [])

  const handleCompleteAnalysis = useCallback(
    async (report: RiskReport) => {
      navigatingAwayRef.current = true
      const nextHistory = saveReportToHistory(report)
      setHistoryItems(nextHistory)
      setReport(report)
      setAnalyzingRoute(null)
      setImportErrorOpen(false)
      await Taro.navigateTo({ url: '/pages/report/index' })
    },
    [setReport]
  )

  const handleOpenHistory = useCallback(
    async (entry: HistoryReportEntry) => {
      const savedReport = loadHistoryReportById(entry.id)
      if (!savedReport) {
        setHistoryItems(loadHistoryEntries())
        setTimelineOpen(false)
        Taro.showToast({
          title: '该历史报告已过期或不可用',
          icon: 'none',
          duration: 2000
        })
        return
      }
      navigatingAwayRef.current = true
      setTimelineOpen(false)
      setReport(savedReport)
      await Taro.navigateTo({ url: '/pages/report/index' })
    },
    [setReport]
  )

  const handleOpenTimeline = useCallback(() => {
    const freshEntries = loadHistoryEntries()
    setHistoryItems(freshEntries)
    if (freshEntries.length === 0) return
    setTimelineOpen(true)
  }, [])

  const handleCloseTimeline = useCallback(() => {
    setTimelineOpen(false)
  }, [])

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
            className={styles.uploadBtn}
            onClick={() => handleImport('wechat')}
          >
            <View className={styles.uploadBtnCopy}>
              <Text className={styles.uploadBtnTitle}>从微信聊天记录上传</Text>
            </View>
            <Text className={styles.uploadBtnArrow}>›</Text>
          </View>

          <View
            className={styles.uploadBtn}
            onClick={() => handleImport('file')}
          >
            <View className={styles.uploadBtnCopy}>
              <Text className={styles.uploadBtnTitle}>从手机上传</Text>
            </View>
            <Text className={styles.uploadBtnArrow}>›</Text>
          </View>
        </View>

        <View className={styles.historySection}>
          <View className={styles.historyHead}>
            <Text className={styles.historyTitle}>历史查询</Text>
            {historyItems.length > 0 && (
              <View className={styles.historyActions}>
                <Text className={styles.historyActionBtn} onClick={handleOpenTimeline}>
                  时间线
                </Text>
              </View>
            )}
          </View>

          {historyItems.length > 0 ? (
            <ScrollView scrollX className={styles.historyScroll} showScrollbar={false}>
              <View className={styles.historyTrack}>
                {historyItems.map((item) => (
                  <View
                    key={item.id}
                    className={styles.historyCard}
                    onClick={() => handleOpenHistory(item)}
                  >
                    <Text className={styles.historyDate}>{item.date}</Text>
                    <Text className={styles.historyName}>{item.name}</Text>
                    <Text className={styles.historyMeta}>{item.meta}</Text>
                    <View
                      className={`${styles.historyResult} ${
                        styles[`pill_${item.tone}`] || styles.pill_unknown
                      }`}
                    >
                      <Text className={styles.historyResultText}>{item.result}</Text>
                    </View>
                  </View>
                ))}
              </View>
            </ScrollView>
          ) : (
            <View className={styles.historyEmpty}>
              <Text className={styles.historyEmptyText}>三个月内无历史报告</Text>
            </View>
          )}
        </View>
      </View>

      <AnalyzingModal
        visible={isAnalyzingModalOpen}
        importedRoute={analyzingRoute}
        initialError={importErrorOpen}
        onCancel={handleCancelAnalysis}
        onComplete={handleCompleteAnalysis}
      />

      <HistoryTimelineSheet
        visible={timelineOpen}
        groups={timelineGroups}
        onClose={handleCloseTimeline}
        onSelectReport={handleOpenHistory}
      />
    </View>
  )
}

export default IndexPage
