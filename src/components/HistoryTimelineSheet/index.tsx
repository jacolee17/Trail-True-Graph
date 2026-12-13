import React, { useCallback, useEffect, useRef, useState } from 'react'
import {
  ScrollView,
  Text,
  View,
  type BaseEventOrig,
  type ITouchEvent
} from '@tarojs/components'
import BounceHorizontalScroll from '@/components/BounceHorizontalScroll'
import { useDelayedCardPress } from '@/hooks/useDelayedCardPress'
import type { HistoryReportEntry, TimelineGroup } from '@/services/historyStorage'
import styles from './index.module.scss'

const ENTER_ANIMATION_MS = 260
const EXIT_ANIMATION_MS = 240
const CARD_DELETE_ANIMATION_MS = 280
const LAST_CARD_FADE_MS = 160
const ACTION_TOUCH_SLOP_PX = 14
const ACTION_CLICK_DEDUP_MS = 400

type HeaderFooterAction = 'manage' | 'done'
type TouchEventLike = ITouchEvent | BaseEventOrig<unknown>

const getTouchXY = (event: TouchEventLike): { x: number; y: number } | null => {
  const touchEvent = event as ITouchEvent
  const touch = touchEvent?.touches?.[0] || touchEvent?.changedTouches?.[0]
  if (!touch) return null
  const x = typeof touch.clientX === 'number' ? touch.clientX : touch.pageX
  const y = typeof touch.clientY === 'number' ? touch.clientY : touch.pageY
  if (typeof x !== 'number' || typeof y !== 'number') return null
  return { x, y }
}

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
  const [isEmptyingLast, setIsEmptyingLast] = useState(false)
  const [deletingIds, setDeletingIds] = useState<Record<string, true>>({})
  const [lastFadeIds, setLastFadeIds] = useState<Record<string, true>>({})
  const [frozenGroups, setFrozenGroups] = useState<TimelineGroup[] | null>(null)
  const [pressedAction, setPressedAction] = useState<HeaderFooterAction | null>(null)

  const mountedRef = useRef(visible)
  const closingRef = useRef(false)
  const isEmptyingLastRef = useRef(false)
  const enterTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const closeTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const emptyDismissTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const clickGuardTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const deleteTimersRef = useRef<Record<string, ReturnType<typeof setTimeout>>>({})
  const pendingDeletesRef = useRef<Record<string, HistoryReportEntry>>({})
  const latestGroupsRef = useRef<TimelineGroup[]>(groups)
  if (groups.length > 0 && !closingRef.current) {
    latestGroupsRef.current = groups
  }
  const onDeleteReportRef = useRef(onDeleteReport)
  onDeleteReportRef.current = onDeleteReport
  const onCloseRef = useRef(onClose)
  onCloseRef.current = onClose
  const wasDraggingRef = useRef(false)
  const actionTouchRef = useRef<{
    target: HeaderFooterAction
    startX: number
    startY: number
    moved: boolean
  } | null>(null)
  const lastActionTouchTriggerRef = useRef<{
    target: HeaderFooterAction | null
    at: number
  }>({ target: null, at: 0 })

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

  const flushPendingDeletes = useCallback((clearVisualState = true) => {
    clearTimer(emptyDismissTimerRef)
    const timers = deleteTimersRef.current
    const pending = pendingDeletesRef.current
    const ids = Object.keys(pending)
    for (const id of Object.keys(timers)) {
      clearTimeout(timers[id])
      delete timers[id]
    }
    if (ids.length === 0) return
    pendingDeletesRef.current = {}
    if (clearVisualState) {
      setDeletingIds({})
    }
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
      clearTimer(emptyDismissTimerRef)
      clearTimer(clickGuardTimerRef)
      flushPendingDeletes(false)
    }
  }, [flushPendingDeletes])

  useEffect(() => {
    clearTimer(enterTimerRef)
    cancelCardPress()

    if (visible) {
      clearTimer(closeTimerRef)
      clearTimer(emptyDismissTimerRef)
      closingRef.current = false
      isEmptyingLastRef.current = false
      wasDraggingRef.current = false
      actionTouchRef.current = null
      setPressedAction(null)
      setClosing(false)
      setIsEmptyingLast(false)
      setLastFadeIds({})
      setFrozenGroups(null)
      setHorizontalDragging(false)

      if (!mountedRef.current) {
        mountedRef.current = true
        setIsManaging(false)
        setDeletingIds({})
        setLastFadeIds({})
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
      const preserveVisualDuringExit = isEmptyingLastRef.current
      if (!closingRef.current) {
        setFrozenGroups((prev) => prev ?? latestGroupsRef.current)
      }
      flushPendingDeletes(!preserveVisualDuringExit)
      closingRef.current = true
      actionTouchRef.current = null
      setPressedAction(null)
      setEntering(false)
      setHorizontalDragging(false)
      setClosing(true)

      if (!closeTimerRef.current) {
        closeTimerRef.current = setTimeout(() => {
          mountedRef.current = false
          closingRef.current = false
          isEmptyingLastRef.current = false
          setMounted(false)
          setClosing(false)
          setHorizontalDragging(false)
          setIsManaging(false)
          setIsEmptyingLast(false)
          setDeletingIds({})
          setLastFadeIds({})
          setFrozenGroups(null)
          closeTimerRef.current = null
        }, EXIT_ANIMATION_MS)
      }
    }
  }, [cancelCardPress, flushPendingDeletes, visible])

  const triggerClose = useCallback(() => {
    if (closingRef.current) return
    cancelCardPress()
    actionTouchRef.current = null
    setPressedAction(null)
    setFrozenGroups((prev) => prev ?? latestGroupsRef.current)
    flushPendingDeletes(false)
    closingRef.current = true
    clearTimer(enterTimerRef)
    setEntering(false)
    setHorizontalDragging(false)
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
      if (
        lastActionTouchTriggerRef.current.target === 'done' &&
        Date.now() - lastActionTouchTriggerRef.current.at < ACTION_CLICK_DEDUP_MS
      ) {
        return
      }
      triggerClose()
    },
    [triggerClose]
  )

  const activateHeaderFooterAction = useCallback(
    (target: HeaderFooterAction) => {
      if (closingRef.current || isEmptyingLastRef.current) return
      cancelCardPress()
      setIsManaging(target === 'manage')
    },
    [cancelCardPress]
  )

  const handleActionTouchStart = useCallback(
    (target: HeaderFooterAction, event: TouchEventLike) => {
      event?.stopPropagation?.()
      if (closingRef.current || isEmptyingLastRef.current) return
      const pt = getTouchXY(event)
      actionTouchRef.current = {
        target,
        startX: pt?.x ?? 0,
        startY: pt?.y ?? 0,
        moved: false
      }
      setPressedAction(target)
    },
    []
  )

  const handleActionTouchMove = useCallback((event: TouchEventLike) => {
    const gesture = actionTouchRef.current
    if (!gesture || gesture.moved) return
    const pt = getTouchXY(event)
    if (!pt) return
    if (Math.hypot(pt.x - gesture.startX, pt.y - gesture.startY) > ACTION_TOUCH_SLOP_PX) {
      gesture.moved = true
      setPressedAction(null)
    }
  }, [])

  const handleActionTouchCancel = useCallback(() => {
    actionTouchRef.current = null
    setPressedAction(null)
  }, [])

  const handleActionTouchEnd = useCallback(
    (target: HeaderFooterAction, event: TouchEventLike) => {
      event?.stopPropagation?.()
      const gesture = actionTouchRef.current
      actionTouchRef.current = null
      setPressedAction(null)
      if (!gesture || gesture.target !== target || gesture.moved) return
      if (closingRef.current || isEmptyingLastRef.current) return
      lastActionTouchTriggerRef.current = { target, at: Date.now() }
      activateHeaderFooterAction(target)
    },
    [activateHeaderFooterAction]
  )

  const handleStartManaging = useCallback(
    (event: ITouchEvent) => {
      event?.stopPropagation?.()
      if (
        lastActionTouchTriggerRef.current.target === 'manage' &&
        Date.now() - lastActionTouchTriggerRef.current.at < ACTION_CLICK_DEDUP_MS
      ) {
        return
      }
      activateHeaderFooterAction('manage')
    },
    [activateHeaderFooterAction]
  )

  const handleFinishManaging = useCallback(
    (event: ITouchEvent) => {
      event?.stopPropagation?.()
      if (
        lastActionTouchTriggerRef.current.target === 'done' &&
        Date.now() - lastActionTouchTriggerRef.current.at < ACTION_CLICK_DEDUP_MS
      ) {
        return
      }
      activateHeaderFooterAction('done')
    },
    [activateHeaderFooterAction]
  )

  const handleDeleteBtnClick = useCallback(
    (event: ITouchEvent, entry: HistoryReportEntry) => {
      if (!isManaging) return
      event?.stopPropagation?.()
      if (closingRef.current || isEmptyingLastRef.current || wasDraggingRef.current) return
      if (pendingDeletesRef.current[entry.id]) return

      cancelCardPress()
      pendingDeletesRef.current[entry.id] = entry
      setDeletingIds((prev) => (prev[entry.id] ? prev : { ...prev, [entry.id]: true }))

      const activeGroups = latestGroupsRef.current
      const remainingCount = activeGroups.reduce(
        (acc, g) => acc + g.items.filter((it) => !pendingDeletesRef.current[it.id]).length,
        0
      )

      if (remainingCount === 0) {
        isEmptyingLastRef.current = true
        setIsEmptyingLast(true)
        setLastFadeIds((prev) => ({ ...prev, [entry.id]: true }))
        // Cancel any earlier individual delete timers so all pending items commit together smoothly
        for (const id of Object.keys(deleteTimersRef.current)) {
          clearTimeout(deleteTimersRef.current[id])
          delete deleteTimersRef.current[id]
        }
        clearTimer(emptyDismissTimerRef)
        emptyDismissTimerRef.current = setTimeout(() => {
          emptyDismissTimerRef.current = null
          setFrozenGroups(latestGroupsRef.current)
          closingRef.current = true
          clearTimer(enterTimerRef)
          setEntering(false)
          setHorizontalDragging(false)
          setClosing(true)
          flushPendingDeletes(false)
          onCloseRef.current()
        }, LAST_CARD_FADE_MS)
        return
      }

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
    [cancelCardPress, flushPendingDeletes, isManaging]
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

  const displayGroups = frozenGroups ?? groups
  const totalReportCount = displayGroups.reduce((acc, g) => acc + g.items.length, 0)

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
            <View
              className={styles.doneBtnWrap}
              onTouchStart={(event) => handleActionTouchStart('done', event)}
              onTouchMove={handleActionTouchMove}
              onTouchEnd={(event) => handleActionTouchEnd('done', event)}
              onTouchCancel={handleActionTouchCancel}
              onClick={handleFinishManaging}
            >
              <View
                className={`${styles.doneBtn} ${
                  pressedAction === 'done' ? styles.doneBtnPressed : ''
                }`}
                hoverClass={styles.doneBtnPressed}
                hoverStartTime={0}
                hoverStayTime={40}
              >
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
              {displayGroups.map((group) => {
                const allItemsDeleting =
                  group.items.length > 0 && group.items.every((it) => Boolean(deletingIds[it.id]))
                const isGroupCollapsing = allItemsDeleting && !isEmptyingLast
                const isGroupFading = allItemsDeleting && isEmptyingLast
                return (
                  <View
                    key={group.key}
                    className={`${styles.groupSection} ${
                      isGroupCollapsing ? styles.groupSectionDeleting : ''
                    } ${isGroupFading ? styles.groupSectionFading : ''}`}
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
                      measureKey={`${mounted ? 1 : 0}-${group.key}-${group.items.map((i) => i.id).join(',')}`}
                      onInteractChange={handleHorizontalInteractChange}
                      onMoveCancel={cancelCardPress}
                    >
                      {group.items.map((item) => {
                        const isDeleting = Boolean(deletingIds[item.id])
                        const shouldCollapseSlot = isDeleting && !lastFadeIds[item.id]
                        return (
                          <View
                            key={item.id}
                            className={`${styles.reportCardSlot} ${
                              shouldCollapseSlot ? styles.reportCardSlotDeleting : ''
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
                  <View
                    className={`${styles.manageActionBtn} ${
                      pressedAction === 'manage' ? styles.manageActionBtnPressed : ''
                    }`}
                    onTouchStart={(event) => handleActionTouchStart('manage', event)}
                    onTouchMove={handleActionTouchMove}
                    onTouchEnd={(event) => handleActionTouchEnd('manage', event)}
                    onTouchCancel={handleActionTouchCancel}
                    onClick={handleStartManaging}
                  >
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
