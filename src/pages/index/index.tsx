import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Image, Text, View } from '@tarojs/components'
import Taro, {
  useDidHide,
  useDidShow,
  useRouter,
  useShareAppMessage,
  useShareTimeline,
  useTabItemTap
} from '@tarojs/taro'
import AnalyzingModal from '@/components/AnalyzingModal'
import BounceHorizontalScroll from '@/components/BounceHorizontalScroll'
import HistoryTimelineSheet from '@/components/HistoryTimelineSheet'
import PhoneUploadNoticeModal from '@/components/PhoneUploadNoticeModal'
import { useDelayedCardPress } from '@/hooks/useDelayedCardPress'
import { useTolerantTap } from '@/hooks/useTolerantTap'
import {
  canPickLocalOsFileNatively,
  chooseAndParseRoute,
  consumePendingForwardMaterial,
  importRouteFromLocalFile,
  isSupportedRouteFileName,
  resolveForwardMaterialFileName,
  setPendingImportedRoute,
  subscribeForwardMaterial,
  type ImportedRouteFile
} from '@/services/routeImport'
import {
  deleteHistoryReportById,
  ensureDesktopPresetHistory,
  groupHistoryByTimeline,
  loadHistoryEntries,
  loadHistoryReportById,
  saveReportToHistory,
  type HistoryReportEntry
} from '@/services/historyStorage'
import app2buluIcon from '@/assets/apps/2bulu.png'
import appCorosIcon from '@/assets/apps/coros.png'
import appFooooootIcon from '@/assets/apps/foooooot.png'
import appGarminIcon from '@/assets/apps/garmin.png'
import appStravaIcon from '@/assets/apps/strava.png'
import { isWebViewUploadEnabled } from '@/services/openGeoApi'
import type { RiskReport } from '@/types/route'
import { useReportStore } from '@/store/reportStore'
import styles from './index.module.scss'

const WECHAT_ICON_URI =
  'data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCIgZmlsbD0ibm9uZSI+PHBhdGggZD0iTTkuNiAzLjVDNS40IDMuNSAyIDYuMzggMiA5Ljk1YzAgMi4wMiAxLjEgMy44MiAyLjgzIDVsLS43MiAyLjI2IDIuNTItMS4yNmMuOTIuMjggMS45Mi40NCAyLjk3LjQ0IDQuMiAwIDcuNi0yLjg4IDcuNi02LjQ0UzEzLjggMy41IDkuNiAzLjVaIiBmaWxsPSIjMjg0ODNkIi8+PGNpcmNsZSBjeD0iNyIgY3k9IjguMyIgcj0iMC45NSIgZmlsbD0iI2U2ZWZlOSIvPjxjaXJjbGUgY3g9IjExLjYiIGN5PSI4LjMiIHI9IjAuOTUiIGZpbGw9IiNlNmVmZTkiLz48cGF0aCBkPSJNMjIuNCAxNC44YzAtMy4yOC0zLjEyLTUuOS02LjktNS45cy02LjkgMi42Mi02LjkgNS45IDMuMTIgNS45IDYuOSA1LjljLjg4IDAgMS43Mi0uMTQgMi41LS40bDIuMjQgMS4xMi0uNjQtMi4wMmMxLjY2LTEuMDggMi44LTIuNzQgMi44LTQuNloiIGZpbGw9IiNlNmVmZTkiLz48cGF0aCBkPSJNMjEuOCAxNC44YzAtMi45LTIuNzgtNS4yNS02LjItNS4yNXMtNi4yIDIuMzUtNi4yIDUuMjUgMi43OCA1LjI1IDYuMiA1LjI1Yy44MSAwIDEuNTgtLjEzIDIuMjktLjM2bDIuMDMgMS4wMS0uNTctMS44MmMxLjQ4LS45NSAyLjQ1LTIuNDIgMi40NS00LjA4WiIgZmlsbD0iIzI4NDgzZCIvPjxjaXJjbGUgY3g9IjEzLjYiIGN5PSIxNC4xIiByPSIwLjg4IiBmaWxsPSIjZTZlZmU5Ii8+PGNpcmNsZSBjeD0iMTcuNiIgY3k9IjE0LjEiIHI9IjAuODgiIGZpbGw9IiNlNmVmZTkiLz48L3N2Zz4='

