import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Image, ScrollView, Swiper, SwiperItem, Text, View } from '@tarojs/components'
import Taro from '@tarojs/taro'
import classnames from 'classnames'
import type { ProfilePoint, RiskTone, RouteSegment } from '@/types/route'
import { getEvidenceCategory } from '@/utils/riskEngine'
import styles from './index.module.scss'

interface ElevationProfileWorkbenchProps {
  distanceKm: number
  segments: RouteSegment[]
  viewAZones?: RouteSegment[]
  profilePoints?: ProfilePoint[]
  selectedSegmentId?: string
  focusSegmentId?: string
  focusKm?: number
  focusNonce?: number
  refreshNonce?: number
  enterReady?: boolean
  onSelectSegment: (segment: RouteSegment) => void
}

const IS_WEAPP = process.env.TARO_ENV === 'weapp'

const TONE_COLOR: Record<RiskTone, string> = {
  safe: '#4d7d66',
  caution: '#b58b3c',
  uncertain: '#bc6c4d',
  critical: '#a64b42',
  extreme: '#7a1c1c',
  unknown: '#6d726e'
}

const TONE_COLOR_HIGHLIGHT: Record<RiskTone, string> = {
  safe: '#2f8562',
  caution: '#cc9324',
  uncertain: '#d4693d',
  critical: '#c4453b',
  extreme: '#9e2424',
  unknown: '#4a5c54'
}

const TONE_BG: Record<RiskTone, string> = {
  safe: 'rgba(77, 125, 102, 0.08)',
  caution: 'rgba(181, 139, 60, 0.09)',
  uncertain: 'rgba(188, 108, 77, 0.10)',
  critical: 'rgba(166, 75, 66, 0.12)',
  extreme: 'rgba(122, 28, 28, 0.19)',
  unknown: 'rgba(109, 114, 110, 0.08)'
}

const TONE_BG_ACTIVE: Record<RiskTone, string> = {
  safe: 'rgba(77, 125, 102, 0.17)',
  caution: 'rgba(181, 139, 60, 0.19)',
  uncertain: 'rgba(188, 108, 77, 0.20)',
  critical: 'rgba(166, 75, 66, 0.22)',
  extreme: 'rgba(122, 28, 28, 0.28)',
  unknown: 'rgba(109, 114, 110, 0.16)'
}

const TRACK_PAD_X = 22
const MAIN_HEIGHT = 156
const MINI_HEIGHT = 48
const B64_CHARS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'

/** Pure-JS ASCII Base64 encoder (safe on all WeChat Mini Program runtimes without btoa/Buffer). */
const encodeBase64Ascii = (input: string): string => {
  let out = ''
  const len = input.length
  let i = 0
  while (i < len) {
    const c1 = input.charCodeAt(i++) & 0xff
    if (i === len) {
      out += B64_CHARS[c1 >> 2] + B64_CHARS[(c1 & 0x3) << 4] + '=='
      break
    }
    const c2 = input.charCodeAt(i++) & 0xff
    if (i === len) {
      out +=
        B64_CHARS[c1 >> 2] +
        B64_CHARS[((c1 & 0x3) << 4) | (c2 >> 4)] +
        B64_CHARS[(c2 & 0xf) << 2] +
        '='
      break
    }
    const c3 = input.charCodeAt(i++) & 0xff
    out +=
      B64_CHARS[c1 >> 2] +
      B64_CHARS[((c1 & 0x3) << 4) | (c2 >> 4)] +
      B64_CHARS[((c2 & 0xf) << 2) | (c3 >> 6)] +
      B64_CHARS[c3 & 0x3f]
  }
  return out
}

const svgToDataUri = (svg: string): string =>
  `data:image/svg+xml;base64,${encodeBase64Ascii(svg)}`

const f1 = (v: number): string => (Math.round(v * 10) / 10).toString()

const gradePctToDeg = (gradePct: number): number =>
  Math.round((Math.atan(Math.max(0, gradePct) / 100) * 180) / Math.PI)

const LEGACY_STEEP_GRADE_RE = /(急升|急降)\s*(\d+(?:\.\d+)?)%(?!）)/g

/** Convert legacy "急升 52.0%" copy to unambiguous "急升约 27°（坡度 52.0%）" on render. */
const formatEvidenceSummary = (summary: string): string =>
  summary.replace(LEGACY_STEEP_GRADE_RE, (_match, dir: string, pctStr: string) => {
    const pct = Number(pctStr)
    if (!Number.isFinite(pct)) return `${dir} ${pctStr}%`
    return `${dir}约 ${gradePctToDeg(pct)}°（坡度 ${pctStr}%）`
  })

const getWindowMetrics = (): { pixelRatio: number; windowWidth: number } => {
  try {
    const info =
      typeof (Taro as any).getWindowInfo === 'function'
        ? (Taro as any).getWindowInfo()
        : Taro.getSystemInfoSync()
    return {
      pixelRatio: Math.min(3, info?.pixelRatio || 2),
      windowWidth: info?.windowWidth || 375
    }
  } catch {
    return { pixelRatio: 2, windowWidth: 375 }
  }
}

const getInitialViewportWidth = (): number => {
  const { windowWidth } = getWindowMetrics()
  // Page horizontal padding is 42rpx (~21px) and profileCard expands by -26rpx (~-13px) on each side
  return Math.max(260, Math.round(windowWidth - 16))
}

const interpolateElevationAtKm = (
  points: Array<{ distanceKm: number; elevationM: number }>,
  targetKm: number
): number => {
  if (!points.length) return 0
  if (targetKm <= points[0].distanceKm) return points[0].elevationM
  const last = points[points.length - 1]
  if (targetKm >= last.distanceKm) return last.elevationM
  let lo = 0
  let hi = points.length - 1
  while (lo + 1 < hi) {
    const mid = (lo + hi) >> 1
    if (points[mid].distanceKm <= targetKm) {
      lo = mid
    } else {
      hi = mid
    }
  }
  const p0 = points[lo]
  const p1 = points[hi]
  const span = p1.distanceKm - p0.distanceKm
  if (span <= 1e-6) return p0.elevationM
  const t = Math.max(0, Math.min(1, (targetKm - p0.distanceKm) / span))
  return p0.elevationM + (p1.elevationM - p0.elevationM) * t
}

const buildEndpointBadgeSvg = (
  rawX: number,
  rawY: number,
  canvasWidth: number,
  canvasHeight: number,
  kind: 'start' | 'finish',
  offsetX = 0
): string => {
  const r = 12
  const cx = Math.max(r + 3, Math.min(canvasWidth - r - 3, rawX)) - offsetX
  const cy = Math.max(r + 3, Math.min(canvasHeight - r - 3, rawY))

  const parts: string[] = [
    `<circle cx="${f1(cx)}" cy="${f1(cy + 1.5)}" r="13" fill="rgba(29,41,36,0.11)"/>`,
    `<circle cx="${f1(cx)}" cy="${f1(cy)}" r="${r}" fill="#ffffff" stroke="#d4ddd7" stroke-width="1.4"/>`
  ]

  if (kind === 'start') {
    const poleX = cx - 3.5
    const topY = cy - 6
    const botY = cy + 6
    parts.push(
      `<line x1="${f1(poleX)}" y1="${f1(topY)}" x2="${f1(poleX)}" y2="${f1(botY)}" stroke="#28483d" stroke-width="1.6" stroke-linecap="round"/>`,
      `<polygon points="${f1(poleX + 0.6)},${f1(topY + 0.2)} ${f1(cx + 6)},${f1(topY + 3.4)} ${f1(poleX + 0.6)},${f1(topY + 6.8)}" fill="#c9543f"/>`
    )
  } else {
    const poleX = cx - 4.5
    const topY = cy - 6
    const botY = cy + 6
    const flagX = poleX + 1.2
    const flagY = topY + 0.4
    const cols = 3
    const rows = 2
    const cellW = 3
    const cellH = 3.2
    parts.push(
      `<line x1="${f1(poleX)}" y1="${f1(topY)}" x2="${f1(poleX)}" y2="${f1(botY)}" stroke="#1d2924" stroke-width="1.6" stroke-linecap="round"/>`
    )
    for (let row = 0; row < rows; row += 1) {
      for (let col = 0; col < cols; col += 1) {
        const fill = (row + col) % 2 === 0 ? '#1d2924' : '#ffffff'
        parts.push(
          `<rect x="${f1(flagX + col * cellW)}" y="${f1(flagY + row * cellH)}" width="${f1(cellW)}" height="${f1(cellH)}" fill="${fill}"/>`
        )
      }
    }
    parts.push(
      `<rect x="${f1(flagX)}" y="${f1(flagY)}" width="${f1(cols * cellW)}" height="${f1(rows * cellH)}" fill="none" stroke="#1d2924" stroke-width="0.8"/>`
    )
  }
  return parts.join('')
}

