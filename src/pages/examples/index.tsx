import React from 'react'
import { Button, Text, View } from '@tarojs/components'
import Taro from '@tarojs/taro'
import { sampleReport } from '@/data/sampleReport'
import { useReportStore } from '@/store/reportStore'
import RiskAxisCard from '@/components/RiskAxisCard'
import styles from './index.module.scss'

const ExamplesPage: React.FC = () => {
  const setReport = useReportStore((state) => state.setReport)

  const openReport = async () => {
    setReport(sampleReport)
    await Taro.navigateTo({ url: '/pages/report/index' })
  }

  return (
    <View className={styles.page}>
      <View className={styles.header}>
        <Text className={styles.kicker}>结构化示例</Text>
        <Text className={styles.title}>先看懂一份{'\n'}可信的风险报告</Text>
        <Text className={styles.subtitle}>示例只用于展示产品能力，不代表真实路线现状。</Text>
      </View>

      <View className={styles.reportCard}>
        <View className={styles.reportTop}>
          <View className={styles.reportIdentity}>
            <Text className={styles.reportName}>{sampleReport.routeName}</Text>
            <Text className={styles.reportMeta}>
              {sampleReport.distanceKm} km · ↑ {sampleReport.ascentM} m · ↓ {sampleReport.descentM} m
            </Text>
          </View>
          <View className={styles.scoreBlock}>
            <Text className={styles.score}>{sampleReport.overallScore}</Text>
            <Text className={styles.scoreUnit}>/10</Text>
          </View>
        </View>

        <View className={styles.axisGrid}>
          <RiskAxisCard title='路况' axis={sampleReport.road} />
          <RiskAxisCard title='地形' axis={sampleReport.terrain} />
          <RiskAxisCard title='体能' axis={sampleReport.fitness} />
        </View>

        <View className={styles.alert}>
          <Text className={styles.alertLabel}>最高优先级</Text>
          <Text className={styles.alertTitle}>20–25 km · 无路且恶劣地形</Text>
          <Text className={styles.alertDesc}>轨迹集中终止、三年无连续通过，同时存在大坡度连续下降。</Text>
        </View>

        <Button className={styles.primaryButton} onClick={openReport}>
          打开完整示例报告
        </Button>
      </View>

      <View className={styles.logicCard}>
        <Text className={styles.logicTitle}>报告回答三个问题</Text>
        <View className={styles.logicRow}>
          <Text className={styles.logicNumber}>01</Text>
          <Text className={styles.logicText}>这条路是否真实存在并能连续走通？</Text>
        </View>
        <View className={styles.logicRow}>
          <Text className={styles.logicNumber}>02</Text>
          <Text className={styles.logicText}>如果有路，危险来自地形还是体能？</Text>
        </View>
        <View className={styles.logicRow}>
          <Text className={styles.logicNumber}>03</Text>
          <Text className={styles.logicText}>每个结论背后有哪些直接与负证据？</Text>
        </View>
      </View>
    </View>
  )
}

export default ExamplesPage
