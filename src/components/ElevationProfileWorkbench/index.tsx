import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Canvas, ScrollView, Text, View } from '@tarojs/components'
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
  refreshNonce?: number
  onSelectSegment: (segment: RouteSegment) => void
}

const TONE_COLOR: Record<RiskTone, string> = {
  safe: '#4d7d66',
  caution: '#b58b3c',
  uncertain: '#bc6c4d',
  critical: '#a64b42',
  unknown: '#6d726e'
}

const TONE_BG: Record<RiskTone, string> = {
  safe: 'rgba(77, 125, 102, 0.08)',
  caution: 'rgba(181, 139, 60, 0.09)',
  uncertain: 'rgba(188, 108, 77, 0.10)',
  critical: 'rgba(166, 75, 66, 0.12)',
  unknown: 'rgba(109, 114, 110, 0.08)'
}

const TONE_BG_ACTIVE: Record<RiskTone, string> = {
  safe: 'rgba(77, 125, 102, 0.17)',
  caution: 'rgba(181, 139, 60, 0.19)',
  uncertain: 'rgba(188, 108, 77, 0.20)',
  critical: 'rgba(166, 75, 66, 0.22)',
  unknown: 'rgba(109, 114, 110, 0.16)'
}

const TRACK_PAD_X = 22
const MAIN_HEIGHT = 156
const MINI_HEIGHT = 48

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

const applyDprTransform = (ctx: any, dpr: number) => {
  if (typeof ctx.setTransform === 'function') {
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  } else {
    ctx.scale(dpr, dpr)
  }
}

const drawRoundedRectPath = (
  ctx: any,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number
) => {
  const radius = Math.min(r, w / 2, h / 2)
  ctx.beginPath()
  ctx.moveTo(x + radius, y)
  ctx.lineTo(x + w - radius, y)
  ctx.quadraticCurveTo(x + w, y, x + w, y + radius)
  ctx.lineTo(x + w, y + h - radius)
  ctx.quadraticCurveTo(x + w, y + h, x + w - radius, y + h)
  ctx.lineTo(x + radius, y + h)
  ctx.quadraticCurveTo(x, y + h, x, y + h - radius)
  ctx.lineTo(x, y + radius)
  ctx.quadraticCurveTo(x, y, x + radius, y)
  ctx.closePath()
}

const drawEndpointBadge = (
  ctx: any,
  rawX: number,
  rawY: number,
  canvasWidth: number,
  canvasHeight: number,
  kind: 'start' | 'finish'
) => {
  const r = 12
  const cx = Math.max(r + 3, Math.min(canvasWidth - r - 3, rawX))
  const cy = Math.max(r + 3, Math.min(canvasHeight - r - 3, rawY))

  // Circular opaque white plate with soft shadow so the trail curve underneath never shows through
  ctx.save()
  ctx.shadowColor = 'rgba(29, 41, 36, 0.20)'
  ctx.shadowBlur = 6
  ctx.shadowOffsetX = 0
  ctx.shadowOffsetY = 2
  ctx.beginPath()
  ctx.arc(cx, cy, r, 0, Math.PI * 2)
  ctx.fillStyle = '#ffffff'
  ctx.fill()
  ctx.restore()

  ctx.save()
  ctx.beginPath()
  ctx.arc(cx, cy, r, 0, Math.PI * 2)
  ctx.strokeStyle = '#d4ddd7'
  ctx.lineWidth = 1.4
  ctx.stroke()

  if (kind === 'start') {
    // Crisp terracotta start pennant (🚩)
    const poleX = cx - 3.5
    const topY = cy - 6
    const botY = cy + 6
    ctx.strokeStyle = '#28483d'
    ctx.lineWidth = 1.6
    ctx.lineCap = 'round'
    ctx.beginPath()
    ctx.moveTo(poleX, topY)
    ctx.lineTo(poleX, botY)
    ctx.stroke()

    ctx.fillStyle = '#c9543f'
    ctx.beginPath()
    ctx.moveTo(poleX + 0.6, topY + 0.2)
    ctx.lineTo(cx + 6, topY + 3.4)
    ctx.lineTo(poleX + 0.6, topY + 6.8)
    ctx.closePath()
    ctx.fill()
  } else {
    // Crisp 3x2 checkered finish flag (🏁)
    const poleX = cx - 4.5
    const topY = cy - 6
    const botY = cy + 6
    ctx.strokeStyle = '#1d2924'
    ctx.lineWidth = 1.6
    ctx.lineCap = 'round'
    ctx.beginPath()
    ctx.moveTo(poleX, topY)
    ctx.lineTo(poleX, botY)
    ctx.stroke()

    const flagX = poleX + 1.2
    const flagY = topY + 0.4
    const cols = 3
    const rows = 2
    const cellW = 3
    const cellH = 3.2
    for (let row = 0; row < rows; row += 1) {
      for (let col = 0; col < cols; col += 1) {
        ctx.fillStyle = (row + col) % 2 === 0 ? '#1d2924' : '#ffffff'
        ctx.fillRect(flagX + col * cellW, flagY + row * cellH, cellW, cellH)
      }
    }
    ctx.strokeStyle = '#1d2924'
    ctx.lineWidth = 0.8
    ctx.strokeRect(flagX, flagY, cols * cellW, rows * cellH)
  }
  ctx.restore()
}

