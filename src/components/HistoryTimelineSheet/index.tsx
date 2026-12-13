import React, { useCallback, useEffect, useRef, useState } from 'react'
import { ScrollView, Text, View, type ITouchEvent } from '@tarojs/components'
import BounceHorizontalScroll from '@/components/BounceHorizontalScroll'
import { useDelayedCardPress } from '@/hooks/useDelayedCardPress'
import type { HistoryReportEntry, TimelineGroup } from '@/services/historyStorage'
import styles from './index.module.scss'

const ENTER_ANIMATION_MS = 260
const EXIT_ANIMATION_MS = 240
const CARD_DELETE_ANIMATION_MS = 280

interface HistoryTimelineSheetProps {
  visible: boolean
  groups: TimelineGroup[]
  onClose: () => void
  onSelectReport: (entry: HistoryReportEntry) => void
  onDeleteReport?: (entry: HistoryReportEntry) => void
}

const HistoryTimelineSheet: React.FC<HistoryTimelineSheetProps> = ({
  visible,
  groups,
  onClose,
  onSelectReport,
  onDeleteReport
}) => {
  const [mounted, setMounted] = useState(visible)
  const [entering, setEntering] = useState(false)
  const [closing, setClosing] = useState(false)
  const [horizontalDragging, setHorizontalDragging] = useState(false)
  const [isManaging, setIsManaging] = useState(false)
  const [deletingIds, setDeletingIds] = useState<Record<string, true>>({})

  const mountedRef = useRef(visible)
  const closingRef = useRef(false)
  const enterTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const closeTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const clickGuardTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const deleteTimersRef = useRef<Record<string, ReturnType<typeof setTimeout>>>({})
  const pendingDeletesRef = useRef<Record<string, HistoryReportEntry>>({})
  const onDeleteReportRef = useRef(onDeleteReport)
  onDeleteReportRef.current = onDeleteReport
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

  const flushPendingDeletes = useCallback(() => {
    const timers = deleteTimersRef.current
    const pending = pendingDeletesRef.current
    const ids = Object.keys(pending)
    for (const id of Object.keys(timers)) {
      clearTimeout(timers[id])
      delete timers[id]
    }
    if (ids.length === 0) return
    pendingDeletesRef.current = {}
    setDeletingIds({})
    for (const id of ids) {
      const entry = pending[id]
      if (entry) {
        onDeleteReportRef.current?.(entry)
      }
    }
  }, [])

  useEffect(() => {
    return () => {
      clearTimer(enterTimerRef)
      clearTimer(closeTimerRef)
      clearTimer(clickGuardTimerRef)
      flushPendingDeletes()
    }
  }, [flushPendingDeletes])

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
        setIsManaging(false)
        setDeletingIds({})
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
      flushPendingDeletes()
      closingRef.current = true
      setEntering(false)
      setHorizontalDragging(false)
      setIsManaging(false)
      setClosing(true)

      closeTimerRef.current = setTimeout(() => {
        mountedRef.current = false
        closingRef.current = false
        setMounted(false)
        setClosing(false)
        setHorizontalDragging(false)
        setIsManaging(false)
        setDeletingIds({})
        closeTimerRef.current = null
      }, EXIT_ANIMATION_MS)
    }
  }, [cancelCardPress, flushPendingDeletes, visible])

  const triggerClose = useCallback(() => {
    if (closingRef.current) return
    cancelCardPress()
    flushPendingDeletes()
    closingRef.current = true
    clearTimer(enterTimerRef)
    setEntering(false)
    setHorizontalDragging(false)
    setIsManaging(false)
    setClosing(true)
    onClose()
  }, [cancelCardPress, flushPendingDeletes, onClose])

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

  const handleStartManaging = useCallback(
    (event: ITouchEvent) => {
      event?.stopPropagation?.()
      if (closingRef.current) return
      cancelCardPress()
      setIsManaging(true)
    },
    [cancelCardPress]
  )

  const handleFinishManaging = useCallback(
    (event: ITouchEvent) => {
      event?.stopPropagation?.()
      if (closingRef.current) return
      cancelCardPress()
      setIsManaging(false)
    },
    [cancelCardPress]
  )

  const handleDeleteBtnClick = useCallback(
    (event: ITouchEvent, entry: HistoryReportEntry) => {
      if (!isManaging) return
      event?.stopPropagation?.()
      if (closingRef.current || wasDraggingRef.current) return
      if (pendingDeletesRef.current[entry.id]) return

      cancelCardPress()
      pendingDeletesRef.current[entry.id] = entry
      setDeletingIds((prev) => (prev[entry.id] ? prev : { ...prev, [entry.id]: true }))

      deleteTimersRef.current[entry.id] = setTimeout(() => {
        delete deleteTimersRef.current[entry.id]
        const target = pendingDeletesRef.current[entry.id]
        delete pendingDeletesRef.current[entry.id]
        setDeletingIds((prev) => {
          if (!prev[entry.id]) return prev
          const next = { ...prev }
          delete next[entry.id]
          return next
        })
        if (target) {
          onDeleteReportRef.current?.(target)
        }
      }, CARD_DELETE_ANIMATION_MS)
    },
    [cancelCardPress, isManaging]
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
      if (closingRef.current || wasDraggingRef.current || isManaging) return
      if (deletingIds[entry.id]) return
      onSelectReport(entry)
    },
    [deletingIds, isManaging, onSelectReport]
  )

  if (!mounted) return null

  const totalReportCount = groups.reduce((acc, g) => acc + g.items.length, 0)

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
          {isManaging ? (
            <View className={styles.doneBtnWrap} onClick={handleFinishManaging}>
              <View className={styles.doneBtn}>
                <Text className={styles.doneBtnText}>完成</Text>
              </View>
            </View>
          ) : (
            <View className={styles.closeBtn} onClick={handleCloseBtnClick}>
              <Text className={styles.closeBtnText}>×</Text>
            </View>
          )}
        </View>

        <ScrollView
          scrollY={!horizontalDragging}
          showScrollbar={false}
          onScroll={handleBodyScroll}
          className={styles.sheetBody}
        >
          <View className={styles.groupsWrap}>
            <View className={styles.groupsList}>
              {groups.map((group) => {
                const isGroupDeleting =
                  group.items.length > 0 && group.items.every((it) => Boolean(deletingIds[it.id]))
                return (
                  <View
                    key={group.key}
                    className={`${styles.groupSection} ${
                      isGroupDeleting ? styles.groupSectionDeleting : ''
                    }`}
                  >
                    <View className={styles.groupHead}>
                      <View className={styles.groupTitleWrap}>
                        <Text className={styles.groupLabel}>{group.label}</Text>
                      </View>
                    </View>

                    <BounceHorizontalScroll
                      className={styles.groupScroll}
                      trackClassName={styles.groupTrack}
                      showScrollbar={false}
                      measureKey={`${visible ? 1 : 0}-${group.key}-${group.items.map((i) => i.id).join(',')}`}
                      onInteractChange={handleHorizontalInteractChange}
                      onMoveCancel={cancelCardPress}
                    >
                      {group.items.map((item) => {
                        const isDeleting = Boolean(deletingIds[item.id])
                        return (
                          <View
                            key={item.id}
                            className={`${styles.reportCardSlot} ${
                              isDeleting ? styles.reportCardSlotDeleting : ''
                            }`}
                          >
                            <View
                              className={`${styles.reportCard} ${
                                !isManaging && pressedCardId === item.id
                                  ? styles.reportCardPressed
                                  : ''
                              } ${isDeleting ? styles.reportCardDeleting : ''}`}
                              onTouchStart={
                                isManaging ? undefined : () => handleCardPressStart(item.id)
                              }
                              onTouchEnd={isManaging ? undefined : handleCardPressEnd}
                              onTouchCancel={isManaging ? undefined : cancelCardPress}
                              onClick={() => handleSelectReport(item)}
                            >
                              <View
                                className={`${styles.deleteBtn} ${
                                  isManaging && !isDeleting ? styles.deleteBtnVisible : ''
                                }`}
                                onClick={(event) => handleDeleteBtnClick(event, item)}
                              >
                                <View className={styles.deleteBadge}>
                                  <View className={styles.deleteMinus} />
                                </View>
                              </View>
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
                          </View>
                        )
                      })}
                    </BounceHorizontalScroll>
                  </View>
                )
              })}
            </View>

            <View className={styles.footerHint}>
              <Text className={styles.footerHintText}>仅保留近 3 个月报告</Text>
              {!isManaging && totalReportCount > 0 && onDeleteReport && (
                <View className={styles.footerManageGroup}>
                  <Text className={styles.footerDivider}>·</Text>
                  <View className={styles.manageActionBtn} onClick={handleStartManaging}>
                    <Text className={styles.manageActionText}>管理报告</Text>
                  </View>
                </View>
              )}
            </View>
          </View>
        </ScrollView>
      </View>
    </View>
  )
}

export default HistoryTimelineSheet
