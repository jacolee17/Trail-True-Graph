import React, { useState } from 'react'
import { ScrollView, Text, View } from '@tarojs/components'
import Taro from '@tarojs/taro'
import { chooseAndParseRoute } from '@/services/routeImport'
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
  const setReport = useReportStore((state) => state.setReport)

  const handleImport = async (source: 'wechat' | 'file') => {
    if (isImporting) return
    setIsImporting(true)
    try {
      const imported = await chooseAndParseRoute()
      Taro.setStorageSync('pendingRoute', imported)
      console.info('[IndexPage] route ready for analysis', {
        source,
        fileName: imported.name,
        pointCount: imported.route.points.length
      })
      await Taro.navigateTo({ url: '/pages/analyzing/index' })
    } catch (error) {
      const message = error instanceof Error ? error.message : '路线导入失败'
      console.error('[IndexPage] import failed', { source, error })
      Taro.showModal({ title: '无法导入路线', content: message, showCancel: false })
    } finally {
      setIsImporting(false)
    }
  }

  const handleOpenHistory = async () => {
    setReport(sampleReport)
    await Taro.navigateTo({ url: '/pages/report/index' })
  }

  const handleViewAllExamples = async () => {
    await Taro.switchTab({ url: '/pages/examples/index' })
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
  )
}

export default IndexPage
