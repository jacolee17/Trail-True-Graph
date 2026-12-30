import React, { useCallback, useEffect, useRef, useState } from 'react'
import { Button, Image, Text, View } from '@tarojs/components'
import Taro, {
  useDidHide,
  useDidShow,
  usePageScroll,
  useReady,
  useRouter,
  useShareAppMessage,
  useShareTimeline
} from '@tarojs/taro'
import classnames from 'classnames'
import ElevationProfileWorkbench from '@/components/ElevationProfileWorkbench'
import { DESKTOP_PRESET_REPORT_ID, getDesktopPresetReport } from '@/data/desktopPresetReport'
import { loadHistoryReportById } from '@/services/historyStorage'
import {
  fetchOpenGeoReportById,
  isOpenGeoBackendAvailable
} from '@/services/openGeoApi'
import { useReportStore } from '@/store/reportStore'
import type { RouteSegment } from '@/types/route'
import styles from './index.module.scss'

const SHARE_BTN_ID = 'report-share-btn'
const SHARE_SHEEN_DELAY_MS = 500
const PAGE_SCROLL_STOP_MS = 140

const getViewportHeightPx = (): number => {
  try {
    const info =
      typeof (Taro as any).getWindowInfo === 'function'
        ? (Taro as any).getWindowInfo()
        : Taro.getSystemInfoSync()
    if (info?.windowHeight && info.windowHeight > 0) {
      return info.windowHeight
    }
  } catch {
    // fallback below
  }
  if (typeof window !== 'undefined' && window.innerHeight > 0) {
    return window.innerHeight
  }
  return 750
}

const WECHAT_SHARE_ICON_URI =
  'data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCIgZmlsbD0ibm9uZSI+PHBhdGggZD0iTTkuNiAzLjVDNS40IDMuNSAyIDYuMzggMiA5Ljk1YzAgMi4wMiAxLjEgMy44MiAyLjgzIDVsLS43MiAyLjI2IDIuNTItMS4yNmMuOTIuMjggMS45Mi40NCAyLjk3LjQ0IDQuMiAwIDcuNi0yLjg4IDcuNi02LjQ0UzEzLjggMy41IDkuNiAzLjVaIiBmaWxsPSIjMjg0ODNkIi8+PGNpcmNsZSBjeD0iNyIgY3k9IjguMyIgcj0iMC45NSIgZmlsbD0iI2U2ZWZlOSIvPjxjaXJjbGUgY3g9IjExLjYiIGN5PSI4LjMiIHI9IjAuOTUiIGZpbGw9IiNlNmVmZTkiLz48cGF0aCBkPSJNMjIuNCAxNC44YzAtMy4yOC0zLjEyLTUuOS02LjktNS45cy02LjkgMi42Mi02LjkgNS45IDMuMTIgNS45IDYuOSA1LjljLjg4IDAgMS43Mi0uMTQgMi41LS40bDIuMjQgMS4xMi0uNjQtMi4wMmMxLjY2LTEuMDggMi44LTIuNzQgMi44LTQuNloiIGZpbGw9IiNlNmVmZTkiLz48cGF0aCBkPSJNMjEuOCAxNC44YzAtMi45LTIuNzgtNS4yNS02LjItNS4yNXMtNi4yIDIuMzUtNi4yIDUuMjUgMi43OCA1LjI1IDYuMiA1LjI1Yy44MSAwIDEuNTgtLjEzIDIuMjktLjM2bDIuMDMgMS4wMS0uNTctMS44MmMxLjQ4LS45NSAyLjQ1LTIuNDIgMi40NS00LjA4WiIgZmlsbD0iIzI4NDgzZCIvPjxjaXJjbGUgY3g9IjEzLjYiIGN5PSIxNC4xIiByPSIwLjg4IiBmaWxsPSIjZTZlZmU5Ii8+PGNpcmNsZSBjeD0iMTcuNiIgY3k9IjE0LjEiIHI9IjAuODgiIGZpbGw9IiNlNmVmZTkiLz48L3N2Zz4='

