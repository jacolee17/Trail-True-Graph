import React, { useCallback, useEffect, useRef, useState } from 'react'
import { ScrollView, Text, View, type ITouchEvent } from '@tarojs/components'
import BounceHorizontalScroll from '@/components/BounceHorizontalScroll'
import { useDelayedCardPress } from '@/hooks/useDelayedCardPress'
import type { HistoryReportEntry, TimelineGroup } from '@/services/historyStorage'
import styles from './index.module.scss'

const ENTER_ANIMATION_MS = 260
const EXIT_ANIMATION_MS = 240
const DRAG_START_SLOP_PX = 8
const BODY_TOP_TOLERANCE_PX = 4
const DISMISS_DISTANCE_PX = 96
const FLICK_MIN_DISTANCE_PX = 36
const FLICK_VELOCITY_PX_PER_MS = 0.45
const SCRIM_FADE_DISTANCE_PX = 340
const DRAG_RENDER_THROTTLE_MS = 16
const VELOCITY_WINDOW_MS = 120

interface TouchPoint {
  x: number
  y: number
}

interface VelocitySample {
  y: number
  t: number
}

interface DragGestureState {
  mode: 'idle' | 'pending' | 'dragging' | 'rejected'
  fromHeader: boolean
  canDragFromBody: boolean
  startX: number
  startY: number
  dragAnchorY: number
  offsetY: number
  lastRenderTs: number
  lastRenderedOffset: number
  samples: VelocitySample[]
}

const createIdleGesture = (): DragGestureState => ({
  mode: 'idle',
  fromHeader: false,
  canDragFromBody: false,
  startX: 0,
  startY: 0,
  dragAnchorY: 0,
  offsetY: 0,
  lastRenderTs: 0,
  lastRenderedOffset: 0,
  samples: []
})

