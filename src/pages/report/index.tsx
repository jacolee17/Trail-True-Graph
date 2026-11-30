import React from 'react'
import { Text, View } from '@tarojs/components'
import classnames from 'classnames'
import ElevationProfileWorkbench from '@/components/ElevationProfileWorkbench'
import { useReportStore } from '@/store/reportStore'
import styles from './index.module.scss'

const ReportPage: React.FC = () => {
  const report = useReportStore((state) => state.report)
  const selectedSegmentId = useReportStore((state) => state.selectedSegmentId)
  const selectSegment = useReportStore((state) => state.selectSegment)

  const topRisk = report.riskSegments[0]
  const activeSegmentId =
    selectedSegmentId || topRisk?.id || report.viewAZones?.[0]?.id || report.fixedDistanceSegments[0]?.id

  const metaParts = [`${report.distanceKm} km`]
  if (report.ascentM !== undefined) {
    metaParts.push(`累计爬升 ${report.ascentM.toLocaleString()} m`)
  }
  if (report.eleMaxM !== undefined) {
    metaParts.push(`最高海拔 ${Math.round(report.eleMaxM).toLocaleString()} m`)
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
        <Text className={classnames(styles.conclusionLevel, styles[report.overallTone])}>
          {report.overallLevel}
        </Text>
        <Text className={styles.conclusionText}>{report.conclusion || report.overallLevel}</Text>
      </View>

      {report.hardAlerts && report.hardAlerts.length > 0 && (
        <View className={styles.hardAlertsCard}>
          <Text className={styles.hardAlertsTitle}>独立预警 · 不计入地形/通险分</Text>
          {report.hardAlerts.map((alert, index) => (
            <Text key={index} className={styles.hardAlertItem}>
              {alert}
            </Text>
          ))}
        </View>
      )}

      <View className={styles.workbenchSection}>
        <ElevationProfileWorkbench
          distanceKm={report.distanceKm}
          segments={report.fixedDistanceSegments}
          viewAZones={report.viewAZones}
          profilePoints={report.profilePoints}
          selectedSegmentId={activeSegmentId}
          onSelectSegment={(segment) => selectSegment(segment.id)}
        />
      </View>

      <Text className={styles.disclaimer}>
        本报告不能替代当地向导、实时天气、封路公告和个人现场决策。
      </Text>
    </View>
  )
}

export default ReportPage