const HELP_CIRCLE_ICON_URI =
  'data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCIgZmlsbD0ibm9uZSIgc3Ryb2tlPSIjMjg0ODNkIiBzdHJva2Utd2lkdGg9IjEuOSIgc3Ryb2tlLWxpbmVjYXA9InJvdW5kIiBzdHJva2UtbGluZWpvaW49InJvdW5kIj48Y2lyY2xlIGN4PSIxMiIgY3k9IjEyIiByPSI5LjIiLz48cGF0aCBkPSJNOS40IDkuM2EyLjY1IDIuNjUgMCAwIDEgNS4xNS44NWMwIDEuNy0yLjU1IDIuMTUtMi41NSAzLjY1Ii8+PGNpcmNsZSBjeD0iMTIiIGN5PSIxNy4xIiByPSIwLjg1IiBmaWxsPSIjMjg0ODNkIiBzdHJva2U9Im5vbmUiLz48L3N2Zz4='

const IMPORT_APP_ICONS = [
  { id: '2bulu', src: app2buluIcon },
  { id: 'coros', src: appCorosIcon },
  { id: 'garmin', src: appGarminIcon },
  { id: 'foooooot', src: appFooooootIcon },
  { id: 'strava', src: appStravaIcon }
] as const

const APP_CAROUSEL_INTERVAL_MS = 2200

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
  items
    .map((item) => `${item.id}:${item.generatedAt}:${item.date}:${item.result}:${item.trackMd5 || ''}`)
    .join('|')

