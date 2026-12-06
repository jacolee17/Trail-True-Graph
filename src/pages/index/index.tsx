import React, { useCallback, useEffect, useState } from 'react'
import { ScrollView, Text, View } from '@tarojs/components'
import Taro, { useDidShow, useRouter } from '@tarojs/taro'
import AnalyzingModal from '@/components/AnalyzingModal'
import {
  canPickLocalOsFileNatively,
  chooseAndParseRoute,
  setPendingImportedRoute,
  type ImportedRouteFile
} from '@/services/routeImport'
import { isWebViewUploadEnabled } from '@/services/openGeoApi'
import { getLocalHistoryReports } from '@/services/reportHistory'
import type { RiskReport } from '@/types/route'
import { sampleReport } from '@/data/sampleReport'
import { useReportStore } from '@/store/reportStore'
import styles from './index.module.scss'

interface HistoryRouteItem {
  id: string
  date: string
  name: string
  meta: string
  result: string
  tone: 'critical' | 'caution' | 'safe'
  report?: RiskReport
}

const DEFAULT_HISTORY_ITEMS: HistoryRouteItem[] = [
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

const formatShortDate = (ts: number): string => {
  const d = new Date(ts || Date.now())
  const mm = String(d.getMonth() + 1).padStart(2, '0')
  const dd = String(d.getDate()).padStart(2, '0')
  return `${mm}/${dd}`
}

const mapToneToHistoryPill = (tone: RiskReport['overallTone']): 'critical' | 'caution' | 'safe' => {
  if (tone === 'critical' || tone === 'uncertain') return 'critical'
  if (tone === 'safe') return 'safe'
  return 'caution'
}

const buildHistoryItems = (): HistoryRouteItem[] => {
  const locals = getLocalHistoryReports().map((rpt): HistoryRouteItem => ({
    id: rpt.id,
    date: formatShortDate(rpt.generatedAt),
    name: rpt.routeName,
    meta: `${rpt.distanceKm.toFixed(1)} km${rpt.ascentM !== undefined ? ` · 爬升 ${Math.round(rpt.ascentM)} m` : ''}`,
    result: rpt.overallScore !== undefined ? `通险 ${rpt.overallScore}` : rpt.overallLevel.slice(0, 6),
    tone: mapToneToHistoryPill(rpt.overallTone),
    report: rpt
  }))
  return [...locals, ...DEFAULT_HISTORY_ITEMS].slice(0, 8)
}

const IndexPage: React.FC = () => {
  const router = useRouter()
  const [isImporting, setIsImporting] = useState(false)
  const [analyzingRoute, setAnalyzingRoute] = useState<ImportedRouteFile | null>(null)
  const [externalJobId, setExternalJobId] = useState<string | null>(null)
  const [importErrorOpen, setImportErrorOpen] = useState(false)
  const [historyItems, setHistoryItems] = useState<HistoryRouteItem[]>(() => buildHistoryItems())
  const setReport = useReportStore((state) => state.setReport)
  const consumePendingOpenReport = useReportStore((state) => state.consumePendingOpenReport)

  const openQueuedReportIfAny = useCallback(() => {
    if (consumePendingOpenReport()) {
      setTimeout(() => {
        Taro.navigateTo({ url: '/pages/report/index' })
      }, 60)
    }
  }, [consumePendingOpenReport])

  useDidShow(() => {
    setHistoryItems(buildHistoryItems())
    openQueuedReportIfAny()
  })

  useEffect(() => {
    openQueuedReportIfAny()
  }, [openQueuedReportIfAny])

  const isModalOpen = analyzingRoute !== null || externalJobId !== null || importErrorOpen

  useEffect(() => {
    const incomingJobId = router.params?.jobId ? decodeURIComponent(router.params.jobId) : ''
    if (incomingJobId) {
      setExternalJobId(incomingJobId)
      setImportErrorOpen(false)
    }
  }, [router.params?.jobId])

  useEffect(() => {
    try {
      if (isModalOpen) {
        Taro.hideTabBar({ animation: true })
      } else {
        Taro.showTabBar({ animation: true })
      }
    } catch {
      // H5 或非 TabBar 环境忽略
    }
    return () => {
      try {
        Taro.showTabBar({ animation: false })
      } catch {
        // ignore
      }
    }
  }, [isModalOpen])

  const handleImport = async (source: 'wechat' | 'file') => {
    if (isImporting || isModalOpen) return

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
    setAnalyzingRoute(null)
    setExternalJobId(null)
    setImportErrorOpen(false)
  }, [])

  const handleCompleteAnalysis = useCallback(
    async (report: RiskReport) => {
      setReport(report)
      setHistoryItems(buildHistoryItems())
      setAnalyzingRoute(null)
      setExternalJobId(null)
      setImportErrorOpen(false)
      await Taro.navigateTo({ url: '/pages/report/index' })
    },
    [setReport]
  )

  const handleOpenHistory = async (item: HistoryRouteItem) => {
    setReport(item.report || sampleReport)
    await Taro.navigateTo({ url: '/pages/report/index' })
  }

  const handleViewAllExamples = async () => {
    await Taro.switchTab({ url: '/pages/examples/index' })
  }

  return (
    <View className={styles.pageWrap}>
      <View className={styles.page}>
        <View className={styles.hero}>
          <Text className={styles.title}>你的轨迹{'\n'}到底有没有坑</Text>
          <Text className={styles.subtitle}>
            上山前先帮你查一遍：哪里真有路、哪里容易走断、哪段最费腿。
          </Text>
        </View>

        <View className={styles.sourceCard}>
          <View className={styles.uploadHead}>
            <Text className={styles.uploadTitle}>
              {isImporting ? '正在读取轨迹...' : '上传路线开始分析'}
            </Text>
            <View className={styles.formatPill}>
              <Text className={styles.formatPillText}>GPX / KML</Text>
            </View>
          </View>

          <View className={styles.uploadActions}>
            <View
              className={styles.uploadBtnPrimary}
              onClick={() => handleImport('wechat')}
            >
              <View className={styles.uploadBtnCopy}>
                <Text className={styles.uploadBtnTitlePrimary}>从微信上传</Text>
                <Text className={styles.uploadBtnDescPrimary}>从微信聊天记录选取轨迹文件</Text>
              </View>
              <Text className={styles.uploadBtnArrowPrimary}>›</Text>
            </View>

            <View
              className={styles.uploadBtnSecondary}
              onClick={() => handleImport('file')}
            >
              <View className={styles.uploadBtnCopy}>
                <Text className={styles.uploadBtnTitleSecondary}>从文件上传</Text>
                <Text className={styles.uploadBtnDescSecondary}>从手机本地文件选取轨迹文件</Text>
              </View>
              <Text className={styles.uploadBtnArrowSecondary}>›</Text>
            </View>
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
              {historyItems.map((item) => (
                <View
                  key={item.id}
                  className={styles.historyCard}
                  onClick={() => handleOpenHistory(item)}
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
        externalJobId={externalJobId}
        initialError={importErrorOpen}
        onCancel={handleCancelAnalysis}
        onComplete={handleCompleteAnalysis}
      />
    </View>
  )
}

export default IndexPage
