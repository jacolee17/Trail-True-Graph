import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Canvas, ScrollView, Text, View } from '@tarojs/components'
import Taro from '@tarojs/taro'
import classnames from 'classnames'
import type { ProfilePoint, RiskTone, RouteSegment } from '@/types/route'
import styles from './index.module.scss'

interface ElevationProfileWorkbenchProps {
  distanceKm: number
  segments: RouteSegment[]
  viewAZones?: RouteSegment[]
  profilePoints?: ProfilePoint[]
  selectedSegmentId?: string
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

const TRACK_PAD_X = 20
const MAIN_HEIGHT = 156
const MINI_HEIGHT = 48

const getPixelRatio = (): number => {
  try {
    const info =
      typeof (Taro as any).getWindowInfo === 'function'
        ? (Taro as any).getWindowInfo()
        : Taro.getSystemInfoSync()
    return Math.min(3, info?.pixelRatio || 2)
  } catch {
    return 2
  }
}

const resolveCanvasContext = (
  canvasId: string,
  fallbackWidth: number,
  fallbackHeight: number,
  onReady: (ctx: any, width: number, height: number) => void
) => {
  const dpr = getPixelRatio()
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
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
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
      ctx.scale(dpr, dpr)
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
  onSelectSegment
}) => {
  const [viewMode, setViewMode] = useState<'zone' | 'km5'>('zone')
  const hasDualViews = Boolean(viewAZones && viewAZones.length > 0 && segments.length > 0)
  const riskZones = useMemo(() => {
    if (viewMode === 'km5' && segments.length > 0) {
      return segments
    }
    if (viewAZones && viewAZones.length > 0) {
      return viewAZones
    }
    return mergeSegmentsByRisk(segments)
  }, [segments, viewAZones, viewMode])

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

  const [viewportWidth, setViewportWidth] = useState(340)
  const [scrollLeft, setScrollLeft] = useState(0)
  const [windowRatio, setWindowRatio] = useState({ left: 0, width: 0.45 })
  const currentScrollLeftRef = useRef(0)
  const minimapRectRef = useRef<{ left: number; width: number }>({ left: 0, width: 320 })
  const instanceId = useRef(`epw-${Math.random().toString(36).slice(2, 8)}`).current
  const mainCanvasId = `${instanceId}-main`
  const miniCanvasId = `${instanceId}-mini`
  const viewportId = `${instanceId}-vp`
  const minimapId = `${instanceId}-mm`

  const selectedSegment = useMemo(() => {
    const direct = riskZones.find((seg) => seg.id === selectedSegmentId)
    if (direct) return direct
    const otherPool = viewMode === 'km5' ? (viewAZones || []) : segments
    const matchedOther = otherPool.find((seg) => seg.id === selectedSegmentId)
    if (matchedOther) {
      const overlapping = riskZones.find(
        (zone) => zone.endKm > matchedOther.startKm && zone.startKm < matchedOther.endKm
      )
      if (overlapping) return overlapping
    }
    return riskZones[0]
  }, [riskZones, segments, selectedSegmentId, viewAZones, viewMode])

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

  const measureContainers = useCallback(() => {
    Taro.createSelectorQuery()
      .select(`#${viewportId}`)
      .boundingClientRect()
      .select(`#${minimapId}`)
      .boundingClientRect()
      .exec((res) => {
        const vpRect = res?.[0]
        const mmRect = res?.[1]
        if (vpRect?.width) {
          setViewportWidth(vpRect.width)
          updateWindowRatio(currentScrollLeftRef.current, vpRect.width)
        }
        if (mmRect?.width) {
          minimapRectRef.current = { left: mmRect.left || 0, width: mmRect.width }
        }
      })
  }, [minimapId, updateWindowRatio, viewportId])

  const drawMainProfile = useCallback(() => {
    resolveCanvasContext(mainCanvasId, trackWidth, MAIN_HEIGHT, (ctx, width, height) => {
      ctx.clearRect(0, 0, width, height)
      const padTop = 18
      const curveBottomPad = 10
      const plotW = Math.max(1, width - TRACK_PAD_X * 2)
      const plotH = Math.max(1, height - padTop - curveBottomPad)
      const xOf = (km: number) =>
        TRACK_PAD_X + (Math.min(totalKm, Math.max(0, km)) / totalKm) * plotW
      const yOf = (elev: number) =>
        hasElevation
          ? padTop + (1 - (elev - elevationBounds.min) / elevationBounds.span) * plotH
          : padTop + plotH * 0.55

      const baseLineY = height

      // 1. Risk-zone tint bands + dashed boundary guides (flush to left, right, and bottom edges)
      riskZones.forEach((seg, idx) => {
        const x1 = xOf(seg.startKm)
        const x2 = xOf(seg.endKm)
        const fillLeft = idx === 0 ? 0 : x1
        const fillRight = idx === riskZones.length - 1 ? width : x2
        const active = seg.id === selectedSegment?.id
        ctx.fillStyle = active ? TONE_BG_ACTIVE[seg.road.tone] : TONE_BG[seg.road.tone]
        ctx.fillRect(fillLeft, 0, Math.max(1, fillRight - fillLeft), baseLineY)

        if (active) {
          ctx.fillStyle = TONE_COLOR[seg.road.tone]
          ctx.fillRect(fillLeft, 0, Math.max(1, fillRight - fillLeft), 3)
        }

        if (seg.startKm > 0) {
          ctx.save()
          ctx.strokeStyle = 'rgba(29, 41, 36, 0.14)'
          ctx.lineWidth = 1
          ctx.setLineDash([3, 3])
          ctx.beginPath()
          ctx.moveTo(x1, 4)
          ctx.lineTo(x1, baseLineY)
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

  const drawMinimap = useCallback(() => {
    const miniW = minimapRectRef.current.width || 320
    resolveCanvasContext(miniCanvasId, miniW, MINI_HEIGHT, (ctx, width, height) => {
      ctx.clearRect(0, 0, width, height)
      const padX = 8
      const padY = 7
      const plotW = Math.max(1, width - padX * 2)
      const plotH = Math.max(1, height - padY * 2)
      const xOf = (km: number) =>
        padX + (Math.min(totalKm, Math.max(0, km)) / totalKm) * plotW
      const yOf = (elev: number) =>
        hasElevation
          ? padY + (1 - (elev - elevationBounds.min) / elevationBounds.span) * plotH
          : height * 0.55

      ctx.beginPath()
      validPoints.forEach((pt, idx) => {
        const x = xOf(pt.distanceKm)
        const y = yOf(pt.elevationM)
        if (idx === 0) ctx.moveTo(x, y)
        else ctx.lineTo(x, y)
      })
      ctx.lineTo(xOf(validPoints[validPoints.length - 1].distanceKm), height - padY)
      ctx.lineTo(xOf(validPoints[0].distanceKm), height - padY)
      ctx.closePath()
      ctx.fillStyle = 'rgba(40, 72, 61, 0.09)'
      ctx.fill()

      ctx.lineWidth = 2.2
      ctx.lineCap = 'round'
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
  }, [
    elevationBounds.min,
    elevationBounds.span,
    hasElevation,
    miniCanvasId,
    segmentToneAtKm,
    totalKm,
    validPoints
  ])

  useEffect(() => {
    const timer = setTimeout(() => {
      measureContainers()
      drawMainProfile()
      drawMinimap()
    }, 60)
    return () => clearTimeout(timer)
  }, [drawMainProfile, drawMinimap, measureContainers])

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
        selectedSegment.forward50mMaxPct !== undefined
          ? `前进50m最大坡 ${selectedSegment.forward50mMaxPct}%`
          : `最大坡度 ${selectedSegment.maxSlopePercent === undefined ? '未知' : `${selectedSegment.maxSlopePercent}%`}`,
        `爬升 ${selectedSegment.ascentM === undefined ? '未知' : `${selectedSegment.ascentM} m`}`,
        `下降 ${selectedSegment.descentM === undefined ? '未知' : `${selectedSegment.descentM} m`}`,
        ...(selectedSegment.osmMatchPct !== undefined && selectedSegment.osmMatchPct !== null
          ? [`OSM ${Math.round(selectedSegment.osmMatchPct)}%`]
          : []),
        ...(selectedSegment.bailoutKm !== undefined && selectedSegment.bailoutKm !== null
          ? [`最近公路 ${selectedSegment.bailoutKm} km`]
          : [])
      ].join(' · ')
    : ''

  const padTop = 18
  const curveBottomPad = 10
  const plotH = Math.max(1, MAIN_HEIGHT - padTop - curveBottomPad)
  const dotYOf = (elev: number) =>
    hasElevation
      ? padTop + (1 - (elev - elevationBounds.min) / elevationBounds.span) * plotH
      : padTop + plotH * 0.55
  const startDotY = Number(dotYOf(validPoints[0].elevationM).toFixed(2))
  const finishDotY = Number(dotYOf(validPoints[validPoints.length - 1].elevationM).toFixed(2))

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
                  const rawLeft = TRACK_PAD_X + (seg.startKm / totalKm) * plotW
                  const rawRight = TRACK_PAD_X + (seg.endKm / totalKm) * plotW
                  const segLeft = idx === 0 ? 0 : rawLeft
                  const segRight = idx === riskZones.length - 1 ? trackWidth : rawRight
                  const segW = Math.max(16, segRight - segLeft)
                  const active = seg.id === selectedSegment?.id
                  const segColor = TONE_COLOR[seg.road.tone]
                  return (
                    <View
                      key={seg.id}
                      className={styles.hitZone}
                      style={{
                        left: `${segLeft}px`,
                        width: `${segW}px`,
                        borderColor: active ? segColor : 'transparent'
                      }}
                      onClick={() => handleSelectSegment(seg)}
                    />
                  )
                })}
              </View>
              <View
                className={classnames(styles.endpointDot, styles.endpointStart)}
                style={{ left: `${TRACK_PAD_X}px`, top: `${startDotY}px` }}
              />
              <View
                className={classnames(styles.endpointDot, styles.endpointFinish)}
                style={{ left: `${trackWidth - TRACK_PAD_X}px`, top: `${finishDotY}px` }}
              />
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

        {hasDualViews && (
          <View className={styles.viewSwitchRow}>
            <View className={styles.viewSwitchTabs}>
              <Text
                className={classnames(
                  styles.viewSwitchTab,
                  viewMode === 'zone' && styles.viewSwitchTabActive
                )}
                onClick={() => setViewMode('zone')}
              >
                视图A · 按通险切段
              </Text>
              <Text
                className={classnames(
                  styles.viewSwitchTab,
                  viewMode === 'km5' && styles.viewSwitchTabActive
                )}
                onClick={() => setViewMode('km5')}
              >
                视图B · 每5km
              </Text>
            </View>
            <Text className={styles.viewSwitchMeta}>共 {riskZones.length} 段</Text>
          </View>
        )}
      </View>

      {selectedSegment && (
        <View className={styles.detailCard}>
          <Text className={styles.detailRange}>
            {selectedSegment.anchorTitle
              ? `${selectedSegment.label} · ${selectedSegment.anchorTitle}`
              : selectedSegment.label}
          </Text>
          <View className={styles.detailBadgeWrap}>
            <Text className={classnames(styles.detailBadge, styles[selectedSegment.road.tone])}>
              {selectedSegment.road.level}
              {selectedSegment.hazardScore !== undefined ? ` ${selectedSegment.hazardScore}` : ''}
            </Text>
            {selectedSegment.relativePhysical && (
              <Text
                className={classnames(
                  styles.physTag,
                  styles[`phys_${selectedSegment.relativePhysical.color}`]
                )}
              >
                {selectedSegment.relativePhysical.emoji} {selectedSegment.relativePhysical.tier}{' '}
                {selectedSegment.relativePhysical.ratio}×
              </Text>
            )}
          </View>

          <Text className={styles.detailConclusion}>{selectedSegment.conclusion}</Text>
          <Text className={styles.inlineMetrics}>{metricLine}</Text>

          <View className={styles.evidenceSection}>
            {selectedSegment.evidence.length > 0 ? (
              selectedSegment.evidence.map((item) => (
                <View key={item.id} className={styles.evidenceRow}>
                  <View
                    className={classnames(
                      styles.evidenceDot,
                      styles[`dot_${item.type}`]
                    )}
                  />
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