const resolveCanvasContext = (
  canvasId: string,
  fallbackWidth: number,
  fallbackHeight: number,
  onReady: (ctx: any, width: number, height: number) => void
) => {
  const { pixelRatio: dpr } = getWindowMetrics()
  if (process.env.TARO_ENV === 'h5') {
    const host = typeof document !== 'undefined' ? document.getElementById(canvasId) : null
    const canvas = (
      host && host.tagName === 'CANVAS' ? host : host?.querySelector('canvas')
    ) as HTMLCanvasElement | null
    if (!canvas) return
    const rect = canvas.getBoundingClientRect()
    const width = Math.max(1, Math.round(rect.width || fallbackWidth))
    const height = Math.max(1, Math.round(rect.height || fallbackHeight))
    canvas.width = Math.round(width * dpr)
    canvas.height = Math.round(height * dpr)
    const ctx = canvas.getContext('2d')
    if (!ctx) return
    applyDprTransform(ctx, dpr)
    onReady(ctx, width, height)
    return
  }

  Taro.createSelectorQuery()
    .select(`#${canvasId}`)
    .fields({ node: true, size: true })
    .exec((res) => {
      const target = res?.[0]
      const canvas = target?.node
      if (!canvas) return
      const width = Math.max(1, Math.round(target.width || fallbackWidth))
      const height = Math.max(1, Math.round(target.height || fallbackHeight))
      canvas.width = Math.round(width * dpr)
      canvas.height = Math.round(height * dpr)
      const ctx = canvas.getContext('2d')
      if (!ctx) return
      applyDprTransform(ctx, dpr)
      onReady(ctx, width, height)
    })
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
  refreshNonce = 0,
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
  const minimapRectRef = useRef<{ left: number; width: number }>({
    left: 0,
    width: initialMiniWidth
  })
  const instanceId = useRef(`epw-${Math.random().toString(36).slice(2, 8)}`).current
  const mainCanvasId = `${instanceId}-main`
  const miniCanvasId = `${instanceId}-mini`
  const viewportId = `${instanceId}-vp`
  const minimapId = `${instanceId}-mm`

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

  const updateWindowRatio = useCallback(
    (currentLeft: number, currentViewportW: number) => {
      const visibleRatio = Math.min(1, Math.max(0.14, currentViewportW / trackWidth))
      const maxScroll = Math.max(1, trackWidth - currentViewportW)
      const clampedLeft = Math.max(0, Math.min(currentLeft, maxScroll))
      const leftRatio = (clampedLeft / maxScroll) * (1 - visibleRatio)
      setWindowRatio({ left: leftRatio, width: visibleRatio })
    },
    [trackWidth]
  )

  const measureContainers = useCallback(
    (onMeasured?: (mmWidth: number) => void) => {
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
            updateWindowRatio(currentScrollLeftRef.current, nextVp)
          }
          if (mmRect?.width && mmRect.width > 0) {
            const nextMm = Math.round(mmRect.width)
            minimapRectRef.current = { left: mmRect.left || 0, width: nextMm }
            setMinimapWidth(nextMm)
            if (onMeasured) onMeasured(nextMm)
          } else if (onMeasured) {
            onMeasured(minimapRectRef.current.width)
          }
        })
    },
    [minimapId, updateWindowRatio, viewportId]
  )

  const drawMainProfile = useCallback(() => {
    resolveCanvasContext(mainCanvasId, trackWidth, MAIN_HEIGHT, (ctx, width, height) => {
      ctx.clearRect(0, 0, width, height)
      const padTop = 18
      const curveBottomPad = 16
      const plotW = Math.max(1, width - TRACK_PAD_X * 2)
      const plotH = Math.max(1, height - padTop - curveBottomPad)
      const xOf = (km: number) =>
        TRACK_PAD_X + (Math.min(totalKm, Math.max(0, km)) / totalKm) * plotW
      const yOf = (elev: number) =>
        hasElevation
          ? padTop + (1 - (elev - elevationBounds.min) / elevationBounds.span) * plotH
          : padTop + plotH * 0.55

      const baseLineY = height
      let activeRect: { left: number; width: number; color: string } | null = null

      // 1. Risk-zone tint bands + dashed boundary guides (integer-snapped, flush to edges)
      riskZones.forEach((seg, idx) => {
        const x1 = Math.round(xOf(seg.startKm))
        const x2 = Math.round(xOf(seg.endKm))
        const fillLeft = idx === 0 ? 0 : x1
        const fillRight = idx === riskZones.length - 1 ? width : x2
        const active = seg.id === selectedSegment?.id
        const prevActive = idx > 0 && riskZones[idx - 1].id === selectedSegment?.id
        ctx.fillStyle = active ? TONE_BG_ACTIVE[seg.road.tone] : TONE_BG[seg.road.tone]
        ctx.fillRect(fillLeft, 0, Math.max(1, fillRight - fillLeft), baseLineY)

        if (active) {
          activeRect = {
            left: fillLeft,
            width: Math.max(16, fillRight - fillLeft),
            color: TONE_COLOR[seg.road.tone]
          }
        }

        if (seg.startKm > 0 && !active && !prevActive) {
          ctx.save()
          ctx.strokeStyle = 'rgba(29, 41, 36, 0.14)'
          ctx.lineWidth = 1
          ctx.setLineDash([3, 3])
          ctx.beginPath()
          ctx.moveTo(x1 + 0.5, 0)
          ctx.lineTo(x1 + 0.5, baseLineY)
          ctx.stroke()
          ctx.restore()
        }
      })

      // 2. Terrain area fill (flush to left, right, and bottom edges)
      const gradient = ctx.createLinearGradient(0, padTop, 0, baseLineY)
      gradient.addColorStop(0, 'rgba(40, 72, 61, 0.16)')
      gradient.addColorStop(1, 'rgba(40, 72, 61, 0.02)')
      const firstPt = validPoints[0]
      const lastPt = validPoints[validPoints.length - 1]
      ctx.beginPath()
      ctx.moveTo(0, yOf(firstPt.elevationM))
      validPoints.forEach((pt) => {
        ctx.lineTo(xOf(pt.distanceKm), yOf(pt.elevationM))
      })
      ctx.lineTo(width, yOf(lastPt.elevationM))
      ctx.lineTo(width, baseLineY)
      ctx.lineTo(0, baseLineY)
      ctx.closePath()
      ctx.fillStyle = gradient
      ctx.fill()

      // 3. Risk-colored elevation stroke (including seamless edge extensions)
      ctx.lineWidth = 2.8
      ctx.lineCap = 'round'
      ctx.lineJoin = 'round'
      ctx.strokeStyle = TONE_COLOR[segmentToneAtKm(0)]
      ctx.beginPath()
      ctx.moveTo(0, yOf(firstPt.elevationM))
      ctx.lineTo(xOf(firstPt.distanceKm), yOf(firstPt.elevationM))
      ctx.stroke()
      for (let i = 1; i < validPoints.length; i += 1) {
        const prev = validPoints[i - 1]
        const curr = validPoints[i]
        const midKm = (prev.distanceKm + curr.distanceKm) / 2
        ctx.strokeStyle = TONE_COLOR[segmentToneAtKm(midKm)]
        ctx.beginPath()
        ctx.moveTo(xOf(prev.distanceKm), yOf(prev.elevationM))
        ctx.lineTo(xOf(curr.distanceKm), yOf(curr.elevationM))
        ctx.stroke()
      }
      ctx.strokeStyle = TONE_COLOR[segmentToneAtKm(totalKm)]
      ctx.beginPath()
      ctx.moveTo(xOf(lastPt.distanceKm), yOf(lastPt.elevationM))
      ctx.lineTo(width, yOf(lastPt.elevationM))
      ctx.stroke()

      // 4. Bottom tick marks aligned with risk-zone axis labels below
      ctx.strokeStyle = 'rgba(29, 41, 36, 0.18)'
      ctx.lineWidth = 1
      const tickKms = [0, ...riskZones.map((s) => s.endKm)]
      tickKms.forEach((km) => {
        const tx = xOf(km)
        ctx.beginPath()
        ctx.moveTo(tx, baseLineY - 5)
        ctx.lineTo(tx, baseLineY)
        ctx.stroke()
      })

      // 5. Active segment outline drawn directly on Canvas so it stays crisp and beneath endpoint badges
      if (activeRect) {
        const { left, width: rectW, color } = activeRect
        ctx.save()
        ctx.strokeStyle = color
        ctx.lineWidth = 2
        drawRoundedRectPath(ctx, left + 1, 1, Math.max(4, rectW - 2), height - 2, 4)
        ctx.stroke()
        ctx.restore()
      }

      // 6. Start & finish flag badges painted LAST directly on Canvas so the trail curve never covers them
      drawEndpointBadge(ctx, TRACK_PAD_X, yOf(firstPt.elevationM), width, height, 'start')
      drawEndpointBadge(ctx, width - TRACK_PAD_X, yOf(lastPt.elevationM), width, height, 'finish')
    })
  }, [
    elevationBounds.min,
    elevationBounds.span,
    hasElevation,
    mainCanvasId,
    riskZones,
    segmentToneAtKm,
    selectedSegment?.id,
    totalKm,
    trackWidth,
    validPoints
  ])

  const drawMinimap = useCallback(
    (explicitWidth?: number) => {
      const miniW = explicitWidth || minimapRectRef.current.width || minimapWidth
      resolveCanvasContext(miniCanvasId, miniW, MINI_HEIGHT, (ctx, width, height) => {
        ctx.clearRect(0, 0, width, height)
        const padTop = 7
        const curveBottomPad = 2
        const plotW = Math.max(1, width)
        const plotH = Math.max(1, height - padTop - curveBottomPad)
        const xOf = (km: number) =>
          (Math.min(totalKm, Math.max(0, km)) / totalKm) * plotW
        const yOf = (elev: number) =>
          hasElevation
            ? padTop + (1 - (elev - elevationBounds.min) / elevationBounds.span) * plotH
            : height * 0.55

        const gradient = ctx.createLinearGradient(0, padTop, 0, height)
        gradient.addColorStop(0, 'rgba(40, 72, 61, 0.16)')
        gradient.addColorStop(1, 'rgba(40, 72, 61, 0.04)')
        ctx.beginPath()
        validPoints.forEach((pt, idx) => {
          const x = xOf(pt.distanceKm)
          const y = yOf(pt.elevationM)
          if (idx === 0) ctx.moveTo(x, y)
          else ctx.lineTo(x, y)
        })
        ctx.lineTo(width, height)
        ctx.lineTo(0, height)
        ctx.closePath()
        ctx.fillStyle = gradient
        ctx.fill()

        ctx.lineWidth = 2.2
        ctx.lineCap = 'round'
        ctx.lineJoin = 'round'
        for (let i = 1; i < validPoints.length; i += 1) {
          const prev = validPoints[i - 1]
          const curr = validPoints[i]
          const midKm = (prev.distanceKm + curr.distanceKm) / 2
          ctx.strokeStyle = TONE_COLOR[segmentToneAtKm(midKm)]
          ctx.beginPath()
          ctx.moveTo(xOf(prev.distanceKm), yOf(prev.elevationM))
          ctx.lineTo(xOf(curr.distanceKm), yOf(curr.elevationM))
          ctx.stroke()
        }
      })
    },
    [
      elevationBounds.min,
      elevationBounds.span,
      hasElevation,
      miniCanvasId,
      minimapWidth,
      segmentToneAtKm,
      totalKm,
      validPoints
    ]
  )

  const viewportWidthRef = useRef(viewportWidth)
  viewportWidthRef.current = viewportWidth

  const routeSignature = `${distanceKm}-${riskZones[0]?.id || ''}-${riskZones.length}`
  useEffect(() => {
    currentScrollLeftRef.current = 0
    setScrollLeft(0)
    updateWindowRatio(0, viewportWidthRef.current)
  }, [routeSignature, updateWindowRatio])

  useEffect(() => {
    let cancelled = false
    const syncLayoutAndDraw = () => {
      if (cancelled) return
      measureContainers((mmWidth) => {
        if (cancelled) return
        drawMainProfile()
        drawMinimap(mmWidth)
      })
    }

    if (typeof Taro.nextTick === 'function') {
      Taro.nextTick(syncLayoutAndDraw)
    }
    const fastTimer = setTimeout(syncLayoutAndDraw, 80)
    // Re-sync after WeChat navigateTo (~300ms) transition settles so same-layer Canvas stays aligned
    const settleTimer = setTimeout(syncLayoutAndDraw, 360)

    return () => {
      cancelled = true
      clearTimeout(fastTimer)
      clearTimeout(settleTimer)
    }
  }, [drawMainProfile, drawMinimap, measureContainers, refreshNonce])

  const handleScroll = useCallback(
    (event: any) => {
      const nextLeft = event?.detail?.scrollLeft ?? event?.target?.scrollLeft ?? 0
      currentScrollLeftRef.current = nextLeft
      updateWindowRatio(nextLeft, viewportWidth)
    },
    [updateWindowRatio, viewportWidth]
  )

  const scrubMinimap = useCallback(
    (clientX: number) => {
      const { left, width } = minimapRectRef.current
      if (!width) return
      const ratio = Math.max(0, Math.min(1, (clientX - left) / width))
      const maxScroll = Math.max(0, trackWidth - viewportWidth)
      const targetCenter = ratio * trackWidth
      const nextScrollLeft = Math.max(0, Math.min(maxScroll, targetCenter - viewportWidth / 2))
      currentScrollLeftRef.current = Math.round(nextScrollLeft)
      setScrollLeft(Math.round(nextScrollLeft))
      updateWindowRatio(nextScrollLeft, viewportWidth)
    },
    [trackWidth, updateWindowRatio, viewportWidth]
  )

  const handleSelectSegment = useCallback(
    (seg: RouteSegment) => {
      setScrollLeft(Math.round(currentScrollLeftRef.current))
      onSelectSegment(seg)
    },
    [onSelectSegment]
  )

  const handleMinimapTouch = useCallback(
    (event: any) => {
      const touch = event?.touches?.[0] || event?.changedTouches?.[0]
      const clientX = touch?.clientX ?? event?.detail?.x
      if (typeof clientX === 'number') {
        scrubMinimap(clientX)
      }
    },
    [scrubMinimap]
  )

  const plotW = trackWidth - TRACK_PAD_X * 2
  const boundaryTicks = useMemo(() => {
    const ticks: { km: number; left: number; label: string }[] = [
      { km: 0, left: TRACK_PAD_X, label: '0 km' }
    ]
    riskZones.forEach((seg) => {
      ticks.push({
        km: seg.endKm,
        left: TRACK_PAD_X + (Math.min(totalKm, seg.endKm) / totalKm) * plotW,
        label: `${Number(seg.endKm.toFixed(1))} km`
      })
    })
    return ticks
  }, [plotW, riskZones, totalKm])

  const metricLine = selectedSegment
    ? [
        `最大坡度 ${
          selectedSegment.maxSlopePercent === undefined
            ? '未知'
            : `${selectedSegment.maxSlopePercent}%`
        }`,
        `爬升 ${selectedSegment.ascentM === undefined ? '未知' : `${selectedSegment.ascentM} m`}`,
        `下降 ${selectedSegment.descentM === undefined ? '未知' : `${selectedSegment.descentM} m`}`
      ].join(' · ')
    : ''

  return (
    <View className={styles.workbench}>
      <View className={styles.profileCard}>
        <View id={viewportId} className={styles.viewport}>
          <ScrollView
            className={styles.scroll}
            scrollX
            enhanced
            showScrollbar={false}
            scrollLeft={scrollLeft}
            onScroll={handleScroll}
          >
            <View className={styles.track} style={{ width: `${trackWidth}px` }}>
              <View className={styles.canvasWrap} style={{ width: `${trackWidth}px` }}>
                <Canvas
                  id={mainCanvasId}
                  canvasId={mainCanvasId}
                  type='2d'
                  className={styles.mainCanvas}
                  style={{ width: `${trackWidth}px`, height: `${MAIN_HEIGHT}px` }}
                />
                {riskZones.map((seg, idx) => {
                  const rawLeft = Math.round(TRACK_PAD_X + (seg.startKm / totalKm) * plotW)
                  const rawRight = Math.round(TRACK_PAD_X + (seg.endKm / totalKm) * plotW)
                  const segLeft = idx === 0 ? 0 : rawLeft
                  const segRight = idx === riskZones.length - 1 ? trackWidth : rawRight
                  const segW = Math.max(16, segRight - segLeft)
                  return (
                    <View
                      key={seg.id}
                      className={styles.hitZone}
                      style={{
                        left: `${segLeft}px`,
                        width: `${segW}px`
                      }}
                      onClick={() => handleSelectSegment(seg)}
                    />
                  )
                })}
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
          </ScrollView>
        </View>

        <View
          id={minimapId}
          className={styles.minimap}
          onTouchStart={handleMinimapTouch}
          onTouchMove={handleMinimapTouch}
          onClick={handleMinimapTouch}
        >
          <View className={styles.minimapArt}>
            <Canvas
              id={miniCanvasId}
              canvasId={miniCanvasId}
              type='2d'
              className={styles.miniCanvas}
              style={{ width: `${minimapWidth}px`, height: `${MINI_HEIGHT}px` }}
            />
          </View>
          <View
            className={styles.minimapWindow}
            style={{
              left: `${(windowRatio.left * 100).toFixed(2)}%`,
              width: `${(windowRatio.width * 100).toFixed(2)}%`
            }}
          />
        </View>
      </View>

      {selectedSegment && (
        <View className={styles.detailCard}>
          <Text className={styles.detailRange}>{selectedSegment.label}</Text>
          <View className={styles.detailBadgeWrap}>
            <Text className={classnames(styles.detailBadge, styles[selectedSegment.road.tone])}>
              {selectedSegment.road.level}
            </Text>
          </View>

          <Text className={styles.detailConclusion}>{selectedSegment.conclusion}</Text>
          <Text className={styles.inlineMetrics}>{metricLine}</Text>

          <View className={styles.evidenceSection}>
            {selectedSegment.evidence.length > 0 ? (
              selectedSegment.evidence.map((item) => (
                <View key={item.id} className={styles.evidenceRow}>
                  <View
                    className={classnames(
                      styles.evidencePill,
                      styles[`pill_${item.type}`]
                    )}
                  >
                    <View
                      className={classnames(
                        styles.evidenceDot,
                        styles[`dot_${item.type}`]
                      )}
                    />
                    <Text className={styles.evidenceTagText}>
                      {getEvidenceCategory(item)}
                    </Text>
                  </View>
                  <View className={styles.evidenceBody}>
                    <Text className={styles.evidenceSummary}>{item.summary}</Text>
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
      )}
    </View>
  )
}

export default ElevationProfileWorkbench
