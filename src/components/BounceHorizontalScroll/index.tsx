import React, { useCallback, useEffect, useRef, useState } from 'react'
import { ScrollView, View, type ITouchEvent } from '@tarojs/components'
import Taro from '@tarojs/taro'
import styles from './index.module.scss'

const EDGE_TOLERANCE_PX = 3
const DIRECTION_SLOP_PX = 6
const MAX_OVERSCROLL_PX = 68
const RUBBER_DAMPING_FACTOR = 0.48
const RENDER_THROTTLE_MS = 16

let instanceSeq = 0

interface TouchPoint {
  x: number
  y: number
}

interface HorizontalGestureState {
  mode: 'idle' | 'pending' | 'scrolling' | 'rubber' | 'rejected'
  rubberSide: 'left' | 'right' | null
  startX: number
  startY: number
  lastX: number
  anchorX: number
  offsetX: number
  lastRenderTs: number
  lastRenderedOffset: number
}

const createIdleGesture = (): HorizontalGestureState => ({
  mode: 'idle',
  rubberSide: null,
  startX: 0,
  startY: 0,
  lastX: 0,
  anchorX: 0,
  offsetX: 0,
  lastRenderTs: 0,
  lastRenderedOffset: 0
})

const getTouchPoint = (event: ITouchEvent): TouchPoint | null => {
  const touch = event?.touches?.[0] || event?.changedTouches?.[0]
  if (!touch) return null
  const x = typeof touch.clientX === 'number' ? touch.clientX : touch.pageX
  const y = typeof touch.clientY === 'number' ? touch.clientY : touch.pageY
  if (typeof x !== 'number' || typeof y !== 'number') return null
  return { x, y }
}

/**
 * iOS UIScrollView-style hyperbolic rubber-band resistance:
 * responsive near edges (~0.48x) and smoothly asymptotes toward MAX_OVERSCROLL_PX.
 */
const applyRubberBand = (rawDeltaPx: number): number => {
  if (rawDeltaPx === 0) return 0
  const sign = rawDeltaPx < 0 ? -1 : 1
  const abs = Math.abs(rawDeltaPx)
  const scaled = abs * RUBBER_DAMPING_FACTOR
  const damped = (scaled * MAX_OVERSCROLL_PX) / (scaled + MAX_OVERSCROLL_PX)
  return sign * Math.round(damped)
}

export interface BounceHorizontalScrollProps {
  className?: string
  trackClassName?: string
  scrollLeft?: number
  scrollWithAnimation?: boolean
  showScrollbar?: boolean
  /** Pass item count or version key so container/track widths re-measure when items change */
  measureKey?: string | number
  children: React.ReactNode
}

