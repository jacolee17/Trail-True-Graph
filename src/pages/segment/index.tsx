import React from 'react'
import { Text, View } from '@tarojs/components'
import classnames from 'classnames'
import { useReportStore } from '@/store/reportStore'
import type { EvidenceType } from '@/types/route'
import styles from './index.module.scss'

const evidenceLabels: Record<EvidenceType, string> = {
  direct: '有人走通',
  partial: '仅过局部',
  indirect: '周边参考',
  negative: '中断/无记录'
}

const SegmentPage: React.FC = () => {
  const segment = useReportStore((state) => state.getSelectedSegment())
  const report = useReportStore((state) => state.report)

  const segmentPoints = (report.profilePoints || []).filter(
    (pt): pt is { distanceKm: number; elevationM: number } =>
      typeof pt.elevationM === 'number' &&
      Number.isFinite(pt.elevationM) &&
      pt.distanceKm >= segment.startKm - 0.2 &&
      pt.distanceKm <= segment.endKm + 0.2
  )
  const hasRealProfile = segmentPoints.length >= 2
  const minElev = hasRealProfile ? Math.min(...segmentPoints.map((pt) => pt.elevationM)) : 0
  const maxElev = hasRealProfile ? Math.max(...segmentPoints.map((pt) => pt.elevationM)) : 0
  const elevSpan = Math.max(1, maxElev - minElev)
  const barCount = 12
  const profileBars = hasRealProfile
    ? Array.from({ length: barCount }, (_, idx) => {
        const ptIdx = Math.round((idx / (barCount - 1)) * (segmentPoints.length - 1))
        const elev = segmentPoints[ptIdx].elevationM
        return Math.max(14, Math.min(96, Math.round(18 + ((elev - minElev) / elevSpan) * 74)))
      })
    : Array.from({ length: barCount }, () => 30)

  const dataStatusLabel =
    report.dataStatus === 'sample'
      ? '示例数据'
      : report.dataStatus === 'available'
        ? '数据完整'
        : '部分评估'

  return (
    <View className={styles.page}>
      <View className={styles.hero}>
        <View className={styles.heroTop}>
          <Text className={styles.range}>{segment.label}</Text>
          <Text className={styles.dataTag}>{dataStatusLabel}</Text>
        </View>
        <Text className={styles.level}>{segment.road.level}</Text>
        <Text className={styles.conclusion}>{segment.conclusion}</Text>
      </View>

      <View className={styles.profileCard}>
        <View className={styles.cardHeader}>
          <Text className={styles.cardTitle}>本段海拔剖面</Text>
          <Text className={styles.cardMeta}>
            {hasRealProfile ? `${minElev}–${maxElev} m` : '无高程数据'}
          </Text>
        </View>
        <View className={styles.profile}>
          {profileBars.map((height, index) => (
            <View
              key={`${height}-${index}`}
              className={classnames(
                styles.profileBar,
                (segment.road.tone === 'critical' || segment.road.tone === 'uncertain') &&
                  styles.profileBarRisk
              )}
              style={{ height: `${height}%` }}
            />
          ))}
        </View>
        <View className={styles.profileAxis}>
          <Text>{segment.startKm.toFixed(1)} km</Text>
          <Text>{segment.endKm.toFixed(1)} km</Text>
        </View>
      </View>

      <View className={styles.metricGrid}>
        <View className={styles.metricCard}>
          <Text className={styles.metricLabel}>最大坡度</Text>
          <Text className={styles.metricValue}>
            {segment.maxSlopePercent === undefined ? '未知' : `${segment.maxSlopePercent}%`}
          </Text>
        </View>
        <View className={styles.metricCard}>
          <Text className={styles.metricLabel}>路段爬升</Text>
          <Text className={styles.metricValue}>
            {segment.ascentM === undefined ? '未知' : `${segment.ascentM} m`}
          </Text>
        </View>
        <View className={styles.metricCard}>
          <Text className={styles.metricLabel}>连续下降</Text>
          <Text className={styles.metricValue}>
            {segment.continuousDescentM === undefined ? '未知' : `${segment.continuousDescentM} m`}
          </Text>
        </View>
        <View className={styles.metricCard}>
          <Text className={styles.metricLabel}>体能风险</Text>
          <Text className={styles.metricValue}>{segment.fitness.level}</Text>
        </View>
      </View>

      <View className={styles.evidenceCard}>
        <Text className={styles.cardTitle}>证据库</Text>
        {segment.evidence.length > 0 ? (
          segment.evidence.map((item) => (
            <View key={item.id} className={styles.evidenceRow}>
              <Text
                className={classnames(
                  styles.evidenceTag,
                  item.type === 'negative' && styles.negativeTag
                )}
              >
                {evidenceLabels[item.type]}
              </Text>
              <View className={styles.evidenceBody}>
                <Text className={styles.evidenceSummary}>{item.summary}</Text>
                <Text className={styles.evidenceSource}>{item.source ?? '来源未提供'}</Text>
              </View>
            </View>
          ))
        ) : (
          <View className={styles.emptyEvidence}>
            <Text className={styles.emptyTitle}>历史轨迹证据未接入</Text>
            <Text className={styles.emptyText}>不能确认该段是否真实可通，请人工补充近期通过记录。</Text>
          </View>
        )}
      </View>

      <View className={styles.adviceCard}>
        <Text className={styles.adviceLabel}>行动建议</Text>
        <Text className={styles.adviceText}>{segment.advice}</Text>
      </View>

      <Text className={styles.disclaimer}>现场情况变化时，以保守撤退和当地可靠信息为准。</Text>
    </View>
  )
}

export default SegmentPage
