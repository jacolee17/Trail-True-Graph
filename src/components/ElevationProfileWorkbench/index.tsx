import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Canvas, ScrollView, Text, View } from '@tarojs/components'
import Taro from '@tarojs/taro'
import classnames from 'classnames'
import type { ProfilePoint, RiskTone, RouteSegment } from '@/types/route'
import styles from './index.module.scss'

interface ElevationProfileWorkbenchProps {
  distanceKm: number
  segments: RouteSegment[]
  profilePoints?: ProfilePoint[]
  selectedSegmentId?: string
  onSelectSegment: (segment: RouteSegment) => void
  onOpenSegmentDetail?: (segment: RouteSegment) => void
}

const TONE_COLOR: Record<RiskTone, string> = {
  safe: '#4f8e6d',
  caution: '#d9a12e',
  uncertain: '#d66a43',
  critical: '#b84235',
  unknown: '#6f625d'
}

const TONE_BG: Record<RiskTone, string> = {
  safe: 'rgba(79, 142, 109, 0.10)',
  caution: 'rgba(217, 161, 46, 0.12)',
  uncertain: 'rgba(214, 106, 67, 0.12)',
  critical: 'rgba(184, 66, 53, 0.16)',
  unknown: 'rgba(111, 98, 93, 0.10)'
}

const TONE_BG_ACTIVE: Record<RiskTone, string> = {
  safe: 'rgba(79, 142, 109, 0.22)',
  caution: 'rgba(217, 161, 46, 0.24)',
  uncertain: 'rgba(214, 106, 67, 0.24)',
  critical: 'rgba(184, 66, 53, 0.28)',
  unknown: 'rgba(111, 98, 93, 0.20)'
}

const TRACK_PAD_X = 16
const MAIN_HEIGHT = 152
const MINI_HEIGHT = 44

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