const BounceHorizontalScroll: React.FC<BounceHorizontalScrollProps> = ({
  className = '',
  trackClassName = '',
  scrollLeft,
  scrollWithAnimation,
  showScrollbar = false,
  measureKey,
  children
}) => {
  const idRef = useRef<string>('')
  if (!idRef.current) {
    instanceSeq += 1
    idRef.current = `bhs-${instanceSeq}`
  }
  const containerId = `${idRef.current}-scroll`
  const trackId = `${idRef.current}-track`

  const [isRubbering, setIsRubbering] = useState(false)
  const [rubberOffsetX, setRubberOffsetX] = useState(0)

  const containerWidthRef = useRef(0)
  const trackWidthRef = useRef(0)
  const scrollLeftRef = useRef(typeof scrollLeft === 'number' ? scrollLeft : 0)
  const atUpperRef = useRef(scrollLeftRef.current <= EDGE_TOLERANCE_PX)
  const atLowerRef = useRef(false)
  const gestureRef = useRef<HorizontalGestureState>(createIdleGesture())

  const measureBounds = useCallback(() => {
    try {
      const query = Taro.createSelectorQuery()
      query.select(`#${containerId}`).boundingClientRect()
      query.select(`#${trackId}`).boundingClientRect()
      query.select(`#${containerId}`).scrollOffset()
      query.exec((res) => {
        const containerRect = res?.[0] as { width?: number } | null | undefined
        const trackRect = res?.[1] as { width?: number } | null | undefined
        const offsetInfo = res?.[2] as
          | { scrollLeft?: number; scrollWidth?: number }
          | null
          | undefined

        if (containerRect && typeof containerRect.width === 'number' && containerRect.width > 0) {
          containerWidthRef.current = containerRect.width
        }
        const measuredTrackW =
          typeof offsetInfo?.scrollWidth === 'number' && offsetInfo.scrollWidth > 0
            ? offsetInfo.scrollWidth
            : trackRect && typeof trackRect.width === 'number' && trackRect.width > 0
              ? trackRect.width
              : 0
        if (measuredTrackW > 0 && gestureRef.current.mode !== 'rubber') {
          trackWidthRef.current = measuredTrackW
        }
        if (offsetInfo && typeof offsetInfo.scrollLeft === 'number') {
          scrollLeftRef.current = offsetInfo.scrollLeft
        }
        if (containerWidthRef.current > 0 && trackWidthRef.current > 0) {
          const maxScroll = Math.max(0, trackWidthRef.current - containerWidthRef.current)
          atUpperRef.current = scrollLeftRef.current <= EDGE_TOLERANCE_PX
          atLowerRef.current = scrollLeftRef.current >= maxScroll - EDGE_TOLERANCE_PX
        }
      })
    } catch {
      // ignore selector query errors on unsupported runtimes
    }
  }, [containerId, trackId])

  useEffect(() => {
    const t1 = setTimeout(measureBounds, 60)
    const t2 = setTimeout(measureBounds, 320)
    return () => {
      clearTimeout(t1)
      clearTimeout(t2)
    }
  }, [measureBounds, measureKey])

  useEffect(() => {
    if (typeof scrollLeft !== 'number' || !Number.isFinite(scrollLeft)) return
    scrollLeftRef.current = Math.max(0, scrollLeft)
    atUpperRef.current = scrollLeftRef.current <= EDGE_TOLERANCE_PX
    if (containerWidthRef.current > 0 && trackWidthRef.current > 0) {
      const maxScroll = Math.max(0, trackWidthRef.current - containerWidthRef.current)
      atLowerRef.current = scrollLeftRef.current >= maxScroll - EDGE_TOLERANCE_PX
    }
  }, [scrollLeft])

  const getEdgeState = useCallback(() => {
    const cw = containerWidthRef.current
    const tw = trackWidthRef.current
    const sl = scrollLeftRef.current
    const hasMeasure = cw > 0 && tw > 0
    const maxScroll = hasMeasure ? Math.max(0, tw - cw) : 0
    const fitsWithoutScroll = hasMeasure && maxScroll <= EDGE_TOLERANCE_PX

    const atStart = fitsWithoutScroll || sl <= EDGE_TOLERANCE_PX || atUpperRef.current
    const atEnd =
      fitsWithoutScroll ||
      (hasMeasure && sl >= maxScroll - EDGE_TOLERANCE_PX) ||
      atLowerRef.current

    return { atStart, atEnd }
  }, [])

  const handleScroll = useCallback(
    (event: {
      detail?: { scrollLeft?: number; scrollWidth?: number; deltaX?: number }
    }) => {
      const sl = Number(event?.detail?.scrollLeft ?? 0)
      const sw = Number(event?.detail?.scrollWidth ?? 0)
      if (Number.isFinite(sl)) {
        scrollLeftRef.current = Math.max(0, sl)
        atUpperRef.current = scrollLeftRef.current <= EDGE_TOLERANCE_PX
      }
      if (gestureRef.current.mode !== 'rubber' && Number.isFinite(sw) && sw > 0) {
        trackWidthRef.current = sw
      }
      if (containerWidthRef.current > 0 && trackWidthRef.current > 0) {
        const maxScroll = Math.max(0, trackWidthRef.current - containerWidthRef.current)
        atLowerRef.current = scrollLeftRef.current >= maxScroll - EDGE_TOLERANCE_PX
      } else if (typeof event?.detail?.deltaX === 'number' && event.detail.deltaX > 0) {
        atLowerRef.current = false
      }
    },
    []
  )

  const handleScrollToUpper = useCallback(() => {
    scrollLeftRef.current = 0
    atUpperRef.current = true
    if (containerWidthRef.current > 0 && trackWidthRef.current > 0) {
      const maxScroll = Math.max(0, trackWidthRef.current - containerWidthRef.current)
      atLowerRef.current = maxScroll <= EDGE_TOLERANCE_PX
    }
  }, [])

  const handleScrollToLower = useCallback(() => {
    atLowerRef.current = true
    if (containerWidthRef.current > 0 && trackWidthRef.current > 0) {
      const maxScroll = Math.max(0, trackWidthRef.current - containerWidthRef.current)
      scrollLeftRef.current = Math.max(scrollLeftRef.current, maxScroll)
      atUpperRef.current = maxScroll <= EDGE_TOLERANCE_PX
    }
  }, [])

  const handleTouchStart = useCallback(
    (event: ITouchEvent) => {
      const pt = getTouchPoint(event)
      if (!pt) return
      if (containerWidthRef.current <= 0 || trackWidthRef.current <= 0) {
        measureBounds()
      }
      gestureRef.current = {
        mode: 'pending',
        rubberSide: null,
        startX: pt.x,
        startY: pt.y,
        lastX: pt.x,
        anchorX: pt.x,
        offsetX: 0,
        lastRenderTs: 0,
        lastRenderedOffset: 0
      }
    },
    [measureBounds]
  )

  const handleTouchMove = useCallback(
    (event: ITouchEvent) => {
      const g = gestureRef.current
      if (g.mode === 'idle' || g.mode === 'rejected') return

      const pt = getTouchPoint(event)
      if (!pt) return

      const dx = pt.x - g.startX
      const dy = pt.y - g.startY
      const stepDx = pt.x - g.lastX
      g.lastX = pt.x

      if (g.mode === 'pending') {
        if (Math.abs(dx) < DIRECTION_SLOP_PX && Math.abs(dy) < DIRECTION_SLOP_PX) {
          return
        }
        // Let vertical scrolling / parent sheet swipe-down win cleanly
        if (Math.abs(dy) >= Math.abs(dx) * 0.9) {
          g.mode = 'rejected'
          return
        }
        const { atStart, atEnd } = getEdgeState()
        if (dx > 0 && atStart) {
          g.mode = 'rubber'
          g.rubberSide = 'left'
          g.anchorX = pt.x
          g.offsetX = 0
          g.lastRenderedOffset = 0
          g.lastRenderTs = Date.now()
          setIsRubbering(true)
        } else if (dx < 0 && atEnd) {
          g.mode = 'rubber'
          g.rubberSide = 'right'
          g.anchorX = pt.x
          g.offsetX = 0
          g.lastRenderedOffset = 0
          g.lastRenderTs = Date.now()
          setIsRubbering(true)
        } else {
          g.mode = 'scrolling'
          return
        }
      }

      if (g.mode === 'scrolling') {
        const { atStart, atEnd } = getEdgeState()
        if (stepDx > 1 && atStart) {
          g.mode = 'rubber'
          g.rubberSide = 'left'
          g.anchorX = pt.x
          g.offsetX = 0
          g.lastRenderedOffset = 0
          g.lastRenderTs = Date.now()
          setIsRubbering(true)
        } else if (stepDx < -1 && atEnd) {
          g.mode = 'rubber'
          g.rubberSide = 'right'
          g.anchorX = pt.x
          g.offsetX = 0
          g.lastRenderedOffset = 0
          g.lastRenderTs = Date.now()
          setIsRubbering(true)
        } else {
          return
        }
      }

      if (g.mode !== 'rubber') return

      const rawOver = pt.x - g.anchorX
      const pulledBackPastOrigin =
        (g.rubberSide === 'left' && rawOver <= 0) || (g.rubberSide === 'right' && rawOver >= 0)

      if (pulledBackPastOrigin) {
        g.mode = 'scrolling'
        g.rubberSide = null
        g.offsetX = 0
        g.lastRenderedOffset = 0
        setIsRubbering(false)
        setRubberOffsetX(0)
        return
      }

      event?.stopPropagation?.()
      const nextOffset = applyRubberBand(rawOver)
      g.offsetX = nextOffset

      const now = Date.now()
      if (
        now - g.lastRenderTs >= RENDER_THROTTLE_MS &&
        Math.abs(nextOffset - g.lastRenderedOffset) >= 1
      ) {
        g.lastRenderTs = now
        g.lastRenderedOffset = nextOffset
        setRubberOffsetX(nextOffset)
      }
    },
    [getEdgeState]
  )

  const releaseRubber = useCallback(() => {
    const g = gestureRef.current
    const wasRubbering = g.mode === 'rubber' || g.offsetX !== 0
    gestureRef.current = createIdleGesture()
    if (wasRubbering) {
      setIsRubbering(false)
      setRubberOffsetX(0)
    }
  }, [])

  const trackStyle: React.CSSProperties = {
    transform: `translate3d(${rubberOffsetX}px, 0, 0)`
  }

  return (
    <ScrollView
      id={containerId}
      scrollX
      enhanced
      bounces={false}
      showScrollbar={showScrollbar}
      scrollLeft={scrollLeft}
      scrollWithAnimation={scrollWithAnimation}
      upperThreshold={4}
      lowerThreshold={4}
      className={`${styles.scroll} ${className}`.trim()}
      onScroll={handleScroll}
      onScrollToUpper={handleScrollToUpper}
      onScrollToLower={handleScrollToLower}
      onTouchStart={handleTouchStart}
      onTouchMove={handleTouchMove}
      onTouchEnd={releaseRubber}
      onTouchCancel={releaseRubber}
    >
      <View
        id={trackId}
        className={`${styles.track} ${isRubbering ? styles.trackDragging : ''} ${trackClassName}`.trim()}
        style={trackStyle}
      >
        {children}
      </View>
    </ScrollView>
  )
}

export default BounceHorizontalScroll
