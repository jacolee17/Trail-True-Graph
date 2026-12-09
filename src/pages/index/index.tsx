import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Image, Text, View } from '@tarojs/components'
import Taro, { useDidHide, useDidShow, useRouter, useTabItemTap } from '@tarojs/taro'
import AnalyzingModal from '@/components/AnalyzingModal'
import BounceHorizontalScroll from '@/components/BounceHorizontalScroll'
import HistoryTimelineSheet from '@/components/HistoryTimelineSheet'
import {
  canPickLocalOsFileNatively,
  chooseAndParseRoute,
  setPendingImportedRoute,
  type ImportedRouteFile
} from '@/services/routeImport'
import {
  groupHistoryByTimeline,
  loadHistoryEntries,
  loadHistoryReportById,
  saveReportToHistory,
  type HistoryReportEntry
} from '@/services/historyStorage'
import { isWebViewUploadEnabled } from '@/services/openGeoApi'
import type { RiskReport } from '@/types/route'
import { useReportStore } from '@/store/reportStore'
import styles from './index.module.scss'

const WECHAT_ICON_URI =
  'data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCIgZmlsbD0ibm9uZSI+PHBhdGggZD0iTTkuNiAzLjVDNS40IDMuNSAyIDYuMzggMiA5Ljk1YzAgMi4wMiAxLjEgMy44MiAyLjgzIDVsLS43MiAyLjI2IDIuNTItMS4yNmMuOTIuMjggMS45Mi40NCAyLjk3LjQ0IDQuMiAwIDcuNi0yLjg4IDcuNi02LjQ0UzEzLjggMy41IDkuNiAzLjVaIiBmaWxsPSIjMjg0ODNkIi8+PGNpcmNsZSBjeD0iNyIgY3k9IjguMyIgcj0iMC45NSIgZmlsbD0iI2U2ZWZlOSIvPjxjaXJjbGUgY3g9IjExLjYiIGN5PSI4LjMiIHI9IjAuOTUiIGZpbGw9IiNlNmVmZTkiLz48cGF0aCBkPSJNMjIuNCAxNC44YzAtMy4yOC0zLjEyLTUuOS02LjktNS45cy02LjkgMi42Mi02LjkgNS45IDMuMTIgNS45IDYuOSA1LjljLjg4IDAgMS43Mi0uMTQgMi41LS40bDIuMjQgMS4xMi0uNjQtMi4wMmMxLjY2LTEuMDggMi44LTIuNzQgMi44LTQuNloiIGZpbGw9IiNlNmVmZTkiLz48cGF0aCBkPSJNMjEuOCAxNC44YzAtMi45LTIuNzgtNS4yNS02LjItNS4yNXMtNi4yIDIuMzUtNi4yIDUuMjUgMi43OCA1LjI1IDYuMiA1LjI1Yy44MSAwIDEuNTgtLjEzIDIuMjktLjM2bDIuMDMgMS4wMS0uNTctMS44MmMxLjQ4LS45NSAyLjQ1LTIuNDIgMi40NS00LjA4WiIgZmlsbD0iIzI4NDgzZCIvPjxjaXJjbGUgY3g9IjEzLjYiIGN5PSIxNC4xIiByPSIwLjg4IiBmaWxsPSIjZTZlZmU5Ii8+PGNpcmNsZSBjeD0iMTcuNiIgY3k9IjE0LjEiIHI9IjAuODgiIGZpbGw9IiNlNmVmZTkiLz48L3N2Zz4='

const FILE_ICON_URI =
  'data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCIgZmlsbD0ibm9uZSIgc3Ryb2tlPSIjMjg0ODNkIiBzdHJva2Utd2lkdGg9IjEuOSIgc3Ryb2tlLWxpbmVjYXA9InJvdW5kIiBzdHJva2UtbGluZWpvaW49InJvdW5kIj48cGF0aCBkPSJNMTQgMi44SDcuMkEyLjIgMi4yIDAgMCAwIDUgNXYxNGEyLjIgMi4yIDAgMCAwIDIuMiAyLjJoOS42QTIuMiAyLjIgMCAwIDAgMTkgMTlWNy44TDE0IDIuOFoiLz48cGF0aCBkPSJNMTMuOCAyLjhWOGg1LjIiLz48cGF0aCBkPSJNOSAxMi42aDYiLz48cGF0aCBkPSJNOSAxNi4yaDQiLz48L3N2Zz4='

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