const getTouchPoint = (event: ITouchEvent): TouchPoint | null => {
  const touch = event?.touches?.[0] || event?.changedTouches?.[0]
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
  const [dragging, setDragging] = useState(false)
  const [horizontalDragging, setHorizontalDragging] = useState(false)
  const [dragOffsetY, setDragOffsetY] = useState(0)

  const mountedRef = useRef(visible)
  const closingRef = useRef(false)
  const enterTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const closeTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const clickGuardTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const scrollTopRef = useRef(0)
  const headerTouchRef = useRef(false)
  const wasDraggingRef = useRef(false)
  const gestureRef = useRef<DragGestureState>(createIdleGesture())
  const scrimTouchRef = useRef<{ x: number; y: number; t: number } | null>(null)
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
      scrollTopRef.current = 0
      headerTouchRef.current = false
      wasDraggingRef.current = false
      gestureRef.current = createIdleGesture()
      scrimTouchRef.current = null

      setClosing(false)
      setDragging(false)
      setHorizontalDragging(false)
      setDragOffsetY(0)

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
      gestureRef.current = createIdleGesture()
      scrimTouchRef.current = null

      setEntering(false)
      setDragging(false)
      setHorizontalDragging(false)
      setClosing(true)

      closeTimerRef.current = setTimeout(() => {
        mountedRef.current = false
        closingRef.current = false
        setMounted(false)
        setClosing(false)
        setDragging(false)
        setHorizontalDragging(false)
        setDragOffsetY(0)
        closeTimerRef.current = null
      }, EXIT_ANIMATION_MS)
    }
  }, [cancelCardPress, visible])

  const triggerClose = useCallback(() => {
    if (closingRef.current) return
    cancelCardPress()
    closingRef.current = true
    clearTimer(enterTimerRef)
    gestureRef.current = createIdleGesture()
    scrimTouchRef.current = null
    setEntering(false)
    setDragging(false)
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

  const handleScrimTouchStart = useCallback((event: ITouchEvent) => {
    if (closingRef.current) return
    const pt = getTouchPoint(event)
    if (!pt) return
    scrimTouchRef.current = { x: pt.x, y: pt.y, t: Date.now() }
  }, [])

  const handleScrimTouchEnd = useCallback(
    (event: ITouchEvent) => {
      const start = scrimTouchRef.current
      scrimTouchRef.current = null
      if (!start || closingRef.current) return
      const pt = getTouchPoint(event)
      if (!pt) return
      const dx = pt.x - start.x
      const dy = pt.y - start.y
      const dist = Math.hypot(dx, dy)
      const elapsed = Date.now() - start.t
      // 放宽底层露出区域的点击容差，并支持在蒙层区域轻下滑直接收起
      if ((dist <= 24 && elapsed <= 550) || (dy >= 20 && dy > Math.abs(dx))) {
        triggerClose()
      }
    },
    [triggerClose]
  )

  const handleScrimTouchCancel = useCallback(() => {
    scrimTouchRef.current = null
  }, [])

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

  const handleHeaderTouchStart = useCallback(() => {
    headerTouchRef.current = true
  }, [])

  const handleSheetTouchStart = useCallback((event: ITouchEvent) => {
    if (closingRef.current) {
      headerTouchRef.current = false
      return
    }
    const fromHeader = headerTouchRef.current
    headerTouchRef.current = false

    const pt = getTouchPoint(event)
    if (!pt) return

    if (entering) {
      clearTimer(enterTimerRef)
      setEntering(false)
    }

    const now = Date.now()
    gestureRef.current = {
      mode: 'pending',
      fromHeader,
      canDragFromBody: fromHeader || scrollTopRef.current <= BODY_TOP_TOLERANCE_PX,
      startX: pt.x,
      startY: pt.y,
      dragAnchorY: pt.y,
      offsetY: 0,
      lastRenderTs: 0,
      lastRenderedOffset: 0,
      samples: [{ y: pt.y, t: now }]
    }
  }, [entering])

  const handleSheetTouchMove = useCallback((event: ITouchEvent) => {
    const g = gestureRef.current
    if (closingRef.current || g.mode === 'idle' || g.mode === 'rejected') return

    const pt = getTouchPoint(event)
    if (!pt) return

    const dx = pt.x - g.startX
    const dy = pt.y - g.startY

    if (g.mode === 'pending') {
      if (!g.canDragFromBody) {
        g.mode = 'rejected'
        return
      }
      if (Math.abs(dx) < DRAG_START_SLOP_PX && Math.abs(dy) < DRAG_START_SLOP_PX) {
        return
      }
      if (
        dy <= 0 ||
        Math.abs(dx) * 1.1 >= dy ||
        (!g.fromHeader && scrollTopRef.current > BODY_TOP_TOLERANCE_PX)
      ) {
        g.mode = 'rejected'
        return
      }
      g.mode = 'dragging'
      cancelCardPress()
      g.dragAnchorY = pt.y
      g.offsetY = 0
      g.lastRenderedOffset = 0
      g.lastRenderTs = Date.now()
      g.samples = [{ y: pt.y, t: g.lastRenderTs }]
      setDragging(true)
    }

    if (g.mode !== 'dragging') return

    event?.stopPropagation?.()
    const now = Date.now()
    const nextOffset = Math.max(0, Math.round(pt.y - g.dragAnchorY))
    g.offsetY = nextOffset
    g.samples.push({ y: pt.y, t: now })
    const cutoff = now - VELOCITY_WINDOW_MS
    while (g.samples.length > 2 && g.samples[0].t < cutoff) {
      g.samples.shift()
    }

    if (
      now - g.lastRenderTs >= DRAG_RENDER_THROTTLE_MS &&
      Math.abs(nextOffset - g.lastRenderedOffset) >= 2
    ) {
      g.lastRenderTs = now
      g.lastRenderedOffset = nextOffset
      setDragOffsetY(nextOffset)
    }
  }, [cancelCardPress])

  const finishSheetDrag = useCallback(
    (event: ITouchEvent, cancelled: boolean) => {
      const g = gestureRef.current
      gestureRef.current = createIdleGesture()
      if (g.mode !== 'dragging') return

      armClickGuard()

      if (cancelled || closingRef.current) {
        setDragging(false)
        setDragOffsetY(0)
        return
      }

      const endPt = getTouchPoint(event)
      const now = Date.now()
      const finalOffset = endPt
        ? Math.max(0, Math.round(endPt.y - g.dragAnchorY))
        : g.offsetY

      const oldest = g.samples[0]
      const endY = endPt ? endPt.y : g.samples[g.samples.length - 1]?.y ?? g.dragAnchorY
      const velocity = oldest
        ? (endY - oldest.y) / Math.max(16, now - oldest.t)
        : 0

      const shouldDismiss =
        finalOffset >= DISMISS_DISTANCE_PX ||
        (finalOffset >= FLICK_MIN_DISTANCE_PX && velocity >= FLICK_VELOCITY_PX_PER_MS)

      if (shouldDismiss) {
        triggerClose()
      } else {
        setDragging(false)
        setDragOffsetY(0)
      }
    },
    [armClickGuard, triggerClose]
  )

  const handleSheetTouchEnd = useCallback(
    (event: ITouchEvent) => {
      finishSheetDrag(event, false)
    },
    [finishSheetDrag]
  )

  const handleSheetTouchCancel = useCallback(
    (event: ITouchEvent) => {
      finishSheetDrag(event, true)
    },
    [finishSheetDrag]
  )

  const handleBodyScroll = useCallback(
    (event: { detail?: { scrollTop?: number } }) => {
      cancelCardPress()
      const nextTop = Number(event?.detail?.scrollTop ?? 0)
      scrollTopRef.current = Number.isFinite(nextTop) ? nextTop : 0
    },
    [cancelCardPress]
  )

  const handleBodyScrollToUpper = useCallback(() => {
    scrollTopRef.current = 0
  }, [])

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
    dragging ? styles.sheetDragging : '',
    closing ? styles.sheetClosing : ''
  ]
    .filter(Boolean)
    .join(' ')

  const scrimClassName = [
    styles.scrim,
    entering ? styles.scrimEntering : '',
    dragging ? styles.scrimDragging : '',
    closing ? styles.scrimClosing : ''
  ]
    .filter(Boolean)
    .join(' ')

  const sheetStyle: React.CSSProperties | undefined = entering
    ? undefined
    : closing
      ? { transform: 'translate3d(0, 100%, 0)' }
      : dragging || dragOffsetY > 0
        ? { transform: `translate3d(0, ${dragOffsetY}px, 0)` }
        : { transform: 'translate3d(0, 0, 0)' }

  const scrimStyle: React.CSSProperties | undefined = entering
    ? undefined
    : closing
      ? { opacity: 0 }
      : dragging && dragOffsetY > 0
        ? {
            opacity: Number(
              Math.max(0.05, 1 - Math.min(1, dragOffsetY / SCRIM_FADE_DISTANCE_PX) * 0.9).toFixed(3)
            )
          }
        : { opacity: 1 }

  return (
    <View
      className={`${styles.overlay} ${closing ? styles.overlayClosing : ''}`}
      catchMove
      onClick={handleBackdropClick}
    >
      <View
        className={scrimClassName}
        style={scrimStyle}
        onClick={handleBackdropClick}
        onTouchStart={handleScrimTouchStart}
        onTouchEnd={handleScrimTouchEnd}
        onTouchCancel={handleScrimTouchCancel}
      />

      <View
        className={sheetClassName}
        style={sheetStyle}
        onClick={handleSheetClick}
        onTouchStart={handleSheetTouchStart}
        onTouchMove={handleSheetTouchMove}
        onTouchEnd={handleSheetTouchEnd}
        onTouchCancel={handleSheetTouchCancel}
      >
        <View className={styles.dragHeader} onTouchStart={handleHeaderTouchStart}>
          <View className={styles.grabBarWrap}>
            <View className={styles.grabBar} />
          </View>

          <View className={styles.sheetHead}>
            <View className={styles.sheetTitleGroup}>
              <Text className={styles.sheetTitle}>时间线</Text>
            </View>
            <View className={styles.closeBtn} onClick={handleCloseBtnClick}>
              <Text className={styles.closeBtnText}>×</Text>
            </View>
          </View>
        </View>

        <ScrollView
          scrollY={!dragging && !horizontalDragging}
          showScrollbar={false}
          upperThreshold={4}
          onScroll={handleBodyScroll}
          onScrollToUpper={handleBodyScrollToUpper}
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