const buildColoredStrokePaths = (
  segments: Array<{ x1: number; y1: number; x2: number; y2: number; tone: RiskTone }>,
  strokeWidth: number,
  strokeOpacity = 1
): string => {
  if (!segments.length) return ''
  const opacityAttr = strokeOpacity < 0.999 ? ` stroke-opacity="${strokeOpacity}"` : ''
  const out: string[] = []
  let curTone = segments[0].tone
  let d = `M${f1(segments[0].x1)} ${f1(segments[0].y1)}L${f1(segments[0].x2)} ${f1(segments[0].y2)}`
  let lastX = segments[0].x2
  let lastY = segments[0].y2

  for (let i = 1; i < segments.length; i += 1) {
    const seg = segments[i]
    if (seg.tone === curTone) {
      if (Math.abs(seg.x1 - lastX) < 0.05 && Math.abs(seg.y1 - lastY) < 0.05) {
        d += `L${f1(seg.x2)} ${f1(seg.y2)}`
      } else {
        d += `M${f1(seg.x1)} ${f1(seg.y1)}L${f1(seg.x2)} ${f1(seg.y2)}`
      }
    } else {
      const w = curTone === 'extreme' ? strokeWidth + 0.5 : strokeWidth
      out.push(
        `<path d="${d}" fill="none" stroke="${TONE_COLOR[curTone]}"${opacityAttr} stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round"/>`
      )
      curTone = seg.tone
      d = `M${f1(seg.x1)} ${f1(seg.y1)}L${f1(seg.x2)} ${f1(seg.y2)}`
    }
    lastX = seg.x2
    lastY = seg.y2
  }
  const finalW = curTone === 'extreme' ? strokeWidth + 0.5 : strokeWidth
  out.push(
    `<path d="${d}" fill="none" stroke="${TONE_COLOR[curTone]}"${opacityAttr} stroke-width="${finalW}" stroke-linecap="round" stroke-linejoin="round"/>`
  )
  return out.join('')
}

const mergeSegmentsByRisk = (segments: RouteSegment[]): RouteSegment[] => {
  if (!segments.length) return []
  const merged: RouteSegment[] = []
  segments.forEach((seg) => {
    const prev = merged[merged.length - 1]
    const prevKey = prev?.zoneKey ?? prev?.road.tone
    const segKey = seg.zoneKey ?? seg.road.tone
    if (prev && prevKey === segKey) {
      const seen = new Set(prev.evidence.map((e) => e.summary))
      const combinedEvidence = [...prev.evidence]
      seg.evidence.forEach((ev) => {
        if (!seen.has(ev.summary)) {
          seen.add(ev.summary)
          combinedEvidence.push(ev)
        }
      })
      const startKm = prev.startKm
      const endKm = seg.endKm
      const maxSlope =
        prev.maxSlopePercent !== undefined && seg.maxSlopePercent !== undefined
          ? Math.max(prev.maxSlopePercent, seg.maxSlopePercent)
          : (prev.maxSlopePercent ?? seg.maxSlopePercent)
      const ascentM =
        prev.ascentM !== undefined || seg.ascentM !== undefined
          ? (prev.ascentM ?? 0) + (seg.ascentM ?? 0)
          : undefined
      const descentM =
        prev.descentM !== undefined || seg.descentM !== undefined
          ? (prev.descentM ?? 0) + (seg.descentM ?? 0)
          : undefined
      merged[merged.length - 1] = {
        ...prev,
        id: prev.id,
        startKm,
        endKm,
        label: `${Number(startKm.toFixed(1))}–${Number(endKm.toFixed(1))} km`,
        ascentM,
        descentM,
        maxSlopePercent: maxSlope,
        road: seg.priority >= prev.priority ? seg.road : prev.road,
        conclusion: seg.priority >= prev.priority ? seg.conclusion : prev.conclusion,
        evidence: combinedEvidence,
        priority: Math.max(prev.priority, seg.priority)
      }
      return
    }
    merged.push({ ...seg, evidence: [...seg.evidence] })
  })
  return merged
}

