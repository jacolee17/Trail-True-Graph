import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Image, Map as WeappMap, ScrollView, Text, View } from '@tarojs/components'
import type { MapProps } from '@tarojs/components'
import Taro, { useDidHide, useDidShow } from '@tarojs/taro'
import cardPinIcon from '@/assets/map/card-pin.png'
import cardReportIcon from '@/assets/map/card-report.png'
import ctrlLayersActiveIcon from '@/assets/map/ctrl-layers-active.png'
import ctrlLayersIcon from '@/assets/map/ctrl-layers.png'
import ctrlLocateIcon from '@/assets/map/ctrl-locate.png'
import tabPinDarkIcon from '@/assets/map/tab-pin-dark.png'
import tabPinWhiteIcon from '@/assets/map/tab-pin-white.png'
import { OFFLINE_PUBLIC_MAP_CARDS } from '@/data/mapSeedReports'
import {
  fetchMiniappReportById,
  fetchNearbyReports,
  fetchReportMapOverlay,
  isOpenGeoBackendAvailable
} from '@/services/openGeoApi'
import {
  getLocalHistoryMapCards,
  mergeNearbyAndLocalCards
} from '@/services/reportHistory'
import { useReportStore } from '@/store/reportStore'
import type {
  NearbyReportCardItem,
  RiskReport,
  RiskTone,
  RouteMapOverlay,
  RouteSegment
} from '@/types/route'
import {
  buildKmMilestones,
  buildRouteElevationChain,
  buildWeappElevationPolylines,
  buildWeappRiskPolylines,
  evaluateLiveProximity,
  formatDistanceShort,
  gcj02ToWgs84,
  getOverlayGcj02FramePoints,
  haversineKm,
  interpolateElevationHex,
  RISK_TONE_HEX,
  RISK_TONE_SHORT_LABEL,
  wgs84ToGcj02
} from '@/utils/geoMap'
import styles from './index.module.scss'

const MAP_ID = 'trail-live-map'
const DEFAULT_RADIUS_KM = 50
const DEFAULT_CENTER_GCJ02 = { latitude: 39.985, longitude: 116.173 }

const TONE_PIN_ICON: Record<RiskTone, string> = {
  safe: '/assets/map/pin-safe.png',
  caution: '/assets/map/pin-caution.png',
  uncertain: '/assets/map/pin-uncertain.png',
  critical: '/assets/map/pin-critical.png',
  unknown: '/assets/map/pin-unknown.png'
}

type LocationState = 'locating' | 'locked' | 'denied' | 'manual'
type MapTrackMode = 'risk' | 'elevation'

interface UserGpsLocation {
  gcjLat: number
  gcjLon: number
  wgsLat: number
  wgsLon: number
}

const SCALE_STEPS_M = [10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000, 100000]

const computeScaleBar = (zoom: number, latDeg: number): { label: string; widthRpx: number } => {
  const metersPerPx =
    (156543.03392 * Math.max(0.2, Math.cos((latDeg * Math.PI) / 180))) / Math.pow(2, zoom)
  const targetMeters = metersPerPx * 64
  let chosen = SCALE_STEPS_M[SCALE_STEPS_M.length - 1]
  for (const step of SCALE_STEPS_M) {
    if (step >= targetMeters * 0.72) {
      chosen = step
      break
    }
  }
  const widthPx = Math.max(36, Math.min(92, Math.round(chosen / Math.max(0.01, metersPerPx))))
  const label = chosen >= 1000 ? `${chosen / 1000} km` : `${chosen} m`
  return { label, widthRpx: widthPx * 2 }
}

const resolveCardRiskDotColor = (card: NearbyReportCardItem): string => {
  if (card.overallTone === 'critical' && (card.overallScore ?? 0) >= 8) {
    return '#d92626'
  }
  return RISK_TONE_HEX[card.overallTone] || RISK_TONE_HEX.unknown
}

const formatCardMeta = (card: NearbyReportCardItem): string => {
  const distPart = `${card.distanceKm.toFixed(1)} km`
  if (card.ascentM !== undefined) {
    return `${distPart} · 爬升 ${Math.round(card.ascentM).toLocaleString()} m`
  }
  return distPart
}

const formatCardDistance = (card: NearbyReportCardItem): string => {
  if (card.distanceToTrackKm !== undefined && card.distanceToTrackKm !== null) {
    return `距 ${formatDistanceShort(card.distanceToTrackKm)}`
  }
  return '距轨迹待定位'
}

