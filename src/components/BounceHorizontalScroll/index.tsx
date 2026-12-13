import React, { useCallback, useEffect, useRef, useState } from 'react'
import { View, type ITouchEvent } from '@tarojs/components'
import Taro from '@tarojs/taro'
import styles from './index.module.scss'

const DIRECTION_SLOP_PX = 5
const DRAG_CLICK_SUPPRESS_PX = 8
const MAX_OVERSCROLL_PX = 92
const RUBBER_DAMPING_FACTOR = 0.56
const RENDER_THROTTLE_MS = 16
const VELOCITY_WINDOW_MS = 110
const MIN_FLICK_VELOCITY = 0.16
const MAX_FLICK_VELOCITY = 2.8
const REBOUND_TRANSITION = 'transform 380ms cubic-bezier(0.22, 1, 0.36, 1)'
const PROGRAMMATIC_TRANSITION = 'transform 280ms cubic-bezier(0.22, 1, 0.36, 1)'

let instanceSeq = 0

interface PointSample {
  x: number
  t: number
}

interface TouchPoint {
  x: number
  y: number
}

interface AnimationState {
  active: boolean
  startX: number
  targetX: number
  startTs: number
  durationMs: number
}

interface GestureState {
  mode: 'idle' | 'pending' | 'dragging' | 'rejected'
  stoppedMomentum: boolean
  startTouchX: number
  startTouchY: number
  startTrackX: number
  currentX: number
  movedDistance: number
  lastRenderTs: number
  lastRenderedX: number
  samples: PointSample[]
}