const ReportPage: React.FC = () => {
  const router = useRouter()
  const report = useReportStore((state) => state.report)
  const setReport = useReportStore((state) => state.setReport)
  const selectedSegmentId = useReportStore((state) => state.selectedSegmentId)
  const focusTarget = useReportStore((state) => state.focusTarget)
  const selectSegment = useReportStore((state) => state.selectSegment)
  const [layoutTick, setLayoutTick] = useState(0)
  const [detailEnterReady, setDetailEnterReady] = useState(false)
  const [shareSheenPhase, setShareSheenPhase] = useState<0 | 1 | 2>(0)

  const pageVisibleRef = useRef(true)
  const isScrollingRef = useRef(false)
  const hasSweptForAppearanceRef = useRef(false)
  const scrollTopRef = useRef(0)
  const windowHeightRef = useRef(getViewportHeightPx())
  const shareBtnDocBoundsRef = useRef<{ top: number; bottom: number } | null>(null)
  const sheenDelayTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const scrollStopTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  const clearSheenDelayTimer = useCallback(() => {
    if (sheenDelayTimerRef.current) {
      clearTimeout(sheenDelayTimerRef.current)
      sheenDelayTimerRef.current = null
    }
  }, [])

  const clearScrollStopTimer = useCallback(() => {
    if (scrollStopTimerRef.current) {
      clearTimeout(scrollStopTimerRef.current)
      scrollStopTimerRef.current = null
    }
  }, [])

  const scheduleShareSheen = useCallback(() => {
    if (
      !pageVisibleRef.current ||
      isScrollingRef.current ||
      hasSweptForAppearanceRef.current ||
      sheenDelayTimerRef.current
    ) {
      return
    }
    sheenDelayTimerRef.current = setTimeout(() => {
      sheenDelayTimerRef.current = null
      if (
        !pageVisibleRef.current ||
        isScrollingRef.current ||
        hasSweptForAppearanceRef.current
      ) {
        return
      }
      hasSweptForAppearanceRef.current = true
      setShareSheenPhase((prev) => (prev === 1 ? 2 : 1))
    }, SHARE_SHEEN_DELAY_MS)
  }, [])

  const checkShareBtnVisibility = useCallback(() => {
    if (!pageVisibleRef.current) return
    const winH = getViewportHeightPx()
    windowHeightRef.current = winH

    const applyRect = (rect?: { top?: number; bottom?: number; height?: number } | null) => {
      if (
        !rect ||
        typeof rect.top !== 'number' ||
        typeof rect.bottom !== 'number' ||
        (rect.height ?? rect.bottom - rect.top) <= 0
      ) {
        return
      }
      const st = scrollTopRef.current
      shareBtnDocBoundsRef.current = {
        top: rect.top + st,
        bottom: rect.bottom + st
      }
      const inViewport = rect.bottom > 4 && rect.top < winH - 4
      if (!inViewport) {
        clearSheenDelayTimer()
        hasSweptForAppearanceRef.current = false
        return
      }
      if (!isScrollingRef.current && !hasSweptForAppearanceRef.current) {
        scheduleShareSheen()
      }
    }

    if (process.env.TARO_ENV === 'h5' && typeof document !== 'undefined') {
      const el = document.getElementById(SHARE_BTN_ID)
      if (el) {
        applyRect(el.getBoundingClientRect())
      }
      return
    }

    Taro.createSelectorQuery()
      .select(`#${SHARE_BTN_ID}`)
      .boundingClientRect()
      .exec((res) => {
        applyRect(res?.[0])
      })
  }, [clearSheenDelayTimer, scheduleShareSheen])

  const handleSelectSegment = useCallback(
    (segment: RouteSegment) => {
      selectSegment(segment.id)
    },
    [selectSegment]
  )

  const incomingReportId = router.params?.reportId
    ? decodeURIComponent(router.params.reportId)
    : ''
  const wantsPresetReport = router.params?.preset === '1'

  useEffect(() => {
    if (wantsPresetReport && !incomingReportId) {
      if (report.id !== DESKTOP_PRESET_REPORT_ID) {
        setReport(getDesktopPresetReport())
        setLayoutTick((tick) => tick + 1)
      }
      return
    }
    if (!incomingReportId || report.id === incomingReportId) return

    const localSaved = loadHistoryReportById(incomingReportId)
    if (localSaved) {
      setReport(localSaved)
      setLayoutTick((tick) => tick + 1)
      return
    }

    if (!isOpenGeoBackendAvailable()) return

    let cancelled = false
    Taro.showLoading({ title: '正在加载报告...' })
    fetchOpenGeoReportById(incomingReportId)
      .then((remoteReport) => {
        if (cancelled) return
        setReport(remoteReport)
        setLayoutTick((tick) => tick + 1)
      })
      .catch(() => {
        if (cancelled) return
        Taro.showToast({
          title: '该报告链接已失效或暂不可用',
          icon: 'none',
          duration: 2000
        })
      })
      .finally(() => {
        Taro.hideLoading()
      })

    return () => {
      cancelled = true
    }
  }, [incomingReportId, report.id, setReport, wantsPresetReport])

  useEffect(() => {
    const fallbackMs = process.env.TARO_ENV === 'h5' ? 32 : 800
    const enterFallbackTimer = setTimeout(() => {
      setDetailEnterReady(true)
    }, fallbackMs)
    return () => {
      clearTimeout(enterFallbackTimer)
      clearSheenDelayTimer()
      clearScrollStopTimer()
    }
  }, [clearScrollStopTimer, clearSheenDelayTimer])

  useShareAppMessage(() => {
    const sharePath =
      report.id === DESKTOP_PRESET_REPORT_ID
        ? '/pages/report/index?preset=1'
        : report.id
          ? `/pages/report/index?reportId=${encodeURIComponent(report.id)}`
          : '/pages/report/index'
    return {
      title: `${report.routeName} · ${report.overallLevel}｜轨迹风险报告`,
      path: sharePath
    }
  })

  useShareTimeline(() => {
    const shareQuery =
      report.id === DESKTOP_PRESET_REPORT_ID
        ? 'preset=1'
        : report.id
          ? `reportId=${encodeURIComponent(report.id)}`
          : ''
    return {
      title: `${report.routeName} · ${report.overallLevel}｜轨迹风险报告`,
      query: shareQuery
    }
  })

  useReady(() => {
    pageVisibleRef.current = true
    setLayoutTick((tick) => tick + 1)
    if (typeof Taro.nextTick === 'function') {
      Taro.nextTick(() => {
        setDetailEnterReady(true)
        checkShareBtnVisibility()
      })
    } else {
      setDetailEnterReady(true)
      checkShareBtnVisibility()
    }
  })

  useDidShow(() => {
    pageVisibleRef.current = true
    setLayoutTick((tick) => tick + 1)
    if (!isScrollingRef.current) {
      if (typeof Taro.nextTick === 'function') {
        Taro.nextTick(checkShareBtnVisibility)
      } else {
        checkShareBtnVisibility()
      }
    }
  })

  useDidHide(() => {
    pageVisibleRef.current = false
    isScrollingRef.current = false
    hasSweptForAppearanceRef.current = false
    clearSheenDelayTimer()
    clearScrollStopTimer()
    setShareSheenPhase(0)
  })

  usePageScroll(({ scrollTop }) => {
    scrollTopRef.current = scrollTop
    isScrollingRef.current = true
    clearSheenDelayTimer()

    const bounds = shareBtnDocBoundsRef.current
    if (bounds) {
      const winH = windowHeightRef.current
      const visibleNow = bounds.bottom > scrollTop + 4 && bounds.top < scrollTop + winH - 4
      if (!visibleNow) {
        hasSweptForAppearanceRef.current = false
      }
    }

    clearScrollStopTimer()
    scrollStopTimerRef.current = setTimeout(() => {
      scrollStopTimerRef.current = null
      isScrollingRef.current = false
      checkShareBtnVisibility()
    }, PAGE_SCROLL_STOP_MS)
  })

  const handleShareClick = () => {
    if (process.env.TARO_ENV !== 'h5' || typeof window === 'undefined') return
    try {
      const shareUrl = new URL(window.location.href)
      if (report.id) {
        shareUrl.searchParams.set('reportId', report.id)
      }
      const link = shareUrl.toString()
      if (navigator.clipboard?.writeText) {
        navigator.clipboard.writeText(link).catch(() => {})
      }
      Taro.showToast({
        title: '已复制报告链接',
        icon: 'none',
        duration: 2000
      })
    } catch {
      // 忽略 H5 剪切板限制
    }
  }

  const activeSegmentId =
    selectedSegmentId ||
    report.viewAZones?.[0]?.id ||
    report.fixedDistanceSegments[0]?.id ||
    report.riskSegments[0]?.id

  const metaParts = [`${report.distanceKm} km`]
  if (report.ascentM !== undefined) {
    metaParts.push(`累计爬升 ${report.ascentM.toLocaleString()} m`)
  }

  return (
    <View className={styles.page}>
      <View className={styles.reportHead}>
        <View className={styles.headCopy}>
          <Text className={styles.routeName}>{report.routeName}</Text>
          <Text className={styles.routeMeta}>{metaParts.join(' · ')}</Text>
        </View>
      </View>

      <View className={styles.conclusionCard}>
        <View className={styles.conclusionHeader}>
          <Text className={classnames(styles.conclusionLevel, styles[report.overallTone])}>
            {report.overallLevel}
          </Text>
          <Button
            id={SHARE_BTN_ID}
            className={styles.shareBtn}
            openType='share'
            onClick={handleShareClick}
          >
            <View className={styles.shareBtnSheenTrack}>
              <View
                className={classnames(
                  styles.shareBtnSheen,
                  shareSheenPhase === 1 && styles.shareBtnSheenRunA,
                  shareSheenPhase === 2 && styles.shareBtnSheenRunB
                )}
              />
            </View>
            <Image
              className={styles.shareBtnIcon}
              src={WECHAT_SHARE_ICON_URI}
              mode='aspectFit'
            />
            <Text className={styles.shareBtnText}>分享给徒友</Text>
          </Button>
        </View>
        <Text className={styles.conclusionText}>{report.conclusion || report.overallLevel}</Text>
      </View>

      <View className={styles.workbenchSection}>
        <ElevationProfileWorkbench
          distanceKm={report.distanceKm}
          segments={report.fixedDistanceSegments}
          viewAZones={report.viewAZones}
          profilePoints={report.profilePoints}
          selectedSegmentId={activeSegmentId}
          focusSegmentId={focusTarget?.segmentId}
          focusKm={focusTarget?.km}
          focusNonce={focusTarget?.nonce ?? 0}
          refreshNonce={layoutTick}
          enterReady={detailEnterReady}
          onSelectSegment={handleSelectSegment}
        />
      </View>

      <View className={styles.footerNotes}>
        <Text className={styles.dataSourceNote}>
          * 路网来自 OpenStreetMap，地形高程结合原轨迹与 Copernicus DEM 核验，历史通行记录来自 OpenStreetMap 公开轨迹库。
        </Text>
        <Text className={styles.disclaimer}>
          * 本报告不能替代当地向导、实时天气、封路公告和个人现场决策。
        </Text>
      </View>
    </View>
  )
}

export default ReportPage
