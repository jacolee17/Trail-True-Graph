import React, { useState } from 'react'
import { Text, View } from '@tarojs/components'
import Taro from '@tarojs/taro'
import classnames from 'classnames'
import ElevationProfileWorkbench from '@/components/ElevationProfileWorkbench'
import RiskAxisCard from '@/components/RiskAxisCard'
import RouteStrip from '@/components/RouteStrip'
import { useReportStore } from '@/store/reportStore'
import type { RouteSegment } from '@/types/route'
import styles from './index.module.scss'

type SegmentMode = 'distance' | 'risk'

const ReportPage: React.FC = () => {
  const [segmentMode, setSegmentMode] = useState<SegmentMode>('distance')
  const report = useReportStore((state) => state.report)
  const selectedSegmentId = useReportStore((state) => state.selectedSegmentId)
  const selectSegment = useReportStore((state) => state.selectSegment)
  const segments =
    segmentMode === 'distance' ? report.fixedDistanceSegments : report.riskSegments
  const topRisk = report.riskSegments[0]
  const activeSegmentId = selectedSegmentId || topRisk?.id || report.fixedDistanceSegments[0]?.id

  const openSegment = async (segment: RouteSegment) => {
    selectSegment(segment.id)
    await Taro.navigateTo({ url: '/pages/segment/index' })
  }

  return (
    <View className={styles.page}>
      <View className={styles.summaryCard}>
        <View className={styles.statusRow}>
          <Text
            className={classnames(
              styles.dataTag,
              report.dataStatus === 'sample' && styles.sampleTag,
              report.dataStatus === 'unknown' && styles.unknownTag
            )}
          >
            {report.dataStatus === 'sample'
              ? '示例数据'
              : report.dataStatus === 'unknown'
                ? '部分评估'
                : '数据完整'}
          </Text>
          <Text className={styles.routeMeta}>
            {report.distanceKm} km · {report.pointCount} 点
          </Text>
        </View>

        <Text className={styles.routeName}>{report.routeName}</Text>
        <View className={styles.overallRow}>
          <View className={styles.overallIdentity}>
            <Text className={styles.overallLabel}>综合判断</Text>
            <Text className={styles.overallLevel}>{report.overallLevel}</Text>
          </View>
          <View className={classnames(styles.overallScore, styles[report.overallTone])}>
            <Text className={styles.overallNumber}>
              {report.overallScore === undefined ? '—' : report.overallScore.toFixed(1)}
            </Text>
            <Text className={styles.overallUnit}>/10</Text>
          </View>
        </View>

        <View className={styles.metrics}>
          <View className={styles.metric}>
            <Text className={styles.metricLabel}>累计爬升</Text>
            <Text className={styles.metricValue}>
              {report.ascentM === undefined ? '未知' : `${report.ascentM} m`}
            </Text>
          </View>
          <View className={styles.metric}>
            <Text className={styles.metricLabel}>累计下降</Text>
            <Text className={styles.metricValue}>
              {report.descentM === undefined ? '未知' : `${report.descentM} m`}
            </Text>
          </View>
        </View>
      </View>

      <View className={styles.axisGrid}>
        <RiskAxisCard title='路况' axis={report.road} />
        <RiskAxisCard title='地形' axis={report.terrain} />
        <RiskAxisCard title='体能' axis={report.fitness} />
      </View>

      <ElevationProfileWorkbench
        distanceKm={report.distanceKm}
        segments={report.fixedDistanceSegments}
        profilePoints={report.profilePoints}
        selectedSegmentId={activeSegmentId}
        onSelectSegment={(segment) => selectSegment(segment.id)}
        onOpenSegmentDetail={openSegment}
      />

      {topRisk && (
        <View className={styles.topRisk} onClick={() => openSegment(topRisk)}>
          <View className={styles.sectionHeading}>
            <Text className={styles.sectionEyebrow}>最高优先级</Text>
            <Text className={styles.chevron}>›</Text>
          </View>
          <Text className={styles.topRiskTitle}>
            {topRisk.label} · {topRisk.road.level}
          </Text>
          <Text className={styles.topRiskDesc}>{topRisk.conclusion}</Text>
        </View>
      )}

      <View className={styles.segmentsCard}>
        <View className={styles.segmentTabs}>
          <View
            className={classnames(styles.segmentTab, segmentMode === 'distance' && styles.segmentTabActive)}
            onClick={() => setSegmentMode('distance')}
          >
            <Text>每 5 km</Text>
          </View>
          <View
            className={classnames(styles.segmentTab, segmentMode === 'risk' && styles.segmentTabActive)}
            onClick={() => setSegmentMode('risk')}
          >
            <Text>按风险排序</Text>
          </View>
        </View>
        <RouteStrip segments={segments} onSelect={openSegment} />
      </View>

      <View className={styles.noticeCard}>
        <Text className={styles.noticeTitle}>数据可信边界</Text>
        <Text className={styles.noticeText}>{report.dataNotice}</Text>
      </View>

      <View className={styles.conclusionCard}>
        <Text className={styles.conclusionLabel}>最终结论</Text>
        <Text className={styles.conclusionText}>{report.conclusion}</Text>
      </View>

      <Text className={styles.disclaimer}>
        本报告不能替代当地向导、实时天气、封路公告和个人现场决策。
      </Text>
    </View>
  )
}

export default ReportPage
