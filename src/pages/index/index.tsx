import React, { useState } from 'react'
import { Button, Text, View } from '@tarojs/components'
import Taro from '@tarojs/taro'
import { chooseAndParseRoute } from '@/services/routeImport'
import { sampleReport } from '@/data/sampleReport'
import { useReportStore } from '@/store/reportStore'
import styles from './index.module.scss'

const IndexPage: React.FC = () => {
  const [isImporting, setIsImporting] = useState(false)
  const setReport = useReportStore((state) => state.setReport)

  const handleImport = async () => {
    if (isImporting) return
    setIsImporting(true)
    try {
      const imported = await chooseAndParseRoute()
      Taro.setStorageSync('pendingRoute', imported)
      console.info('[IndexPage] route ready for analysis', {
        fileName: imported.name,
        pointCount: imported.route.points.length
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

  const handleSample = async () => {
    setReport(sampleReport)
    await Taro.navigateTo({ url: '/pages/report/index' })
  }

  const handleLiveTrack = () => {
    Taro.showToast({ title: '手机实时轨迹即将开放', icon: 'none' })
  }

  return (
    <View className={styles.page}>
      <View className={styles.hero}>
        <Text className={styles.title}>先确认有路，{'\n'}再判断有多难。</Text>
        <Text className={styles.subtitle}>越野路线可信度与风险评估</Text>
      </View>

      <View className={styles.importCard}>
        <View className={styles.dropZone} onClick={handleImport}>
          <View className={styles.dropHead}>
            <Text className={styles.cardTitle}>导入轨迹文件</Text>
            <View className={styles.formatPill}>
              <Text className={styles.formatPillText}>GPX / KML</Text>
            </View>
          </View>
          <Text className={styles.cardDesc}>
            从微信聊天记录选取文件，自动分段评估路况、坡度与爬升风险。
          </Text>
        </View>

        <Button className={styles.primaryButton} loading={isImporting} onClick={handleImport}>
          {isImporting ? '正在读取轨迹' : '选择路线并开始评估'}
        </Button>
      </View>

      <View className={styles.actionCard}>
        <View className={styles.actionRow} onClick={handleSample}>
          <View className={styles.actionCopy}>
            <Text className={styles.actionTitle}>查看完整示例报告</Text>
            <Text className={styles.actionDesc}>先看一条真实路线如何拆解分段风险</Text>
          </View>
          <Text className={styles.actionLink}>体验 ›</Text>
        </View>

        <View className={styles.actionRowMuted} onClick={handleLiveTrack}>
          <View className={styles.actionCopy}>
            <Text className={styles.actionTitleMuted}>手机实时轨迹</Text>
          </View>
          <Text className={styles.comingTag}>即将开放</Text>
        </View>
      </View>

      <View className={styles.principle}>
        <Text className={styles.principleLabel}>风险判断优先级</Text>
        <View className={styles.priorityChain}>
          <View className={styles.priorityItem}>
            <View className={styles.dotCritical} />
            <Text className={styles.priorityText}>无路且恶劣地形</Text>
          </View>
          <Text className={styles.priorityArrow}>›</Text>
          <View className={styles.priorityItem}>
            <View className={styles.dotHigh} />
            <Text className={styles.priorityText}>无路</Text>
          </View>
          <Text className={styles.priorityArrow}>›</Text>
          <View className={styles.priorityItem}>
            <View className={styles.dotSafe} />
            <Text className={styles.priorityText}>有路但很累</Text>
          </View>
        </View>
      </View>
    </View>
  )
}

export default IndexPage
