import React, { useCallback, useEffect, useRef, useState } from 'react'
import { ScrollView, Text, View, type ITouchEvent } from '@tarojs/components'
import BounceHorizontalScroll from '@/components/BounceHorizontalScroll'
import { useDelayedCardPress } from '@/hooks/useDelayedCardPress'
import type { HistoryReportEntry, TimelineGroup } from '@/services/historyStorage'
import styles from './index.module.scss'

const ENTER_ANIMATION_MS = 260
const EXIT_ANIMATION_MS = 240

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
  const [entering, setEntering] = useState(false)
  const [closing, setClosing] = useState(false)
  const [horizontalDragging, setHorizontalDragging] = useState(false)

  const mountedRef = useRef(visible)
  const closingRef = useRef(false)
  const enterTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const closeTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const clickGuardTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const wasDraggingRef = useRef(false)
  const {
    pressedId: pressedCardId,
    handlePressStart: handleCardPressStart,
    handlePressEnd: handleCardPressEnd,
    cancelPress: cancelCardPress
  } = useDelayedCardPress(100)

  const clearTimer = (ref: React.MutableRefObject<ReturnType<typeof setTimeout> | null>) => {
    if (ref.current) {
      clearTimeout(ref.current)
      ref.current = null
    }
  }

  useEffect(() => {
    return () => {
      clearTimer(enterTimerRef)
      clearTimer(closeTimerRef)
      clearTimer(clickGuardTimerRef)
    }
  }, [])

  useEffect(() => {
    clearTimer(closeTimerRef)
    clearTimer(enterTimerRef)
    cancelCardPress()

    if (visible) {
      closingRef.current = false
      wasDraggingRef.current = false
      setClosing(false)
      setHorizontalDragging(false)

      if (!mountedRef.current) {
        mountedRef.current = true
        setMounted(true)
        setEntering(true)
        enterTimerRef.current = setTimeout(() => {
          setEntering(false)
          enterTimerRef.current = null
        }, ENTER_ANIMATION_MS)
      } else {
        setEntering(false)
      }
    } else if (mountedRef.current) {
      closingRef.current = true
      setEntering(false)
      setHorizontalDragging(false)
      setClosing(true)

      closeTimerRef.current = setTimeout(() => {
        mountedRef.current = false
        closingRef.current = false
        setMounted(false)
        setClosing(false)
        setHorizontalDragging(false)
        closeTimerRef.current = null
      }, EXIT_ANIMATION_MS)
    }
  }, [cancelCardPress, visible])

  const triggerClose = useCallback(() => {
    if (closingRef.current) return
    cancelCardPress()
    closingRef.current = true
    clearTimer(enterTimerRef)
    setEntering(false)
    setHorizontalDragging(false)
    setClosing(true)
    onClose()
  }, [cancelCardPress, onClose])

  const armClickGuard = useCallback(() => {
    wasDraggingRef.current = true
    clearTimer(clickGuardTimerRef)
    clickGuardTimerRef.current = setTimeout(() => {
      wasDraggingRef.current = false
      clickGuardTimerRef.current = null
    }, 140)
  }, [])

  const handleBackdropClick = useCallback(() => {
    triggerClose()
  }, [triggerClose])

  const handleSheetClick = useCallback((event: ITouchEvent) => {
    event?.stopPropagation?.()
  }, [])

  const handleCloseBtnClick = useCallback(
    (event: ITouchEvent) => {
      event?.stopPropagation?.()
      triggerClose()
    },
    [triggerClose]
  )

  const handleBodyScroll = useCallback(() => {
    cancelCardPress()
  }, [cancelCardPress])

  const handleHorizontalInteractChange = useCallback(
    (interacting: boolean) => {
      if (interacting) {
        cancelCardPress()
      }
      setHorizontalDragging(interacting)
      if (!interacting) {
        armClickGuard()
      }
    },
    [armClickGuard, cancelCardPress]
  )

  const handleSelectReport = useCallback(
    (entry: HistoryReportEntry) => {
      if (closingRef.current || wasDraggingRef.current) return
      onSelectReport(entry)
    },
    [onSelectReport]
  )

  if (!mounted) return null

  const sheetClassName = [
    styles.sheet,
    entering ? styles.sheetEntering : '',
    closing ? styles.sheetClosing : ''
  ]
    .filter(Boolean)
    .join(' ')

  const scrimClassName = [
    styles.scrim,
    entering ? styles.scrimEntering : '',
    closing ? styles.scrimClosing : ''
  ]
    .filter(Boolean)
    .join(' ')

  return (
    <View
      className={`${styles.overlay} ${closing ? styles.overlayClosing : ''}`}
      catchMove
      onClick={handleBackdropClick}
    >
      <View className={scrimClassName} onClick={handleBackdropClick} />

      <View className={sheetClassName} onClick={handleSheetClick}>
        <View className={styles.sheetHead}>
          <View className={styles.sheetTitleGroup}>
            <Text className={styles.sheetTitle}>时间线</Text>
          </View>
          <View className={styles.closeBtn} onClick={handleCloseBtnClick}>
            <Text className={styles.closeBtnText}>×</Text>
          </View>
        </View>

        <ScrollView
          scrollY={!horizontalDragging}
          showScrollbar={false}
          onScroll={handleBodyScroll}
          className={styles.sheetBody}
        >
          <View className={styles.groupsWrap}>
            <View className={styles.groupsList}>
              {groups.map((group) => (
                <View key={group.key} className={styles.groupSection}>
                  <View className={styles.groupHead}>
                    <View className={styles.groupTitleWrap}>
                      <Text className={styles.groupLabel}>{group.label}</Text>
                    </View>
                  </View>

                  <BounceHorizontalScroll
                    className={styles.groupScroll}
                    trackClassName={styles.groupTrack}
                    showScrollbar={false}
                    measureKey={`${visible ? 1 : 0}-${group.key}-${group.items.length}`}
                    onInteractChange={handleHorizontalInteractChange}
                    onMoveCancel={cancelCardPress}
                  >
                    {group.items.map((item) => (
                      <View
                        key={item.id}
                        className={`${styles.reportCard} ${
                          pressedCardId === item.id ? styles.reportCardPressed : ''
                        }`}
                        onTouchStart={() => handleCardPressStart(item.id)}
                        onTouchEnd={handleCardPressEnd}
                        onTouchCancel={cancelCardPress}
                        onClick={() => handleSelectReport(item)}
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
                  </BounceHorizontalScroll>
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
