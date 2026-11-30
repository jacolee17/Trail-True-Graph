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
    return { items, total: items.length }
  }, [report.fixedDistanceSegments])

  const entryLabel =
    evidenceSummary.total > 0
      ? `已分析 ${evidenceSummary.total} 条轨迹线索`
      : '暂未找到相关线索'

  const metaParts = [`${report.distanceKm} km`]
  if (report.ascentM !== undefined) {
    metaParts.push(`累计爬升 ${report.ascentM.toLocaleString()} m`)
  }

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

      <View className={styles.conclusionCard}>
        <Text className={classnames(styles.conclusionLevel, styles[report.overallTone])}>
          {report.overallLevel}
        </Text>
        <Text className={styles.conclusionText}>{report.conclusion || report.overallLevel}</Text>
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

            <Text className={styles.sheetListLabel}>公开来源与分段证据</Text>
            <ScrollView scrollY className={styles.sheetRecords}>
              {evidenceSummary.items.length > 0 ? (
                evidenceSummary.items.map((item) => {
                  const tagText =
                    item.type === 'direct'
                      ? '有人走通'
                      : item.type === 'partial'
                        ? '仅过局部'
                        : item.type === 'indirect'
                          ? '周边参考'
                          : '中断/无记录'
                  return (
                    <View key={`${item.segmentLabel}-${item.id}`} className={styles.recordRow}>
                      <Text
                        className={classnames(
                          styles.recordTag,
                          item.type === 'negative' && styles.recordTagNeg
                        )}
                      >
                        {tagText}
                      </Text>
                      <View className={styles.recordCopy}>
                        <Text className={styles.recordTitle}>{item.summary}</Text>
                        <Text className={styles.recordMeta}>
                          {item.segmentLabel} · {item.source || '来源未提供'}
                        </Text>
                      </View>
                    </View>
                  )
                })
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