const ElevationProfileWorkbench: React.FC<ElevationProfileWorkbenchProps> = ({
  distanceKm,
  segments,
  profilePoints,
  selectedSegmentId,
  onSelectSegment,
  onOpenSegmentDetail
}) => {
  const totalKm = useMemo(() => {
    const segMax = segments.reduce((max, seg) => Math.max(max, seg.endKm), 0)
    return Math.max(0.1, distanceKm || segMax || 1)
  }, [distanceKm, segments])

  const trackWidth = useMemo(() => {
    return Math.max(640, Math.min(1280, Math.round(totalKm * 24 + TRACK_PAD_X * 2)))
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

  const [viewportWidth, setViewportWidth] = useState(320)
  const [scrollLeft, setScrollLeft] = useState(0)
  const [windowRatio, setWindowRatio] = useState({ left: 0, width: 0.45 })
  const minimapRectRef = useRef<{ left: number; width: number }>({ left: 0, width: 320 })
  const instanceId = useRef(`epw-${Math.random().toString(36).slice(2, 8)}`).current
  const mainCanvasId = `${instanceId}-main`
  const miniCanvasId = `${instanceId}-mini`
  const viewportId = `${instanceId}-vp`
  const minimapId = `${instanceId}-mm`

  const selectedSegment = useMemo(
    () => segments.find((seg) => seg.id === selectedSegmentId) || segments[0],
    [segments, selectedSegmentId]
  )

  const segmentToneAtKm = useCallback(
    (km: number): RiskTone => {
      const hit =
        segments.find((seg) => km >= seg.startKm && km <= seg.endKm) ||
        segments[segments.length - 1]
      return hit?.road.tone || 'unknown'
    },
    [segments]
  )

  const updateWindowRatio = useCallback(
    (currentScrollLeft: number, currentViewportW: number) => {
      const visibleRatio = Math.min(1, Math.max(0.14, currentViewportW / trackWidth))
      const maxScroll = Math.max(1, trackWidth - currentViewportW)
      const clampedLeft = Math.max(0, Math.min(currentScrollLeft, maxScroll))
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
          updateWindowRatio(scrollLeft, vpRect.width)
        }
        if (mmRect?.width) {
          minimapRectRef.current = { left: mmRect.left || 0, width: mmRect.width }
        }
      })
  }, [minimapId, scrollLeft, updateWindowRatio, viewportId])

  const drawMainProfile = useCallback(() => {
    resolveCanvasContext(mainCanvasId, trackWidth, MAIN_HEIGHT, (ctx, width, height) => {
      ctx.clearRect(0, 0, width, height)
      const padTop = 18
      const padBottom = 14
      const plotW = Math.max(1, width - TRACK_PAD_X * 2)
      const plotH = Math.max(1, height - padTop - padBottom)
      const xOf = (km: number) => TRACK_PAD_X + (Math.min(totalKm, Math.max(0, km)) / totalKm) * plotW
      const yOf = (elev: number) =>
        hasElevation
          ? padTop + (1 - (elev - elevationBounds.min) / elevationBounds.span) * plotH
          : padTop + plotH * 0.55

      // 1. Segment risk bands
      segments.forEach((seg) => {
        const x1 = xOf(seg.startKm)
        const x2 = xOf(seg.endKm)
        const isSelected = seg.id === selectedSegment?.id
        ctx.fillStyle = isSelected ? TONE_BG_ACTIVE[seg.road.tone] : TONE_BG[seg.road.tone]
        ctx.fillRect(x1, 0, Math.max(1, x2 - x1), height - padBottom)

        if (isSelected) {
          ctx.fillStyle = TONE_COLOR[seg.road.tone]
          ctx.fillRect(x1, 0, Math.max(1, x2 - x1), 3)
        }

        if (seg.startKm > 0) {
          ctx.save()
          ctx.strokeStyle = 'rgba(29, 41, 36, 0.10)'
          ctx.lineWidth = 1
          ctx.setLineDash([3, 3])
          ctx.beginPath()
          ctx.moveTo(x1, 4)
          ctx.lineTo(x1, height - padBottom)
          ctx.stroke()
          ctx.restore()
        }
      })

      // 2. Terrain area fill
      const baseLineY = height - padBottom
      const gradient = ctx.createLinearGradient(0, padTop, 0, baseLineY)
      gradient.addColorStop(0, 'rgba(40, 72, 61, 0.18)')
      gradient.addColorStop(1, 'rgba(40, 72, 61, 0.02)')
      ctx.beginPath()
      validPoints.forEach((pt, idx) => {
        const x = xOf(pt.distanceKm)
        const y = yOf(pt.elevationM)
        if (idx === 0) ctx.moveTo(x, y)
        else ctx.lineTo(x, y)
      })
      ctx.lineTo(xOf(validPoints[validPoints.length - 1].distanceKm), baseLineY)
      ctx.lineTo(xOf(validPoints[0].distanceKm), baseLineY)
      ctx.closePath()
      ctx.fillStyle = gradient
      ctx.fill()

      // 3. Risk-colored elevation stroke
      ctx.lineWidth = 2.6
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

      // 4. Baseline
      ctx.strokeStyle = 'rgba(29, 41, 36, 0.16)'
      ctx.lineWidth = 1
      ctx.beginPath()
      ctx.moveTo(TRACK_PAD_X, baseLineY)
      ctx.lineTo(width - TRACK_PAD_X, baseLineY)
      ctx.stroke()

      // 5. Start & finish dots
      const first = validPoints[0]
      const last = validPoints[validPoints.length - 1]
      ;[
        { pt: first, fill: '#28483d' },
        { pt: last, fill: '#b84235' }
      ].forEach(({ pt, fill }) => {
        ctx.beginPath()
        ctx.arc(xOf(pt.distanceKm), yOf(pt.elevationM), 4, 0, Math.PI * 2)
        ctx.fillStyle = '#ffffff'
        ctx.fill()
        ctx.lineWidth = 2
        ctx.strokeStyle = fill
        ctx.stroke()
      })
    })
  }, [
    elevationBounds.min,
    elevationBounds.span,
    hasElevation,
    mainCanvasId,
    segmentToneAtKm,
    segments,
    selectedSegment?.id,
    totalKm,
    trackWidth,
    validPoints
  ])

  const drawMinimap = useCallback(() => {
    const miniW = minimapRectRef.current.width || 320
    resolveCanvasContext(miniCanvasId, miniW, MINI_HEIGHT, (ctx, width, height) => {
      ctx.clearRect(0, 0, width, height)
      const padX = 6
      const padY = 6
      const plotW = Math.max(1, width - padX * 2)
      const plotH = Math.max(1, height - padY * 2)
      const xOf = (km: number) => padX + (Math.min(totalKm, Math.max(0, km)) / totalKm) * plotW
      const yOf = (elev: number) =>
        hasElevation
          ? padY + (1 - (elev - elevationBounds.min) / elevationBounds.span) * plotH
          : height * 0.55

      // Soft area fill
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
      ctx.fillStyle = 'rgba(40, 72, 61, 0.10)'
      ctx.fill()

      // Risk-colored miniature stroke
      ctx.lineWidth = 2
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

  const currentScrollLeftRef = useRef(0)

  const handleScroll = useCallback(
    (event: any) => {
      const nextLeft = event?.detail?.scrollLeft ?? 0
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
    segments.forEach((seg) => {
      ticks.push({
        km: seg.endKm,
        left: TRACK_PAD_X + (Math.min(totalKm, seg.endKm) / totalKm) * plotW,
        label: `${Number(seg.endKm.toFixed(1))} km`
      })
    })
    return ticks
  }, [plotW, segments, totalKm])

  return (
    <View className={styles.workbench}>
      <View className={styles.header}>
        <Text className={styles.title}>路线海拔与风险剖面</Text>
        <Text className={styles.meta}>
          {hasElevation
            ? `${elevationBounds.min}–${elevationBounds.max} m · 横滑浏览`
            : '无高程数据 · 可点选分段'}
        </Text>
      </View>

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
            <Canvas
              id={mainCanvasId}
              canvasId={mainCanvasId}
              type='2d'
              className={styles.mainCanvas}
              style={{ width: `${trackWidth}px`, height: `${MAIN_HEIGHT}px` }}
            />
            {segments.map((seg) => {
              const segLeft = TRACK_PAD_X + (seg.startKm / totalKm) * plotW
              const segW = Math.max(12, ((seg.endKm - seg.startKm) / totalKm) * plotW)
              const active = seg.id === selectedSegment?.id
              return (
                <View
                  key={seg.id}
                  className={classnames(styles.hitZone, active && styles.hitZoneActive)}
                  style={{ left: `${segLeft}px`, width: `${segW}px` }}
                  onClick={() => handleSelectSegment(seg)}
                />
              )
            })}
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
        <Canvas
          id={miniCanvasId}
          canvasId={miniCanvasId}
          type='2d'
          className={styles.miniCanvas}
        />
        <View
          className={styles.minimapWindow}
          style={{
            left: `${(windowRatio.left * 100).toFixed(2)}%`,
            width: `${(windowRatio.width * 100).toFixed(2)}%`
          }}
        />
      </View>

      {selectedSegment && (
        <View
          className={styles.selectedPanel}
          onClick={() => onOpenSegmentDetail?.(selectedSegment)}
        >
          <View className={styles.selectedHead}>
            <View className={styles.selectedMeta}>
              <Text className={styles.selectedRange}>{selectedSegment.label}</Text>
              <Text className={classnames(styles.selectedBadge, styles[selectedSegment.road.tone])}>
                {selectedSegment.road.level}
              </Text>
            </View>
            <Text className={styles.selectedLink}>分段详情 ›</Text>
          </View>
          <Text className={styles.selectedSummary}>{selectedSegment.conclusion}</Text>
          <View className={styles.selectedMetrics}>
            <View className={styles.selectedMetricItem}>
              <Text className={styles.selectedMetricLabel}>最大坡度</Text>
              <Text className={styles.selectedMetricVal}>
                {selectedSegment.maxSlopePercent === undefined
                  ? '未知'
                  : `${selectedSegment.maxSlopePercent}%`}
              </Text>
            </View>
            <View className={styles.selectedMetricItem}>
              <Text className={styles.selectedMetricLabel}>爬升</Text>
              <Text className={styles.selectedMetricVal}>
                {selectedSegment.ascentM === undefined ? '未知' : `${selectedSegment.ascentM} m`}
              </Text>
            </View>
            <View className={styles.selectedMetricItem}>
              <Text className={styles.selectedMetricLabel}>下降</Text>
              <Text className={styles.selectedMetricVal}>
                {selectedSegment.descentM === undefined ? '未知' : `${selectedSegment.descentM} m`}
              </Text>
            </View>
          </View>
        </View>
      )}
    </View>
  )
}

export default ElevationProfileWorkbench