const buildOfflineFallbackReport = (
  card: NearbyReportCardItem,
  overlay?: RouteMapOverlay | null
): RiskReport => {
  const zones = overlay?.zones || []
  const totalKm = Math.max(0.5, card.distanceKm || 1)
  const ascentM = card.ascentM ?? 0
  const descentM = card.descentM ?? ascentM
  const overallLabel = card.overallLevel || RISK_TONE_SHORT_LABEL[card.overallTone] || '待核验'

  const segments: RouteSegment[] =
    zones.length > 0
      ? zones.map((zone, idx) => {
          const spanKm = Math.max(0.1, zone.endKm - zone.startKm)
          const ratio = spanKm / totalKm
          const segAscent = Math.round(ascentM * ratio)
          const segDescent = Math.round(descentM * ratio)
          const toneLabel = RISK_TONE_SHORT_LABEL[zone.tone] || '待核验'
          const segScore = zone.hazardScore ?? card.overallScore ?? undefined
          const axis = {
            status: 'available' as const,
            score: segScore,
            level: zone.badge || toneLabel,
            tone: zone.tone,
            reasons: [
              zone.anchorTitle
                ? `途经 ${zone.anchorTitle}，区间评级：${toneLabel}`
                : `${zone.label} 区间通险评级：${toneLabel}`
            ]
          }
          return {
            id: zone.zoneId || `seg-${idx + 1}`,
            zoneKey: zone.zoneId,
            label: zone.label,
            anchorTitle: zone.anchorTitle,
            startKm: zone.startKm,
            endKm: zone.endKm,
            ascentM: segAscent,
            descentM: segDescent,
            hazardBadge: zone.badge,
            hazardScore: segScore,
            coupledDanger: zone.coupledDanger,
            road: axis,
            terrain: axis,
            fitness: axis,
            evidence: [],
            priority: zone.tone === 'critical' ? 3 : zone.tone === 'uncertain' ? 2 : 1,
            conclusion: zone.anchorTitle
              ? `${zone.anchorTitle}（${toneLabel}）`
              : `${zone.label} 风险等级：${toneLabel}`,
            advice:
              zone.tone === 'critical' || zone.tone === 'uncertain'
                ? '该区间存在较高通行风险，建议结伴并结合实时天气与路况谨慎通过。'
                : '整体路线较清晰，注意控制配速并提前备足饮水。'
          }
        })
      : [
          {
            id: 'seg-1',
            label: `0.0–${totalKm.toFixed(1)} km`,
            startKm: 0,
            endKm: totalKm,
            ascentM,
            descentM,
            road: {
              status: 'available',
              score: card.overallScore,
              level: overallLabel,
              tone: card.overallTone,
              reasons: [`综合通险评级：${overallLabel}`]
            },
            terrain: {
              status: 'available',
              score: card.overallScore,
              level: overallLabel,
              tone: card.overallTone,
              reasons: [`全程 ${totalKm.toFixed(1)} km，累计爬升 ${Math.round(ascentM)} m`]
            },
            fitness: {
              status: 'available',
              score: card.overallScore,
              level: overallLabel,
              tone: card.overallTone,
              reasons: []
            },
            evidence: [],
            priority: 1,
            conclusion: `${card.routeName} 综合评级为${overallLabel}。`,
            advice: '请结合现场天气、体能与离线轨迹导航安全通行。'
          }
        ]

  const sampleSteps = 24
  const baseEle = 220
  const peakGain = Math.max(120, Math.min(1800, ascentM * 0.55))
  const profilePoints = Array.from({ length: sampleSteps + 1 }, (_, i) => {
    const t = i / sampleSteps
    const wave = Math.sin(t * Math.PI) * peakGain + Math.sin(t * Math.PI * 3) * (peakGain * 0.14)
    return {
      distanceKm: Number((t * totalKm).toFixed(2)),
      elevationM: Math.round(baseEle + Math.max(0, wave))
    }
  })

  const rootAxis = {
    status: 'available' as const,
    score: card.overallScore,
    level: overallLabel,
    tone: card.overallTone,
    reasons: [`全程 ${totalKm.toFixed(1)} km · 爬升 ${Math.round(ascentM)} m`]
  }

  return {
    id: card.reportId,
    routeName: card.routeName,
    dataStatus: 'available',
    dataNotice: '当前展示实测库离线摘要报告，联网后将同步完整路网与高程核验详情。',
    distanceKm: Number(totalKm.toFixed(2)),
    ascentM: card.ascentM,
    descentM: card.descentM,
    overallScore: card.overallScore,
    overallLevel: overallLabel,
    overallTone: card.overallTone,
    conclusion: `${card.routeName} 全程 ${totalKm.toFixed(1)} km，累计爬升 ${Math.round(ascentM)} m，综合通险评级：${overallLabel}。`,
    road: rootAxis,
    terrain: rootAxis,
    fitness: rootAxis,
    viewAZones: segments,
    fixedDistanceSegments: segments,
    riskSegments: segments,
    profilePoints,
    mapOverlay: overlay || undefined,
    pointCount: overlay?.pointCount || segments.length * 10,
    generatedAt: card.generatedAt || Date.now()
  }
}

