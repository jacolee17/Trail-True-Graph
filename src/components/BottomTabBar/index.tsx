import React from 'react'
import { Image, Text, View } from '@tarojs/components'
import analyzeSelectedIcon from '@/assets/tabbar/analyze-selected.png'
import examplesIcon from '@/assets/tabbar/examples.png'
import styles from './index.module.scss'

interface BottomTabBarProps {
  onSelectAnalyze?: () => void
  onSelectLiveMap: () => void
}

const BottomTabBar: React.FC<BottomTabBarProps> = ({
  onSelectAnalyze,
  onSelectLiveMap
}) => (
  <View className={styles.tabBarWrap}>
    <View className={styles.tabBar}>
      <View className={styles.tabItem} onClick={onSelectAnalyze}>
        <Image
          className={styles.icon}
          src={analyzeSelectedIcon}
          mode='aspectFit'
        />
        <Text className={styles.labelActive}>评估</Text>
      </View>

      <View className={styles.tabItem} onClick={onSelectLiveMap}>
        <Image className={styles.icon} src={examplesIcon} mode='aspectFit' />
        <Text className={styles.label}>实时地图</Text>
      </View>
    </View>
  </View>
)

export default BottomTabBar
