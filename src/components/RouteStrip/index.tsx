import React from 'react'
import { ScrollView, Text, View } from '@tarojs/components'
import classnames from 'classnames'
import type { RouteSegment } from '@/types/route'
import styles from './index.module.scss'

interface RouteStripProps {
  segments: RouteSegment[]
  onSelect: (segment: RouteSegment) => void
}

const RouteStrip: React.FC<RouteStripProps> = ({ segments, onSelect }) => (
  <ScrollView className={styles.scroll} scrollX enhanced showScrollbar={false}>
    <View className={styles.track}>
      {segments.map((segment) => (
        <View
          key={segment.id}
          className={classnames(styles.segment, styles[segment.road.tone])}
          onClick={() => onSelect(segment)}
        >
          <Text className={styles.range}>{segment.label}</Text>
          <Text className={styles.level}>{segment.road.level}</Text>
        </View>
      ))}
    </View>
  </ScrollView>
)

export default RouteStrip