const getHistorySignature = (items: HistoryReportEntry[]): string =>
  items.map((item) => `${item.id}:${item.date}:${item.result}`).join('|')

const IndexPage: React.FC = () => {
  const router = useRouter()
  const [isImporting, setIsImporting] = useState(false)
  const [analyzingRoute, setAnalyzingRoute] = useState<ImportedRouteFile | null>(null)
  const [externalJobId, setExternalJobId] = useState<string | null>(null)
  const [importErrorOpen, setImportErrorOpen] = useState(false)
  const [historyItems, setHistoryItems] = useState<HistoryReportEntry[]>(() =>
    loadHistoryEntries()
  )
  const [timelineOpen, setTimelineOpen] = useState(false)
  const [enterPhase, setEnterPhase] = useState<0 | 1 | 2>(0)
  const [isRedirectingReport, setIsRedirectingReport] = useState(false)
  const navigatingAwayRef = useRef(false)
  const historySigRef = useRef<string>(getHistorySignature(historyItems))
  const hasShownOnceRef = useRef(false)
  const wasTabBarHiddenRef = useRef(false)
  const lastImportSourceRef = useRef<'wechat' | 'file'>('wechat')
  const setReport = useReportStore((state) => state.setReport)
  const consumePendingOpenReport = useReportStore((state) => state.consumePendingOpenReport)

  const isAnalyzingModalOpen =
    analyzingRoute !== null || externalJobId !== null || importErrorOpen

  const timelineGroups = useMemo(
    () => groupHistoryByTimeline(historyItems),
    [historyItems]
  )

  const openQueuedReportIfAny = useCallback((): boolean => {
    if (!consumePendingOpenReport()) return false
    navigatingAwayRef.current = true
    setTimelineOpen(false)
    setIsRedirectingReport(true)
    const safetyTimer = setTimeout(() => {
      setIsRedirectingReport(false)
    }, 400)
    setTimeout(() => {
      Taro.navigateTo({
        url: '/pages/report/index',
        fail: () => {
          clearTimeout(safetyTimer)
          setIsRedirectingReport(false)
        }
      })
    }, 24)
    return true
  }, [consumePendingOpenReport])

  useEffect(() => {
    const incomingJobId = router.params?.jobId ? decodeURIComponent(router.params.jobId) : ''
    if (incomingJobId) {
      setExternalJobId(incomingJobId)
      setImportErrorOpen(false)
    }
  }, [router.params?.jobId])

  useEffect(() => {
    openQueuedReportIfAny()
  }, [openQueuedReportIfAny])

  useEffect(() => {
    if (isAnalyzingModalOpen && !wasTabBarHiddenRef.current) {
      navigatingAwayRef.current = false
      wasTabBarHiddenRef.current = true
      syncTabBarVisibility(false, true)
    } else if (!isAnalyzingModalOpen && wasTabBarHiddenRef.current && !navigatingAwayRef.current) {
      wasTabBarHiddenRef.current = false
      syncTabBarVisibility(true, true)
    }
  }, [isAnalyzingModalOpen])

  useDidShow(() => {
    navigatingAwayRef.current = false
    const fresh = loadHistoryEntries()
    const nextSig = getHistorySignature(fresh)
    if (nextSig !== historySigRef.current) {
      historySigRef.current = nextSig
      setHistoryItems(fresh)
    }
    if (wasTabBarHiddenRef.current && !isAnalyzingModalOpen) {
      wasTabBarHiddenRef.current = false
      syncTabBarVisibility(true, false)
    }
    const redirected = openQueuedReportIfAny()
    if (!redirected && hasShownOnceRef.current) {
      setIsRedirectingReport(false)
      setEnterPhase((prev) => (prev === 1 ? 2 : 1))
    }
    hasShownOnceRef.current = true
  })

  useDidHide(() => {
    setTimelineOpen(false)
    setIsRedirectingReport(false)
  })

  useTabItemTap(() => {
    setTimelineOpen(false)
  })

  const handleImport = async (source: 'wechat' | 'file', bypassModalGuard = false) => {
    if (isImporting || (!bypassModalGuard && isAnalyzingModalOpen)) return
    lastImportSourceRef.current = source

    if (source === 'file' && !canPickLocalOsFileNatively()) {
      if (isWebViewUploadEnabled()) {
        await Taro.navigateTo({ url: '/pages/file-upload/index' })
        return
      }
      const res = await Taro.showModal({
        title: '暂未配置系统文件上传服务',
        content:
          '微信小程序需通过已配置的 HTTPS 业务域名桥接拉起手机系统文件选择器。当前可先将轨迹发送到微信「文件传输助手」，再从微信聊天记录选取。',
        confirmText: '从微信选取',
        cancelText: '取消'
      })
      if (!res.confirm) return
    }

    setIsImporting(true)
    try {
      const imported = await chooseAndParseRoute(source)
      setPendingImportedRoute(imported)
      console.info('[IndexPage] route ready for modal analysis', {
        source,
        fileName: imported.name,
        pointCount: imported.route.points.length
      })
      setImportErrorOpen(false)
      setExternalJobId(null)
      setAnalyzingRoute(imported)
    } catch (error) {
      const message = error instanceof Error ? error.message : '路线导入失败'
      console.error('[IndexPage] import failed', { source, error })
      if (!/cancel|未选择/i.test(message)) {
        setAnalyzingRoute(null)
        setExternalJobId(null)
        setImportErrorOpen(true)
      }
    } finally {
      setIsImporting(false)
    }
  }

  const handleCancelAnalysis = useCallback(() => {
    navigatingAwayRef.current = false
    setAnalyzingRoute(null)
    setExternalJobId(null)
    setImportErrorOpen(false)
  }, [])

  const handleRetryImport = () => {
    navigatingAwayRef.current = false
    setAnalyzingRoute(null)
    setExternalJobId(null)
    setImportErrorOpen(false)
    handleImport(lastImportSourceRef.current, true)
  }

  const handleCompleteAnalysis = useCallback(
    async (report: RiskReport) => {
      navigatingAwayRef.current = true
      const nextHistory = saveReportToHistory(report)
      historySigRef.current = getHistorySignature(nextHistory)
      setHistoryItems(nextHistory)
      setReport(report)
      setAnalyzingRoute(null)
      setExternalJobId(null)
      setImportErrorOpen(false)
      await Taro.navigateTo({ url: '/pages/report/index' })
    },
    [setReport]
  )

  const historyDragUntilRef = useRef(0)

  const handleHistoryInteractChange = useCallback((interacting: boolean) => {
    if (interacting) {
      historyDragUntilRef.current = Date.now() + 600
    } else {
      historyDragUntilRef.current = Date.now() + 260
    }
  }, [])

  const handleOpenHistory = useCallback(
    async (entry: HistoryReportEntry) => {
      if (Date.now() < historyDragUntilRef.current) return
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
      <View
        className={`${styles.page} ${
          isRedirectingReport
            ? styles.pageRedirecting
            : enterPhase === 1
              ? styles.pageEnterA
              : enterPhase === 2
                ? styles.pageEnterB
                : ''
        }`}
      >
        <View className={styles.hero}>
          <Text className={styles.title}>
            你的轨迹靠不靠谱？{'\n'}能不能走通？{'\n'}上传路线开始分析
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
            <Image
              className={styles.uploadBtnIcon}
              src={WECHAT_ICON_URI}
              mode='aspectFit'
            />
            <View className={styles.uploadBtnCopy}>
              <Text className={styles.uploadBtnTitle}>从微信聊天记录上传</Text>
            </View>
            <Text className={styles.uploadBtnArrow}>›</Text>
          </View>

          <View
            className={styles.uploadBtn}
            onClick={() => handleImport('file')}
          >
            <Image
              className={styles.uploadBtnIcon}
              src={FILE_ICON_URI}
              mode='aspectFit'
            />
            <View className={styles.uploadBtnCopy}>
              <Text className={styles.uploadBtnTitle}>从手机上传</Text>
            </View>
            <Text className={styles.uploadBtnArrow}>›</Text>
          </View>
        </View>

        <View className={styles.historySection}>
          <View
            className={`${styles.historyHead} ${
              historyItems.length === 0 ? styles.historyHeadEmpty : ''
            }`}
          >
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
            <BounceHorizontalScroll
              className={styles.historyScroll}
              trackClassName={styles.historyTrack}
              showScrollbar={false}
              measureKey={historyItems.length}
              onInteractChange={handleHistoryInteractChange}
            >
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
            </BounceHorizontalScroll>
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
        externalJobId={externalJobId}
        initialError={importErrorOpen}
        onCancel={handleCancelAnalysis}
        onRetryImport={handleRetryImport}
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
