import React, { useState } from 'react'
import { ScrollView, Text, View } from '@tarojs/components'
import Taro from '@tarojs/taro'
import { chooseAndParseRoute } from '@/services/routeImport'
import { sampleReport } from '@/data/sampleReport'
import { useReportStore } from '@/store/reportStore'
import styles from './index.module.scss'

const MODEL_OPTIONS = [
  'deepseek-v4.1-flash',
  'deepseek-v4-pro',
  'doubao-seed-2.1-pro',
  'agy-custom',
  'gemini-2.5-flash'
]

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
    id: 'example',
    date: '示例路线',
    name: '麻田岭—东甸子梁越野A队',
    meta: '47.8 km · 爬升 2,337 m',
    result: '网页文本推断已完成',
    tone: 'critical'
  },
  {
    id: 'east-ridge',
    date: '08/09',
    name: '东脊环线',
    meta: '18.4 km · 爬升 1,120 m',
    result: '部分路段待核验',
    tone: 'caution'
  },
  {
    id: 'north-slope',
    date: '07/28',
    name: '北坡营地线',
    meta: '12.8 km · 爬升 760 m',
    result: '有重复通过记录',
    tone: 'safe'
  }
]

const IndexPage: React.FC = () => {
  const [isImporting, setIsImporting] = useState(false)
  const [selectedModel, setSelectedModel] = useState(MODEL_OPTIONS[0])
  const setReport = useReportStore((state) => state.setReport)

  const handleImport = async () => {
    if (isImporting) return
    setIsImporting(true)
    try {
      const imported = await chooseAndParseRoute()
      Taro.setStorageSync('pendingRoute', imported)
      Taro.setStorageSync('selectedModel', selectedModel)
      console.info('[IndexPage] route ready for analysis', {
        fileName: imported.name,
        pointCount: imported.route.points.length,
        model: selectedModel
      })
      await Taro.navigateTo({ url: '/pages/analyzing/index' })
    } catch (error) {
      const message = error instanceof Error ? error.message : '路线导入失败'
      console.error('[IndexPage] import failed', { error })
      Taro.showModal({ title: '无法导入路线', content: message, showCancel: false })
    } finally {
      setIsImporting(false)
    }
  }

  const handleSelectModel = async () => {
    try {
      const res = await Taro.showActionSheet({ itemList: MODEL_OPTIONS })
      const picked = MODEL_OPTIONS[res.tapIndex]
      if (picked) setSelectedModel(picked)
    } catch {
      // 用户取消选择
    }
  }

  const handleOpenHistory = async () => {
    setReport(sampleReport)
    await Taro.navigateTo({ url: '/pages/report/index' })
  }

  const handleViewAllExamples = async () => {
    await Taro.switchTab({ url: '/pages/examples/index' })
  }

  const handleLiveTrack = () => {
    Taro.showToast({ title: '手机实时轨迹即将开放', icon: 'none' })
  }

  return (
    <View className={styles.page}>
      <View className={styles.hero}>
        <Text className={styles.title}>你的轨迹{'\n'}有没有人走过</Text>
        <Text className={styles.subtitle}>
          AI 交叉分析轨迹数据库和等高线，核对分段路况、坡度和轨迹证据
        </Text>
      </View>

      <View className={styles.sourceCard}>
        <View className={styles.uploadZone} onClick={handleImport}>
          <View className={styles.fileRow}>
            <View className={styles.fileIcon}>
              <Text className={styles.fileIconText}>GPX</Text>
              <View className={styles.fileCorner} />
              <View className={styles.fileUploadMark}>
                <Text className={styles.fileUploadArrow}>↑</Text>
              </View>
            </View>

            <View className={styles.fileCopy}>
              <Text className={styles.fileTitle}>
                {isImporting ? '正在读取轨迹...' : '上传路线，开始分析'}
              </Text>
              <Text className={styles.fileMeta}>支持 GPX / KML · 从微信聊天选取</Text>
            </View>
          </View>
        </View>

        <View className={styles.modelControl} onClick={handleSelectModel}>
          <Text className={styles.modelLabel}>使用模型</Text>
          <View className={styles.modelValue}>
            <View className={styles.onlineDot} />
            <Text className={styles.modelName}>{selectedModel}</Text>
            <Text className={styles.modelChevron}>⌄</Text>
          </View>
        </View>
      </View>

      <View className={styles.liveTrackRow} onClick={handleLiveTrack}>
        <View className={styles.liveIcon}>
          <Text className={styles.liveIconText}>◎</Text>
        </View>
        <View className={styles.liveCopy}>
          <Text className={styles.liveTitle}>手机实时轨迹</Text>
          <Text className={styles.liveDesc}>边走边记录，实时评估路线可信度</Text>
        </View>
        <View className={styles.liveStatus}>
          <Text className={styles.liveStatusText}>即将开放</Text>
        </View>
      </View>

      <View className={styles.historySection}>
        <View className={styles.historyHead}>
          <Text className={styles.historyTitle}>历史查询</Text>
          <View className={styles.historyActions}>
            <Text className={styles.historyActionBtn} onClick={handleImport}>
              导入轨迹
            </Text>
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
                <View className={`${styles.historyStripe} ${styles[item.tone]}`} />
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
  )
}

export default IndexPage
