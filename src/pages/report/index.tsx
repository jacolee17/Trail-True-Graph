import React, { useCallback, useEffect, useState } from 'react'
import { Button, Image, Text, View } from '@tarojs/components'
import Taro, {
  useDidShow,
  useReady,
  useRouter,
  useShareAppMessage
} from '@tarojs/taro'
import classnames from 'classnames'
import ElevationProfileWorkbench from '@/components/ElevationProfileWorkbench'
import { loadHistoryReportById } from '@/services/historyStorage'
import {
  fetchOpenGeoReportById,
  isOpenGeoBackendAvailable
} from '@/services/openGeoApi'
import { useReportStore } from '@/store/reportStore'
import type { RouteSegment } from '@/types/route'
import styles from './index.module.scss'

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

  const handleSelectSegment = useCallback(
    (segment: RouteSegment) => {
      selectSegment(segment.id)
    },
    [selectSegment]
  )

  const incomingReportId = router.params?.reportId
    ? decodeURIComponent(router.params.reportId)
    : ''

  useEffect(() => {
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
  }, [incomingReportId, report.id, setReport])

  useShareAppMessage(() => {
    const sharePath = report.id
      ? `/pages/report/index?reportId=${encodeURIComponent(report.id)}`
      : '/pages/report/index'
    return {
      title: `${report.routeName} · ${report.overallLevel}｜轨迹风险报告`,
      path: sharePath
    }
  })

  useReady(() => {
    setLayoutTick((tick) => tick + 1)
  })

  useDidShow(() => {
    setLayoutTick((tick) => tick + 1)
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
            className={styles.shareBtn}
            openType='share'
            onClick={handleShareClick}
          >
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
