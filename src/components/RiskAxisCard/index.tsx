import React from 'react'
import { Text, View } from '@tarojs/components'
import classnames from 'classnames'
import type { RiskAxis } from '@/types/route'
import styles from './index.module.scss'

interface RiskAxisCardProps {
  title: string
  axis: RiskAxis
}

const RiskAxisCard: React.FC<RiskAxisCardProps> = ({ title, axis }) => {
  const score = axis.score === undefined ? '—' : axis.score.toFixed(1)
  return (
    <View className={classnames(styles.card, styles[axis.tone])}>
      <Text className={styles.title}>{title}</Text>
      <Text className={styles.score}>{score}</Text>
      <Text className={styles.level}>{axis.level}</Text>
    </View>
  )
}

export default RiskAxisCard