const LiveRiskMapPage: React.FC = () => {
  const queueOpenReport = useReportStore((state) => state.queueOpenReport)

  const [mapCenter, setMapCenter] = useState(DEFAULT_CENTER_GCJ02)
  const [mapScale, setMapScale] = useState(12)
  const [liveScaleZoom, setLiveScaleZoom] = useState(12)
  const [liveScaleLat, setLiveScaleLat] = useState(DEFAULT_CENTER_GCJ02.latitude)
  const [isSatellite, setIsSatellite] = useState(false)
  const [mapTrackMode, setMapTrackMode] = useState<MapTrackMode>('risk')
  const [locationState, setLocationState] = useState<LocationState>('locating')
  const [userLoc, setUserLoc] = useState<UserGpsLocation | null>(null)

  const [publicCards, setPublicCards] = useState<NearbyReportCardItem[]>([])
  const [localCards, setLocalCards] = useState<NearbyReportCardItem[]>([])
  const [selectedReportId, setSelectedReportId] = useState<string>('')
  const [overlayCache, setOverlayCache] = useState<Record<string, RouteMapOverlay>>({})
  const [openingReportId, setOpeningReportId] = useState<string>('')
  const [cardScrollLeft, setCardScrollLeft] = useState<number>(0)
  const [animateCardScroll, setAnimateCardScroll] = useState<boolean>(false)
  const [isDeckExpanded, setIsDeckExpanded] = useState(true)

  const trackingActiveRef = useRef(false)
  const lastLocUpdateAtRef = useRef(0)
  const lastLocRef = useRef<UserGpsLocation | null>(null)
  const markerToReportRef = useRef<Record<number, string>>({})
  const locationHandlerRef = useRef<((res: { latitude: number; longitude: number }) => void) | null>(
    null
  )
  const hasAutoCenteredOnGpsRef = useRef(false)
  const programmaticMoveUntilRef = useRef(0)
  const lastMarkerTapAtRef = useRef(0)

  const markProgrammaticMove = useCallback((durationMs = 900) => {
    programmaticMoveUntilRef.current = Date.now() + durationMs
  }, [])

  const merged = useMemo(
    () =>
      mergeNearbyAndLocalCards(publicCards, localCards, {
        refLat: userLoc?.wgsLat ?? null,
        refLon: userLoc?.wgsLon ?? null,
        radiusKm: DEFAULT_RADIUS_KM,
        sourceFilter: 'all'
      }),
    [publicCards, localCards, userLoc]
  )

  const cards = merged.items

  const selectedCard = useMemo(() => {
    if (!cards.length) return null
    return cards.find((c) => c.reportId === selectedReportId) || cards[0]
  }, [cards, selectedReportId])

  const activeOverlay: RouteMapOverlay | null = useMemo(() => {
    if (!selectedCard) return null
    return selectedCard.mapOverlay || overlayCache[selectedCard.reportId] || null
  }, [selectedCard, overlayCache])

  const frameOverlayOnMap = useCallback(
    (overlay: RouteMapOverlay | null, deckOpen = true) => {
      if (!overlay || process.env.TARO_ENV === 'h5') return
      const points = getOverlayGcj02FramePoints(overlay)
      if (points.length < 2) return
      markProgrammaticMove(900)
      try {
        const ctx = Taro.createMapContext(MAP_ID)
        ctx.includePoints({
          points,
          padding: [96, 44, deckOpen ? 240 : 120, 44]
        })
      } catch {
        const [cLat, cLon] = wgs84ToGcj02(overlay.center[0], overlay.center[1])
        setMapCenter({ latitude: cLat, longitude: cLon })
        setMapScale(13)
      }
    },
    [markProgrammaticMove]
  )

  useEffect(() => {
    if (!cards.length) {
      if (selectedReportId) setSelectedReportId('')
      return
    }
    if (!selectedReportId || !cards.some((c) => c.reportId === selectedReportId)) {
      setSelectedReportId(cards[0].reportId)
    }
  }, [cards, selectedReportId])

  useEffect(() => {
    if (!selectedCard) return
    const existing = selectedCard.mapOverlay || overlayCache[selectedCard.reportId]
    if (existing) {
      frameOverlayOnMap(existing, isDeckExpanded)
      return
    }
    if (!isOpenGeoBackendAvailable()) return

    let cancelled = false
    fetchReportMapOverlay(selectedCard.reportId)
      .then((ov) => {
        if (cancelled) return
        setOverlayCache((prev) => ({ ...prev, [selectedCard.reportId]: ov }))
        frameOverlayOnMap(ov, isDeckExpanded)
      })
      .catch((err) => {
        console.warn('[LiveMap] failed to load map overlay', {
          reportId: selectedCard.reportId,
          err
        })
      })

    return () => {
      cancelled = true
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedCard, overlayCache, frameOverlayOnMap])

  const loadReports = useCallback(async (latWgs?: number | null, lonWgs?: number | null) => {
    setLocalCards(getLocalHistoryMapCards())

    if (!isOpenGeoBackendAvailable()) {
      setPublicCards(OFFLINE_PUBLIC_MAP_CARDS)
      return
    }

    try {
      const res = await fetchNearbyReports({
        lat: latWgs ?? null,
        lon: lonWgs ?? null,
        radiusKm: DEFAULT_RADIUS_KM,
        limit: 15
      })
      setPublicCards(res.items)
    } catch (err) {
      console.warn('[LiveMap] nearby API unavailable, using offline curated public catalog', err)
      setPublicCards(OFFLINE_PUBLIC_MAP_CARDS)
    }
  }, [])

  const stopForegroundTracking = useCallback(() => {
    if (process.env.TARO_ENV === 'h5') return
    if (locationHandlerRef.current && typeof Taro.offLocationChange === 'function') {
      try {
        Taro.offLocationChange(locationHandlerRef.current)
      } catch {
        // ignore
      }
    }
    if (trackingActiveRef.current && typeof Taro.stopLocationUpdate === 'function') {
      try {
        Taro.stopLocationUpdate()
      } catch {
        // ignore
      }
    }
    trackingActiveRef.current = false
  }, [])

  const startForegroundTracking = useCallback(() => {
    if (process.env.TARO_ENV === 'h5' || trackingActiveRef.current) return
    if (
      typeof Taro.startLocationUpdate !== 'function' ||
      typeof Taro.onLocationChange !== 'function'
    ) {
      return
    }

    const handler = (res: { latitude: number; longitude: number }) => {
      const now = Date.now()
      const [wgsLat, wgsLon] = gcj02ToWgs84(res.latitude, res.longitude)
      const prev = lastLocRef.current
      const movedM = prev ? haversineKm(prev.wgsLat, prev.wgsLon, wgsLat, wgsLon) * 1000 : Infinity
      if (now - lastLocUpdateAtRef.current < 2500 && movedM < 15) return
      lastLocUpdateAtRef.current = now
      const next: UserGpsLocation = {
        gcjLat: res.latitude,
        gcjLon: res.longitude,
        wgsLat,
        wgsLon
      }
      lastLocRef.current = next
      setUserLoc(next)
      setLocationState('locked')
    }

    locationHandlerRef.current = handler
    Taro.onLocationChange(handler)
    Taro.startLocationUpdate({
      type: 'gcj02',
      success: () => {
        trackingActiveRef.current = true
      },
      fail: (err) => {
        console.warn('[LiveMap] startLocationUpdate unavailable', err)
        trackingActiveRef.current = false
      }
    })
  }, [])

  const locateAndRefresh = useCallback(
    async (moveCamera = true) => {
      setLocationState('locating')

      if (process.env.TARO_ENV === 'h5') {
        if (typeof navigator !== 'undefined' && navigator.geolocation) {
          navigator.geolocation.getCurrentPosition(
            (pos) => {
              const wgsLat = pos.coords.latitude
              const wgsLon = pos.coords.longitude
              const [gcjLat, gcjLon] = wgs84ToGcj02(wgsLat, wgsLon)
              const next = { gcjLat, gcjLon, wgsLat, wgsLon }
              lastLocRef.current = next
              setUserLoc(next)
              setLocationState('locked')
              if (moveCamera) setMapCenter({ latitude: gcjLat, longitude: gcjLon })
              loadReports(wgsLat, wgsLon)
            },
            () => {
              setLocationState('manual')
              loadReports()
            },
            { enableHighAccuracy: true, timeout: 6000 }
          )
          return
        }
        setLocationState('manual')
        await loadReports()
        return
      }

      try {
        const res = await Taro.getLocation({
          type: 'gcj02',
          isHighAccuracy: true
        })
        const [wgsLat, wgsLon] = gcj02ToWgs84(res.latitude, res.longitude)
        const next: UserGpsLocation = {
          gcjLat: res.latitude,
          gcjLon: res.longitude,
          wgsLat,
          wgsLon
        }
        lastLocRef.current = next
        setUserLoc(next)
        setLocationState('locked')
        if (moveCamera || !hasAutoCenteredOnGpsRef.current) {
          hasAutoCenteredOnGpsRef.current = true
          markProgrammaticMove(900)
          setMapCenter({ latitude: res.latitude, longitude: res.longitude })
          setMapScale(12)
        }
        startForegroundTracking()
        await loadReports(wgsLat, wgsLon)
      } catch (err) {
        console.warn('[LiveMap] getLocation failed or denied, falling back to catalog mode', err)
        setLocationState('denied')
        await loadReports()
      }
    },
    [loadReports, markProgrammaticMove, startForegroundTracking]
  )

  useEffect(() => {
    locateAndRefresh(true)
    return () => {
      stopForegroundTracking()
    }
  }, [locateAndRefresh, stopForegroundTracking])

  useDidShow(() => {
    setLocalCards(getLocalHistoryMapCards())
    if (locationState === 'locked') {
      startForegroundTracking()
    }
  })

  useDidHide(() => {
    stopForegroundTracking()
  })

  const activeProfilePoints = selectedCard?.fullReport?.profilePoints

  // Risk-colored OR real DEM elevation-gradient GCJ-02 polylines with soft dark drop shadow
  const polylines = useMemo(() => {
    if (mapTrackMode === 'elevation') {
      return buildWeappElevationPolylines(
        activeOverlay,
        activeProfilePoints,
        selectedCard?.distanceKm,
        selectedCard?.ascentM
      )
    }
    return buildWeappRiskPolylines(activeOverlay)
  }, [mapTrackMode, activeOverlay, activeProfilePoints, selectedCard?.distanceKm, selectedCard?.ascentM])

  // Unselected nearby route pins + selected route start/end/(hazard OR km milestone) markers
  const markers = useMemo(() => {
    const result: NonNullable<MapProps['markers']> = []
    const idMap: Record<number, string> = {}
    let nextId = 1
    const isEleMode = mapTrackMode === 'elevation'

    for (const card of cards) {
      if (selectedCard && card.reportId === selectedCard.reportId) continue
      const [gLat, gLon] = wgs84ToGcj02(card.startPoint[0], card.startPoint[1])
      const id = nextId++
      idMap[id] = card.reportId
      const shortTitle =
        card.routeName.length > 8 ? `${card.routeName.slice(0, 8)}…` : card.routeName
      result.push({
        id,
        latitude: Number(gLat.toFixed(6)),
        longitude: Number(gLon.toFixed(6)),
        iconPath: TONE_PIN_ICON[card.overallTone] || TONE_PIN_ICON.unknown,
        width: 24,
        height: 24,
        anchor: { x: 0.5, y: 0.5 },
        label: {
          content: shortTitle,
          color: '#1d2924',
          fontSize: 10,
          bgColor: '#ffffffEE',
          borderColor: RISK_TONE_HEX[card.overallTone] || RISK_TONE_HEX.unknown,
          borderWidth: 1,
          borderRadius: 6,
          padding: 4,
          anchorX: -28,
          anchorY: 12
        }
      })
    }

    if (activeOverlay?.markers?.length) {
      for (const m of activeOverlay.markers) {
        if (isEleMode && m.kind === 'hazard') continue
        const [gLat, gLon] = wgs84ToGcj02(m.lat, m.lon)
        const id = nextId++
        const iconPath =
          m.kind === 'start'
            ? '/assets/map/pin-start.png'
            : m.kind === 'end'
              ? '/assets/map/pin-end.png'
              : '/assets/map/pin-hazard.png'
        const isHazard = m.kind === 'hazard'
        result.push({
          id,
          latitude: Number(gLat.toFixed(6)),
          longitude: Number(gLon.toFixed(6)),
          iconPath,
          width: isHazard ? 28 : 26,
          height: isHazard ? 28 : 26,
          anchor: { x: 0.5, y: 0.5 },
          zIndex: isHazard ? 20 : 15,
          callout: {
            content: isHazard ? `${m.label}${m.km !== undefined ? ` (${m.km}km)` : ''}` : m.label,
            color: isHazard ? '#ffffff' : '#1d2924',
            fontSize: 11,
            borderRadius: 8,
            bgColor: isHazard ? RISK_TONE_HEX.critical : '#ffffff',
            padding: 6,
            display: isHazard ? 'ALWAYS' : 'BYCLICK'
          }
        })
      }
    }

    if (isEleMode && activeOverlay) {
      const milestones = buildKmMilestones(
        activeOverlay,
        activeProfilePoints,
        selectedCard?.distanceKm,
        liveScaleZoom,
        selectedCard?.ascentM,
        userLoc?.wgsLat,
        userLoc?.wgsLon
      )
      for (const kmPt of milestones) {
        const id = nextId++
        result.push({
          id,
          latitude: kmPt.gcjLat,
          longitude: kmPt.gcjLon,
          iconPath: '/assets/map/pin-km-anchor.png',
          width: 2,
          height: 2,
          anchor: { x: 0.5, y: 0.5 },
          zIndex: 12,
          label: {
            content: kmPt.label,
            color: '#1d2924',
            fontSize: 10,
            bgColor: '#ffffffF5',
            borderColor: kmPt.colorHex,
            borderWidth: 1.5,
            borderRadius: 9,
            padding: 4,
            anchorX: kmPt.label.length >= 4 ? -18 : -14,
            anchorY: -10
          }
        })
      }
    }

    markerToReportRef.current = idMap
    return result
  }, [
    mapTrackMode,
    cards,
    selectedCard,
    activeOverlay,
    activeProfilePoints,
    liveScaleZoom,
    userLoc?.wgsLat,
    userLoc?.wgsLon
  ])

  // Phase 2: Real-time GPS x Risk-Zone Proximity banner (only when GPS locked & near/on route)
  const liveProximity = useMemo(() => {
    if (!userLoc || !activeOverlay) return null
    const info = evaluateLiveProximity(userLoc.wgsLat, userLoc.wgsLon, activeOverlay)
    return info.status === 'far' ? null : info
  }, [userLoc, activeOverlay])

  const scrollToCardById = useCallback(
    (reportId: string) => {
      const idx = cards.findIndex((c) => c.reportId === reportId)
      if (idx < 0) return
      let windowWidth = 375
      try {
        const sys = Taro.getSystemInfoSync()
        if (sys?.windowWidth) windowWidth = sys.windowWidth
      } catch {
        // fallback to 375px reference width
      }
      const stridePx = ((408 + 26) * windowWidth) / 750
      setCardScrollLeft(Math.max(0, Math.round(idx * stridePx)))
    },
    [cards]
  )

  const handleMarkerTap = useCallback(
    (e: { detail: { markerId: number } }) => {
      lastMarkerTapAtRef.current = Date.now()
      const rid = markerToReportRef.current[e.detail.markerId]
      if (rid) {
        setSelectedReportId(rid)
        if (!isDeckExpanded) {
          setAnimateCardScroll(false)
          scrollToCardById(rid)
          setIsDeckExpanded(true)
        } else {
          setAnimateCardScroll(true)
          scrollToCardById(rid)
        }
      }
    },
    [isDeckExpanded, scrollToCardById]
  )

  const handleMapTap = useCallback(() => {
    if (Date.now() - lastMarkerTapAtRef.current < 300) return
    setAnimateCardScroll(false)
    setIsDeckExpanded(false)
  }, [])

  const syncLiveScaleBar = useCallback(() => {
    if (process.env.TARO_ENV === 'h5') return
    try {
      const ctx = Taro.createMapContext(MAP_ID)
      ctx.getScale({
        success: (res) => {
          if (typeof res?.scale === 'number' && Number.isFinite(res.scale)) {
            setLiveScaleZoom(res.scale)
          }
        }
      })
      ctx.getCenterLocation({
        success: (res) => {
          if (typeof res?.latitude === 'number' && Number.isFinite(res.latitude)) {
            setLiveScaleLat(res.latitude)
          }
        }
      })
    } catch {
      // ignore if map context not yet mounted
    }
  }, [])

  const scaleBar = useMemo(
    () => computeScaleBar(liveScaleZoom, liveScaleLat),
    [liveScaleZoom, liveScaleLat]
  )

  const handleRegionChange = useCallback(
    (e: {
      type?: string
      causedBy?: string
      detail?: { type?: string; causedBy?: string }
    }) => {
      const phase = e.detail?.type || e.type
      const causedBy = e.detail?.causedBy || e.causedBy
      if (phase === 'end') {
        syncLiveScaleBar()
      }
      if (causedBy === 'update') return
      if (Date.now() < programmaticMoveUntilRef.current) return
      const isUserMove =
        (phase === 'begin' && causedBy === 'gesture') ||
        (phase === 'end' && (causedBy === 'drag' || causedBy === 'scale'))
      if (isUserMove) {
        setAnimateCardScroll(false)
        setIsDeckExpanded(false)
      }
    },
    [syncLiveScaleBar]
  )

  const handleOpenFullReport = useCallback(
    async (card: NearbyReportCardItem, e?: { stopPropagation?: () => void }) => {
      if (e?.stopPropagation) e.stopPropagation()
      if (openingReportId) return

      const openUnderEvaluateTab = async (report: RiskReport) => {
        queueOpenReport(report)
        await Taro.switchTab({ url: '/pages/index/index' })
      }

      if (card.fullReport) {
        await openUnderEvaluateTab(card.fullReport)
        return
      }

      const fallbackOverlay = card.mapOverlay || overlayCache[card.reportId] || null

      if (isOpenGeoBackendAvailable()) {
        setOpeningReportId(card.reportId)
        Taro.showLoading({ title: '读取报告中…' })
        try {
          const full = await fetchMiniappReportById(card.reportId)
          await openUnderEvaluateTab(full)
          return
        } catch (err) {
          console.warn('[LiveMap] failed to fetch full report, using offline card summary', err)
          await openUnderEvaluateTab(buildOfflineFallbackReport(card, fallbackOverlay))
          return
        } finally {
          Taro.hideLoading()
          setOpeningReportId('')
        }
      }

      await openUnderEvaluateTab(buildOfflineFallbackReport(card, fallbackOverlay))
    },
    [openingReportId, overlayCache, queueOpenReport]
  )

  const handleSelectCard = useCallback(
    (card: NearbyReportCardItem) => {
      if (card.reportId === selectedReportId) {
        const ov = card.mapOverlay || overlayCache[card.reportId] || null
        frameOverlayOnMap(ov, true)
        return
      }
      setSelectedReportId(card.reportId)
    },
    [selectedReportId, overlayCache, frameOverlayOnMap]
  )

  const handleExpandDeck = useCallback(() => {
    setIsDeckExpanded(true)
  }, [])

  const handleLocateButton = useCallback(async () => {
    if (locationState === 'denied' && process.env.TARO_ENV !== 'h5') {
      try {
        const res = await Taro.openSetting()
        if (res.authSetting?.['scope.userLocation']) {
          await locateAndRefresh(true)
          return
        }
      } catch {
        // fall through to retry
      }
    }
    if (userLoc && process.env.TARO_ENV !== 'h5') {
      markProgrammaticMove(900)
      try {
        Taro.createMapContext(MAP_ID).moveToLocation({
          latitude: userLoc.gcjLat,
          longitude: userLoc.gcjLon
        })
      } catch {
        setMapCenter({ latitude: userLoc.gcjLat, longitude: userLoc.gcjLon })
      }
      await loadReports(userLoc.wgsLat, userLoc.wgsLon)
      return
    }
    await locateAndRefresh(true)
  }, [locationState, userLoc, locateAndRefresh, loadReports, markProgrammaticMove])

  const renderH5FallbackMap = () => {
    if (!activeOverlay?.zones?.length) {
      return (
        <View className={styles.h5MapFallback} onClick={handleMapTap}>
          <Text className={styles.emptyText}>选择下方路线卡片查看通险颜色叠加</Text>
        </View>
      )
    }
    const [minLon, minLat, maxLon, maxLat] = activeOverlay.bbox
    const lonToMercX = (lon: number) => (lon + 180) / 360
    const latToMercY = (lat: number) => {
      const rad = (Math.max(-85.0511, Math.min(85.0511, lat)) * Math.PI) / 180
      return (1 - Math.log(Math.tan(rad) + 1 / Math.cos(rad)) / Math.PI) / 2
    }
    const mxMin = lonToMercX(minLon)
    const mxMax = lonToMercX(maxLon)
    const myMin = latToMercY(maxLat)
    const myMax = latToMercY(minLat)
    const dMx = Math.max(0.00003, mxMax - mxMin)
    const dMy = Math.max(0.00003, myMax - myMin)

    let zoom = 13
    for (let z = 15; z >= 10; z -= 1) {
      const n = 2 ** z
      if (dMx * n <= 2.2 && dMy * n <= 2.6) {
        zoom = z
        break
      }
    }
    const n = 2 ** zoom
    const cols = 3
    const rows = 4
    const centerTileX = (mxMin + mxMax) * 0.5 * n
    const centerTileY = (myMin + myMax) * 0.5 * n + 0.15
    const x0 = Math.floor(centerTileX - cols / 2)
    const y0 = Math.floor(centerTileY - rows / 2)
    const viewW = cols * 256
    const viewH = rows * 256

    const toXY = (lat: number, lon: number) => [
      (lonToMercX(lon) * n - x0) * 256,
      (latToMercY(lat) * n - y0) * 256
    ]

    const tiles: Array<{ key: string; url: string; leftPct: string; topPct: string }> = []
    for (let ry = 0; ry < rows; ry += 1) {
      for (let rx = 0; rx < cols; rx += 1) {
        const tx = x0 + rx
        const ty = y0 + ry
        const url = isSatellite
          ? `https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/${zoom}/${ty}/${tx}`
          : `https://tile.openstreetmap.org/${zoom}/${tx}/${ty}.png`
        tiles.push({
          key: `${zoom}-${tx}-${ty}`,
          url,
          leftPct: `${(rx / cols) * 100}%`,
          topPct: `${(ry / rows) * 100}%`
        })
      }
    }

    const isEleMode = mapTrackMode === 'elevation'
    const eleChain = isEleMode
      ? buildRouteElevationChain(
          activeOverlay,
          activeProfilePoints,
          selectedCard?.distanceKm,
          selectedCard?.ascentM
        )
      : null

    const linesSvg =
      isEleMode && eleChain
        ? eleChain.vertices
            .slice(0, -1)
            .map((a, idx) => {
              const b = eleChain.vertices[idx + 1]
              const [x0, y0] = toXY(a.lat, a.lon)
              const [x1, y1] = toXY(b.lat, b.lon)
              const stroke = interpolateElevationHex((a.norm + b.norm) * 0.5)
              return `<line x1="${x0.toFixed(1)}" y1="${y0.toFixed(1)}" x2="${x1.toFixed(1)}" y2="${y1.toFixed(1)}" stroke="${stroke}" stroke-width="10" stroke-linecap="round"/>`
            })
            .join('')
        : activeOverlay.zones
            .map((z) => {
              const ptsStr = z.points
                .map(([lat, lon]) => {
                  const [x, y] = toXY(lat, lon)
                  return `${x.toFixed(1)},${y.toFixed(1)}`
                })
                .join(' ')
              const stroke = RISK_TONE_HEX[z.tone] || RISK_TONE_HEX.unknown
              const dash = z.tone === 'unknown' ? ' stroke-dasharray="10 8"' : ''
              return `<polyline points="${ptsStr}" fill="none" stroke="${stroke}" stroke-width="10"${dash} stroke-linecap="round" stroke-linejoin="round"/>`
            })
            .join('')

    const kmMilestonesSvg = isEleMode
      ? buildKmMilestones(
          activeOverlay,
          activeProfilePoints,
          selectedCard?.distanceKm,
          zoom,
          selectedCard?.ascentM,
          userLoc?.wgsLat,
          userLoc?.wgsLon
        )
          .map((kmPt) => {
            const [x, y] = toXY(kmPt.lat, kmPt.lon)
            const w = kmPt.label.length >= 4 ? 64 : 54
            const h = 34
            const rx = x - w * 0.5
            const ry = y - h * 0.5
            return `<g><rect x="${rx.toFixed(1)}" y="${ry.toFixed(1)}" width="${w}" height="${h}" rx="17" fill="#ffffff" fill-opacity="0.96" stroke="${kmPt.colorHex}" stroke-width="3"/><text x="${x.toFixed(1)}" y="${(y + 6).toFixed(1)}" text-anchor="middle" font-size="18" font-weight="700" fill="#1d2924" font-family="system-ui, sans-serif">${kmPt.label}</text></g>`
          })
          .join('')
      : ''

    const markersSvg = activeOverlay.markers
      .filter((m) => !(isEleMode && m.kind === 'hazard'))
      .map((m) => {
        const [x, y] = toXY(m.lat, m.lon)
        const col =
          m.kind === 'start'
            ? '#28483d'
            : m.kind === 'end'
              ? '#1d2924'
              : RISK_TONE_HEX.critical
        return `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="13" fill="${col}" stroke="#ffffff" stroke-width="4"/>`
      })
      .join('')
    const svgUri = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(
      `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${viewW} ${viewH}"><defs><filter id="trackShadow" x="-15%" y="-15%" width="130%" height="130%"><feDropShadow dx="0" dy="4" stdDeviation="4" flood-color="#14221c" flood-opacity="0.34"/></filter></defs><g filter="url(#trackShadow)">${linesSvg}</g>${kmMilestonesSvg}${markersSvg}</svg>`
    )}`

    return (
      <View className={styles.h5MapFallback} onClick={handleMapTap}>
        <View className={styles.h5MapStage}>
          {tiles.map((tile) => (
            <Image
              key={tile.key}
              className={styles.h5TileImg}
              src={tile.url}
              mode='scaleToFill'
              style={{
                left: tile.leftPct,
                top: tile.topPct,
                width: `${100 / cols}%`,
                height: `${100 / rows}%`
              }}
            />
          ))}
          <Image className={styles.h5MapSvg} mode='scaleToFill' src={svgUri} />
        </View>
      </View>
    )
  }

  return (
    <View className={styles.page}>
      {process.env.TARO_ENV === 'h5' ? (
        renderH5FallbackMap()
      ) : (
        <WeappMap
          id={MAP_ID}
          className={styles.mapCanvas}
          latitude={mapCenter.latitude}
          longitude={mapCenter.longitude}
          scale={mapScale}
          showLocation={locationState === 'locked'}
          enableSatellite={isSatellite}
          showCompass
          showScale={false}
          enableZoom
          enableScroll
          enableRotate
          polyline={polylines}
          markers={markers}
          onTap={handleMapTap}
          onMarkerTap={handleMarkerTap}
          onRegionChange={handleRegionChange}
        />
      )}

      {/* 居中悬浮比例尺，随底部卡片展开/收起平滑调整高度 */}
      <View className={`${styles.scaleBarWrap} ${!isDeckExpanded ? styles.scaleBarWrapCompact : ''}`}>
        <View className={styles.scaleBarInner}>
          <Text
            className={`${styles.scaleBarLabel} ${isSatellite ? styles.scaleBarLabelLight : ''}`}
          >
            {scaleBar.label}
          </Text>
          <View
            className={`${styles.scaleBarTick} ${isSatellite ? styles.scaleBarTickLight : ''}`}
            style={{ width: `${scaleBar.widthRpx}rpx` }}
          />
        </View>
      </View>

      {/* 右侧悬浮地图工具（纯 Icon：地图类型切换、定位），固定位置不随卡片收起/展开移动 */}
      <View className={styles.mapControls}>
        <View
          className={`${styles.ctrlBtn} ${isSatellite ? styles.ctrlBtnActive : ''}`}
          hoverClass={styles.ctrlBtnPressed}
          hoverStartTime={0}
          hoverStayTime={40}
          onClick={() => setIsSatellite((prev) => !prev)}
        >
          <Image
            className={styles.ctrlIconImg}
            src={isSatellite ? ctrlLayersActiveIcon : ctrlLayersIcon}
            mode='aspectFit'
          />
        </View>

        <View
          className={styles.ctrlBtn}
          hoverClass={styles.ctrlBtnPressed}
          hoverStartTime={0}
          hoverStayTime={40}
          onClick={handleLocateButton}
        >
          <Image className={styles.ctrlIconImg} src={ctrlLocateIcon} mode='aspectFit' />
        </View>
      </View>

      {/* 底部卡片组白底渐变遮罩（卡片展开时柔和托底，收起时平滑消隐） */}
      <View
        className={`${styles.bottomGradientMask} ${
          !isDeckExpanded ? styles.bottomGradientMaskHidden : ''
        }`}
      />

      {/* 收起态底部悬浮栏：居中 Liquid Glass iOS 胶囊切换 Tab（风险 / 当前公里数），右侧纯白圆形「▲数量」按钮 */}
      <View
        className={`${styles.collapsedDock} ${isDeckExpanded ? styles.collapsedDockHidden : ''}`}
      >
        {liveProximity && (() => {
          const isRiskActive = mapTrackMode === 'risk'
          const toneKey = liveProximity.riskLabel === '极高风险' ? 'extreme' : liveProximity.tone
          const activeThumbToneClass = styles[`thumb_${toneKey}`] || styles.thumb_unknown
          const inactiveRiskTextClass = styles[`riskText_${toneKey}`] || styles.riskText_unknown
          return (
            <View
              className={`${styles.proximityBanner} ${
                isSatellite ? styles.proximityBannerSat : ''
              }`}
              hoverClass={styles.proximityBannerPressed}
              hoverStartTime={0}
              hoverStayTime={40}
            >
              <View className={styles.proximityTabTrack}>
                <View
                  className={`${styles.proximityTabThumb} ${
                    isRiskActive ? activeThumbToneClass : styles.proximityTabThumbKm
                  }`}
                />
                <View
                  className={styles.proximityTabBtn}
                  onClick={() => setMapTrackMode('risk')}
                >
                  <Text
                    className={`${styles.proximityTabText} ${
                      isRiskActive ? styles.proximityTabTextActive : inactiveRiskTextClass
                    }`}
                  >
                    {liveProximity.riskLabel}
                  </Text>
                </View>
                <View
                  className={styles.proximityTabBtn}
                  onClick={() => setMapTrackMode('elevation')}
                >
                  <Image
                    className={styles.proximityPinIcon}
                    src={isRiskActive ? tabPinDarkIcon : tabPinWhiteIcon}
                    mode='aspectFit'
                  />
                  <Text
                    className={`${styles.proximityTabText} ${styles.proximityKmText} ${
                      isRiskActive ? styles.proximityKmTextIdle : styles.proximityTabTextActive
                    }`}
                  >
                    {`${liveProximity.projectedKm.toFixed(1)} km`}
                  </Text>
                </View>
              </View>
            </View>
          )
        })()}

        <View
          className={styles.collapsedCountBtn}
          hoverClass={styles.collapsedCountBtnPressed}
          hoverStartTime={0}
          hoverStayTime={40}
          onClick={handleExpandDeck}
        >
          <Text className={styles.collapsedCountChevron}>▲</Text>
          <Text className={styles.collapsedCountNum}>{cards.length}</Text>
        </View>
      </View>

      {/* 底部横向滑动报告卡片组：严格复用 main 上传页 historyCard 视觉结构；移动或点击地图时向下滑出隐藏 */}
      <View className={`${styles.bottomDeck} ${!isDeckExpanded ? styles.bottomDeckHidden : ''}`}>
        {cards.length > 0 ? (
          <ScrollView
            scrollX
            scrollWithAnimation={animateCardScroll}
            scrollLeft={cardScrollLeft}
            className={styles.cardScroll}
            showScrollbar={false}
          >
            <View className={styles.cardTrack}>
              {cards.map((card) => {
                const isActive = selectedCard?.reportId === card.reportId
                return (
                  <View
                    key={card.reportId}
                    id={`card-${card.reportId}`}
                    className={`${styles.historyCard} ${isActive ? styles.historyCardActive : ''}`}
                    onClick={() => handleSelectCard(card)}
                  >
                    <View className={styles.historyTitleRow}>
                      <View
                        className={styles.riskDot}
                        style={{ backgroundColor: resolveCardRiskDotColor(card) }}
                      />
                      <Text className={styles.historyName}>{card.routeName}</Text>
                    </View>
                    <View className={styles.historyBody}>
                      <View className={styles.historyInfo}>
                        <Text className={styles.historyMeta}>{formatCardMeta(card)}</Text>
                        <View className={styles.historyDistRow}>
                          <Image className={styles.distPinIcon} src={cardPinIcon} mode='aspectFit' />
                          <Text className={styles.historyDistText}>{formatCardDistance(card)}</Text>
                        </View>
                      </View>
                      <View
                        className={styles.reportJumpBtn}
                        hoverClass={styles.reportJumpBtnPressed}
                        hoverStartTime={0}
                        hoverStayTime={40}
                        hoverStopPropagation
                        onClick={(ev) => handleOpenFullReport(card, ev)}
                      >
                        <Image
                          className={styles.reportJumpIcon}
                          src={cardReportIcon}
                          mode='aspectFit'
                        />
                      </View>
                    </View>
                  </View>
                )
              })}
            </View>
          </ScrollView>
        ) : (
          <View className={styles.emptyCard}>
            <Text className={styles.emptyText}>
              {userLoc ? `当前定位 ${DEFAULT_RADIUS_KM} km 内暂无可用报告` : '附近暂无可用路线报告'}
            </Text>
          </View>
        )}
      </View>
    </View>
  )
}

export default LiveRiskMapPage