const IndexPage: React.FC = () => {
  const router = useRouter()
  const [isImporting, setIsImporting] = useState(false)
  const [analyzingRoute, setAnalyzingRoute] = useState<ImportedRouteFile | null>(null)
  const [externalJobId, setExternalJobId] = useState<string | null>(null)
  const [importErrorOpen, setImportErrorOpen] = useState(false)
  const [phoneUploadNoticeOpen, setPhoneUploadNoticeOpen] = useState(false)
  const [historyItems, setHistoryItems] = useState<HistoryReportEntry[]>(() =>
    ensureDesktopPresetHistory()
  )
  const [timelineOpen, setTimelineOpen] = useState(false)
  const [isRedirectingReport, setIsRedirectingReport] = useState(false)
  const [isPageVisible, setIsPageVisible] = useState(true)
  const [appCarouselTick, setAppCarouselTick] = useState(0)
  const navigatingAwayRef = useRef(false)
  const historySigRef = useRef<string>(getHistorySignature(historyItems))
  const wasTabBarHiddenRef = useRef(false)
  const lastImportSourceRef = useRef<'wechat' | 'file'>('wechat')
  const isImportingForwardRef = useRef(false)
  const setReport = useReportStore((state) => state.setReport)
  const consumePendingOpenReport = useReportStore((state) => state.consumePendingOpenReport)
  const {
    pressedId: pressedHistoryId,
    handlePressStart: handleHistoryPressStart,
    handlePressEnd: handleHistoryPressEnd,
    cancelPress: cancelHistoryPress
  } = useDelayedCardPress(100)
  const {
    pressedKey: pressedBtnKey,
    bindTap: bindPageTap,
    resetTap: resetPageTap
  } = useTolerantTap<'upload-wechat' | 'upload-file' | 'timeline'>({ slopPx: 22 })

  const isAnalyzingModalOpen =
    analyzingRoute !== null || externalJobId !== null || importErrorOpen
  const isOverlayModalOpen = isAnalyzingModalOpen || phoneUploadNoticeOpen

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

  const consumeForwardMaterialIfAny = useCallback(async (): Promise<boolean> => {
    if (isImportingForwardRef.current) return false
    const material = consumePendingForwardMaterial()
    if (!material) return false

    const resolvedName = resolveForwardMaterialFileName(material)
    setTimelineOpen(false)
    setPhoneUploadNoticeOpen(false)

    if (!isSupportedRouteFileName(resolvedName)) {
      Taro.showModal({
        title: '暂不支持该文件格式',
        content: `「${resolvedName}」不是 GPX 或 KML 轨迹文件，请在微信聊天中选择 .gpx 或 .kml 轨迹文件打开。`,
        showCancel: false,
        confirmText: '知道了'
      })
      return true
    }

    isImportingForwardRef.current = true
    lastImportSourceRef.current = 'wechat'
    setIsImporting(true)
    try {
      const imported = await importRouteFromLocalFile(
        material.path,
        resolvedName,
        material.size
      )
      setPendingImportedRoute(imported)
      console.info('[IndexPage] chat forwardMaterial ready for analysis', {
        fileName: imported.name,
        pointCount: imported.route.points.length
      })
      setImportErrorOpen(false)
      setExternalJobId(null)
      setAnalyzingRoute(imported)
    } catch (error) {
      console.error('[IndexPage] chat forwardMaterial import failed', { material, error })
      setAnalyzingRoute(null)
      setExternalJobId(null)
      setImportErrorOpen(true)
    } finally {
      isImportingForwardRef.current = false
      setIsImporting(false)
    }
    return true
  }, [])

  useEffect(() => {
    const incomingJobId = router.params?.jobId ? decodeURIComponent(router.params.jobId) : ''
    if (incomingJobId) {
      setPhoneUploadNoticeOpen(false)
      setExternalJobId(incomingJobId)
      setImportErrorOpen(false)
    }
  }, [router.params?.jobId])

  useEffect(() => {
    openQueuedReportIfAny()
  }, [openQueuedReportIfAny])

  useEffect(() => {
    consumeForwardMaterialIfAny()
    return subscribeForwardMaterial(() => {
      consumeForwardMaterialIfAny()
    })
  }, [consumeForwardMaterialIfAny])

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

  useEffect(() => {
    if (!isPageVisible || isOverlayModalOpen || timelineOpen) return
    const timer = setInterval(() => {
      setAppCarouselTick((tick) => tick + 1)
    }, APP_CAROUSEL_INTERVAL_MS)
    return () => clearInterval(timer)
  }, [isPageVisible, isOverlayModalOpen, timelineOpen])

  useDidShow(() => {
    setIsPageVisible(true)
    navigatingAwayRef.current = false
    const fresh = ensureDesktopPresetHistory()
    const nextSig = getHistorySignature(fresh)
    if (nextSig !== historySigRef.current) {
      historySigRef.current = nextSig
      setHistoryItems(fresh)
    }
    if (wasTabBarHiddenRef.current && !isAnalyzingModalOpen) {
      wasTabBarHiddenRef.current = false
      syncTabBarVisibility(true, false)
    }
    consumeForwardMaterialIfAny()
    const redirected = openQueuedReportIfAny()
    if (!redirected) {
      setIsRedirectingReport(false)
    }
  })

  useDidHide(() => {
    setIsPageVisible(false)
    cancelHistoryPress()
    resetPageTap()
    setTimelineOpen(false)
    setPhoneUploadNoticeOpen(false)
    setIsRedirectingReport(false)
  })

  useTabItemTap(() => {
    setTimelineOpen(false)
    setPhoneUploadNoticeOpen(false)
  })

  useShareAppMessage(() => ({
    title: '有路么 · 用真实等高线与全网实走记录评估徒步路线风险',
    path: '/pages/index/index'
  }))

  useShareTimeline(() => ({
    title: '有路么 · 用真实等高线与全网实走记录评估徒步路线风险'
  }))

  const handleImport = async (source: 'wechat' | 'file', bypassModalGuard = false) => {
    if (isImporting || (!bypassModalGuard && isOverlayModalOpen)) return
    lastImportSourceRef.current = source

    if (source === 'file' && !canPickLocalOsFileNatively()) {
      if (isWebViewUploadEnabled()) {
        await Taro.navigateTo({ url: '/pages/file-upload/index' })
        return
      }
      setPhoneUploadNoticeOpen(true)
      return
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

  const handleClosePhoneUploadNotice = useCallback(() => {
    navigatingAwayRef.current = false
    setPhoneUploadNoticeOpen(false)
  }, [])

  const handleOpenImportGuide = () => {
    if (isImporting || isOverlayModalOpen) return
    setPhoneUploadNoticeOpen(true)
  }

  const handlePickWechatFromGuide = () => {
    navigatingAwayRef.current = false
    setPhoneUploadNoticeOpen(false)
    handleImport('wechat', true)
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

  const handleHistoryInteractChange = useCallback(
    (interacting: boolean) => {
      if (interacting) {
        cancelHistoryPress()
        historyDragUntilRef.current = Date.now() + 600
      } else {
        historyDragUntilRef.current = Date.now() + 260
      }
    },
    [cancelHistoryPress]
  )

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
    const freshSig = getHistorySignature(freshEntries)
    if (freshSig !== historySigRef.current) {
      historySigRef.current = freshSig
      setHistoryItems(freshEntries)
    }
    if (freshEntries.length === 0) return
    setTimelineOpen(true)
  }, [])

  const handleCloseTimeline = useCallback(() => {
    setTimelineOpen(false)
  }, [])

  const handleDeleteHistoryReport = useCallback((entry: HistoryReportEntry) => {
    const nextHistory = deleteHistoryReportById(entry.id)
    historySigRef.current = getHistorySignature(nextHistory)
    setHistoryItems(nextHistory)
    if (nextHistory.length === 0) {
      setTimelineOpen(false)
    }
  }, [])

  const wechatUploadTapHandlers = bindPageTap('upload-wechat', () => handleImport('wechat'))
  const guideUploadTapHandlers = bindPageTap('upload-file', handleOpenImportGuide)
  const timelineTapHandlers = bindPageTap('timeline', handleOpenTimeline)

  return (
    <View className={styles.pageWrap}>
      <View className={`${styles.page} ${isRedirectingReport ? styles.pageRedirecting : ''}`}>
        <View className={styles.hero}>
          <Text className={styles.title}>
            你的轨迹靠不靠谱？{'\n'}能不能走通？{'\n'}上传路线开始分析
          </Text>
          <View className={styles.subtitleBlock}>
            <Text className={styles.subtitle}>
              用真实等高线、路网、全网实走记录分析轨迹有没有坑。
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
            className={`${styles.uploadBtn} ${
              pressedBtnKey === 'upload-wechat' ? styles.uploadBtnPressed : ''
            }`}
            {...wechatUploadTapHandlers}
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
            className={`${styles.uploadBtn} ${styles.uploadBtnSecondary} ${
              pressedBtnKey === 'upload-file' ? styles.uploadBtnPressed : ''
            }`}
            {...guideUploadTapHandlers}
          >
            <Image
              className={styles.uploadBtnIcon}
              src={HELP_CIRCLE_ICON_URI}
              mode='aspectFit'
            />
            <View className={`${styles.uploadBtnCopy} ${styles.uploadBtnCopySecondary}`}>
              <Text className={styles.uploadBtnTitle}>如何从手表 / 其他 App 导入</Text>
            </View>
            <View className={styles.appCarouselStage}>
              {IMPORT_APP_ICONS.map((app, idx) => {
                const total = IMPORT_APP_ICONS.length
                const activeIdx = appCarouselTick % total
                const backIdx = (activeIdx + total - 1) % total
                const exitIdx = (activeIdx + total - 2) % total
                const hasAnimated = appCarouselTick > 0
                const stateClass =
                  idx === activeIdx
                    ? hasAnimated
                      ? styles.appCarouselEnter
                      : styles.appCarouselFrontStatic
                    : idx === backIdx
                      ? hasAnimated
                        ? styles.appCarouselBack
                        : styles.appCarouselBackStatic
                      : idx === exitIdx
                        ? hasAnimated
                          ? styles.appCarouselExit
                          : styles.appCarouselHiddenStatic
                        : styles.appCarouselHiddenStatic
                return (
                  <View key={app.id} className={`${styles.appCarouselItem} ${stateClass}`}>
                    <Image
                      className={styles.appCarouselImg}
                      src={app.src}
                      mode='aspectFill'
                    />
                  </View>
                )
              })}
            </View>
          </View>
        </View>

        <View className={styles.historySection}>
          <View
            className={`${styles.historyHead} ${
              historyItems.length === 0 ? styles.historyHeadEmpty : ''
            }`}
          >
            <Text className={styles.historyTitle}>历史报告</Text>
            {historyItems.length > 0 && (
              <View
                className={`${styles.historyActions} ${
                  pressedBtnKey === 'timeline' ? styles.historyActionBtnPressed : ''
                }`}
                {...timelineTapHandlers}
              >
                <Text className={styles.historyActionBtn}>查看所有</Text>
              </View>
            )}
          </View>

          {historyItems.length > 0 ? (
            <BounceHorizontalScroll
              className={styles.historyScroll}
              trackClassName={styles.historyTrack}
              showScrollbar={false}
              measureKey={`${historyItems.length}-${historyItems[0]?.id || ''}`}
              onInteractChange={handleHistoryInteractChange}
              onMoveCancel={cancelHistoryPress}
            >
              {historyItems.map((item) => (
                <View
                  key={item.id}
                  className={`${styles.historyCard} ${
                    pressedHistoryId === item.id ? styles.historyCardPressed : ''
                  }`}
                  onTouchStart={() => handleHistoryPressStart(item.id)}
                  onTouchEnd={handleHistoryPressEnd}
                  onTouchCancel={cancelHistoryPress}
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

      <PhoneUploadNoticeModal
        visible={phoneUploadNoticeOpen}
        onClose={handleClosePhoneUploadNotice}
        onPickWechat={handlePickWechatFromGuide}
      />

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
        onDeleteReport={handleDeleteHistoryReport}
      />
    </View>
  )
}

export default IndexPage
