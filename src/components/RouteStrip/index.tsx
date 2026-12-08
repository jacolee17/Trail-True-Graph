import React from 'react'
import { Text, View } from '@tarojs/components'
import classnames from 'classnames'
import BounceHorizontalScroll from '@/components/BounceHorizontalScroll'
import type { RouteSegment } from '@/types/route'
import styles from './index.module.scss'

interface RouteStripProps {
  segments: RouteSegment[]
  onSelect: (segment: RouteSegment) => void
}

const RouteStrip: React.FC<RouteStripProps> = ({ segments, onSelect }) => (
  <BounceHorizontalScroll
    className={styles.scroll}
    trackClassName={styles.track}
    showScrollbar={false}
    measureKey={segments.length}
  >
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
  </BounceHorizontalScroll>
)

export default RouteStrip
