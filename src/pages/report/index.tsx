import React, { useMemo, useState } from 'react'
import { ScrollView, Text, View } from '@tarojs/components'
import classnames from 'classnames'
import ElevationProfileWorkbench from '@/components/ElevationProfileWorkbench'
import { useReportStore } from '@/store/reportStore'
import styles from './index.module.scss'

const ReportPage: React.FC = () => {
  const report = useReportStore((state) => state.report)
  const selectedSegmentId = useReportStore((state) => state.selectedSegmentId)
  const selectSegment = useReportStore((state) => state.selectSegment)
  const [sheetOpen, setSheetOpen] = useState(false)
  const [sheetExpanded, setSheetExpanded] = useState(false)

  const topRisk = report.riskSegments[0]
  const activeSegmentId =
    selectedSegmentId || topRisk?.id || report.fixedDistanceSegments[0]?.id

  const evidenceSummary = useMemo(() => {
    const items = report.fixedDistanceSegments.flatMap((seg) =>
      seg.evidence.map((ev) => ({
        ...ev,
        segmentLabel: seg.label
      }))
    )
    const directCount = items.filter((item) => item.type === 'direct').length
    const partialCount = items.filter(
      (item) => item.type === 'partial' || item.type === 'indirect'
    ).length
    const negativeCount = items.filter((item) => item.type === 'negative').length
    return { items, total: items.length, directCount, partialCount, negativeCount }
  }, [report.fixedDistanceSegments])

  const entryLabel =
    evidenceSummary.total > 0
      ? `已分析 ${evidenceSummary.total} 条轨迹线索`
      : '暂未找到相关线索'

  const metaParts = [`${report.distanceKm} km`]
  if (report.ascentM !== undefined) {
    metaParts.push(`累计爬升 ${report.ascentM.toLocaleString()} m`)
  }

  const isUnknownDecision =
    report.overallTone === 'unknown' || report.dataStatus === 'unknown'
  const isSafeDecision = report.overallTone === 'safe'

  return (
    <View className={styles.page}>
      <View className={styles.reportHead}>
        <View className={styles.headCopy}>
          <View
            className={styles.trackEvidenceEntry}
            onClick={() => {
              setSheetOpen(true)
              setSheetExpanded(false)
            }}
          >
            <Text className={styles.trackEvidenceEntryText}>{entryLabel}</Text>
            <Text className={styles.trackEvidenceArrow}>›</Text>
          </View>
          <Text className={styles.routeName}>{report.routeName}</Text>
          <Text className={styles.routeMeta}>{metaParts.join(' · ')}</Text>
        </View>
      </View>

      <View
        className={classnames(
          styles.decisionPanel,
          isUnknownDecision && styles.decisionUnknown,
          isSafeDecision && styles.decisionSafe
        )}
      >
        <Text className={styles.decisionTitle}>{report.conclusion || report.overallLevel}</Text>
        <Text className={styles.decisionWatermark}>!</Text>
      </View>

      <View className={styles.workbenchSection}>
        <ElevationProfileWorkbench
          distanceKm={report.distanceKm}
          segments={report.fixedDistanceSegments}
          profilePoints={report.profilePoints}
          selectedSegmentId={activeSegmentId}
          onSelectSegment={(segment) => selectSegment(segment.id)}
        />
      </View>

      <Text className={styles.disclaimer}>
        本报告不能替代当地向导、实时天气、封路公告和个人现场决策。
      </Text>

      {sheetOpen && (
        <View className={styles.sheetLayer}>
          <View
            className={styles.sheetScrim}
            onClick={() => {
              setSheetOpen(false)
              setSheetExpanded(false)
            }}
          />
          <View
            className={classnames(
              styles.sheet,
              sheetExpanded && styles.sheetExpanded
            )}
          >
            <View
              className={styles.sheetHandleWrap}
              onClick={() => setSheetExpanded((prev) => !prev)}
            >
              <View className={styles.sheetHandle} />
            </View>
            <View className={styles.sheetHead}>
              <Text className={styles.sheetTitle}>轨迹证据</Text>
              <Text
                className={styles.sheetClose}
                onClick={() => {
                  setSheetOpen(false)
                  setSheetExpanded(false)
                }}
              >
                ×
              </Text>
            </View>

            <View className={styles.sheetStats}>
              <View className={styles.sheetStat}>
                <Text className={styles.sheetStatNum}>{evidenceSummary.directCount} 条</Text>
                <Text className={styles.sheetStatLabel}>直接通过</Text>
              </View>
              <View className={classnames(styles.sheetStat, styles.sheetStatBorder)}>
                <Text className={styles.sheetStatNum}>{evidenceSummary.partialCount} 条</Text>
                <Text className={styles.sheetStatLabel}>待核实线索</Text>
              </View>
              <View className={classnames(styles.sheetStat, styles.sheetStatBorder)}>
                <Text className={styles.sheetStatNum}>{evidenceSummary.negativeCount} 条</Text>
                <Text className={styles.sheetStatLabel}>风险/负证据</Text>
              </View>
            </View>

            <Text className={styles.sheetListLabel}>公开来源与分段证据</Text>
            <ScrollView scrollY className={styles.sheetRecords}>
              {evidenceSummary.items.length > 0 ? (
                evidenceSummary.items.map((item) => (
                  <View key={`${item.segmentLabel}-${item.id}`} className={styles.recordRow}>
                    <Text className={styles.recordIcon}>
                      {item.type === 'negative' ? '×' : item.type === 'direct' ? '✓' : '?'}
                    </Text>
                    <View className={styles.recordCopy}>
                      <Text className={styles.recordTitle}>{item.summary}</Text>
                      <Text className={styles.recordMeta}>
                        {item.segmentLabel} · {item.source || '来源未提供'}
                      </Text>
                    </View>
                  </View>
                ))
              ) : (
                <Text className={styles.sheetEmpty}>
                  暂无已核验公开轨迹记录，几何指标仍可正常查看。
                </Text>
              )}
            </ScrollView>
          </View>
        </View>
      )}
    </View>
  )
}

export default ReportPage
