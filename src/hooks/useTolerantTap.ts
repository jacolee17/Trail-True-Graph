import { useCallback, useRef, useState } from 'react'
import type { BaseEventOrig, ITouchEvent } from '@tarojs/components'

export type TolerantTouchEvent = ITouchEvent | BaseEventOrig<unknown>

export const DEFAULT_TOLERANT_TAP_SLOP_PX = 22
export const DEFAULT_TOLERANT_TAP_DEDUP_MS = 450

interface ActiveTapGesture<K extends string> {
  key: K
  startX: number
  startY: number
  moved: boolean
  slopPx: number
}

interface LastTriggerRecord<K extends string> {
  key: K | null
  at: number
}

export interface BindTapOptions {
  /** Allowed viewport finger drift (clientX/clientY) in logical px before cancelling tap */
  slopPx?: number
  /** Whether touchStart/touchEnd stop propagation (set false inside scrollable carousels so swipes pass through) */
  stopPropagation?: boolean
  /** Disable triggering while keeping gesture harmless */
  disabled?: boolean
  /** Optional runtime guard evaluated right before firing */
  shouldTrigger?: () => boolean
  /** Optional callback invoked immediately on touchStart */
  onPressStart?: () => void
  /** Optional callback invoked when press cancels or ends */
  onPressEnd?: () => void
}

export interface BoundTapHandlers {
  onTouchStart: (event: TolerantTouchEvent) => void
  onTouchMove: (event: TolerantTouchEvent) => void
  onTouchEnd: (event: TolerantTouchEvent) => void
  onTouchCancel: () => void
  onClick: (event: TolerantTouchEvent) => void
}

const getViewportTouchPoint = (event: TolerantTouchEvent): { x: number; y: number } | null => {
  const touchEvent = event as ITouchEvent
  const touch = touchEvent?.touches?.[0] || touchEvent?.changedTouches?.[0]
  if (!touch) return null
  // Prefer clientX/clientY (viewport-relative) so slight underlying page/ScrollView shift
  // does not falsely inflate finger travel distance.
  const x = typeof touch.clientX === 'number' ? touch.clientX : touch.pageX
  const y = typeof touch.clientY === 'number' ? touch.clientY : touch.pageY
  if (typeof x !== 'number' || typeof y !== 'number') return null
  return { x, y }
}

/**
 * Touch-tolerant tap hook for WeChat Mini Program & H5 buttons:
 * - Tolerates small finger slides / micro page scroll during tap (using clientX/clientY)
 * - Triggers reliably on release even after long-press (> 350ms, where WeChat suppresses bindtap)
 * - Deduplicates against trailing synthetic onClick while preserving H5 mouse click fallback
 */
export function useTolerantTap<K extends string = string>(options?: {
  slopPx?: number
  dedupMs?: number
}) {
  const defaultSlopPx = options?.slopPx ?? DEFAULT_TOLERANT_TAP_SLOP_PX
  const dedupMs = options?.dedupMs ?? DEFAULT_TOLERANT_TAP_DEDUP_MS

  const [pressedKey, setPressedKey] = useState<K | null>(null)
  const gestureRef = useRef<ActiveTapGesture<K> | null>(null)
  const lastTriggerRef = useRef<LastTriggerRecord<K>>({ key: null, at: 0 })

  const resetTap = useCallback(() => {
    gestureRef.current = null
    setPressedKey(null)
  }, [])

  const wasRecentlyTriggered = useCallback(
    (key?: K, withinMs: number = dedupMs): boolean => {
      const rec = lastTriggerRef.current
      if (!rec.at || Date.now() - rec.at >= withinMs) return false
      if (key === undefined) return true
      return rec.key === key
    },
    [dedupMs]
  )

  const bindTap = useCallback(
    (
      key: K,
      action: (event: TolerantTouchEvent) => void,
      opts?: BindTapOptions
    ): BoundTapHandlers => {
      const slopPx = opts?.slopPx ?? defaultSlopPx
      const stopPropagation = opts?.stopPropagation ?? false

      return {
        onTouchStart: (event: TolerantTouchEvent) => {
          if (stopPropagation) {
            event?.stopPropagation?.()
          }
          opts?.onPressStart?.()
          if (opts?.disabled) return
          const pt = getViewportTouchPoint(event)
          gestureRef.current = {
            key,
            startX: pt?.x ?? 0,
            startY: pt?.y ?? 0,
            moved: false,
            slopPx
          }
          setPressedKey(key)
        },

        onTouchMove: (event: TolerantTouchEvent) => {
          const gesture = gestureRef.current
          if (!gesture || gesture.key !== key || gesture.moved) return
          const pt = getViewportTouchPoint(event)
          if (!pt) return
          if (Math.hypot(pt.x - gesture.startX, pt.y - gesture.startY) > gesture.slopPx) {
            gesture.moved = true
            setPressedKey((prev) => (prev === key ? null : prev))
            opts?.onPressEnd?.()
          }
        },

        onTouchEnd: (event: TolerantTouchEvent) => {
          const gesture = gestureRef.current
          if (gesture && gesture.key === key) {
            gestureRef.current = null
          }
          setPressedKey((prev) => (prev === key ? null : prev))
          opts?.onPressEnd?.()

          if (opts?.disabled) return
          if (!gesture || gesture.key !== key || gesture.moved) return

          const pt = getViewportTouchPoint(event)
          if (pt && Math.hypot(pt.x - gesture.startX, pt.y - gesture.startY) > gesture.slopPx) {
            return
          }
          if (opts?.shouldTrigger && !opts.shouldTrigger()) {
            return
          }

          event?.stopPropagation?.()
          lastTriggerRef.current = { key, at: Date.now() }
          action(event)
        },

        onTouchCancel: () => {
          if (gestureRef.current?.key === key) {
            gestureRef.current = null
          }
          setPressedKey((prev) => (prev === key ? null : prev))
          opts?.onPressEnd?.()
        },

        onClick: (event: TolerantTouchEvent) => {
          if (stopPropagation) {
            event?.stopPropagation?.()
          }
          if (opts?.disabled) return
          const rec = lastTriggerRef.current
          if (rec.key === key && Date.now() - rec.at < dedupMs) {
            event?.stopPropagation?.()
            return
          }
          if (opts?.shouldTrigger && !opts.shouldTrigger()) {
            return
          }
          event?.stopPropagation?.()
          action(event)
        }
      }
    },
    [dedupMs, defaultSlopPx]
  )

  return {
    pressedKey,
    bindTap,
    wasRecentlyTriggered,
    resetTap
  }
}
