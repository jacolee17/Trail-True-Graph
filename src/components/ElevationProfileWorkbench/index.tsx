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
}

const TONE_COLOR: Record<RiskTone, string> = {
  safe: '#6d967e',
  caution: '#c38a24',
  uncertain: '#d46b43',
  critical: '#bd3c2f',
  unknown: '#626a64'
}

const TONE_BG: Record<RiskTone, string> = {
  safe: 'rgba(109, 150, 126, 0.08)',
  caution: 'rgba(195, 138, 36, 0.09)',
  uncertain: 'rgba(212, 107, 67, 0.09)',
  critical: 'rgba(189, 60, 47, 0.15)',
  unknown: 'rgba(98, 106, 100, 0.08)'
}

const TRACK_PAD_X = 21
const MAIN_HEIGHT = 184
const MINI_HEIGHT = 55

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
  onSelectSegment
}) => {
  const totalKm = useMemo(() => {
    const segMax = segments.reduce((max, seg) => Math.max(max, seg.endKm), 0)
    return Math.max(0.1, distanceKm || segMax || 1)
  }, [distanceKm, segments])

  const trackWidth = useMemo(() => {
    return Math.max(820, Math.min(1360, Math.round(totalKm * 24 + TRACK_PAD_X * 2)))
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

  const [viewportWidth, setViewportWidth] = useState(375)
  const [scrollLeft, setScrollLeft] = useState(0)
  const [windowRatio, setWindowRatio] = useState({ left: 0, width: 0.45 })
  const currentScrollLeftRef = useRef(0)
  const minimapRectRef = useRef<{ left: number; width: number }>({ left: 0, width: 330 })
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
      const padTop = 26
      const padBottom = 26
      const plotW = Math.max(1, width - TRACK_PAD_X * 2)
      const plotH = Math.max(1, height - padTop - padBottom)
      const xOf = (km: number) =>
        TRACK_PAD_X + (Math.min(totalKm, Math.max(0, km)) / totalKm) * plotW
      const yOf = (elev: number) =>
        hasElevation
          ? padTop + (1 - (elev - elevationBounds.min) / elevationBounds.span) * plotH
          : padTop + plotH * 0.55

      // 1. Segment risk tint bands (matching flash-risk-result.html)
      segments.forEach((seg) => {
        const x1 = xOf(seg.startKm)
        const x2 = xOf(seg.endKm)
        ctx.fillStyle = TONE_BG[seg.road.tone]
        ctx.fillRect(x1, 0, Math.max(1, x2 - x1), height - padBottom)
      })

      // 2. Terrain area fill
      const baseLineY = height - padBottom
      const gradient = ctx.createLinearGradient(0, padTop, 0, baseLineY)
      gradient.addColorStop(0, 'rgba(45, 102, 82, 0.18)')
      gradient.addColorStop(1, 'rgba(45, 102, 82, 0.02)')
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
      ctx.lineWidth = 3.2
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
      ctx.strokeStyle = 'rgba(23, 39, 32, 0.18)'
      ctx.lineWidth = 1
      ctx.beginPath()
      ctx.moveTo(TRACK_PAD_X, baseLineY)
      ctx.lineTo(width - TRACK_PAD_X, baseLineY)
      ctx.stroke()

      // 5. Start & finish endpoint badges
      const first = validPoints[0]
      const last = validPoints[validPoints.length - 1]
      ;[first, last].forEach((pt) => {
        const cx = xOf(pt.distanceKm)
        const cy = yOf(pt.elevationM)
        ctx.beginPath()
        ctx.arc(cx, cy, 5, 0, Math.PI * 2)
        ctx.fillStyle = '#dbe5dc'
        ctx.fill()
        ctx.lineWidth = 1.5
        ctx.strokeStyle = '#173e32'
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
    totalKm,
    trackWidth,
    validPoints
  ])

  const drawMinimap = useCallback(() => {
    const miniW = minimapRectRef.current.width || 330
    resolveCanvasContext(miniCanvasId, miniW, MINI_HEIGHT, (ctx, width, height) => {
      ctx.clearRect(0, 0, width, height)
      const padX = 8
      const padY = 8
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
      ctx.fillStyle = 'rgba(45, 102, 82, 0.08)'
      ctx.fill()

      ctx.lineWidth = 2.4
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
      { km: 0, left: TRACK_PAD_X, label: '起点 · 0 km' }
    ]
    segments.forEach((seg, idx) => {
      const isLast = idx === segments.length - 1
      ticks.push({
        km: seg.endKm,
        left: TRACK_PAD_X + (Math.min(totalKm, seg.endKm) / totalKm) * plotW,
        label: isLast
          ? `终点 · ${Number(seg.endKm.toFixed(1))} km`
          : `${Number(seg.endKm.toFixed(1))} km`
      })
    })
    return ticks
  }, [plotW, segments, totalKm])

  const activeColor = selectedSegment ? TONE_COLOR[selectedSegment.road.tone] : '#626a64'

  return (
    <View className={styles.workbench}>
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
              const segW = Math.max(16, ((seg.endKm - seg.startKm) / totalKm) * plotW)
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
            <View className={styles.axis}>
              {boundaryTicks.map((tick, index) => (
                <Text
                  key={`${tick.km}-${index}`}
                  className={classnames(
                    styles.axisPill,
                    index === 0 && styles.axisPillStart,
                    index === boundaryTicks.length - 1 && styles.axisPillEnd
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

      {selectedSegment && (
        <View
          className={styles.segmentEvidence}
          style={{ borderLeftColor: activeColor }}
        >
          <View className={styles.segmentHead}>
            <View className={styles.segmentHeadingCopy}>
              <Text className={styles.segmentDistance}>{selectedSegment.label}</Text>
              <Text className={styles.segmentTitle}>{selectedSegment.road.level}</Text>
            </View>
            <Text className={styles.segmentLevel} style={{ color: activeColor }}>
              {selectedSegment.road.level}
            </Text>
          </View>

          <Text className={styles.segmentSummary}>{selectedSegment.conclusion}</Text>

          <View className={styles.segmentMetrics}>
            <View className={styles.segmentMetric}>
              <Text className={styles.metricIcon}>↗</Text>
              <View className={styles.metricCopy}>
                <Text className={styles.metricLabel}>最大坡度</Text>
                <Text className={styles.metricValue}>
                  {selectedSegment.maxSlopePercent === undefined
                    ? '未知'
                    : `${selectedSegment.maxSlopePercent}%`}
                </Text>
              </View>
            </View>
            <View className={classnames(styles.segmentMetric, styles.segmentMetricBorder)}>
              <Text className={styles.metricIcon}>↑</Text>
              <View className={styles.metricCopy}>
                <Text className={styles.metricLabel}>爬升</Text>
                <Text className={styles.metricValue}>
                  {selectedSegment.ascentM === undefined ? '未知' : `${selectedSegment.ascentM} m`}
                </Text>
              </View>
            </View>
            <View className={classnames(styles.segmentMetric, styles.segmentMetricBorder)}>
              <Text className={styles.metricIcon}>↓</Text>
              <View className={styles.metricCopy}>
                <Text className={styles.metricLabel}>下降</Text>
                <Text className={styles.metricValue}>
                  {selectedSegment.descentM === undefined
                    ? '未知'
                    : `${selectedSegment.descentM} m`}
                </Text>
              </View>
            </View>
          </View>

          {selectedSegment.evidence.length > 0 ? (
            <View className={styles.proofList}>
              {selectedSegment.evidence.map((item) => {
                const isNeg = item.type === 'negative'
                const isDirect = item.type === 'direct'
                return (
                  <View key={item.id} className={styles.proofRow}>
                    <Text
                      className={classnames(
                        styles.proofIcon,
                        isNeg
                          ? styles.proofIconNeg
                          : isDirect
                            ? styles.proofIconDirect
                            : styles.proofIconIndirect
                      )}
                    >
                      {isNeg ? '×' : isDirect ? '✓' : '?'}
                    </Text>
                    <Text className={styles.proofText}>{item.summary}</Text>
                  </View>
                )
              })}
            </View>
          ) : (
            <View className={styles.proofList}>
              <View className={styles.proofRow}>
                <Text className={classnames(styles.proofIcon, styles.proofIconIndirect)}>?</Text>
                <Text className={styles.proofText}>
                  暂无逐段轨迹文件证据，地形指标已计算，出行前请核验近期通过记录。
                </Text>
              </View>
            </View>
          )}
        </View>
      )}
    </View>
  )
}

export default ElevationProfileWorkbench
