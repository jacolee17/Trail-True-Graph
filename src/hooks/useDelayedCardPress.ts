import { useCallback, useEffect, useRef, useState } from 'react'

/**
 * Delays card press visual feedback by `delayMs` (default 100ms) so quick
 * swipes never flash a pressed state, and immediately clears any active
 * press feedback the moment scrolling begins (via `cancelPress`) or the
 * touch cancels.
 */
export function useDelayedCardPress(delayMs = 100, releaseStayMs = 50) {
  const [pressedId, setPressedId] = useState<string | null>(null)
  const pressedIdRef = useRef<string | null>(null)
  const pendingIdRef = useRef<string | null>(null)
  const delayTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const releaseTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  const clearTimers = useCallback(() => {
    if (delayTimerRef.current) {
      clearTimeout(delayTimerRef.current)
      delayTimerRef.current = null
    }
    if (releaseTimerRef.current) {
      clearTimeout(releaseTimerRef.current)
      releaseTimerRef.current = null
    }
  }, [])

  const cancelPress = useCallback(() => {
    clearTimers()
    pendingIdRef.current = null
    if (pressedIdRef.current !== null) {
      pressedIdRef.current = null
      setPressedId(null)
    }
  }, [clearTimers])

  const handlePressStart = useCallback(
    (id: string) => {
      clearTimers()
      pendingIdRef.current = id
      if (pressedIdRef.current !== null) {
        pressedIdRef.current = null
        setPressedId(null)
      }
      delayTimerRef.current = setTimeout(() => {
        delayTimerRef.current = null
        if (pendingIdRef.current !== id) return
        pressedIdRef.current = id
        setPressedId(id)
      }, delayMs)
    },
    [clearTimers, delayMs]
  )

  const handlePressEnd = useCallback(() => {
    if (delayTimerRef.current) {
      clearTimeout(delayTimerRef.current)
      delayTimerRef.current = null
    }
    pendingIdRef.current = null
    if (pressedIdRef.current === null) return
    if (releaseStayMs <= 0) {
      pressedIdRef.current = null
      setPressedId(null)
      return
    }
    if (releaseTimerRef.current) {
      clearTimeout(releaseTimerRef.current)
    }
    releaseTimerRef.current = setTimeout(() => {
      releaseTimerRef.current = null
      if (pendingIdRef.current !== null) return
      if (pressedIdRef.current !== null) {
        pressedIdRef.current = null
        setPressedId(null)
      }
    }, releaseStayMs)
  }, [releaseStayMs])

  useEffect(() => {
    return () => {
      clearTimers()
    }
  }, [clearTimers])

  return {
    pressedId,
    handlePressStart,
    handlePressEnd,
    cancelPress
  }
}
