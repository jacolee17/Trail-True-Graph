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
        <Text className={styles.eyebrow}>TRAIL INTELLIGENCE</Text>
        <Text className={styles.title}>先确认有路，{'\n'}再判断有多难。</Text>
        <Text className={styles.subtitle}>越野路线可信度与风险评估</Text>
      </View>

      <View className={styles.importCard}>
        <View className={styles.fileMark}>
          <Text className={styles.fileMarkText}>GPX</Text>
        </View>
        <Text className={styles.cardTitle}>导入路线文件</Text>
        <Text className={styles.cardDesc}>支持 GPX / KML，真实计算距离、升降、坡度与每 5 km 分段。</Text>
        <Button className={styles.primaryButton} loading={isImporting} onClick={handleImport}>
          {isImporting ? '正在读取' : '选择路线并开始评估'}
        </Button>
      </View>

      <View className={styles.secondaryGrid}>
        <View className={styles.secondaryCard} onClick={handleLiveTrack}>
          <View className={styles.secondaryTop}>
            <Text className={styles.secondaryIcon}>◎</Text>
            <Text className={styles.comingTag}>即将开放</Text>
          </View>
          <Text className={styles.secondaryTitle}>手机实时轨迹</Text>
          <Text className={styles.secondaryDesc}>保留入口，本版不申请定位权限</Text>
        </View>

        <View className={styles.secondaryCard} onClick={handleSample}>
          <View className={styles.secondaryTop}>
            <Text className={styles.secondaryIcon}>⌁</Text>
            <Text className={styles.sampleTag}>示例数据</Text>
          </View>
          <Text className={styles.secondaryTitle}>查看完整报告</Text>
          <Text className={styles.secondaryDesc}>先理解产品如何判断风险</Text>
        </View>
      </View>

      <View className={styles.principle}>
        <Text className={styles.principleLabel}>核心原则</Text>
        <Text className={styles.principleText}>无路且恶劣地形 ＞ 无路 ＞ 有路但很累</Text>
      </View>
    </View>
  )
}

export default IndexPage