const ElevationProfileWorkbench: React.FC<ElevationProfileWorkbenchProps> = ({
  distanceKm,
  segments,
  viewAZones,
  profilePoints,
  selectedSegmentId,
  focusSegmentId,
  focusKm,
  focusNonce = 0,
  refreshNonce = 0,
  enterReady = true,
  onSelectSegment
}) => {
  const riskZones = useMemo(() => {
    if (viewAZones && viewAZones.length > 0) {
      return viewAZones
    }
    return mergeSegmentsByRisk(segments)
  }, [segments, viewAZones])

  const totalKm = useMemo(() => {
    const segMax = riskZones.reduce((max, seg) => Math.max(max, seg.endKm), 0)
    return Math.max(0.1, distanceKm || segMax || 1)
  }, [distanceKm, riskZones])

  const trackWidth = useMemo(() => {
    return Math.max(760, Math.min(1320, Math.round(totalKm * 24 + TRACK_PAD_X * 2)))
  }, [totalKm])

  const validPoints = useMemo(() => {
    const raw = (profilePoints || []).filter(
      (pt): pt is { distanceKm: number; elevationM: number } =>
        typeof pt.elevationM === 'number' && Number.isFinite(pt.elevationM)
    )
    if (raw.length >= 2) return raw
    return [
      { distanceKm: 0, elevationM: 0 },
      { distanceKm: totalKm, elevationM: 0 }
    ]
  }, [profilePoints, totalKm])

  const hasElevation = useMemo(
    () =>
      (profilePoints || []).some(
        (pt) => typeof pt.elevationM === 'number' && Number.isFinite(pt.elevationM)
      ),
    [profilePoints]
  )

  const elevationBounds = useMemo(() => {
    const values = validPoints.map((pt) => pt.elevationM)
    const min = Math.min(...values)
    const max = Math.max(...values)
    return { min, max, span: Math.max(1, max - min) }
  }, [validPoints])

  const initialVpWidth = useMemo(() => getInitialViewportWidth(), [])
  const initialMiniWidth = Math.max(220, initialVpWidth - 26)
  const [viewportWidth, setViewportWidth] = useState(initialVpWidth)
  const [minimapWidth, setMinimapWidth] = useState(initialMiniWidth)
  const [scrollLeft, setScrollLeft] = useState(0)
  const [windowRatio, setWindowRatio] = useState(() => ({
    left: 0,
    width: Math.min(1, Math.max(0.14, initialVpWidth / Math.max(760, trackWidth)))
  }))
  const currentScrollLeftRef = useRef(0)
  const minimapWidthRef = useRef(initialMiniWidth)
  minimapWidthRef.current = minimapWidth
  const lastWindowRatioRef = useRef<{ left: number; width: number }>({
    left: 0,
    width: Math.min(1, Math.max(0.14, initialVpWidth / Math.max(760, trackWidth)))
  })
  const tapTouchRef = useRef<{
    segId: string
    x: number
    y: number
    t: number
    moved: boolean
  } | null>(null)
  const lastFastTapAtRef = useRef(0)
  const minimapRectRef = useRef<{ left: number; width: number }>({
    left: 0,
    width: initialMiniWidth
  })
  const instanceId = useRef(`epw-${Math.random().toString(36).slice(2, 8)}`).current
  const viewportId = `${instanceId}-vp`
  const minimapId = `${instanceId}-mm`
  const minimapWindowId = `${instanceId}-mw`

  const selectedSegment = useMemo(() => {
    const direct = riskZones.find((seg) => seg.id === selectedSegmentId)
    if (direct) return direct
    const matchedRaw = segments.find((seg) => seg.id === selectedSegmentId)
    if (matchedRaw) {
      const overlapping = riskZones.find(
        (zone) => zone.endKm > matchedRaw.startKm && zone.startKm < matchedRaw.endKm
      )
      if (overlapping) return overlapping
    }
    return riskZones[0]
  }, [riskZones, segments, selectedSegmentId])

  const segmentToneAtKm = useCallback(
    (km: number): RiskTone => {
      const hit =
        riskZones.find((seg) => km >= seg.startKm && km <= seg.endKm) ||
        riskZones[riskZones.length - 1]
      return hit?.road.tone || 'unknown'
    },
    [riskZones]
  )

  const h5DampRef = useRef({
    initialized: false,
    currentX: 0,
    targetX: 0,
    velocity: 0,
    scrollVelocity: 0,
    scrollVelocityAt: 0,
    lastSampleAt: 0,
    winW: 80,
    maxWinX: 0,
    smoothTime: 0.02,
    rafId: 0,
    lastFrameAt: 0
  })

  useEffect(() => {
    return () => {
      if (h5DampRef.current.rafId && typeof cancelAnimationFrame === 'function') {
        cancelAnimationFrame(h5DampRef.current.rafId)
        h5DampRef.current.rafId = 0
      }
    }
  }, [])

  const syncDomMinimapTransform = useCallback(
    (
      currentLeft: number,
      currentViewportW: number,
      commitState = false,
      smoothTime = 0,
      forceDamp = false
    ) => {
      const visibleRatio = Math.min(1, Math.max(0.14, currentViewportW / trackWidth))
      const maxScroll = Math.max(0, trackWidth - currentViewportW)
      const clampedLeft = maxScroll > 0 ? Math.max(0, Math.min(currentLeft, maxScroll)) : 0
      const leftRatio = maxScroll > 0 ? (clampedLeft / maxScroll) * (1 - visibleRatio) : 0

      if (!IS_WEAPP && typeof document !== 'undefined') {
        const el = document.getElementById(minimapWindowId)
        if (el) {
          const mmW = Math.max(1, minimapWidthRef.current)
          const winW = mmW * visibleRatio
          const maxWinX = Math.max(0, mmW - winW)
          const targetX = maxWinX * (maxScroll > 0 ? clampedLeft / maxScroll : 0)
          const damp = h5DampRef.current
          const nowTs = Date.now()
          damp.winW = winW
          damp.maxWinX = maxWinX
          damp.targetX = targetX

          const paint = (x: number) => {
            const node = document.getElementById(minimapWindowId)
            if (!node) return
            node.style.width = `${damp.winW.toFixed(2)}px`
            node.style.transition = 'none'
            node.style.transform = `translate3d(${x.toFixed(2)}px, 0, 0)`
          }

          const delta = targetX - damp.currentX
          const dist = Math.abs(delta)
          if (
            smoothTime > 0 &&
            damp.initialized &&
            (forceDamp || dist <= 18) &&
            typeof requestAnimationFrame === 'function'
          ) {
            damp.smoothTime = smoothTime
            damp.lastSampleAt = nowTs
            if (!damp.rafId) {
              damp.lastFrameAt = nowTs
              if (
                !forceDamp &&
                damp.scrollVelocity &&
                damp.scrollVelocityAt &&
                nowTs - damp.scrollVelocityAt <= 85 &&
                delta * damp.scrollVelocity > 0
              ) {
                damp.velocity = damp.scrollVelocity
              }
              damp.scrollVelocity = 0
              const tick = () => {
                const now = Date.now()
                const dt = Math.min(0.05, Math.max(0.008, (now - damp.lastFrameAt) / 1000))
                damp.lastFrameAt = now
                const omega = 2.0 / Math.max(0.0001, damp.smoothTime)
                const x = omega * dt
                const exp = 1.0 / (1.0 + x + 0.48 * x * x + 0.235 * x * x * x)
                const change = damp.currentX - damp.targetX
                const temp = (damp.velocity + omega * change) * dt
                let nextVel = (damp.velocity - omega * temp) * exp
                let nextX = damp.targetX + (change + temp) * exp
                const origMinusCurrent = damp.targetX - damp.currentX
                const outMinusOrig = nextX - damp.targetX
                if (
                  (origMinusCurrent > 0 && outMinusOrig > 0) ||
                  (origMinusCurrent < 0 && outMinusOrig < 0)
                ) {
                  nextX = damp.targetX
                  nextVel = 0
                }
                nextX = Math.max(0, Math.min(damp.maxWinX, nextX))
                if ((nextX <= 0 && nextVel < 0) || (nextX >= damp.maxWinX && nextVel > 0)) {
                  nextVel = 0
                }
                if (Math.abs(damp.targetX - nextX) < 0.08 && Math.abs(nextVel) < 1.5) {
                  damp.currentX = damp.targetX
                  damp.velocity = 0
                  damp.scrollVelocity = 0
                  damp.rafId = 0
                  paint(damp.targetX)
                  return
                }
                damp.currentX = nextX
                damp.velocity = nextVel
                paint(nextX)
                damp.rafId = requestAnimationFrame(tick)
              }
              damp.rafId = requestAnimationFrame(tick)
            }
          } else {
            if (damp.rafId && typeof cancelAnimationFrame === 'function') {
              cancelAnimationFrame(damp.rafId)
              damp.rafId = 0
            }
            if (smoothTime > 0 && damp.initialized) {
              const dtSec = damp.lastSampleAt
                ? Math.min(0.05, Math.max(0.008, (nowTs - damp.lastSampleAt) / 1000))
                : 0.0166
              damp.scrollVelocity = Math.max(-1800, Math.min(1800, delta / dtSec))
              damp.scrollVelocityAt = nowTs
            } else {
              damp.scrollVelocity = 0
              damp.scrollVelocityAt = 0
            }
            damp.initialized = true
            damp.currentX = targetX
            damp.velocity = 0
            damp.lastSampleAt = nowTs
            paint(targetX)
          }
          if (!commitState) {
            lastWindowRatioRef.current = { left: leftRatio, width: visibleRatio }
            return
          }
        }
      }

      const prev = lastWindowRatioRef.current
      if (
        !commitState &&
        Math.abs(leftRatio - prev.left) < 0.002 &&
        Math.abs(visibleRatio - prev.width) < 0.002
      ) {
        return
      }
      lastWindowRatioRef.current = { left: leftRatio, width: visibleRatio }
      setWindowRatio({ left: leftRatio, width: visibleRatio })
    },
    [minimapWindowId, trackWidth]
  )

  const handleNativeMetrics = useCallback(
    (event: { detail?: { viewportWidth?: number; minimapWidth?: number } }) => {
      const nextVp = event?.detail?.viewportWidth
      const nextMm = event?.detail?.minimapWidth
      if (typeof nextVp === 'number' && nextVp > 0) {
        setViewportWidth((prev) => (prev === nextVp ? prev : nextVp))
      }
      if (typeof nextMm === 'number' && nextMm > 0) {
        minimapRectRef.current = { ...minimapRectRef.current, width: nextMm }
        setMinimapWidth((prev) => (prev === nextMm ? prev : nextMm))
      }
    },
    []
  )

  const measureContainers = useCallback(() => {
    if (IS_WEAPP) return
    Taro.createSelectorQuery()
      .select(`#${viewportId}`)
      .boundingClientRect()
      .select(`#${minimapId}`)
      .boundingClientRect()
      .exec((res) => {
        const vpRect = res?.[0]
        const mmRect = res?.[1]
        if (vpRect?.width && vpRect.width > 0) {
          const nextVp = Math.round(vpRect.width)
          setViewportWidth(nextVp)
          syncDomMinimapTransform(currentScrollLeftRef.current, nextVp, true)
        }
        if (mmRect?.width && mmRect.width > 0) {
          const nextMm = Math.round(mmRect.width)
          minimapRectRef.current = { left: mmRect.left || 0, width: nextMm }
          setMinimapWidth(nextMm)
        }
      })
  }, [minimapId, syncDomMinimapTransform, viewportId])

  const plotW = trackWidth - TRACK_PAD_X * 2

  // Precomputed segment rectangles shared by background bands, active outline, and tap hit zones
  const zoneBoxes = useMemo(() => {
    const safePlotW = Math.max(1, plotW)
    return riskZones.map((seg, idx) => {
      const rawLeft = Math.round(
        TRACK_PAD_X + (Math.min(totalKm, Math.max(0, seg.startKm)) / totalKm) * safePlotW
      )
      const rawRight = Math.round(
        TRACK_PAD_X + (Math.min(totalKm, Math.max(0, seg.endKm)) / totalKm) * safePlotW
      )
      const left = idx === 0 ? 0 : rawLeft
      const right = idx === riskZones.length - 1 ? trackWidth : rawRight
      return {
        segment: seg,
        left,
        width: Math.max(1, right - left),
        hitWidth: Math.max(16, right - left)
      }
    })
  }, [plotW, riskZones, totalKm, trackWidth])

  const activeZoneBox = useMemo(
    () => zoneBoxes.find((box) => box.segment.id === selectedSegment?.id) || null,
    [zoneBoxes, selectedSegment?.id]
  )

  // Static Pure-DOM SVG elevation curve (zero dependency on selectedSegment?.id -> zero re-encode/re-decode lag on segment tap!)
  const mainSvgUri = useMemo(() => {
    const width = trackWidth
    const height = MAIN_HEIGHT
    const padTop = 18
    const curveBottomPad = 16
    const safePlotW = Math.max(1, width - TRACK_PAD_X * 2)
    const plotH = Math.max(1, height - padTop - curveBottomPad)
    const xOf = (km: number) =>
      TRACK_PAD_X + (Math.min(totalKm, Math.max(0, km)) / totalKm) * safePlotW
    const yOf = (elev: number) =>
      hasElevation
        ? padTop + (1 - (elev - elevationBounds.min) / elevationBounds.span) * plotH
        : padTop + plotH * 0.55

    const layers: string[] = [
      `<defs>` +
        `<linearGradient id="epwFill" x1="0" y1="0" x2="0" y2="1">` +
        `<stop offset="0%" stop-color="#28483d" stop-opacity="0.16"/>` +
        `<stop offset="100%" stop-color="#28483d" stop-opacity="0.02"/>` +
        `</linearGradient>` +
        `<pattern id="epwHazardHatch" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">` +
        `<line x1="0" y1="0" x2="0" y2="8" stroke="#7a1c1c" stroke-opacity="0.18" stroke-width="1.5"/>` +
        `</pattern>` +
        `</defs>`
    ]

    // 1. Static extreme/coupled-danger diagonal hatch overlay (solid risk tint bands are rendered in DOM behind SVG)
    zoneBoxes.forEach(({ segment: seg, left, width: bandW }) => {
      if (seg.road.tone === 'extreme' || seg.coupledDanger) {
        layers.push(
          `<rect x="${left}" y="0" width="${bandW}" height="${height}" fill="url(#epwHazardHatch)"/>`
        )
      }
    })

    // 2. Terrain area fill
    const firstPt = validPoints[0]
    const lastPt = validPoints[validPoints.length - 1]
    const areaParts: string[] = [`M0 ${f1(yOf(firstPt.elevationM))}`]
    validPoints.forEach((pt) => {
      areaParts.push(`L${f1(xOf(pt.distanceKm))} ${f1(yOf(pt.elevationM))}`)
    })
    areaParts.push(`L${width} ${f1(yOf(lastPt.elevationM))}L${width} ${height}L0 ${height}Z`)
    layers.push(`<path d="${areaParts.join('')}" fill="url(#epwFill)"/>`)

    // 3. Risk-colored elevation stroke (grouped by tone into compact vector paths)
    const strokeSegs: Array<{ x1: number; y1: number; x2: number; y2: number; tone: RiskTone }> = [
      {
        x1: 0,
        y1: yOf(firstPt.elevationM),
        x2: xOf(firstPt.distanceKm),
        y2: yOf(firstPt.elevationM),
        tone: segmentToneAtKm(0)
      }
    ]
    for (let i = 1; i < validPoints.length; i += 1) {
      const prev = validPoints[i - 1]
      const curr = validPoints[i]
      const midKm = (prev.distanceKm + curr.distanceKm) / 2
      strokeSegs.push({
        x1: xOf(prev.distanceKm),
        y1: yOf(prev.elevationM),
        x2: xOf(curr.distanceKm),
        y2: yOf(curr.elevationM),
        tone: segmentToneAtKm(midKm)
      })
    }
    strokeSegs.push({
      x1: xOf(lastPt.distanceKm),
      y1: yOf(lastPt.elevationM),
      x2: width,
      y2: yOf(lastPt.elevationM),
      tone: segmentToneAtKm(totalKm)
    })
    layers.push(buildColoredStrokePaths(strokeSegs, 2.2, 0.36))

    // 4. Bottom tick marks aligned with risk-zone axis labels
    const tickKms = [0, ...riskZones.map((s) => s.endKm)]
    tickKms.forEach((km) => {
      const tx = f1(xOf(km))
      layers.push(
        `<line x1="${tx}" y1="${height - 5}" x2="${tx}" y2="${height}" stroke="rgba(29,41,36,0.18)" stroke-width="1"/>`
      )
    })

    const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">${layers.join('')}</svg>`
    return svgToDataUri(svg)
  }, [
    elevationBounds.min,
    elevationBounds.span,
    hasElevation,
    riskZones,
    segmentToneAtKm,
    totalKm,
    trackWidth,
    validPoints,
    zoneBoxes
  ])

  // Dedicated static start & finish flag badges painted above active curve highlight & outline
  const endpointBadges = useMemo(() => {
    const width = trackWidth
    const height = MAIN_HEIGHT
    const padTop = 18
    const curveBottomPad = 16
    const plotH = Math.max(1, height - padTop - curveBottomPad)
    const yOf = (elev: number) =>
      hasElevation
        ? padTop + (1 - (elev - elevationBounds.min) / elevationBounds.span) * plotH
        : padTop + plotH * 0.55

    const firstPt = validPoints[0]
    const lastPt = validPoints[validPoints.length - 1]
    const BADGE_SIZE = 32
    const HALF = BADGE_SIZE / 2
    const clampX = (x: number) => Math.max(15, Math.min(width - 15, x))
    const clampY = (y: number) => Math.max(15, Math.min(height - 15, y))

    const startCx = clampX(TRACK_PAD_X)
    const startCy = clampY(yOf(firstPt.elevationM))
    const finishCx = clampX(width - TRACK_PAD_X)
    const finishCy = clampY(yOf(lastPt.elevationM))

    const makeBadgeUri = (kind: 'start' | 'finish') =>
      svgToDataUri(
        `<svg xmlns="http://www.w3.org/2000/svg" width="${BADGE_SIZE}" height="${BADGE_SIZE}" viewBox="0 0 ${BADGE_SIZE} ${BADGE_SIZE}">` +
          buildEndpointBadgeSvg(HALF, HALF, BADGE_SIZE, BADGE_SIZE, kind) +
          `</svg>`
      )

    return [
      {
        key: 'start',
        left: Math.round(startCx - HALF),
        top: Math.round(startCy - HALF),
        size: BADGE_SIZE,
        uri: makeBadgeUri('start')
      },
      {
        key: 'finish',
        left: Math.round(finishCx - HALF),
        top: Math.round(finishCy - HALF),
        size: BADGE_SIZE,
        uri: makeBadgeUri('finish')
      }
    ]
  }, [elevationBounds.min, elevationBounds.span, hasElevation, trackWidth, validPoints])

  // Precomputed per-zone luminous trajectory highlight overlays strictly clipped inside each zone box (0ms opacity switch on tap)
  const zoneHighlightOverlays = useMemo(() => {
    const width = trackWidth
    const height = MAIN_HEIGHT
    const padTop = 18
    const curveBottomPad = 16
    const safePlotW = Math.max(1, width - TRACK_PAD_X * 2)
    const plotH = Math.max(1, height - padTop - curveBottomPad)
    const xOf = (km: number) =>
      TRACK_PAD_X + (Math.min(totalKm, Math.max(0, km)) / totalKm) * safePlotW
    const yOf = (elev: number) =>
      hasElevation
        ? padTop + (1 - (elev - elevationBounds.min) / elevationBounds.span) * plotH
        : padTop + plotH * 0.55

    const firstPt = validPoints[0]
    const lastPt = validPoints[validPoints.length - 1]

    return zoneBoxes.map(({ segment: seg, left, width: bandW }, idx) => {
      const isFirst = idx === 0
      const isLast = idx === zoneBoxes.length - 1
      // Inset by 1px inside the 2px activeOutline border so neither stroke nor glow ever protrudes past the box
      const inset = bandW >= 4 ? 1 : 0
      const svgLeft = left + inset
      const svgW = Math.max(1, bandW - inset * 2)

      const pts: Array<[number, number]> = []
      if (isFirst) {
        const y0 = yOf(firstPt.elevationM)
        pts.push([0, y0])
        const firstX = xOf(firstPt.distanceKm)
        if (firstX > 0.2) {
          pts.push([firstX, y0])
        }
      } else {
        pts.push([xOf(seg.startKm), yOf(interpolateElevationAtKm(validPoints, seg.startKm))])
      }

      const minInteriorKm = isFirst ? Math.max(seg.startKm, firstPt.distanceKm) : seg.startKm
      const maxInteriorKm = isLast ? Math.min(seg.endKm, lastPt.distanceKm) : seg.endKm
      for (let i = 0; i < validPoints.length; i += 1) {
        const pt = validPoints[i]
        if (pt.distanceKm > minInteriorKm + 1e-5 && pt.distanceKm < maxInteriorKm - 1e-5) {
          pts.push([xOf(pt.distanceKm), yOf(pt.elevationM)])
        }
      }

      if (isLast) {
        const yLast = yOf(lastPt.elevationM)
        const lastX = xOf(lastPt.distanceKm)
        if (lastX < width - 0.2) {
          pts.push([lastX, yLast])
        }
        pts.push([width, yLast])
      } else {
        pts.push([xOf(seg.endKm), yOf(interpolateElevationAtKm(validPoints, seg.endKm))])
      }

      const d = pts
        .map(([x, y], pIdx) => `${pIdx === 0 ? 'M' : 'L'}${f1(x - svgLeft)} ${f1(y)}`)
        .join('')

      const tone = seg.road.tone
      const color = TONE_COLOR_HIGHLIGHT[tone] || TONE_COLOR_HIGHLIGHT.unknown
      const coreW = tone === 'extreme' ? 4.0 : 3.6
      const haloW = tone === 'extreme' ? 7.4 : 6.8

      const parts: string[] = [
        `<defs><clipPath id="c"><rect x="0" y="0" width="${svgW}" height="${height}"/></clipPath></defs>`,
        `<g clip-path="url(#c)">`,
        `<path d="${d}" fill="none" stroke="${color}" stroke-opacity="0.16" stroke-width="${haloW}" stroke-linecap="butt" stroke-linejoin="round"/>`,
        `<path d="${d}" fill="none" stroke="${color}" stroke-width="${coreW}" stroke-linecap="butt" stroke-linejoin="round"/>`,
        `</g>`
      ]

      const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${svgW}" height="${height}" viewBox="0 0 ${svgW} ${height}" overflow="hidden">${parts.join('')}</svg>`
      return {
        segId: seg.id,
        left: svgLeft,
        width: svgW,
        uri: svgToDataUri(svg)
      }
    })
  }, [
    elevationBounds.min,
    elevationBounds.span,
    hasElevation,
    totalKm,
    trackWidth,
    validPoints,
    zoneBoxes
  ])

  // Pure-DOM SVG minimap sparkline
  const miniSvgUri = useMemo(() => {
    const width = Math.max(160, minimapWidth)
    const height = MINI_HEIGHT
    const padTop = 7
    const curveBottomPad = 2
    const safePlotW = Math.max(1, width)
    const plotH = Math.max(1, height - padTop - curveBottomPad)
    const xOf = (km: number) => (Math.min(totalKm, Math.max(0, km)) / totalKm) * safePlotW
    const yOf = (elev: number) =>
      hasElevation
        ? padTop + (1 - (elev - elevationBounds.min) / elevationBounds.span) * plotH
        : height * 0.55

    const areaParts: string[] = []
    validPoints.forEach((pt, idx) => {
      areaParts.push(`${idx === 0 ? 'M' : 'L'}${f1(xOf(pt.distanceKm))} ${f1(yOf(pt.elevationM))}`)
    })
    areaParts.push(`L${width} ${height}L0 ${height}Z`)

    const strokeSegs: Array<{ x1: number; y1: number; x2: number; y2: number; tone: RiskTone }> = []
    for (let i = 1; i < validPoints.length; i += 1) {
      const prev = validPoints[i - 1]
      const curr = validPoints[i]
      const midKm = (prev.distanceKm + curr.distanceKm) / 2
      strokeSegs.push({
        x1: xOf(prev.distanceKm),
        y1: yOf(prev.elevationM),
        x2: xOf(curr.distanceKm),
        y2: yOf(curr.elevationM),
        tone: segmentToneAtKm(midKm)
      })
    }

    const svg =
      `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">` +
      `<defs><linearGradient id="epwMiniFill" x1="0" y1="0" x2="0" y2="1">` +
      `<stop offset="0%" stop-color="#28483d" stop-opacity="0.16"/>` +
      `<stop offset="100%" stop-color="#28483d" stop-opacity="0.04"/>` +
      `</linearGradient></defs>` +
      `<path d="${areaParts.join('')}" fill="url(#epwMiniFill)"/>` +
      buildColoredStrokePaths(strokeSegs, 2.2) +
      `</svg>`
    return svgToDataUri(svg)
  }, [
    elevationBounds.min,
    elevationBounds.span,
    hasElevation,
    minimapWidth,
    segmentToneAtKm,
    totalKm,
    validPoints
  ])

  const viewportWidthRef = useRef(viewportWidth)
  viewportWidthRef.current = viewportWidth

  const computeFocusCenterPx = useCallback(
    (segId?: string, km?: number, vpW = viewportWidthRef.current): number => {
      const safePlotW = Math.max(1, plotW)
      let targetBox =
        (segId ? zoneBoxes.find((box) => box.segment.id === segId) : undefined) || null
      if (!targetBox && typeof km === 'number' && Number.isFinite(km)) {
        targetBox =
          zoneBoxes.find(
            (box) => km >= box.segment.startKm - 0.01 && km <= box.segment.endKm + 0.01
          ) || null
      }
      const kmPx =
        typeof km === 'number' && Number.isFinite(km)
          ? TRACK_PAD_X + (Math.min(totalKm, Math.max(0, km)) / totalKm) * safePlotW
          : null

      if (targetBox) {
        if (targetBox.width <= vpW || kmPx === null) {
          return Math.round(targetBox.left + targetBox.width / 2)
        }
        const halfVp = vpW / 2
        const minCenter = targetBox.left + halfVp
        const maxCenter = targetBox.left + targetBox.width - halfVp
        if (minCenter <= maxCenter) {
          return Math.round(Math.max(minCenter, Math.min(maxCenter, kmPx)))
        }
        return Math.round(kmPx)
      }
      if (kmPx !== null) {
        return Math.round(kmPx)
      }
      return -1
    },
    [plotW, totalKm, zoneBoxes]
  )

  const routeSignature = `${distanceKm}-${riskZones[0]?.id || ''}-${riskZones.length}`
  const scrollCmdSeqRef = useRef(0)
  const scrollCommand = useMemo(() => {
    scrollCmdSeqRef.current += 1
    const centerPx =
      focusNonce > 0
        ? computeFocusCenterPx(focusSegmentId || selectedSegmentId, focusKm, viewportWidthRef.current)
        : -1
    return {
      centerPx,
      seq: scrollCmdSeqRef.current
    }
    // Intentionally triggered only on route changes or an explicit focusNonce increment
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [routeSignature, focusNonce])

  useEffect(() => {
    if (IS_WEAPP) return
    const vpW = viewportWidthRef.current
    const maxScroll = Math.max(0, trackWidth - vpW)
    const nextLeft =
      scrollCommand.centerPx >= 0 && maxScroll > 0
        ? Math.round(Math.max(0, Math.min(maxScroll, scrollCommand.centerPx - vpW / 2)))
        : 0
    currentScrollLeftRef.current = nextLeft
    setScrollLeft(nextLeft)
    lastWindowRatioRef.current = { left: -1, width: -1 }
    syncDomMinimapTransform(nextLeft, vpW, true)
  }, [scrollCommand, syncDomMinimapTransform, trackWidth])

  useEffect(() => {
    if (IS_WEAPP) return
    if (typeof Taro.nextTick === 'function') {
      Taro.nextTick(measureContainers)
    }
    const timer = setTimeout(measureContainers, 260)
    return () => clearTimeout(timer)
  }, [measureContainers, refreshNonce])

  const [h5ScrollAnim, setH5ScrollAnim] = useState(false)
  const h5ScrubIgnoreUntilRef = useRef(0)
  const h5MinimapDragRef = useRef<{
    active: boolean
    mode: 'idle' | 'thumb' | 'track'
    moved: boolean
    startX: number
    startLocalX: number
    grabWinX: number
  }>({ active: false, mode: 'idle', moved: false, startX: 0, startLocalX: 0, grabWinX: 0 })

  const handleScroll = useCallback(
    (event: any) => {
      if (h5MinimapDragRef.current.active || Date.now() < h5ScrubIgnoreUntilRef.current) {
        return
      }
      const nextLeft = event?.detail?.scrollLeft ?? event?.target?.scrollLeft ?? 0
      currentScrollLeftRef.current = nextLeft
      syncDomMinimapTransform(nextLeft, viewportWidth, false, 0.02)
    },
    [syncDomMinimapTransform, viewportWidth]
  )

  const applyH5ScrubScrollLeft = useCallback(
    (nextScrollLeft: number, smoothTap: boolean) => {
      currentScrollLeftRef.current = nextScrollLeft
      setH5ScrollAnim(smoothTap)
      setScrollLeft(nextScrollLeft)
      if (smoothTap) {
        h5ScrubIgnoreUntilRef.current = Date.now() + 480
        syncDomMinimapTransform(nextScrollLeft, viewportWidth, false, 0.065, true)
      } else {
        h5ScrubIgnoreUntilRef.current = Date.now() + 320
        syncDomMinimapTransform(nextScrollLeft, viewportWidth, false, 0, false)
      }
    },
    [syncDomMinimapTransform, viewportWidth]
  )

  const scrubMinimap = useCallback(
    (clientX: number, smoothTap: boolean) => {
      const { left, width } = minimapRectRef.current
      if (!width) return
      const ratio = Math.max(0, Math.min(1, (clientX - left) / width))
      const maxScroll = Math.max(0, trackWidth - viewportWidth)
      const targetCenter = ratio * trackWidth
      const nextScrollLeft = Math.round(
        Math.max(0, Math.min(maxScroll, targetCenter - viewportWidth / 2))
      )
      applyH5ScrubScrollLeft(nextScrollLeft, smoothTap)
    },
    [applyH5ScrubScrollLeft, trackWidth, viewportWidth]
  )

  const handleSelectSegment = useCallback(
    (seg: RouteSegment) => {
      if (seg.id === selectedSegment?.id) return
      onSelectSegment(seg)
    },
    [onSelectSegment, selectedSegment?.id]
  )

  const handleHitTouchStart = useCallback((seg: RouteSegment, event: any) => {
    const touch = event?.touches?.[0] || event?.changedTouches?.[0]
    if (!touch) return
    tapTouchRef.current = {
      segId: seg.id,
      x: touch.clientX ?? touch.pageX ?? 0,
      y: touch.clientY ?? touch.pageY ?? 0,
      t: Date.now(),
      moved: false
    }
  }, [])

  const handleHitTouchMove = useCallback((event: any) => {
    const start = tapTouchRef.current
    if (!start || start.moved) return
    const touch = event?.touches?.[0] || event?.changedTouches?.[0]
    if (!touch) return
    const dx = (touch.clientX ?? touch.pageX ?? 0) - start.x
    const dy = (touch.clientY ?? touch.pageY ?? 0) - start.y
    if (Math.hypot(dx, dy) > 18) {
      start.moved = true
    }
  }, [])

  const handleHitTouchEnd = useCallback(
    (seg: RouteSegment, event: any) => {
      const start = tapTouchRef.current
      tapTouchRef.current = null
      if (!start || start.segId !== seg.id || start.moved) return
      const touch = event?.changedTouches?.[0]
      if (touch) {
        const dx = (touch.clientX ?? touch.pageX ?? 0) - start.x
        const dy = (touch.clientY ?? touch.pageY ?? 0) - start.y
        if (Math.hypot(dx, dy) > 18) return
      }
      lastFastTapAtRef.current = Date.now()
      handleSelectSegment(seg)
    },
    [handleSelectSegment]
  )

  const handleHitTouchCancel = useCallback(() => {
    tapTouchRef.current = null
  }, [])

  const handleHitClick = useCallback(
    (seg: RouteSegment) => {
      if (Date.now() - lastFastTapAtRef.current < 400) return
      handleSelectSegment(seg)
    },
    [handleSelectSegment]
  )

  const getH5ThumbGeometry = useCallback(() => {
    const { left, width } = minimapRectRef.current
    const maxScroll = Math.max(0, trackWidth - viewportWidth)
    const visibleRatio = Math.max(0.14, Math.min(1, viewportWidth / Math.max(1, trackWidth)))
    const winW = width * visibleRatio
    const maxWinX = Math.max(0, width - winW)
    const curWinX =
      maxScroll > 0.5
        ? (Math.max(0, Math.min(maxScroll, currentScrollLeftRef.current)) / maxScroll) * maxWinX
        : 0
    return { left, width, maxScroll, winW, maxWinX, curWinX }
  }, [trackWidth, viewportWidth])

  const handleMinimapTouchStart = useCallback(
    (event: any) => {
      const touch = event?.touches?.[0] || event?.changedTouches?.[0]
      const clientX = touch?.clientX ?? event?.detail?.x
      if (typeof clientX !== 'number') return
      const { left, winW, curWinX } = getH5ThumbGeometry()
      const localX = clientX - left
      const inThumb = localX >= curWinX - 4 && localX <= curWinX + winW + 4
      h5MinimapDragRef.current = {
        active: true,
        mode: inThumb ? 'thumb' : 'track',
        moved: false,
        startX: clientX,
        startLocalX: localX,
        grabWinX: curWinX
      }
    },
    [getH5ThumbGeometry]
  )

  const handleMinimapTouchMove = useCallback(
    (event: any) => {
      const touch = event?.touches?.[0] || event?.changedTouches?.[0]
      const clientX = touch?.clientX ?? event?.detail?.x
      if (typeof clientX !== 'number') return
      const drag = h5MinimapDragRef.current
      if (!drag.active || drag.mode === 'idle') return
      const dx = clientX - drag.startX
      if (!drag.moved) {
        if (Math.abs(dx) < 3) return
        drag.moved = true
      }
      if (drag.mode === 'thumb') {
        const { maxScroll, maxWinX } = getH5ThumbGeometry()
        if (maxScroll <= 0.5 || maxWinX <= 0.5) return
        const nextWinX = Math.max(0, Math.min(maxWinX, drag.grabWinX + dx))
        const nextScrollLeft = Math.round((nextWinX / maxWinX) * maxScroll)
        applyH5ScrubScrollLeft(nextScrollLeft, false)
        return
      }
      scrubMinimap(clientX, false)
    },
    [applyH5ScrubScrollLeft, getH5ThumbGeometry, scrubMinimap]
  )

  const handleMinimapTouchEnd = useCallback(() => {
    const drag = h5MinimapDragRef.current
    const wasTrackTap = drag.active && drag.mode === 'track' && !drag.moved
    const tapClientX = drag.startX
    h5MinimapDragRef.current = {
      active: false,
      mode: 'idle',
      moved: false,
      startX: 0,
      startLocalX: 0,
      grabWinX: 0
    }
    if (wasTrackTap) {
      scrubMinimap(tapClientX, true)
    }
  }, [scrubMinimap])

  const handleMinimapClick = useCallback(
    (event: any) => {
      const clientX = event?.clientX ?? event?.detail?.x
      if (typeof clientX !== 'number') return
      const { left, winW, curWinX } = getH5ThumbGeometry()
      const localX = clientX - left
      if (localX >= curWinX - 4 && localX <= curWinX + winW + 4) {
        return
      }
      scrubMinimap(clientX, true)
    },
    [getH5ThumbGeometry, scrubMinimap]
  )

  const boundaryTicks = useMemo(() => {
    const rawTicks: { km: number; left: number; label: string }[] = [
      { km: 0, left: TRACK_PAD_X, label: '0 km' }
    ]
    riskZones.forEach((seg) => {
      rawTicks.push({
        km: seg.endKm,
        left: TRACK_PAD_X + (Math.min(totalKm, seg.endKm) / totalKm) * plotW,
        label: `${Number(seg.endKm.toFixed(1))} km`
      })
    })
    if (rawTicks.length <= 2) return rawTicks

    // Guard against overlapping X-axis labels when hazard-driven zones are closely spaced
    const minGapPx = 46
    const lastTick = rawTicks[rawTicks.length - 1]
    const visible: { km: number; left: number; label: string }[] = [rawTicks[0]]
    for (let i = 1; i < rawTicks.length - 1; i += 1) {
      const candidate = rawTicks[i]
      const prevKept = visible[visible.length - 1]
      if (candidate.left - prevKept.left >= minGapPx && lastTick.left - candidate.left >= minGapPx) {
        visible.push(candidate)
      }
    }
    visible.push(lastTick)
    return visible
  }, [plotW, riskZones, totalKm])

  const selectedZoneIndex = useMemo(
    () => riskZones.findIndex((seg) => seg.id === selectedSegment?.id),
    [riskZones, selectedSegment?.id]
  )
  const safeZoneIndex = selectedZoneIndex >= 0 ? selectedZoneIndex : 0

  const [revealCommand, setRevealCommand] = useState({
    left: 0,
    right: 0,
    dir: 0,
    seq: 0
  })

  const estimateSlideHeightPx = useCallback((seg?: RouteSegment): number => {
    const evCount = seg?.evidence?.length || 1
    return Math.max(240, Math.min(540, 216 + evCount * 54))
  }, [])

  const enterOffscreenPx = useMemo(
    () => Math.max(375, Math.ceil(getWindowMetrics().windowWidth) + 16),
    []
  )
  const [detailEnterPhase, setDetailEnterPhase] = useState<'hidden' | 'entering' | 'done'>(
    'hidden'
  )
  const enterStartTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const enterDoneTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const [swiperCurrent, setSwiperCurrent] = useState(safeZoneIndex)
  const [swiperDuration, setSwiperDuration] = useState(240)
  const [swiperHeightPx, setSwiperHeightPx] = useState<number>(() =>
    estimateSlideHeightPx(selectedSegment)
  )
  const [swiperHeightReady, setSwiperHeightReady] = useState(false)
  const [jumpOverlay, setJumpOverlay] = useState<{
    key: number
    fromIdx: number
    toIdx: number
    dir: 1 | -1
  } | null>(null)
  const swiperLiveIdxRef = useRef(safeZoneIndex)
  const swiperCurrentRef = useRef(safeZoneIndex)
  swiperCurrentRef.current = swiperCurrent
  const programmaticTargetRef = useRef<number | null>(null)
  const cardHeightsRef = useRef<Record<number, number>>({})
  const syncFallbackTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const jumpSeqRef = useRef(0)
  const jumpTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  const clearJumpOverlay = useCallback(() => {
    if (jumpTimerRef.current) {
      clearTimeout(jumpTimerRef.current)
      jumpTimerRef.current = null
    }
    setJumpOverlay(null)
    setSwiperDuration(240)
  }, [])

  useEffect(() => {
    if (!enterReady || detailEnterPhase !== 'hidden' || enterStartTimerRef.current) return
    // Wait 120ms after Page.onReady so initial offscreen frame is painted, then slide in over 400ms
    enterStartTimerRef.current = setTimeout(() => {
      enterStartTimerRef.current = null
      setDetailEnterPhase('entering')
      enterDoneTimerRef.current = setTimeout(() => {
        enterDoneTimerRef.current = null
        setDetailEnterPhase('done')
      }, 460)
    }, 120)
  }, [detailEnterPhase, enterReady])

  useEffect(() => {
    return () => {
      if (enterStartTimerRef.current) {
        clearTimeout(enterStartTimerRef.current)
        enterStartTimerRef.current = null
      }
      if (enterDoneTimerRef.current) {
        clearTimeout(enterDoneTimerRef.current)
        enterDoneTimerRef.current = null
      }
      if (syncFallbackTimerRef.current) {
        clearTimeout(syncFallbackTimerRef.current)
        syncFallbackTimerRef.current = null
      }
      if (jumpTimerRef.current) {
        clearTimeout(jumpTimerRef.current)
        jumpTimerRef.current = null
      }
    }
  }, [])

  const detailEnterStyle = useMemo<React.CSSProperties | undefined>(() => {
    if (detailEnterPhase === 'hidden') {
      return {
        transform: `translate3d(${enterOffscreenPx}px, 0, 0)`,
        transition: 'none'
      }
    }
    if (detailEnterPhase === 'entering') {
      return {
        transform: 'translate3d(0px, 0, 0)',
        transition: 'transform 400ms cubic-bezier(0.22, 1, 0.36, 1)',
        willChange: 'transform'
      }
    }
    return undefined
  }, [detailEnterPhase, enterOffscreenPx])

  const applyMeasuredSlideHeight = useCallback((idx: number, rawHeight: number) => {
    if (!Number.isFinite(rawHeight) || rawHeight < 60) return
    const nextH = Math.ceil(rawHeight) + 2
    cardHeightsRef.current[idx] = nextH
    if (idx === swiperLiveIdxRef.current) {
      setSwiperHeightPx((prev) => (Math.abs(prev - nextH) > 1 ? nextH : prev))
      setSwiperHeightReady(true)
    }
  }, [])

  const measureAllSlideHeights = useCallback(() => {
    if (riskZones.length <= 1) return
    if (!IS_WEAPP && typeof document !== 'undefined') {
      riskZones.forEach((_, idx) => {
        const el = document.getElementById(`${instanceId}-slide-${idx}`)
        if (el) {
          applyMeasuredSlideHeight(idx, el.getBoundingClientRect().height)
        }
      })
      return
    }
    const query = Taro.createSelectorQuery()
    riskZones.forEach((_, idx) => {
      query.select(`#${instanceId}-slide-${idx}`).boundingClientRect()
    })
    query.exec((res) => {
      if (!Array.isArray(res)) return
      res.forEach((rect, idx) => {
        if (rect && typeof rect.height === 'number' && rect.height > 60) {
          applyMeasuredSlideHeight(idx, rect.height)
        }
      })
    })
  }, [applyMeasuredSlideHeight, instanceId, riskZones])

  const measureSingleSlideHeight = useCallback(
    (idx: number) => {
      if (riskZones.length <= 1 || idx < 0 || idx >= riskZones.length) return
      if (!IS_WEAPP && typeof document !== 'undefined') {
        const el = document.getElementById(`${instanceId}-slide-${idx}`)
        if (el) {
          applyMeasuredSlideHeight(idx, el.getBoundingClientRect().height)
        }
        return
      }
      Taro.createSelectorQuery()
        .select(`#${instanceId}-slide-${idx}`)
        .boundingClientRect()
        .exec((res) => {
          const rect = res?.[0]
          if (rect && typeof rect.height === 'number' && rect.height > 60) {
            applyMeasuredSlideHeight(idx, rect.height)
          }
        })
    },
    [applyMeasuredSlideHeight, instanceId, riskZones.length]
  )

  useEffect(() => {
    if (syncFallbackTimerRef.current) {
      clearTimeout(syncFallbackTimerRef.current)
      syncFallbackTimerRef.current = null
    }
    if (jumpTimerRef.current) {
      clearTimeout(jumpTimerRef.current)
      jumpTimerRef.current = null
    }
    cardHeightsRef.current = {}
    programmaticTargetRef.current = null
    setJumpOverlay(null)
    setSwiperDuration(240)
    setSwiperHeightReady(false)
    swiperLiveIdxRef.current = safeZoneIndex
    setSwiperCurrent(safeZoneIndex)
    setSwiperHeightPx(estimateSlideHeightPx(riskZones[safeZoneIndex]))
    // Reset pager state only when switching to a different route
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [routeSignature])

  useEffect(() => {
    if (riskZones.length <= 1) return
    const run = () => measureAllSlideHeights()
    if (typeof Taro.nextTick === 'function') {
      Taro.nextTick(run)
    } else {
      run()
    }
    const t1 = setTimeout(run, 140)
    const t2 = setTimeout(run, 380)
    return () => {
      clearTimeout(t1)
      clearTimeout(t2)
    }
  }, [measureAllSlideHeights, refreshNonce, riskZones.length, routeSignature])

  useEffect(() => {
    if (riskZones.length <= 1) return
    const cachedH = cardHeightsRef.current[safeZoneIndex]
    if (cachedH) {
      setSwiperHeightPx((prev) => (Math.abs(prev - cachedH) > 1 ? cachedH : prev))
    } else {
      measureSingleSlideHeight(safeZoneIndex)
    }

    if (safeZoneIndex === swiperLiveIdxRef.current) return

    const prevLiveIdx = swiperLiveIdxRef.current
    const delta = safeZoneIndex - prevLiveIdx
    swiperLiveIdxRef.current = safeZoneIndex
    programmaticTargetRef.current = safeZoneIndex

    if (Math.abs(delta) > 1) {
      // Multi-card programmatic jump: play a single-hop 1-card slide overlay directly to target
      if (jumpTimerRef.current) {
        clearTimeout(jumpTimerRef.current)
      }
      setSwiperDuration(1)
      setJumpOverlay({
        key: ++jumpSeqRef.current,
        fromIdx: prevLiveIdx,
        toIdx: safeZoneIndex,
        dir: delta > 0 ? 1 : -1
      })
      jumpTimerRef.current = setTimeout(() => {
        jumpTimerRef.current = null
        setJumpOverlay(null)
        setSwiperDuration(240)
      }, 280)
    } else {
      clearJumpOverlay()
    }

    if (safeZoneIndex !== swiperCurrentRef.current) {
      setSwiperCurrent(safeZoneIndex)
    } else if (IS_WEAPP && prevLiveIdx !== safeZoneIndex) {
      // Rare race: user tapped back to swiperCurrent before animationfinish synced it
      setSwiperCurrent(prevLiveIdx)
      if (syncFallbackTimerRef.current) {
        clearTimeout(syncFallbackTimerRef.current)
      }
      syncFallbackTimerRef.current = setTimeout(() => {
        syncFallbackTimerRef.current = null
        setSwiperCurrent(safeZoneIndex)
      }, 16)
    }
  }, [clearJumpOverlay, measureSingleSlideHeight, riskZones.length, safeZoneIndex])

  const revealZoneInProfile = useCallback(
    (targetBox: { left: number; hitWidth: number }, dir: number) => {
      const boxLeft = Math.max(0, targetBox.left)
      const boxRight = Math.min(trackWidth, targetBox.left + targetBox.hitWidth)
      if (IS_WEAPP) {
        setRevealCommand((prev) => ({
          left: boxLeft,
          right: boxRight,
          dir,
          seq: prev.seq + 1
        }))
        return
      }
      const vpW = viewportWidthRef.current
      const maxScroll = Math.max(0, trackWidth - vpW)
      if (maxScroll <= 0.5) return
      const cur = Math.max(0, Math.min(maxScroll, currentScrollLeftRef.current))
      const boxW = boxRight - boxLeft
      const eps = 1
      let target = cur
      let needMove = false

      if (boxW > vpW) {
        target =
          dir < 0
            ? Math.max(0, Math.min(maxScroll, boxRight - vpW))
            : Math.max(0, Math.min(maxScroll, boxLeft))
        needMove = Math.abs(target - cur) > eps
      } else if (boxLeft < cur - eps) {
        target = Math.max(0, Math.min(maxScroll, boxLeft))
        needMove = Math.abs(target - cur) > eps
      } else if (boxRight > cur + vpW + eps) {
        target = Math.max(0, Math.min(maxScroll, boxRight - vpW))
        needMove = Math.abs(target - cur) > eps
      }

      if (needMove) {
        applyH5ScrubScrollLeft(Math.round(target), true)
      }
    },
    [applyH5ScrubScrollLeft, trackWidth]
  )

  const handleDetailSwiperChange = useCallback(
    (event: any) => {
      const nextIdx = Number(event?.detail?.current)
      if (!Number.isFinite(nextIdx) || nextIdx < 0 || nextIdx >= riskZones.length) return
      const source = String(event?.detail?.source || '')
      const prevIdx = swiperLiveIdxRef.current
      swiperLiveIdxRef.current = nextIdx

      const cachedH = cardHeightsRef.current[nextIdx]
      if (cachedH) {
        setSwiperHeightPx((prev) => (Math.abs(prev - cachedH) > 1 ? cachedH : prev))
      } else {
        measureSingleSlideHeight(nextIdx)
      }

      const isProgrammatic =
        programmaticTargetRef.current !== null && programmaticTargetRef.current === nextIdx
      if (isProgrammatic) {
        programmaticTargetRef.current = null
      }

      if (!IS_WEAPP) {
        setSwiperCurrent(nextIdx)
      }

      const isUserSwipe = source === 'touch' || (!isProgrammatic && nextIdx !== safeZoneIndex)
      if (!isUserSwipe) return

      clearJumpOverlay()
      const nextSeg = riskZones[nextIdx]
      const nextBox = zoneBoxes[nextIdx]
      if (!nextSeg || !nextBox) return

      const dir = nextIdx >= prevIdx ? 1 : -1
      revealZoneInProfile(nextBox, dir)
      handleSelectSegment(nextSeg)
    },
    [
      clearJumpOverlay,
      handleSelectSegment,
      measureSingleSlideHeight,
      revealZoneInProfile,
      riskZones,
      safeZoneIndex,
      zoneBoxes
    ]
  )

  const handleDetailSwiperAnimationFinish = useCallback(
    (event: any) => {
      const finalIdx = Number(event?.detail?.current)
      if (!Number.isFinite(finalIdx) || finalIdx < 0 || finalIdx >= riskZones.length) return
      swiperLiveIdxRef.current = finalIdx
      setSwiperCurrent(finalIdx)
      const cachedH = cardHeightsRef.current[finalIdx]
      if (cachedH) {
        setSwiperHeightPx((prev) => (Math.abs(prev - cachedH) > 1 ? cachedH : prev))
      }
      measureSingleSlideHeight(finalIdx)
    },
    [measureSingleSlideHeight, riskZones.length]
  )

  const renderDetailCard = (seg: RouteSegment, zoneIdx: number) => {
    const segMetricLine = [
      `最大坡度 ${
        seg.maxSlopePercent === undefined
          ? '未知'
          : `约 ${gradePctToDeg(seg.maxSlopePercent)}°（${seg.maxSlopePercent}%）`
      }`,
      `爬升 ${seg.ascentM === undefined ? '未知' : `${seg.ascentM} m`}`,
      `下降 ${seg.descentM === undefined ? '未知' : `${seg.descentM} m`}`
    ].join(' · ')

    return (
      <View className={styles.detailCard}>
        <View className={styles.detailHeadRow}>
          <View className={styles.detailRange}>{seg.label}</View>
          {riskZones.length > 1 && zoneIdx >= 0 && (
            <View className={styles.detailPager}>
              <View className={styles.detailPagerNum}>{zoneIdx + 1}</View>
              <View className={styles.detailPagerSlash}>/</View>
              <View className={styles.detailPagerNum}>{riskZones.length}</View>
            </View>
          )}
        </View>
        <View className={styles.detailBadgeWrap}>
          <Text
            className={classnames(
              styles.detailBadge,
              styles[seg.coupledDanger && seg.road.tone !== 'extreme' ? 'extreme' : seg.road.tone]
            )}
          >
            {seg.road.level}
          </Text>
        </View>

        <Text className={styles.detailConclusion}>{seg.conclusion}</Text>
        <Text className={styles.inlineMetrics}>{segMetricLine}</Text>

        <View className={styles.evidenceSection}>
          {seg.evidence.length > 0 ? (
            seg.evidence.map((item) => (
              <View key={item.id} className={styles.evidenceRow}>
                <View className={classnames(styles.evidencePill, styles[`pill_${item.type}`])}>
                  <View className={classnames(styles.evidenceDot, styles[`dot_${item.type}`])} />
                  <Text className={styles.evidenceTagText}>{getEvidenceCategory(item)}</Text>
                </View>
                <View className={styles.evidenceBody}>
                  <Text className={styles.evidenceSummary}>
                    {formatEvidenceSummary(item.summary)}
                  </Text>
                  {item.source && item.source !== '结构化示例' && (
                    <Text className={styles.evidenceSource}>{item.source}</Text>
                  )}
                </View>
              </View>
            ))
          ) : (
            <View className={styles.emptyEvidence}>
              <Text className={styles.emptyTitle}>历史轨迹证据未接入</Text>
              <Text className={styles.emptyText}>
                不能确认该段是否真实可通，请人工补充近期通过记录。
              </Text>
            </View>
          )}
        </View>
      </View>
    )
  }

  const trackContent = (
    <View className={styles.track} style={{ width: `${trackWidth}px` }}>
      <View className={styles.canvasWrap} style={{ width: `${trackWidth}px` }}>
        {/* Layer 1: Lightweight DOM risk-zone tint bands (instant style diff on tap) */}
        {zoneBoxes.map(({ segment: seg, left, width: bandW }, idx) => {
          const isActive = seg.id === selectedSegment?.id
          const prevActive = idx > 0 && zoneBoxes[idx - 1].segment.id === selectedSegment?.id
          const showDivider = seg.startKm > 0 && !isActive && !prevActive
          return (
            <View
              key={`band-${seg.id}`}
              className={classnames(styles.zoneBand, showDivider && styles.zoneBandDivider)}
              style={{
                left: `${left}px`,
                width: `${bandW}px`,
                backgroundColor: isActive
                  ? TONE_BG_ACTIVE[seg.road.tone]
                  : TONE_BG[seg.road.tone]
              }}
            />
          )
        })}

        {/* Layer 2: Static vector curve + hatch + ticks + flags (never re-decodes on tap) */}
        <Image
          src={mainSvgUri}
          mode='scaleToFill'
          className={styles.mainCanvas}
          style={{ width: `${trackWidth}px`, height: `${MAIN_HEIGHT}px` }}
        />

        {/* Layer 3: Pre-decoded selected-segment luminous curve highlight (GPU opacity flip, 0ms decode lag) */}
        {zoneHighlightOverlays.length <= 20
          ? zoneHighlightOverlays.map((overlay) => {
              const isActive = overlay.segId === selectedSegment?.id
              return (
                <Image
                  key={`hl-${overlay.segId}`}
                  src={overlay.uri}
                  mode='scaleToFill'
                  className={styles.zoneHighlightLayer}
                  style={{
                    left: `${overlay.left}px`,
                    width: `${overlay.width}px`,
                    height: `${MAIN_HEIGHT}px`,
                    opacity: isActive ? 1 : 0
                  }}
                />
              )
            })
          : (() => {
              const activeOverlay = zoneHighlightOverlays.find(
                (overlay) => overlay.segId === selectedSegment?.id
              )
              if (!activeOverlay) return null
              return (
                <Image
                  key={`hl-${activeOverlay.segId}`}
                  src={activeOverlay.uri}
                  mode='scaleToFill'
                  className={styles.zoneHighlightLayer}
                  style={{
                    left: `${activeOverlay.left}px`,
                    width: `${activeOverlay.width}px`,
                    height: `${MAIN_HEIGHT}px`,
                    opacity: 1
                  }}
                />
              )
            })()}

        {/* Layer 4: Crisp active-segment border outline (instant DOM repositioning) */}
        {activeZoneBox && (
          <View
            className={styles.activeOutline}
            style={{
              left: `${activeZoneBox.left}px`,
              width: `${activeZoneBox.hitWidth}px`,
              borderColor: TONE_COLOR[activeZoneBox.segment.road.tone]
            }}
          />
        )}

        {/* Layer 5: Start & finish flag badges always crisp above curve highlight & box border */}
        {endpointBadges.map((badge) => (
          <Image
            key={`ep-${badge.key}`}
            src={badge.uri}
            mode='scaleToFill'
            className={styles.endpointBadge}
            style={{
              left: `${badge.left}px`,
              top: `${badge.top}px`,
              width: `${badge.size}px`,
              height: `${badge.size}px`
            }}
          />
        ))}

        {/* Layer 6: Fast-tap segment hit targets (touchend instant + click fallback) */}
        {zoneBoxes.map(({ segment: seg, left, hitWidth }) => (
          <View
            key={seg.id}
            className={styles.hitZone}
            style={{
              left: `${left}px`,
              width: `${hitWidth}px`
            }}
            onTouchStart={(e) => handleHitTouchStart(seg, e)}
            onTouchMove={handleHitTouchMove}
            onTouchEnd={(e) => handleHitTouchEnd(seg, e)}
            onTouchCancel={handleHitTouchCancel}
            onClick={() => handleHitClick(seg)}
          />
        ))}
      </View>
      <View className={styles.axis}>
        {boundaryTicks.map((tick, index) => (
          <Text
            key={`${tick.km}-${index}`}
            className={classnames(
              styles.axisTick,
              index === 0 && styles.axisTickStart,
              index === boundaryTicks.length - 1 && styles.axisTickEnd
            )}
            style={{ left: `${tick.left}px` }}
          >
            {tick.label}
          </Text>
        ))}
      </View>
    </View>
  )

  return (
    <View className={styles.workbench}>
      <View className={styles.profileCard}>
        {IS_WEAPP ? (
          <profile-sync-scroller
            trackwidth={trackWidth}
            minisvg={miniSvgUri}
            focusx={scrollCommand.centerPx}
            focusseq={scrollCommand.seq}
            revealleft={revealCommand.left}
            revealright={revealCommand.right}
            revealdir={revealCommand.dir}
            revealseq={revealCommand.seq}
            refresh={refreshNonce}
            onMetrics={handleNativeMetrics}
          >
            {trackContent}
          </profile-sync-scroller>
        ) : (
          <>
            <View id={viewportId} className={styles.viewport}>
              <ScrollView
                className={styles.scroll}
                scrollX
                scrollLeft={scrollLeft}
                scrollWithAnimation={h5ScrollAnim}
                onScroll={handleScroll}
              >
                {trackContent}
              </ScrollView>
            </View>

            <View
              id={minimapId}
              className={styles.minimap}
              onTouchStart={handleMinimapTouchStart}
              onTouchMove={handleMinimapTouchMove}
              onTouchEnd={handleMinimapTouchEnd}
              onTouchCancel={handleMinimapTouchEnd}
              onClick={handleMinimapClick}
            >
              <View className={styles.minimapArt}>
                <Image
                  src={miniSvgUri}
                  mode='scaleToFill'
                  className={styles.miniCanvas}
                  style={{ width: `${minimapWidth}px`, height: `${MINI_HEIGHT}px` }}
                />
              </View>
              <View
                id={minimapWindowId}
                className={styles.minimapWindow}
                style={{
                  width: `${(windowRatio.width * minimapWidth).toFixed(2)}px`,
                  transform: `translate3d(${(windowRatio.left * minimapWidth).toFixed(2)}px, 0, 0)`
                }}
              />
            </View>
          </>
        )}
      </View>

      {selectedSegment &&
        (riskZones.length > 1 ? (
          <View className={styles.detailSwiperBleed} style={detailEnterStyle}>
            <Swiper
              key={routeSignature}
              className={classnames(
                styles.detailSwiper,
                swiperHeightReady && styles.detailSwiperAnimated
              )}
              style={{ height: `${swiperHeightPx}px` }}
              current={swiperCurrent}
              duration={swiperDuration}
              easingFunction='easeOutCubic'
              indicatorDots={false}
              circular={false}
              skipHiddenItemLayout={false}
              onChange={handleDetailSwiperChange}
              onAnimationFinish={handleDetailSwiperAnimationFinish}
            >
              {riskZones.map((seg, idx) => (
                <SwiperItem key={seg.id} className={styles.detailSwiperItem}>
                  <View id={`${instanceId}-slide-${idx}`} className={styles.detailSwiperSlide}>
                    {renderDetailCard(seg, idx)}
                  </View>
                </SwiperItem>
              ))}
            </Swiper>

            {jumpOverlay &&
              riskZones[jumpOverlay.fromIdx] &&
              riskZones[jumpOverlay.toIdx] && (
                <View className={styles.detailJumpOverlay}>
                  <View
                    key={`jump-${jumpOverlay.key}`}
                    className={classnames(
                      styles.detailJumpTrack,
                      jumpOverlay.dir > 0
                        ? styles.detailJumpTrackLeft
                        : styles.detailJumpTrackRight
                    )}
                  >
                    {jumpOverlay.dir > 0 ? (
                      <>
                        <View className={styles.detailJumpSlot}>
                          <View className={styles.detailSwiperSlide}>
                            {renderDetailCard(riskZones[jumpOverlay.fromIdx], jumpOverlay.fromIdx)}
                          </View>
                        </View>
                        <View className={styles.detailJumpSlot}>
                          <View className={styles.detailSwiperSlide}>
                            {renderDetailCard(riskZones[jumpOverlay.toIdx], jumpOverlay.toIdx)}
                          </View>
                        </View>
                      </>
                    ) : (
                      <>
                        <View className={styles.detailJumpSlot}>
                          <View className={styles.detailSwiperSlide}>
                            {renderDetailCard(riskZones[jumpOverlay.toIdx], jumpOverlay.toIdx)}
                          </View>
                        </View>
                        <View className={styles.detailJumpSlot}>
                          <View className={styles.detailSwiperSlide}>
                            {renderDetailCard(riskZones[jumpOverlay.fromIdx], jumpOverlay.fromIdx)}
                          </View>
                        </View>
                      </>
                    )}
                  </View>
                </View>
              )}
          </View>
        ) : (
          <View className={styles.detailSingleWrap} style={detailEnterStyle}>
            {renderDetailCard(selectedSegment, safeZoneIndex)}
          </View>
        ))}
    </View>
  )
}

export default React.memo(ElevationProfileWorkbench)