const createIdleGesture = (): GestureState => ({
  mode: 'idle',
  stoppedMomentum: false,
  startTouchX: 0,
  startTouchY: 0,
  startTrackX: 0,
  currentX: 0,
  movedDistance: 0,
  lastRenderTs: 0,
  lastRenderedX: 0,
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

/**
 * iOS UIScrollView-style hyperbolic rubber-band resistance:
 * responsive near edges (~0.56x) and smoothly asymptotes toward MAX_OVERSCROLL_PX.
 */
const applyRubberBand = (rawOverPx: number): number => {
  if (rawOverPx <= 0) return 0
  const scaled = rawOverPx * RUBBER_DAMPING_FACTOR
  return Math.round((scaled * MAX_OVERSCROLL_PX) / (scaled + MAX_OVERSCROLL_PX))
}

const mapRawToDisplayX = (rawX: number, maxScroll: number): number => {
  if (rawX > 0) {
    return applyRubberBand(rawX)
  }
  if (rawX < -maxScroll) {
    return -maxScroll - applyRubberBand(-maxScroll - rawX)
  }
  return Math.round(rawX)
}

const clampInBounds = (x: number, maxScroll: number): number => {
  if (x > 0) return 0
  if (x < -maxScroll) return -maxScroll
  return Math.round(x)
}

export interface BounceHorizontalScrollProps {
  className?: string
  trackClassName?: string
  scrollLeft?: number
  scrollWithAnimation?: boolean
  showScrollbar?: boolean
  /**
   * When true, uses WXML `catchMove` and stops touch propagation so underlying native
   * components (such as WeChat <map>) cannot steal swipes or collapse overlays.
   */
  lockParentTouch?: boolean
  /** Increment to force re-applying scrollLeft even when its numeric value is unchanged */
  scrollResetNonce?: number
  /** Pass item count / visibility key so viewport & track widths re-measure */
  measureKey?: string | number
  /** Notifies parent when active horizontal drag starts or ends */
  onInteractChange?: (interacting: boolean) => void
  /** One-shot notification when touch moves past slop in any direction (horizontal or vertical) */
  onMoveCancel?: () => void
  children: React.ReactNode
}

const IS_WEAPP = process.env.TARO_ENV === 'weapp'

const BounceHorizontalScroll: React.FC<BounceHorizontalScrollProps> = ({
  className = '',
  trackClassName = '',
  scrollLeft,
  scrollWithAnimation,
  scrollResetNonce,
  lockParentTouch = false,
  measureKey,
  onInteractChange,
  onMoveCancel,
  children
}) => {
  const scrollCmdSeqRef = useRef(0)
  const lastScrollCmdKeyRef = useRef<string>('')
  const nextScrollCmdKey =
    typeof scrollLeft === 'number' && Number.isFinite(scrollLeft)
      ? `${scrollLeft}:${scrollResetNonce ?? 0}:${scrollWithAnimation ? 1 : 0}`
      : ''
  if (nextScrollCmdKey && nextScrollCmdKey !== lastScrollCmdKeyRef.current) {
    lastScrollCmdKeyRef.current = nextScrollCmdKey
    scrollCmdSeqRef.current += 1
  }
  const scrollCmdSeq = scrollCmdSeqRef.current

  const handleNativeInteract = useCallback(
    (event: { detail?: { interacting?: boolean } }) => {
      const interacting = Boolean(event?.detail?.interacting)
      if (interacting) {
        onMoveCancel?.()
      }
      onInteractChange?.(interacting)
    },
    [onInteractChange, onMoveCancel]
  )

  const handleNativeMoveCancel = useCallback(() => {
    onMoveCancel?.()
  }, [onMoveCancel])

  const idRef = useRef<string>('')
  if (!idRef.current) {
    instanceSeq += 1
    idRef.current = `bhs-${instanceSeq}`
  }
  const containerId = `${idRef.current}-scroll`
  const trackId = `${idRef.current}-track`

  const [translateX, setTranslateX] = useState(0)
  const [transitionCss, setTransitionCss] = useState('none')

  const xRef = useRef(0)
  const containerWidthRef = useRef(0)
  const trackWidthRef = useRef(0)
  const maxScrollRef = useRef(0)
  const measuredRef = useRef(false)
  const pendingScrollLeftRef = useRef<number | null>(
    typeof scrollLeft === 'number' && Number.isFinite(scrollLeft) ? Math.max(0, scrollLeft) : null
  )
  const gestureRef = useRef<GestureState>(createIdleGesture())
  const animRef = useRef<AnimationState>({
    active: false,
    startX: 0,
    targetX: 0,
    startTs: 0,
    durationMs: 0
  })
  const reboundTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const suppressClickUntilRef = useRef(0)
  const h5MouseDownRef = useRef(false)
  const viewportDomRef = useRef<HTMLElement | null>(null)

  const clearReboundTimer = useCallback(() => {
    if (reboundTimerRef.current) {
      clearTimeout(reboundTimerRef.current)
      reboundTimerRef.current = null
    }
  }, [])

  const applyTransform = useCallback(
    (nextX: number, transition: string, durationMs = 0) => {
      const prevX = xRef.current
      xRef.current = nextX
      if (durationMs > 0 && transition !== 'none') {
        animRef.current = {
          active: true,
          startX: prevX,
          targetX: nextX,
          startTs: Date.now(),
          durationMs
        }
      } else {
        animRef.current.active = false
      }
      setTransitionCss(transition)
      setTranslateX(nextX)
    },
    []
  )

  const freezeRunningAnimation = useCallback((): number => {
    clearReboundTimer()
    const anim = animRef.current
    if (!anim.active || anim.durationMs <= 0) {
      return xRef.current
    }
    const elapsed = Date.now() - anim.startTs
    animRef.current.active = false
    if (elapsed >= anim.durationMs) {
      return anim.targetX
    }
    const progress = Math.max(0, Math.min(1, elapsed / anim.durationMs))
    const eased = 1 - Math.pow(1 - progress, 3)
    const visualX = Math.round(anim.startX + (anim.targetX - anim.startX) * eased)
    xRef.current = visualX
    setTransitionCss('none')
    setTranslateX(visualX)
    return visualX
  }, [clearReboundTimer])

  const measureBounds = useCallback(() => {
    if (IS_WEAPP) return
    if (process.env.TARO_ENV === 'h5' && typeof document !== 'undefined') {
      const containerEl = document.getElementById(containerId)
      const trackEl = document.getElementById(trackId)
      if (containerEl) {
        viewportDomRef.current = containerEl
      }
      const cw = containerEl?.clientWidth || containerEl?.getBoundingClientRect().width || 0
      const tw = trackEl?.scrollWidth || trackEl?.getBoundingClientRect().width || 0
      if (cw > 0 && tw > 0) {
        containerWidthRef.current = cw
        trackWidthRef.current = tw
        const nextMax = Math.max(0, Math.ceil(tw - cw))
        maxScrollRef.current = nextMax
        measuredRef.current = true
        if (pendingScrollLeftRef.current !== null && gestureRef.current.mode !== 'dragging') {
          const target = clampInBounds(-pendingScrollLeftRef.current, nextMax)
          pendingScrollLeftRef.current = null
          if (Math.abs(target - xRef.current) > 0.5) {
            applyTransform(target, 'none', 0)
          }
        } else if (gestureRef.current.mode !== 'dragging' && !animRef.current.active) {
          const clamped = clampInBounds(xRef.current, nextMax)
          if (clamped !== xRef.current) {
            applyTransform(clamped, REBOUND_TRANSITION, 320)
          }
        }
      }
      return
    }

    try {
      const query = Taro.createSelectorQuery()
      query.select(`#${containerId}`).boundingClientRect()
      query.select(`#${trackId}`).boundingClientRect()
      query.exec((res) => {
        const containerRect = res?.[0] as { width?: number } | null | undefined
        const trackRect = res?.[1] as { width?: number } | null | undefined
        const cw =
          containerRect && typeof containerRect.width === 'number' && containerRect.width > 0
            ? containerRect.width
            : 0
        const tw =
          trackRect && typeof trackRect.width === 'number' && trackRect.width > 0
            ? trackRect.width
            : 0
        if (cw > 0 && tw > 0) {
          containerWidthRef.current = cw
          trackWidthRef.current = tw
          const nextMax = Math.max(0, Math.ceil(tw - cw))
          maxScrollRef.current = nextMax
          measuredRef.current = true

          if (pendingScrollLeftRef.current !== null && gestureRef.current.mode !== 'dragging') {
            const target = clampInBounds(-pendingScrollLeftRef.current, nextMax)
            pendingScrollLeftRef.current = null
            if (Math.abs(target - xRef.current) > 0.5) {
              applyTransform(target, 'none', 0)
            }
          } else if (gestureRef.current.mode !== 'dragging' && !animRef.current.active) {
            const clamped = clampInBounds(xRef.current, nextMax)
            if (clamped !== xRef.current) {
              applyTransform(clamped, REBOUND_TRANSITION, 320)
            }
          }
        }
      })
    } catch {
      // ignore selector query errors on unsupported runtimes
    }
  }, [applyTransform, containerId, trackId])

  useEffect(() => {
    if (IS_WEAPP) return
    const t1 = setTimeout(measureBounds, 30)
    const t2 = setTimeout(measureBounds, 180)
    const t3 = setTimeout(measureBounds, 420)
    return () => {
      clearTimeout(t1)
      clearTimeout(t2)
      clearTimeout(t3)
    }
  }, [measureBounds, measureKey])

  useEffect(() => {
    return () => {
      clearReboundTimer()
    }
  }, [clearReboundTimer])

  useEffect(() => {
    if (IS_WEAPP) return
    if (typeof scrollLeft !== 'number' || !Number.isFinite(scrollLeft)) return
    const normalized = Math.max(0, scrollLeft)
    clearReboundTimer()
    if (!measuredRef.current) {
      pendingScrollLeftRef.current = normalized
      const tentative = -Math.round(normalized)
      applyTransform(
        tentative,
        scrollWithAnimation ? PROGRAMMATIC_TRANSITION : 'none',
        scrollWithAnimation ? 280 : 0
      )
      measureBounds()
      return
    }
    pendingScrollLeftRef.current = null
    const target = clampInBounds(-normalized, maxScrollRef.current)
    applyTransform(
      target,
      scrollWithAnimation ? PROGRAMMATIC_TRANSITION : 'none',
      scrollWithAnimation ? 280 : 0
    )
  }, [applyTransform, clearReboundTimer, measureBounds, scrollLeft, scrollResetNonce, scrollWithAnimation])

  const beginPointer = useCallback(
    (pt: TouchPoint) => {
      const wasMoving = Boolean(
        animRef.current.active &&
          animRef.current.durationMs > 0 &&
          Date.now() - animRef.current.startTs < animRef.current.durationMs
      )
      const currentVisualX = freezeRunningAnimation()
      measureBounds()
      const now = Date.now()
      gestureRef.current = {
        mode: 'pending',
        stoppedMomentum: wasMoving,
        startTouchX: pt.x,
        startTouchY: pt.y,
        startTrackX: currentVisualX,
        currentX: currentVisualX,
        movedDistance: 0,
        lastRenderTs: 0,
        lastRenderedX: currentVisualX,
        samples: [{ x: pt.x, t: now }]
      }
      if (wasMoving) {
        onMoveCancel?.()
        onInteractChange?.(true)
      }
    },
    [freezeRunningAnimation, measureBounds, onInteractChange, onMoveCancel]
  )

  const movePointer = useCallback(
    (pt: TouchPoint, stopEvent?: () => void) => {
      const g = gestureRef.current
      if (g.mode === 'idle' || g.mode === 'rejected') return

      const dx = pt.x - g.startTouchX
      const dy = pt.y - g.startTouchY
      g.movedDistance = Math.max(g.movedDistance, Math.abs(dx))

      if (g.mode === 'pending') {
        if (Math.abs(dx) < DIRECTION_SLOP_PX && Math.abs(dy) < DIRECTION_SLOP_PX) {
          return
        }
        onMoveCancel?.()
        if (Math.abs(dy) >= Math.abs(dx) * 1.08) {
          g.mode = 'rejected'
          return
        }
        g.mode = 'dragging'
        if (!g.stoppedMomentum) {
          onInteractChange?.(true)
        }
        setTransitionCss('none')
      }

      if (g.mode !== 'dragging') return

      stopEvent?.()

      const now = Date.now()
      g.samples.push({ x: pt.x, t: now })
      const cutoff = now - VELOCITY_WINDOW_MS
      while (g.samples.length > 2 && g.samples[0].t < cutoff) {
        g.samples.shift()
      }

      const rawX = g.startTrackX + dx
      const displayX = mapRawToDisplayX(rawX, maxScrollRef.current)
      g.currentX = displayX

      if (
        now - g.lastRenderTs >= RENDER_THROTTLE_MS &&
        Math.abs(displayX - g.lastRenderedX) >= 1
      ) {
        g.lastRenderTs = now
        g.lastRenderedX = displayX
        xRef.current = displayX
        setTranslateX(displayX)
      }
    },
    [onInteractChange, onMoveCancel]
  )

  const finishPointer = useCallback(
    (endPt: TouchPoint | null, cancelled: boolean) => {
      const g = gestureRef.current
      gestureRef.current = createIdleGesture()

      if (g.mode !== 'dragging') {
        if (g.stoppedMomentum) {
          onInteractChange?.(false)
          suppressClickUntilRef.current = Date.now() + 260
        }
        const maxScroll = maxScrollRef.current
        if (xRef.current > 0 || xRef.current < -maxScroll) {
          applyTransform(clampInBounds(xRef.current, maxScroll), REBOUND_TRANSITION, 380)
        }
        return
      }

      onInteractChange?.(false)

      if (g.movedDistance >= DRAG_CLICK_SUPPRESS_PX) {
        suppressClickUntilRef.current = Date.now() + 260
      }

      const maxScroll = maxScrollRef.current
      const finalX = endPt
        ? mapRawToDisplayX(g.startTrackX + (endPt.x - g.startTouchX), maxScroll)
        : g.currentX
      xRef.current = finalX

      if (cancelled || finalX > 0 || finalX < -maxScroll) {
        const clamped = clampInBounds(finalX, maxScroll)
        if (Math.abs(finalX - g.lastRenderedX) <= 1) {
          applyTransform(clamped, REBOUND_TRANSITION, 380)
        } else {
          setTranslateX(finalX)
          setTransitionCss('none')
          reboundTimerRef.current = setTimeout(() => {
            reboundTimerRef.current = null
            applyTransform(clamped, REBOUND_TRANSITION, 380)
          }, 32)
        }
        return
      }

      const now = Date.now()
      const oldest = g.samples[0]
      const lastSample = g.samples[g.samples.length - 1]
      const endX = endPt ? endPt.x : lastSample?.x ?? g.startTouchX
      const dt = oldest ? Math.max(16, now - oldest.t) : 1000
      const rawVx = oldest ? (endX - oldest.x) / dt : 0
      const vx = Math.max(-MAX_FLICK_VELOCITY, Math.min(MAX_FLICK_VELOCITY, rawVx))

      if (Math.abs(vx) < MIN_FLICK_VELOCITY) {
        applyTransform(finalX, 'none', 0)
        return
      }

      const decelDist = Math.max(-960, Math.min(960, vx * 360))
      const projectedX = finalX + decelDist

      if (projectedX <= 0 && projectedX >= -maxScroll) {
        const target = Math.round(projectedX)
        const dur = Math.round(Math.max(320, Math.min(720, 260 + Math.abs(decelDist) * 0.58)))
        applyTransform(target, `transform ${dur}ms cubic-bezier(0.16, 0.88, 0.28, 1)`, dur)
        return
      }

      const boundary = projectedX > 0 ? 0 : -maxScroll
      const overRaw = Math.abs(projectedX - boundary)
      const overshoot = Math.min(54, Math.max(18, applyRubberBand(overRaw * 0.72)))
      const peakX = boundary === 0 ? overshoot : -maxScroll - overshoot
      const distToPeak = Math.abs(peakX - finalX)
      const goDur = Math.round(Math.max(140, Math.min(240, 110 + distToPeak * 0.24)))

      applyTransform(peakX, `transform ${goDur}ms cubic-bezier(0.16, 0.84, 0.44, 1)`, goDur)
      reboundTimerRef.current = setTimeout(() => {
        reboundTimerRef.current = null
        applyTransform(boundary, REBOUND_TRANSITION, 380)
      }, goDur)
    },
    [applyTransform, onInteractChange]
  )

  const handleTouchStart = useCallback(
    (event: ITouchEvent) => {
      if (lockParentTouch) {
        event?.stopPropagation?.()
      }
      const pt = getTouchPoint(event)
      if (!pt) return
      beginPointer(pt)
    },
    [beginPointer, lockParentTouch]
  )

  const handleTouchMove = useCallback(
    (event: ITouchEvent) => {
      if (lockParentTouch) {
        event?.stopPropagation?.()
      }
      const pt = getTouchPoint(event)
      if (!pt) return
      movePointer(pt, () => {
        event?.stopPropagation?.()
      })
    },
    [lockParentTouch, movePointer]
  )

  const handleTouchEnd = useCallback(
    (event: ITouchEvent) => {
      if (lockParentTouch) {
        event?.stopPropagation?.()
      }
      finishPointer(getTouchPoint(event), false)
    },
    [finishPointer, lockParentTouch]
  )

  const handleTouchCancel = useCallback(
    (event: ITouchEvent) => {
      if (lockParentTouch) {
        event?.stopPropagation?.()
      }
      finishPointer(getTouchPoint(event), true)
    },
    [finishPointer, lockParentTouch]
  )

  // H5 desktop mouse-drag + click-after-drag suppression
  useEffect(() => {
    if (process.env.TARO_ENV !== 'h5' || typeof window === 'undefined' || typeof document === 'undefined') {
      return
    }
    const el = document.getElementById(containerId)
    if (!el) return
    viewportDomRef.current = el

    const onMouseDown = (ev: MouseEvent) => {
      if (ev.button !== 0) return
      h5MouseDownRef.current = true
      if (lockParentTouch) ev.stopPropagation()
      beginPointer({ x: ev.clientX, y: ev.clientY })
    }
    const onMouseMove = (ev: MouseEvent) => {
      if (!h5MouseDownRef.current) return
      movePointer({ x: ev.clientX, y: ev.clientY }, () => {
        ev.preventDefault()
        if (lockParentTouch) ev.stopPropagation()
      })
    }
    const onMouseUp = (ev: MouseEvent) => {
      if (!h5MouseDownRef.current) return
      h5MouseDownRef.current = false
      finishPointer({ x: ev.clientX, y: ev.clientY }, false)
    }
    const onClickCapture = (ev: MouseEvent) => {
      if (Date.now() < suppressClickUntilRef.current) {
        ev.preventDefault()
        ev.stopPropagation()
      }
    }

    el.addEventListener('mousedown', onMouseDown)
    el.addEventListener('click', onClickCapture, true)
    window.addEventListener('mousemove', onMouseMove)
    window.addEventListener('mouseup', onMouseUp)
    return () => {
      el.removeEventListener('mousedown', onMouseDown)
      el.removeEventListener('click', onClickCapture, true)
      window.removeEventListener('mousemove', onMouseMove)
      window.removeEventListener('mouseup', onMouseUp)
    }
  }, [beginPointer, containerId, finishPointer, lockParentTouch, movePointer])

  if (IS_WEAPP) {
    return (
      <View
        catchMove={lockParentTouch ? true : undefined}
        className={`${styles.viewport} ${className}`.trim()}
      >
        <bounce-scroll-x
          scrollleft={typeof scrollLeft === 'number' && Number.isFinite(scrollLeft) ? Math.max(0, scrollLeft) : 0}
          scrollanim={scrollWithAnimation ? 1 : 0}
          scrollseq={scrollCmdSeq}
          measurekey={measureKey === undefined ? '' : String(measureKey)}
          onInteract={handleNativeInteract}
          onMovecancel={handleNativeMoveCancel}
        >
          <View className={`${styles.track} ${trackClassName}`.trim()}>
            {children}
          </View>
        </bounce-scroll-x>
      </View>
    )
  }

  const trackStyle: React.CSSProperties = {
    transform: `translate3d(${translateX}px, 0, 0)`,
    transition: transitionCss
  }

  return (
    <View
      id={containerId}
      catchMove={lockParentTouch ? true : undefined}
      className={`${styles.viewport} ${className}`.trim()}
      onTouchStart={handleTouchStart}
      onTouchMove={handleTouchMove}
      onTouchEnd={handleTouchEnd}
      onTouchCancel={handleTouchCancel}
    >
      <View
        id={trackId}
        className={`${styles.track} ${trackClassName}`.trim()}
        style={trackStyle}
      >
        {children}
      </View>
    </View>
  )
}

export default BounceHorizontalScroll
