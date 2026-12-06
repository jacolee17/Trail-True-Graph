import React, { useEffect, useRef, useState } from 'react'
import { ScrollView, Text, View } from '@tarojs/components'
import type { HistoryReportEntry, TimelineGroup } from '@/services/historyStorage'
import styles from './index.module.scss'

const EXIT_ANIMATION_MS = 260

interface HistoryTimelineSheetProps {
  visible: boolean
  groups: TimelineGroup[]
  onClose: () => void
  onSelectReport: (entry: HistoryReportEntry) => void
}

const HistoryTimelineSheet: React.FC<HistoryTimelineSheetProps> = ({
  visible,
  groups,
  onClose,
  onSelectReport
}) => {
  const [mounted, setMounted] = useState(visible)
  const [closing, setClosing] = useState(false)
  const closeTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  useEffect(() => {
    if (closeTimerRef.current) {
      clearTimeout(closeTimerRef.current)
      closeTimerRef.current = null
    }

    if (visible) {
      setClosing(false)
      setMounted(true)
    } else if (mounted) {
      setClosing(true)
      closeTimerRef.current = setTimeout(() => {
        setMounted(false)
        setClosing(false)
        closeTimerRef.current = null
      }, EXIT_ANIMATION_MS)
    }

    return () => {
      if (closeTimerRef.current) {
        clearTimeout(closeTimerRef.current)
        closeTimerRef.current = null
      }
    }
  }, [visible, mounted])

  if (!mounted) return null

  return (
    <View
      className={`${styles.overlay} ${closing ? styles.overlayClosing : ''}`}
      catchMove
    >
      <View
        className={`${styles.scrim} ${closing ? styles.scrimClosing : ''}`}
        onClick={closing ? undefined : onClose}
      />

      <View className={`${styles.sheet} ${closing ? styles.sheetClosing : ''}`}>
        <View className={styles.grabBar} />

        <View className={styles.sheetHead}>
          <View className={styles.sheetTitleGroup}>
            <Text className={styles.sheetTitle}>时间线</Text>
          </View>
          <View className={styles.closeBtn} onClick={closing ? undefined : onClose}>
            <Text className={styles.closeBtnText}>×</Text>
          </View>
        </View>

        <ScrollView scrollY showScrollbar={false} className={styles.sheetBody}>
          <View className={styles.groupsWrap}>
            <View className={styles.groupsList}>
              {groups.map((group) => (
                <View key={group.key} className={styles.groupSection}>
                  <View className={styles.groupHead}>
                    <View className={styles.groupTitleWrap}>
                      <View
                        className={`${styles.groupDot} ${
                          group.key === 'today' || group.key === 'this_week'
                            ? styles.groupDotCurrent
                            : styles.groupDotPast
                        }`}
                      />
                      <Text className={styles.groupLabel}>{group.label}</Text>
                    </View>
                    <Text className={styles.groupCount}>{group.items.length} 份</Text>
                  </View>

                  <ScrollView
                    scrollX
                    showScrollbar={false}
                    className={styles.groupScroll}
                  >
                    <View className={styles.groupTrack}>
                      {group.items.map((item) => (
                        <View
                          key={item.id}
                          className={styles.reportCard}
                          onClick={() => onSelectReport(item)}
                        >
                          <Text className={styles.cardDate}>{item.date}</Text>
                          <Text className={styles.cardName}>{item.name}</Text>
                          <Text className={styles.cardMeta}>{item.meta}</Text>
                          <View
                            className={`${styles.cardResult} ${
                              styles[`pill_${item.tone}`] || styles.pill_unknown
                            }`}
                          >
                            <Text className={styles.cardResultText}>{item.result}</Text>
                          </View>
                        </View>
                      ))}
                    </View>
                  </ScrollView>
                </View>
              ))}
            </View>

            <View className={styles.footerHint}>
              <Text className={styles.footerHintText}>仅保留近 3 个月报告</Text>
            </View>
          </View>
        </ScrollView>
      </View>
    </View>
  )
}

export default HistoryTimelineSheet
