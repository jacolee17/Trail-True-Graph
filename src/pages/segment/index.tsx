import React from 'react'
import { Text, View } from '@tarojs/components'
import classnames from 'classnames'
import { useReportStore } from '@/store/reportStore'
import type { EvidenceType } from '@/types/route'
import styles from './index.module.scss'

const evidenceLabels: Record<EvidenceType, string> = {
  direct: '直接证据',
  partial: '部分证据',
  indirect: '间接证据',
  negative: '负证据'
}

const SegmentPage: React.FC = () => {
  const segment = useReportStore((state) => state.getSelectedSegment())
  const report = useReportStore((state) => state.report)
  const profileBars = [28, 35, 46, 62, 78, 66, 88, 72, 52, 38, 24]

  return (
    <View className={styles.page}>
      <View className={styles.hero}>
        <View className={styles.heroTop}>
          <Text className={styles.range}>{segment.label}</Text>
          <Text className={styles.dataTag}>{report.dataStatus === 'sample' ? '示例数据' : '部分评估'}</Text>
        </View>
        <Text className={styles.level}>{segment.road.level}</Text>
        <Text className={styles.conclusion}>{segment.conclusion}</Text>
      </View>

      <View className={styles.profileCard}>
        <View className={styles.cardHeader}>
          <Text className={styles.cardTitle}>海拔剖面</Text>
          <Text className={styles.cardMeta}>示意</Text>
        </View>
        <View className={styles.profile}>
          {profileBars.map((height, index) => (
            <View
              key={`${height}-${index}`}
              className={classnames(styles.profileBar, index >= 6 && styles.profileBarRisk)}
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
