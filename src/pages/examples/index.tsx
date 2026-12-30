import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Image, Input, Map as WeappMap, ScrollView, Text, View } from '@tarojs/components'
import type { ITouchEvent, MapProps } from '@tarojs/components'
import Taro, {
  useDidHide,
  useDidShow,
  useShareAppMessage,
  useShareTimeline,
  useTabItemTap
} from '@tarojs/taro'
import cardPinIcon from '@/assets/map/card-pin.png'
import cardReportIcon from '@/assets/map/card-report.png'
import ctrlCompassIcon from '@/assets/map/ctrl-compass.png'
import ctrlLayersActiveIcon from '@/assets/map/ctrl-layers-active.png'
import ctrlLayersIcon from '@/assets/map/ctrl-layers.png'
import ctrlLocateIcon from '@/assets/map/ctrl-locate.png'
import ctrlPinActiveIcon from '@/assets/map/ctrl-pin-active.png'
import ctrlPinIcon from '@/assets/map/ctrl-pin.png'
import BounceHorizontalScroll from '@/components/BounceHorizontalScroll'
import { OFFLINE_PUBLIC_MAP_CARDS } from '@/data/mapSeedReports'
import { useDelayedCardPress } from '@/hooks/useDelayedCardPress'
import { useTolerantTap } from '@/hooks/useTolerantTap'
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
  computeTravelHeadingDeg,
  evaluateLiveProximity,
  formatDistanceShort,
  gcj02ToWgs84,
  getOverlayGcj02FramePoints,
  haversineKm,
  interpolateElevationHex,
  RISK_TONE_HEX,
  RISK_TONE_SHORT_LABEL,
  wgs84ToGcj02,
  type GpsTrackFix
} from '@/utils/geoMap'
import {
  loadPreferredMapReportId,
  resolveActiveMapRouteSelection,
  savePreferredMapReportId
} from '@/utils/mapRouteSelection'
import {
  buildOverlayGcjGeometry,
  computeOverlayFitCamera,
  hasOverlayVisibleInRegion,
  parseRegionBounds,
  type MapRegionBounds,
  type RawMapRegionLike
} from '@/utils/mapViewportVisibility'
import styles from './index.module.scss'

const MAP_ID = 'trail-live-map'
const DECK_ID = 'live-map-bottom-deck'
const TAB_TRACK_ID = 'live-map-proximity-track'
const DEFAULT_RADIUS_KM = 50
const DEFAULT_CENTER_GCJ02 = { latitude: 39.985, longitude: 116.173 }
const MANUAL_SHEET_EXIT_MS = 260
const USER_MANUAL_PIN_ICON = '/assets/map/pin-user.png'
const DECK_DRAG_SLOP_PX = 5
const DECK_FLICK_MIN_PX = 32
const DECK_FLICK_VELOCITY_PX_PER_MS = 0.42
const DECK_DEFAULT_HEIGHT_PX = 170
const DECK_VELOCITY_WINDOW_MS = 110
const DECK_RENDER_THROTTLE_MS = 16
const TAB_DRAG_SLOP_PX = 10
const TAB_INACTIVE_DRAG_SLOP_PX = 18
const TAB_FLICK_MIN_PX = 14
const TAB_FLICK_VELOCITY_PX_PER_MS = 0.35
const TAB_VELOCITY_WINDOW_MS = 110
const TAB_RENDER_THROTTLE_MS = 16
const TRACK_MODE_DEFER_MS = 160
const TAB_REGION_FALLBACK_MS = 120

interface DeckSwipeGesture {
  mode: 'idle' | 'pending' | 'dragging' | 'rejected'
  startX: number
  startY: number
  anchorY: number
  offsetY: number
  lastRenderTs: number
  lastRenderedY: number
  samples: Array<{ y: number; t: number }>
}

const createIdleDeckSwipe = (): DeckSwipeGesture => ({
  mode: 'idle',
  startX: 0,
  startY: 0,
  anchorY: 0,
  offsetY: 0,
  lastRenderTs: 0,
  lastRenderedY: 0,
  samples: []
})

interface TabThumbGesture {
  mode: 'idle' | 'pending' | 'dragging'
  startX: number
  startProgress: number
  currentProgress: number
  lastRenderTs: number
  lastRenderedProgress: number
  samples: Array<{ x: number; t: number }>
}

const createIdleTabThumbGesture = (): TabThumbGesture => ({
  mode: 'idle',
  startX: 0,
  startProgress: 0,
  currentProgress: 0,
  lastRenderTs: 0,
  lastRenderedProgress: 0,
  samples: []
})

const getDeckTouchPoint = (event?: ITouchEvent): { x: number; y: number } | null => {
  const touch = event?.touches?.[0] || event?.changedTouches?.[0]
  if (!touch) return null
  const x = typeof touch.clientX === 'number' ? touch.clientX : touch.pageX
  const y = typeof touch.clientY === 'number' ? touch.clientY : touch.pageY
  if (typeof x !== 'number' || typeof y !== 'number') return null
  return { x, y }
}

interface ManualLocationPreset {
  id: string
  name: string
  region: string
  hint: string
  wgsLat: number
  wgsLon: number
}

const MANUAL_LOCATION_PRESETS: ManualLocationPreset[] = [
  {
    id: 'xiangshan_start',
    name: '香山 SN 起点',
    region: '北京 · 海淀',
    hint: '轨迹起点 · 距香山路线 0 m',
    wgsLat: 39.997722,
    wgsLon: 116.187933
  },
  {
    id: 'matianling_hazard',
    name: '麻田岭高危段',
    region: '河北 · 蔚县',
    hint: '上里罗村无路陡坡 · 触发高危提示',
    wgsLat: 39.644967,
    wgsLon: 114.822276
  },
  {
    id: 'yili_start',
    name: '伊犁托赛线起点',
    region: '新疆 · 伊犁',
    hint: '轨迹起点 · 距伊赛牧道 0 m',
    wgsLat: 44.212172,
    wgsLon: 81.28767
  }
]

const TONE_PIN_ICON: Record<RiskTone, string> = {
  safe: '/assets/map/pin-safe.png',
  caution: '/assets/map/pin-caution.png',
  uncertain: '/assets/map/pin-uncertain.png',
  critical: '/assets/map/pin-critical.png',
  extreme: '/assets/map/pin-hazard.png',
  unknown: '/assets/map/pin-unknown.png'
}

const SHOW_MANUAL_LOCATION_CONTROL = false

type LocationState = 'locating' | 'locked' | 'denied' | 'manual'
type MapTrackMode = 'risk' | 'elevation'

interface UserGpsLocation {
  gcjLat: number
  gcjLon: number
  wgsLat: number
  wgsLon: number
  headingDeg?: number
}

const SCALE_STEPS_M = [
  5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000, 100000, 200000, 500000,
  1000000
]

const computeScaleBar = (zoom: number, latDeg: number): { label: string; widthRpx: number } => {
  const safeZoom = Number.isFinite(zoom) ? Math.max(3, Math.min(20, zoom)) : 12
  const safeLat = Number.isFinite(latDeg) ? Math.max(-85, Math.min(85, latDeg)) : 39.985
  const metersPerPx =
    (156543.03392 * Math.max(0.2, Math.cos((safeLat * Math.PI) / 180))) / Math.pow(2, safeZoom)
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

const estimateOverlayZoom = (overlay: RouteMapOverlay): number => {
  const [minLon, minLat, maxLon, maxLat] = overlay.bbox
  const latRad = (Math.max(-80, Math.min(80, overlay.center[0])) * Math.PI) / 180
  const spanLonDeg = Math.max(0.002, Math.abs(maxLon - minLon))
  const spanLatDeg = Math.max(0.002, Math.abs(maxLat - minLat))
  const zoomLon = Math.log2((360 * 0.72) / spanLonDeg)
  const zoomLat = Math.log2((180 * Math.max(0.2, Math.cos(latRad)) * 0.65) / spanLatDeg)
  return Math.max(5, Math.min(16, Math.min(zoomLon, zoomLat)))
}

const resolveCardRiskDotColor = (card: NearbyReportCardItem): string => {
  if (
    card.overallTone === 'extreme' ||
    (card.overallTone === 'critical' && (card.overallScore ?? 0) >= 8)
  ) {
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
  const overallLabel = card.overallLevel || RISK_TONE_SHORT_LABEL[card.overallTone] || '状态待核验'

  const segments: RouteSegment[] =
    zones.length > 0
      ? zones.map((zone, idx) => {
          const spanKm = Math.max(0.1, zone.endKm - zone.startKm)
          const ratio = spanKm / totalKm
          const segAscent = Math.round(ascentM * ratio)
          const segDescent = Math.round(descentM * ratio)
          const toneLabel = zone.riskLevel || RISK_TONE_SHORT_LABEL[zone.tone] || '状态待核验'
          const segScore = zone.hazardScore ?? card.overallScore ?? undefined
          const axis = {
            status: 'available' as const,
            score: segScore,
            level: toneLabel,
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
            priority:
              zone.tone === 'extreme' || zone.tone === 'critical'
                ? 3
                : zone.tone === 'uncertain'
                  ? 2
                  : 1,
            conclusion: zone.anchorTitle
              ? `${zone.anchorTitle}（${toneLabel}）`
              : `${zone.label} 风险等级：${toneLabel}`,
            advice:
              zone.tone === 'extreme' ||
              zone.tone === 'critical' ||
              zone.tone === 'uncertain'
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
  const setReport = useReportStore((state) => state.setReport)

  const [mapCenter, setMapCenter] = useState(DEFAULT_CENTER_GCJ02)
  const [mapScale, setMapScale] = useState(12)
  const [mapRotate, setMapRotate] = useState(0)
  const [liveMapRotate, setLiveMapRotate] = useState(0)
  const [liveScaleZoom, setLiveScaleZoom] = useState(12)
  const [liveScaleLat, setLiveScaleLat] = useState(DEFAULT_CENTER_GCJ02.latitude)
  const [isSatellite, setIsSatellite] = useState(false)
  const [mapTrackMode, setMapTrackMode] = useState<MapTrackMode>('risk')
  const [renderedTrackMode, setRenderedTrackMode] = useState<MapTrackMode>('risk')
  const [isNetworkOnline, setIsNetworkOnline] = useState<boolean>(() => {
    if (process.env.TARO_ENV === 'h5' && typeof navigator !== 'undefined') {
      return navigator.onLine !== false
    }
    return true
  })
  const [locationState, setLocationState] = useState<LocationState>('locating')
  const [userLoc, setUserLoc] = useState<UserGpsLocation | null>(null)
  const [manualLabel, setManualLabel] = useState<string>('')
  const [manualSheetVisible, setManualSheetVisible] = useState(false)
  const [manualSheetMounted, setManualSheetMounted] = useState(false)
  const [manualSheetClosing, setManualSheetClosing] = useState(false)
  const [manualLatInput, setManualLatInput] = useState('')
  const [manualLonInput, setManualLonInput] = useState('')

  const [publicCards, setPublicCards] = useState<NearbyReportCardItem[]>([])
  const [localCards, setLocalCards] = useState<NearbyReportCardItem[]>(() =>
    getLocalHistoryMapCards()
  )
  const [preferredReportId, setPreferredReportId] = useState<string>(() =>
    loadPreferredMapReportId()
  )
  const [selectedReportId, setSelectedReportId] = useState<string>(() =>
    loadPreferredMapReportId()
  )
  const [deckLeadReportId, setDeckLeadReportId] = useState<string>(() =>
    loadPreferredMapReportId()
  )
  const [reportsSettled, setReportsSettled] = useState<boolean>(false)
  const [overlayCache, setOverlayCache] = useState<Record<string, RouteMapOverlay>>({})
  const [openingReportId, setOpeningReportId] = useState<string>('')
  const [cardScrollLeft, setCardScrollLeft] = useState<number>(0)
  const [cardScrollNonce, setCardScrollNonce] = useState<number>(0)
  const [animateCardScroll, setAnimateCardScroll] = useState<boolean>(false)
  const [isDeckExpanded, setIsDeckExpanded] = useState(false)
  const [deckDragging, setDeckDragging] = useState(false)
  const [deckDragY, setDeckDragY] = useState(0)
  const [deckHeightPx, setDeckHeightPx] = useState(DECK_DEFAULT_HEIGHT_PX)
  const [deckTransitionMs, setDeckTransitionMs] = useState(0)
  const [modeToastText, setModeToastText] = useState('')
  const [modeToastVisible, setModeToastVisible] = useState(false)
  const [tabThumbDragging, setTabThumbDragging] = useState(false)
  const [tabThumbProgress, setTabThumbProgress] = useState(0)

  const trackingActiveRef = useRef(false)
  const lastLocUpdateAtRef = useRef(0)
  const lastLocRef = useRef<UserGpsLocation | null>(null)
  const gpsTrackHistoryRef = useRef<GpsTrackFix[]>([])
  const lastMatchedProgressRef = useRef<{ reportId: string; projectedKm: number } | null>(null)
  const lastNearbyFetchLocRef = useRef<{ wgsLat: number; wgsLon: number } | null>(null)
  const loadReportsSeqRef = useRef(0)
  const markerToReportRef = useRef<Record<number, string>>({})
  const locationHandlerRef = useRef<
    | ((res: {
        latitude: number
        longitude: number
        speed?: number
        accuracy?: number
        horizontalAccuracy?: number
        heading?: number
        course?: number
      }) => void)
    | null
  >(null)

  const recordGpsFixAndComputeHeading = useCallback(
    (
      wgsLat: number,
      wgsLon: number,
      nativeHeadingDeg?: number,
      nativeSpeedMps?: number,
      accuracyM?: number
    ): number | undefined => {
      const now = Date.now()
      const hist = gpsTrackHistoryRef.current
      if (hist.length > 0) {
        const last = hist[hist.length - 1]
        const gapMs = now - last.timestamp
        const jumpM = haversineKm(last.lat, last.lon, wgsLat, wgsLon) * 1000
        if (gapMs > 300_000 || jumpM > 500) {
          gpsTrackHistoryRef.current = []
          lastMatchedProgressRef.current = null
        }
      }
      const nextHist = gpsTrackHistoryRef.current
      const accuracyAcceptable = !Number.isFinite(accuracyM) || (accuracyM as number) <= 50
      if (accuracyAcceptable) {
        const last = nextHist[nextHist.length - 1]
        const stepM = last ? haversineKm(last.lat, last.lon, wgsLat, wgsLon) * 1000 : Infinity
        if (!last || stepM >= 5) {
          nextHist.push({ lat: wgsLat, lon: wgsLon, timestamp: now })
          while (nextHist.length > 30 || (nextHist.length > 1 && now - nextHist[0].timestamp > 180_000)) {
            nextHist.shift()
          }
        }
      }
      return computeTravelHeadingDeg(nextHist, nativeHeadingDeg, nativeSpeedMps)
    },
    []
  )
  const hasAutoCenteredOnGpsRef = useRef(false)
  const programmaticMoveUntilRef = useRef(0)
  const lastMarkerTapAtRef = useRef(0)
  const localCardsSigRef = useRef(
    localCards.map((c) => `${c.reportId}:${c.generatedAt || 0}`).join('|')
  )
  const lastFramedKeyRef = useRef('')

  const commitPreferredReport = useCallback((reportId: string) => {
    setSelectedReportId(reportId)
    setPreferredReportId(reportId)
    savePreferredMapReportId(reportId)
  }, [])

  const syncLocalCardsIfChanged = useCallback(() => {
    const next = getLocalHistoryMapCards()
    const nextSig = next.map((c) => `${c.reportId}:${c.generatedAt || 0}`).join('|')
    if (nextSig !== localCardsSigRef.current) {
      localCardsSigRef.current = nextSig
      setLocalCards(next)
    }
  }, [])
  const deckInteractingRef = useRef(false)
  const deckTouchUntilRef = useRef(0)
  const deckDragClickUntilRef = useRef(0)
  const ignoreNextCardPressRef = useRef(false)
  const returningFromReportRef = useRef(false)
  const {
    pressedId: pressedCardId,
    handlePressStart: handleCardPressStart,
    handlePressEnd: handleCardPressEnd,
    cancelPress: cancelCardPress
  } = useDelayedCardPress(100)
  const { pressedKey: pressedMapBtnKey, bindTap: bindMapTap } = useTolerantTap<string>({
    slopPx: 22
  })
  const deckSwipeRef = useRef<DeckSwipeGesture>(createIdleDeckSwipe())
  const deckHeightRef = useRef(DECK_DEFAULT_HEIGHT_PX)
  const deckSnapTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const modeToastTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const trackModeSyncTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const mapTrackModeRef = useRef<MapTrackMode>('risk')
  const renderedTrackModeRef = useRef<MapTrackMode>('risk')
  const tabActionSeqRef = useRef(0)
  const tabSwipeRef = useRef<TabThumbGesture>(createIdleTabThumbGesture())
  const tabTrackWidthRef = useRef(210)
  const tabTrackLeftRef = useRef(0)
  const tabTrackMeasuredRef = useRef(false)
  const tabTapTargetRef = useRef<MapTrackMode | null>(null)
  const lastFastTabTapAtRef = useRef(0)
  const tabDragClickUntilRef = useRef(0)
  const mapTouchRef = useRef<{
    x: number
    y: number
    t: number
    moved: boolean
    multi: boolean
  } | null>(null)
  const mapTapCollapseTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const isCardDeckVisibleRef = useRef(false)
  const compassResetTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const manualCloseTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const scalePollTimerRef = useRef<ReturnType<typeof setInterval> | null>(null)
  const scalePollStopRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const scaleWatchdogTimerRef = useRef<ReturnType<typeof setInterval> | null>(null)
  const scaleSettleTimersRef = useRef<Array<ReturnType<typeof setTimeout>>>([])
  const lastUpdatedSyncAtRef = useRef(0)
  const mapWidthPxRef = useRef(0)
  const mapHeightPxRef = useRef(0)
  const mapCtxRef = useRef<ReturnType<typeof Taro.createMapContext> | null>(null)
  const lastRegionZoomRef = useRef<number | null>(null)
  const lastGetScaleRef = useRef<number | null>(null)
  const scaleCalibrationOffsetRef = useRef(0)
  const liveMapRotateRef = useRef(0)
  const cameraJitterSignRef = useRef(1)
  const lastRegionBoundsRef = useRef<MapRegionBounds | null>(null)
  const lastRegionBoundsAtRef = useRef(0)
  const tabTouchStartAtRef = useRef(0)
  const inFlightTabRegionRef = useRef<{
    id: number
    pending: Array<(bounds: MapRegionBounds | null) => void>
  } | null>(null)
  const tabRegionReqSeqRef = useRef(0)
  const tabRegionFallbackTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const regionDirtyRef = useRef(true)
  const isRegionChangingRef = useRef(false)
  const regionChangeBeginAtRef = useRef(0)
  const framingOverlayRef = useRef<{ overlay: RouteMapOverlay; until: number } | null>(null)

  const getMapContext = useCallback(() => {
    if (!mapCtxRef.current) {
      mapCtxRef.current = Taro.createMapContext(MAP_ID)
    }
    return mapCtxRef.current
  }, [])

  useEffect(() => {
    if (manualCloseTimerRef.current) {
      clearTimeout(manualCloseTimerRef.current)
      manualCloseTimerRef.current = null
    }
    if (manualSheetVisible) {
      setManualSheetClosing(false)
      setManualSheetMounted(true)
    } else if (manualSheetMounted) {
      setManualSheetClosing(true)
      manualCloseTimerRef.current = setTimeout(() => {
        setManualSheetMounted(false)
        setManualSheetClosing(false)
        manualCloseTimerRef.current = null
      }, MANUAL_SHEET_EXIT_MS)
    }
    return () => {
      if (manualCloseTimerRef.current) {
        clearTimeout(manualCloseTimerRef.current)
        manualCloseTimerRef.current = null
      }
    }
  }, [manualSheetVisible, manualSheetMounted])

  const markProgrammaticMove = useCallback((durationMs = 900) => {
    programmaticMoveUntilRef.current = Date.now() + durationMs
    regionDirtyRef.current = true
    framingOverlayRef.current = null
    tabTouchStartAtRef.current = 0
  }, [])

  const updateLiveScale = useCallback((nextZoom?: number, nextLat?: number) => {
    if (typeof nextZoom === 'number' && Number.isFinite(nextZoom) && nextZoom >= 3 && nextZoom <= 22) {
      setLiveScaleZoom((prev) => (Math.abs(prev - nextZoom) > 0.03 ? nextZoom : prev))
    }
    if (typeof nextLat === 'number' && Number.isFinite(nextLat) && Math.abs(nextLat) <= 90) {
      setLiveScaleLat((prev) => (Math.abs(prev - nextLat) > 0.05 ? nextLat : prev))
    }
  }, [])

  const getMapViewportSizePx = useCallback((): { width: number; height: number } => {
    if (mapWidthPxRef.current > 0 && mapHeightPxRef.current > 0) {
      return { width: mapWidthPxRef.current, height: mapHeightPxRef.current }
    }
    try {
      const info =
        typeof (Taro as any).getWindowInfo === 'function'
          ? (Taro as any).getWindowInfo()
          : Taro.getSystemInfoSync()
      if (info?.windowWidth && info.windowWidth > 0) {
        mapWidthPxRef.current = info.windowWidth
      }
      if (info?.windowHeight && info.windowHeight > 0) {
        mapHeightPxRef.current = info.windowHeight
      }
      if (mapWidthPxRef.current > 0 && mapHeightPxRef.current > 0) {
        return { width: mapWidthPxRef.current, height: mapHeightPxRef.current }
      }
    } catch {
      // fallback to standard 375 × 667 logical px
    }
    if (mapWidthPxRef.current <= 0) mapWidthPxRef.current = 375
    if (mapHeightPxRef.current <= 0) mapHeightPxRef.current = 667
    return { width: mapWidthPxRef.current, height: mapHeightPxRef.current }
  }, [])

  const getMapViewportWidthPx = useCallback((): number => {
    return getMapViewportSizePx().width
  }, [getMapViewportSizePx])

  const syncLiveScaleBar = useCallback(() => {
    if (process.env.TARO_ENV === 'h5') return
    if (deckInteractingRef.current) return
    try {
      const ctx = getMapContext()
      const viewportWidthPx = getMapViewportWidthPx()
      let regionUpdatedThisTick = false
      let tickRegionZoom: number | null = null
      let tickGetScale: number | null = null

      const maybeCalibrateScaleOffset = () => {
        if (tickRegionZoom === null || tickGetScale === null) return
        if (Math.abs(liveMapRotateRef.current) >= 3) return
        const regionActive =
          isRegionChangingRef.current && Date.now() - regionChangeBeginAtRef.current < 1800
        if (regionActive || mapTouchRef.current?.moved) return
        const offset = tickGetScale - tickRegionZoom
        if (Number.isFinite(offset) && Math.abs(offset) <= 1.5) {
          scaleCalibrationOffsetRef.current = offset
        }
      }

      if (typeof ctx.getRegion === 'function') {
        ctx.getRegion({
          success: (res) => {
            const parsedBounds = parseRegionBounds(res)
            if (parsedBounds) {
              lastRegionBoundsRef.current = parsedBounds
              lastRegionBoundsAtRef.current = Date.now()
              const regionActive =
                isRegionChangingRef.current && Date.now() - regionChangeBeginAtRef.current < 1800
              if (!regionActive && !mapTouchRef.current?.moved) {
                regionDirtyRef.current = false
              }
            }
            const ne = res?.northeast
            const sw = res?.southwest
            if (
              ne &&
              sw &&
              typeof ne.latitude === 'number' &&
              typeof sw.latitude === 'number' &&
              typeof ne.longitude === 'number' &&
              typeof sw.longitude === 'number'
            ) {
              const midLat = (ne.latitude + sw.latitude) * 0.5
              const lonSpanDeg =
                ne.longitude >= sw.longitude
                  ? ne.longitude - sw.longitude
                  : ne.longitude + 360 - sw.longitude
              if (lonSpanDeg > 1e-6 && lonSpanDeg < 360) {
                const regionZoom = Math.log2((viewportWidthPx * 360) / (256 * lonSpanDeg))
                if (Number.isFinite(regionZoom) && regionZoom >= 3 && regionZoom <= 22) {
                  tickRegionZoom = regionZoom
                  maybeCalibrateScaleOffset()
                  const prevRegionZoom = lastRegionZoomRef.current
                  if (prevRegionZoom === null || Math.abs(regionZoom - prevRegionZoom) > 0.03) {
                    regionUpdatedThisTick = true
                    lastRegionZoomRef.current = regionZoom
                    updateLiveScale(regionZoom, midLat)
                  } else {
                    updateLiveScale(undefined, midLat)
                  }
                  return
                }
              }
              updateLiveScale(undefined, midLat)
            }
          }
        })
      }

      ctx.getScale({
        success: (res) => {
          const gs = res?.scale
          if (typeof gs === 'number' && Number.isFinite(gs) && gs >= 3 && gs <= 22) {
            tickGetScale = gs
            maybeCalibrateScaleOffset()
            const prevGetScale = lastGetScaleRef.current
            lastGetScaleRef.current = gs
            if (prevGetScale === null) {
              if (lastRegionZoomRef.current === null) {
                updateLiveScale(gs, undefined)
              }
            } else if (!regionUpdatedThisTick && Math.abs(gs - prevGetScale) > 0.03) {
              const delta = gs - prevGetScale
              if (lastRegionZoomRef.current !== null) {
                const calibrated = Math.max(3, Math.min(22, lastRegionZoomRef.current + delta))
                lastRegionZoomRef.current = calibrated
                updateLiveScale(calibrated, undefined)
              } else {
                updateLiveScale(gs, undefined)
              }
            }
          }
        }
      })

      if (typeof ctx.getRotate === 'function') {
        ctx.getRotate({
          success: (res) => {
            const rot = res?.rotate
            if (typeof rot === 'number' && Number.isFinite(rot)) {
              liveMapRotateRef.current = rot
              setLiveMapRotate((prev) => (Math.abs(prev - rot) > 0.5 ? rot : prev))
            }
          }
        })
      }

      if (lastRegionZoomRef.current === null) {
        ctx.getCenterLocation({
          success: (res) => {
            if (typeof res?.latitude === 'number' && Number.isFinite(res.latitude)) {
              updateLiveScale(undefined, res.latitude)
            }
          }
        })
      }
    } catch {
      // ignore if map context not yet mounted
    }
  }, [getMapContext, getMapViewportWidthPx, updateLiveScale])

  const stopScalePolling = useCallback(() => {
    if (scalePollTimerRef.current) {
      clearInterval(scalePollTimerRef.current)
      scalePollTimerRef.current = null
    }
    if (scalePollStopRef.current) {
      clearTimeout(scalePollStopRef.current)
      scalePollStopRef.current = null
    }
  }, [])

  const stopScaleWatchdog = useCallback(() => {
    if (scaleWatchdogTimerRef.current) {
      clearInterval(scaleWatchdogTimerRef.current)
      scaleWatchdogTimerRef.current = null
    }
  }, [])

  const startScaleWatchdog = useCallback(() => {
    if (process.env.TARO_ENV === 'h5') return
    if (scaleWatchdogTimerRef.current) return
    // Low-frequency fallback only (active zoom/pan uses event-driven startScalePolling)
    // and skipped while card deck is expanded or interacting to keep frame pacing silky.
    scaleWatchdogTimerRef.current = setInterval(() => {
      if (isCardDeckVisibleRef.current || deckInteractingRef.current) return
      syncLiveScaleBar()
    }, 1500)
  }, [syncLiveScaleBar])

  const clearScaleSettleTimers = useCallback(() => {
    for (const t of scaleSettleTimersRef.current) {
      clearTimeout(t)
    }
    scaleSettleTimersRef.current = []
  }, [])

  const startScalePolling = useCallback(() => {
    if (process.env.TARO_ENV === 'h5') return
    stopScalePolling()
    syncLiveScaleBar()
    scalePollTimerRef.current = setInterval(() => {
      syncLiveScaleBar()
    }, 110)
    scalePollStopRef.current = setTimeout(() => {
      stopScalePolling()
    }, 3500)
  }, [stopScalePolling, syncLiveScaleBar])

  const scheduleScaleSync = useCallback(
    (skipImmediate = false) => {
      if (process.env.TARO_ENV === 'h5') return
      clearScaleSettleTimers()
      if (!skipImmediate) {
        syncLiveScaleBar()
      }
      const delays = skipImmediate ? [220, 480, 820] : [100, 320, 700]
      scaleSettleTimersRef.current = delays.map((delay) =>
        setTimeout(() => syncLiveScaleBar(), delay)
      )
    },
    [clearScaleSettleTimers, syncLiveScaleBar]
  )

  const handleMapUpdated = useCallback(() => {
    const now = Date.now()
    if (now - lastUpdatedSyncAtRef.current < 120) return
    lastUpdatedSyncAtRef.current = now
    syncLiveScaleBar()
  }, [syncLiveScaleBar])

  const clearMapTapCollapseTimer = useCallback(() => {
    if (mapTapCollapseTimerRef.current) {
      clearTimeout(mapTapCollapseTimerRef.current)
      mapTapCollapseTimerRef.current = null
    }
  }, [])

  const collapseDeckForMapTap = useCallback(() => {
    clearMapTapCollapseTimer()
    if (deckSnapTimerRef.current) {
      clearTimeout(deckSnapTimerRef.current)
      deckSnapTimerRef.current = null
    }
    if (!isCardDeckVisibleRef.current) return
    setDeckTransitionMs(260)
    setDeckDragging(false)
    setAnimateCardScroll(false)
    setIsDeckExpanded(false)
  }, [clearMapTapCollapseTimer])

  const handleMapTouchStart = useCallback(
    (e: ITouchEvent) => {
      clearMapTapCollapseTimer()
      tabTouchStartAtRef.current = 0
      const touchCount = e?.touches?.length || 0
      const pt = getDeckTouchPoint(e)
      const isMulti = touchCount > 1
      mapTouchRef.current = pt
        ? { x: pt.x, y: pt.y, t: Date.now(), moved: isMulti, multi: isMulti }
        : { x: 0, y: 0, t: Date.now(), moved: isMulti, multi: isMulti }
      if (isMulti) {
        regionDirtyRef.current = true
        framingOverlayRef.current = null
        programmaticMoveUntilRef.current = 0
        startScalePolling()
      }
    },
    [clearMapTapCollapseTimer, startScalePolling]
  )

  const handleMapTouchMove = useCallback(
    (e: ITouchEvent) => {
      const state = mapTouchRef.current
      if (!state) return
      const touchCount = e?.touches?.length || 0
      if (touchCount > 1) {
        if (!state.multi) {
          state.multi = true
          state.moved = true
          regionDirtyRef.current = true
          framingOverlayRef.current = null
          programmaticMoveUntilRef.current = 0
          startScalePolling()
        }
        return
      }
      if (state.moved) return
      const pt = getDeckTouchPoint(e)
      if (!pt) return
      if (Math.hypot(pt.x - state.x, pt.y - state.y) > 12) {
        state.moved = true
        regionDirtyRef.current = true
        framingOverlayRef.current = null
        programmaticMoveUntilRef.current = 0
        startScalePolling()
      }
    },
    [startScalePolling]
  )

  const handleMapTouchEnd = useCallback(
    (e: ITouchEvent) => {
      const state = mapTouchRef.current
      mapTouchRef.current = null

      if (!state || state.moved || state.multi) {
        stopScalePolling()
        scheduleScaleSync()
        return
      }

      const endPt = getDeckTouchPoint(e)
      const dist = endPt ? Math.hypot(endPt.x - state.x, endPt.y - state.y) : 0
      const elapsed = Date.now() - state.t
      const isCleanTap = dist <= 12 && elapsed <= 350

      if (!isCleanTap) {
        stopScalePolling()
        scheduleScaleSync()
        return
      }

      if (
        isCardDeckVisibleRef.current &&
        !deckInteractingRef.current &&
        Date.now() >= deckTouchUntilRef.current &&
        Date.now() - lastMarkerTapAtRef.current >= 300
      ) {
        // Bypass WeChat <map enableZoom> ~300ms double-tap wait while giving onMarkerTap 25ms to preempt
        clearMapTapCollapseTimer()
        mapTapCollapseTimerRef.current = setTimeout(() => {
          mapTapCollapseTimerRef.current = null
          if (
            Date.now() - lastMarkerTapAtRef.current < 300 ||
            deckInteractingRef.current ||
            Date.now() < deckTouchUntilRef.current
          ) {
            return
          }
          collapseDeckForMapTap()
        }, 25)
      }
    },
    [clearMapTapCollapseTimer, collapseDeckForMapTap, scheduleScaleSync, stopScalePolling]
  )

  const handleMapTouchCancel = useCallback(() => {
    mapTouchRef.current = null
    clearMapTapCollapseTimer()
    stopScalePolling()
    scheduleScaleSync()
  }, [clearMapTapCollapseTimer, scheduleScaleSync, stopScalePolling])

  const merged = useMemo(
    () =>
      mergeNearbyAndLocalCards(publicCards, localCards, {
        refLat: userLoc?.wgsLat ?? null,
        refLon: userLoc?.wgsLon ?? null,
        radiusKm: DEFAULT_RADIUS_KM,
        sourceFilter: 'all',
        overlayById: overlayCache
      }),
    [publicCards, localCards, userLoc, overlayCache]
  )

  const cards = merged.items

  const deckCards = useMemo(() => {
    if (!deckLeadReportId || cards.length <= 1) return cards
    const idx = cards.findIndex((c) => c.reportId === deckLeadReportId)
    if (idx <= 0) return cards
    return [cards[idx], ...cards.slice(0, idx), ...cards.slice(idx + 1)]
  }, [cards, deckLeadReportId])

  const selectedCard = useMemo(() => {
    if (!cards.length) return null
    const matched = cards.find((c) => c.reportId === selectedReportId)
    if (matched) return matched
    if (!reportsSettled && preferredReportId) return null
    return cards[0]
  }, [cards, selectedReportId, reportsSettled, preferredReportId])

  const activeOverlay: RouteMapOverlay | null = useMemo(() => {
    if (!selectedCard) return null
    return selectedCard.mapOverlay || overlayCache[selectedCard.reportId] || null
  }, [selectedCard, overlayCache])

  const activeOverlayGcjGeom = useMemo(() => buildOverlayGcjGeometry(activeOverlay), [activeOverlay])

  const frameOverlayOnMap = useCallback(
    (overlay: RouteMapOverlay | null, deckOpen = true) => {
      if (!overlay) return
      if (process.env.TARO_ENV === 'h5') {
        const estZoom = estimateOverlayZoom(overlay)
        updateLiveScale(estZoom, overlay.center[0])
        return
      }
      const padding: [number, number, number, number] = [96, 44, deckOpen ? 240 : 120, 44]
      const vp = getMapViewportSizePx()
      const fit = computeOverlayFitCamera(
        overlay,
        vp.width,
        vp.height,
        padding,
        liveMapRotateRef.current,
        scaleCalibrationOffsetRef.current
      )
      if (fit) {
        stopScalePolling()
        clearScaleSettleTimers()
        markProgrammaticMove(900)
        framingOverlayRef.current = { overlay, until: Date.now() + 450 }
        // Alternate an imperceptible micro-jitter (~10 cm / 0.002 zoom) so Taro always emits
        // latitude/longitude/scale into Frame-0 setData even when re-framing the same route.
        const jitterSign = (cameraJitterSignRef.current = -cameraJitterSignRef.current)
        const nextLat = Number((fit.latitude + jitterSign * 1e-6).toFixed(6))
        const nextLon = Number((fit.longitude + jitterSign * 1e-6).toFixed(6))
        const nextScale = Number(
          Math.max(3, Math.min(18, fit.scale + jitterSign * 0.002)).toFixed(3)
        )
        setMapCenter({ latitude: nextLat, longitude: nextLon })
        setMapScale(nextScale)
        scheduleScaleSync(true)
        return
      }

      const points = getOverlayGcj02FramePoints(overlay)
      if (points.length < 2) return
      stopScalePolling()
      clearScaleSettleTimers()
      markProgrammaticMove(900)
      framingOverlayRef.current = { overlay, until: Date.now() + 450 }
      try {
        const ctx = getMapContext()
        ctx.includePoints({
          points,
          padding,
          complete: () => {
            scheduleScaleSync(true)
          }
        })
      } catch {
        framingOverlayRef.current = null
        const [cLat, cLon] = wgs84ToGcj02(overlay.center[0], overlay.center[1])
        setMapCenter({ latitude: cLat, longitude: cLon })
        setMapScale(13)
        updateLiveScale(13, cLat)
        scheduleScaleSync(true)
      }
    },
    [
      clearScaleSettleTimers,
      getMapContext,
      getMapViewportSizePx,
      markProgrammaticMove,
      scheduleScaleSync,
      stopScalePolling,
      updateLiveScale
    ]
  )

  useEffect(() => {
    const resolved = resolveActiveMapRouteSelection({
      cards,
      preferredReportId,
      currentSelectedId: selectedReportId,
      hasLocation: Boolean(userLoc),
      reportsSettled,
      radiusKm: DEFAULT_RADIUS_KM
    })
    if (resolved.selectedReportId !== selectedReportId) {
      setSelectedReportId(resolved.selectedReportId)
    }
    if (resolved.preferredReportId !== preferredReportId) {
      setPreferredReportId(resolved.preferredReportId)
    }
    if (resolved.shouldPersistPreferred) {
      savePreferredMapReportId(resolved.preferredReportId)
    }
  }, [cards, preferredReportId, selectedReportId, userLoc, reportsSettled])

  useEffect(() => {
    if (!selectedCard) return
    const existing = selectedCard.mapOverlay || overlayCache[selectedCard.reportId]
    if (existing) {
      const frameKey = `${selectedCard.reportId}:ready`
      if (lastFramedKeyRef.current !== frameKey) {
        lastFramedKeyRef.current = frameKey
        frameOverlayOnMap(existing, isDeckExpanded)
      }
      return
    }
    if (!isOpenGeoBackendAvailable()) return

    let cancelled = false
    fetchReportMapOverlay(selectedCard.reportId)
      .then((ov) => {
        if (cancelled) return
        setOverlayCache((prev) => ({ ...prev, [selectedCard.reportId]: ov }))
        lastFramedKeyRef.current = `${selectedCard.reportId}:ready`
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

  const loadReports = useCallback(
    async (latWgs?: number | null, lonWgs?: number | null) => {
      const seq = ++loadReportsSeqRef.current
      setReportsSettled(false)
      syncLocalCardsIfChanged()

      const recordFetchLoc = () => {
        lastNearbyFetchLocRef.current =
          typeof latWgs === 'number' && typeof lonWgs === 'number'
            ? { wgsLat: latWgs, wgsLon: lonWgs }
            : null
      }

      if (!isOpenGeoBackendAvailable()) {
        if (seq !== loadReportsSeqRef.current) return
        recordFetchLoc()
        setPublicCards(OFFLINE_PUBLIC_MAP_CARDS)
        setReportsSettled(true)
        return
      }

      try {
        const res = await fetchNearbyReports({
          lat: latWgs ?? null,
          lon: lonWgs ?? null,
          radiusKm: DEFAULT_RADIUS_KM,
          limit: 15
        })
        if (seq !== loadReportsSeqRef.current) return
        recordFetchLoc()
        setPublicCards(res.items)
        setReportsSettled(true)
      } catch (err) {
        if (seq !== loadReportsSeqRef.current) return
        console.warn('[LiveMap] nearby API unavailable, using offline curated public catalog', err)
        recordFetchLoc()
        setPublicCards(OFFLINE_PUBLIC_MAP_CARDS)
        setReportsSettled(true)
      }
    },
    [syncLocalCardsIfChanged]
  )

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

    const handler = (res: {
      latitude: number
      longitude: number
      speed?: number
      accuracy?: number
      horizontalAccuracy?: number
      heading?: number
      course?: number
    }) => {
      const now = Date.now()
      const [wgsLat, wgsLon] = gcj02ToWgs84(res.latitude, res.longitude)
      const prev = lastLocRef.current
      const movedM = prev ? haversineKm(prev.wgsLat, prev.wgsLon, wgsLat, wgsLon) * 1000 : Infinity
      if (now - lastLocUpdateAtRef.current < 2500 && movedM < 15) return
      lastLocUpdateAtRef.current = now
      const nativeHeading =
        typeof res.heading === 'number' && Number.isFinite(res.heading)
          ? res.heading
          : typeof res.course === 'number' && Number.isFinite(res.course)
            ? res.course
            : undefined
      const accuracyM =
        typeof res.horizontalAccuracy === 'number' && Number.isFinite(res.horizontalAccuracy)
          ? res.horizontalAccuracy
          : typeof res.accuracy === 'number' && Number.isFinite(res.accuracy)
            ? res.accuracy
            : undefined
      const headingDeg = recordGpsFixAndComputeHeading(
        wgsLat,
        wgsLon,
        nativeHeading,
        res.speed,
        accuracyM
      )
      const next: UserGpsLocation = {
        gcjLat: res.latitude,
        gcjLon: res.longitude,
        wgsLat,
        wgsLon,
        headingDeg
      }
      lastLocRef.current = next
      setUserLoc(next)
      setLocationState('locked')

      const lastFetched = lastNearbyFetchLocRef.current
      if (!lastFetched || haversineKm(lastFetched.wgsLat, lastFetched.wgsLon, wgsLat, wgsLon) >= 3) {
        loadReports(wgsLat, wgsLon)
      }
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
  }, [loadReports, recordGpsFixAndComputeHeading])

  const locateAndRefresh = useCallback(
    async (moveCamera = true): Promise<boolean> => {
      setReportsSettled(false)
      setLocationState('locating')

      if (process.env.TARO_ENV === 'h5') {
        if (typeof navigator !== 'undefined' && navigator.geolocation) {
          return new Promise<boolean>((resolve) => {
            navigator.geolocation.getCurrentPosition(
              (pos) => {
                const wgsLat = pos.coords.latitude
                const wgsLon = pos.coords.longitude
                const [gcjLat, gcjLon] = wgs84ToGcj02(wgsLat, wgsLon)
                const headingDeg = recordGpsFixAndComputeHeading(
                  wgsLat,
                  wgsLon,
                  pos.coords.heading ?? undefined,
                  pos.coords.speed ?? undefined,
                  pos.coords.accuracy
                )
                const next: UserGpsLocation = { gcjLat, gcjLon, wgsLat, wgsLon, headingDeg }
                lastLocRef.current = next
                setManualLabel('')
                setUserLoc(next)
                setLocationState('locked')
                if (moveCamera) setMapCenter({ latitude: gcjLat, longitude: gcjLon })
                loadReports(wgsLat, wgsLon).finally(() => resolve(true))
              },
              () => {
                lastLocRef.current = null
                gpsTrackHistoryRef.current = []
                lastMatchedProgressRef.current = null
                setUserLoc(null)
                setLocationState('denied')
                loadReports().finally(() => resolve(false))
              },
              { enableHighAccuracy: true, timeout: 6000 }
            )
          })
        }
        lastLocRef.current = null
        gpsTrackHistoryRef.current = []
        lastMatchedProgressRef.current = null
        setUserLoc(null)
        setLocationState('denied')
        await loadReports()
        return false
      }

      try {
        let res: Taro.getLocation.SuccessCallbackResult
        try {
          res = await Taro.getLocation({
            type: 'gcj02',
            isHighAccuracy: true,
            highAccuracyExpireTime: 3500
          })
        } catch {
          res = await Taro.getLocation({
            type: 'gcj02'
          })
        }
        const [wgsLat, wgsLon] = gcj02ToWgs84(res.latitude, res.longitude)
        const headingDeg = recordGpsFixAndComputeHeading(
          wgsLat,
          wgsLon,
          undefined,
          res.speed,
          res.horizontalAccuracy ?? res.accuracy
        )
        const next: UserGpsLocation = {
          gcjLat: res.latitude,
          gcjLon: res.longitude,
          wgsLat,
          wgsLon,
          headingDeg
        }
        lastLocRef.current = next
        setManualLabel('')
        setUserLoc(next)
        setLocationState('locked')
        if (moveCamera || !hasAutoCenteredOnGpsRef.current) {
          hasAutoCenteredOnGpsRef.current = true
          markProgrammaticMove(900)
          setMapCenter({ latitude: res.latitude, longitude: res.longitude })
          setMapScale(12)
          updateLiveScale(12, res.latitude)
          scheduleScaleSync()
        }
        startForegroundTracking()
        await loadReports(wgsLat, wgsLon)
        return true
      } catch (err) {
        console.warn('[LiveMap] getLocation failed or denied, falling back to catalog mode', err)
        lastLocRef.current = null
        gpsTrackHistoryRef.current = []
        lastMatchedProgressRef.current = null
        setUserLoc(null)
        setLocationState('denied')
        await loadReports()
        return false
      }
    },
    [
      loadReports,
      markProgrammaticMove,
      recordGpsFixAndComputeHeading,
      scheduleScaleSync,
      startForegroundTracking,
      updateLiveScale
    ]
  )

  const openManualLocationSheet = useCallback(() => {
    if (userLoc) {
      setManualLatInput(userLoc.wgsLat.toFixed(6))
      setManualLonInput(userLoc.wgsLon.toFixed(6))
    }
    setManualSheetVisible(true)
  }, [userLoc])

  const closeManualLocationSheet = useCallback(() => {
    setManualSheetVisible(false)
  }, [])

  const applyManualLocation = useCallback(
    async (wgsLat: number, wgsLon: number, label = '自定义坐标') => {
      stopForegroundTracking()
      setReportsSettled(false)
      const [gcjLat, gcjLon] = wgs84ToGcj02(wgsLat, wgsLon)
      const headingDeg = recordGpsFixAndComputeHeading(wgsLat, wgsLon)
      const next: UserGpsLocation = {
        gcjLat,
        gcjLon,
        wgsLat,
        wgsLon,
        headingDeg
      }
      lastLocRef.current = next
      setUserLoc(next)
      setLocationState('manual')
      setManualLabel(label)
      setManualLatInput(wgsLat.toFixed(6))
      setManualLonInput(wgsLon.toFixed(6))
      setManualSheetVisible(false)

      const nextCenter = {
        latitude: Number(gcjLat.toFixed(6)),
        longitude: Number(gcjLon.toFixed(6))
      }
      markProgrammaticMove(900)
      setMapCenter(nextCenter)
      setMapScale(13)
      updateLiveScale(13, nextCenter.latitude)
      if (process.env.TARO_ENV !== 'h5') {
        try {
          Taro.createMapContext(MAP_ID).moveToLocation(nextCenter)
        } catch {
          // ignore if map context does not support coordinate args
        }
      }
      scheduleScaleSync()

      await loadReports(wgsLat, wgsLon)
      Taro.showToast({
        title: `已定位：${label}`,
        icon: 'none',
        duration: 1800
      })
    },
    [
      loadReports,
      markProgrammaticMove,
      recordGpsFixAndComputeHeading,
      scheduleScaleSync,
      stopForegroundTracking,
      updateLiveScale
    ]
  )

  const handleUseMapCenter = useCallback(async () => {
    if (process.env.TARO_ENV === 'h5') {
      const [wgsLat, wgsLon] = activeOverlay?.center
        ? activeOverlay.center
        : gcj02ToWgs84(mapCenter.latitude, mapCenter.longitude)
      await applyManualLocation(wgsLat, wgsLon, '地图中心')
      return
    }

    const readCenter = () =>
      new Promise<{ latitude: number; longitude: number }>((resolve) => {
        try {
          Taro.createMapContext(MAP_ID).getCenterLocation({
            success: (res) => {
              if (
                typeof res?.latitude === 'number' &&
                typeof res?.longitude === 'number' &&
                Number.isFinite(res.latitude) &&
                Number.isFinite(res.longitude)
              ) {
                resolve({ latitude: res.latitude, longitude: res.longitude })
              } else {
                resolve(mapCenter)
              }
            },
            fail: () => resolve(mapCenter)
          })
        } catch {
          resolve(mapCenter)
        }
      })

    const gcjCenter = await readCenter()
    const [wgsLat, wgsLon] = gcj02ToWgs84(gcjCenter.latitude, gcjCenter.longitude)
    await applyManualLocation(wgsLat, wgsLon, '地图中心')
  }, [activeOverlay, applyManualLocation, mapCenter])

  const handleApplyManualCoords = useCallback(async () => {
    let rawLat = manualLatInput.trim()
    let rawLon = manualLonInput.trim()

    if (rawLat && !rawLon && /[,，\s]+/.test(rawLat)) {
      const parts = rawLat.split(/[,，\s]+/).filter(Boolean)
      if (parts.length >= 2) {
        rawLat = parts[0]
        rawLon = parts[1]
        setManualLatInput(rawLat)
        setManualLonInput(rawLon)
      }
    }

    const lat = Number(rawLat)
    const lon = Number(rawLon)
    if (!rawLat || !rawLon || !Number.isFinite(lat) || !Number.isFinite(lon)) {
      Taro.showToast({ title: '请输入有效的纬度与经度', icon: 'none', duration: 2000 })
      return
    }
    if (Math.abs(lat) > 90 && Math.abs(lon) <= 90) {
      Taro.showToast({
        title: '纬度需在 -90~90，请检查是否与经度填反',
        icon: 'none',
        duration: 2400
      })
      return
    }
    if (lat < -90 || lat > 90 || lon < -180 || lon > 180) {
      Taro.showToast({ title: '经纬度超出范围（纬 -90~90，经 -180~180）', icon: 'none', duration: 2200 })
      return
    }

    await applyManualLocation(lat, lon, '自定义坐标')
  }, [applyManualLocation, manualLatInput, manualLonInput])

  const handleRestoreAutoLocation = useCallback(async () => {
    setManualSheetVisible(false)
    setManualLabel('')
    const ok = await locateAndRefresh(true)
    if (!ok) {
      Taro.showToast({
        title: '真实定位暂不可用，已切换全部路线',
        icon: 'none',
        duration: 2200
      })
    } else {
      Taro.showToast({
        title: '已恢复实时定位',
        icon: 'none',
        duration: 1800
      })
    }
  }, [locateAndRefresh])

  const handleClearManualLocation = useCallback(async () => {
    stopForegroundTracking()
    setReportsSettled(false)
    lastLocRef.current = null
    setUserLoc(null)
    setManualLabel('')
    setLocationState('denied')
    setManualSheetVisible(false)
    await loadReports()
    Taro.showToast({
      title: '已清除定位，展示全部实测路线',
      icon: 'none',
      duration: 1800
    })
  }, [loadReports, stopForegroundTracking])

  const syncNetworkStatus = useCallback(() => {
    if (process.env.TARO_ENV === 'h5') {
      if (typeof navigator !== 'undefined') {
        setIsNetworkOnline(navigator.onLine !== false)
      }
      return
    }
    try {
      Taro.getNetworkType({
        success: (res) => {
          setIsNetworkOnline(res?.networkType !== 'none')
        },
        fail: () => {}
      })
    } catch {
      // ignore unsupported environment
    }
  }, [])

  useEffect(() => {
    syncNetworkStatus()
    if (process.env.TARO_ENV === 'h5' && typeof window !== 'undefined') {
      const handleOnline = () => setIsNetworkOnline(true)
      const handleOffline = () => setIsNetworkOnline(false)
      window.addEventListener('online', handleOnline)
      window.addEventListener('offline', handleOffline)
      return () => {
        window.removeEventListener('online', handleOnline)
        window.removeEventListener('offline', handleOffline)
      }
    }
    const handleNetworkChange: Taro.onNetworkStatusChange.Callback = (res) => {
      const online = Boolean(res?.isConnected) && res?.networkType !== 'none'
      setIsNetworkOnline(online)
    }
    try {
      Taro.onNetworkStatusChange?.(handleNetworkChange)
    } catch {
      // ignore unsupported environment
    }
    return () => {
      try {
        Taro.offNetworkStatusChange?.(handleNetworkChange)
      } catch {
        // ignore unsupported environment
      }
    }
  }, [syncNetworkStatus])

  useEffect(() => {
    locateAndRefresh(true)
    scheduleScaleSync()
    startScaleWatchdog()
    return () => {
      stopForegroundTracking()
      stopScalePolling()
      stopScaleWatchdog()
      clearScaleSettleTimers()
      if (compassResetTimerRef.current) {
        clearTimeout(compassResetTimerRef.current)
        compassResetTimerRef.current = null
      }
      if (deckSnapTimerRef.current) {
        clearTimeout(deckSnapTimerRef.current)
        deckSnapTimerRef.current = null
      }
      if (modeToastTimerRef.current) {
        clearTimeout(modeToastTimerRef.current)
        modeToastTimerRef.current = null
      }
      if (trackModeSyncTimerRef.current) {
        clearTimeout(trackModeSyncTimerRef.current)
        trackModeSyncTimerRef.current = null
      }
      if (tabRegionFallbackTimerRef.current) {
        clearTimeout(tabRegionFallbackTimerRef.current)
        tabRegionFallbackTimerRef.current = null
      }
      inFlightTabRegionRef.current = null
      clearMapTapCollapseTimer()
    }
  }, [
    clearMapTapCollapseTimer,
    clearScaleSettleTimers,
    locateAndRefresh,
    scheduleScaleSync,
    startScaleWatchdog,
    stopForegroundTracking,
    stopScalePolling,
    stopScaleWatchdog
  ])

  useDidShow(() => {
    returningFromReportRef.current = false
    syncNetworkStatus()
    syncLocalCardsIfChanged()
    scheduleScaleSync()
    startScaleWatchdog()
    if (locationState === 'locked') {
      startForegroundTracking()
    }
  })

  useDidHide(() => {
    cancelCardPress()
    stopForegroundTracking()
    stopScalePolling()
    stopScaleWatchdog()
    clearScaleSettleTimers()
    clearMapTapCollapseTimer()
    if (modeToastTimerRef.current) {
      clearTimeout(modeToastTimerRef.current)
      modeToastTimerRef.current = null
    }
    if (tabRegionFallbackTimerRef.current) {
      clearTimeout(tabRegionFallbackTimerRef.current)
      tabRegionFallbackTimerRef.current = null
    }
    inFlightTabRegionRef.current = null
    if (trackModeSyncTimerRef.current) {
      clearTimeout(trackModeSyncTimerRef.current)
      trackModeSyncTimerRef.current = null
      if (renderedTrackModeRef.current !== mapTrackModeRef.current) {
        renderedTrackModeRef.current = mapTrackModeRef.current
        setRenderedTrackMode(mapTrackModeRef.current)
      }
    }
    setModeToastVisible(false)
    if (!returningFromReportRef.current) {
      if (deckSnapTimerRef.current) {
        clearTimeout(deckSnapTimerRef.current)
        deckSnapTimerRef.current = null
      }
      setDeckTransitionMs(0)
      setDeckDragging(false)
      setDeckDragY(0)
      setAnimateCardScroll(false)
      setIsDeckExpanded(false)
    }
  })

  useTabItemTap(() => {
    if (isCardDeckVisibleRef.current) {
      if (deckSnapTimerRef.current) {
        clearTimeout(deckSnapTimerRef.current)
        deckSnapTimerRef.current = null
      }
      setDeckTransitionMs(260)
      setDeckDragging(false)
      setDeckDragY(0)
      setAnimateCardScroll(false)
      setIsDeckExpanded(false)
    }
  })

  useShareAppMessage(() => {
    const title = selectedCard
      ? `${selectedCard.routeName} · ${
          selectedCard.overallLevel || RISK_TONE_SHORT_LABEL[selectedCard.overallTone] || '通行风险'
        }｜有路么实时地图`
      : '有路么 · 实时户外轨迹风险地图'
    return {
      title,
      path: '/pages/examples/index'
    }
  })

  useShareTimeline(() => {
    const title = selectedCard
      ? `${selectedCard.routeName} · ${
          selectedCard.overallLevel || RISK_TONE_SHORT_LABEL[selectedCard.overallTone] || '通行风险'
        }｜有路么实时地图`
      : '有路么 · 实时户外轨迹风险地图'
    return {
      title
    }
  })

  const activeProfilePoints = selectedCard?.fullReport?.profilePoints

  // Pre-memoize both track polyline sets per selected route so toggling modes is an O(1) swap
  const riskPolylines = useMemo(() => buildWeappRiskPolylines(activeOverlay), [activeOverlay])
  const elevationPolylines = useMemo(
    () =>
      buildWeappElevationPolylines(
        activeOverlay,
        activeProfilePoints,
        selectedCard?.distanceKm,
        selectedCard?.ascentM
      ),
    [activeOverlay, activeProfilePoints, selectedCard?.distanceKm, selectedCard?.ascentM]
  )
  const polylines = renderedTrackMode === 'elevation' ? elevationPolylines : riskPolylines

  const activeZoneLevelById = useMemo(() => {
    const zones = selectedCard?.fullReport?.viewAZones
    if (!zones?.length) return undefined
    const map: Record<string, string> = {}
    for (const seg of zones) {
      if (seg.id && seg.road?.level) {
        map[seg.id] = seg.road.level
      }
    }
    return map
  }, [selectedCard])

  // Phase 2: Real-time GPS x Risk-Zone Proximity (heading + continuity aware for overlapping out-and-back tracks)
  const liveProximity = useMemo(() => {
    if (!userLoc || !activeOverlay) return null
    const reportId = selectedCard?.reportId || ''
    const prevKm =
      reportId && lastMatchedProgressRef.current?.reportId === reportId
        ? lastMatchedProgressRef.current.projectedKm
        : undefined
    const info = evaluateLiveProximity(
      userLoc.wgsLat,
      userLoc.wgsLon,
      activeOverlay,
      activeZoneLevelById,
      {
        headingDeg: userLoc.headingDeg,
        previousProjectedKm: prevKm
      }
    )
    return info.status === 'far' ? null : info
  }, [userLoc, activeOverlay, activeZoneLevelById, selectedCard?.reportId])

  useEffect(() => {
    const reportId = selectedCard?.reportId || ''
    if (!reportId) {
      lastMatchedProgressRef.current = null
      return
    }
    if (liveProximity && (liveProximity.status === 'on_track' || liveProximity.status === 'off_track')) {
      lastMatchedProgressRef.current = {
        reportId,
        projectedKm: liveProximity.projectedKm
      }
    } else if (lastMatchedProgressRef.current?.reportId === reportId) {
      lastMatchedProgressRef.current = null
    }
  }, [liveProximity, selectedCard?.reportId])

  const kmZoomForMarkers = renderedTrackMode === 'elevation' ? Math.round(liveScaleZoom * 2) / 2 : 0

  // Unselected nearby route pins + selected route start/end/(hazard OR km milestone) markers + user location & high-risk transition tag
  const markers = useMemo(() => {
    const result: NonNullable<MapProps['markers']> = []
    const idMap: Record<number, string> = {}
    let nextId = 1
    const isEleMode = renderedTrackMode === 'elevation'
    const riskTransition = !isEleMode ? liveProximity?.highRiskTransition : undefined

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
          anchorY: 12,
          textAlign: 'center'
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
            borderWidth: 0,
            borderColor: 'transparent',
            bgColor: isHazard ? RISK_TONE_HEX.critical : '#ffffff',
            padding: 6,
            display: isHazard ? 'ALWAYS' : 'BYCLICK',
            textAlign: 'center',
            anchorX: 0,
            anchorY: 0
          }
        })
      }
    }

    if (isEleMode && activeOverlay) {
      const milestones = buildKmMilestones(
        activeOverlay,
        activeProfilePoints,
        selectedCard?.distanceKm,
        kmZoomForMarkers || 12,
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
            anchorY: -10,
            textAlign: 'center'
          }
        })
      }
    }

    const buildRiskTransitionCallout = (anchorY: number) =>
      riskTransition
        ? {
            content: riskTransition.label,
            color: '#ffffff',
            fontSize: 12,
            borderRadius: 10,
            borderWidth: 1.5,
            borderColor: '#ffffff',
            bgColor:
              riskTransition.action === 'enter'
                ? riskTransition.targetTone === 'extreme'
                  ? RISK_TONE_HEX.extreme
                  : RISK_TONE_HEX.critical
                : '#28483d',
            padding: 7,
            display: 'ALWAYS' as const,
            textAlign: 'center' as const,
            anchorX: 0,
            anchorY
          }
        : undefined

    if (locationState === 'manual' && userLoc) {
      const transitionCallout = buildRiskTransitionCallout(-2)
      result.push({
        id: transitionCallout
          ? riskTransition!.action === 'enter'
            ? 90002
            : 90003
          : 90001,
        latitude: Number(userLoc.gcjLat.toFixed(6)),
        longitude: Number(userLoc.gcjLon.toFixed(6)),
        iconPath: USER_MANUAL_PIN_ICON,
        width: 30,
        height: 30,
        anchor: { x: 0.5, y: 0.5 },
        zIndex: 35,
        callout: transitionCallout || {
          content: manualLabel ? `手动定位 · ${manualLabel}` : '手动指定位置',
          color: '#ffffff',
          fontSize: 11,
          borderRadius: 8,
          borderWidth: 0,
          borderColor: 'transparent',
          bgColor: '#2563eb',
          padding: 6,
          display: 'BYCLICK',
          textAlign: 'center',
          anchorX: 0,
          anchorY: 0
        }
      })
    } else if (locationState === 'locked' && userLoc && riskTransition) {
      const transitionCallout = buildRiskTransitionCallout(-12)
      if (transitionCallout) {
        result.push({
          id: riskTransition.action === 'enter' ? 90004 : 90005,
          latitude: Number(userLoc.gcjLat.toFixed(6)),
          longitude: Number(userLoc.gcjLon.toFixed(6)),
          iconPath: '/assets/map/pin-km-anchor.png',
          width: 2,
          height: 2,
          anchor: { x: 0.5, y: 0.5 },
          zIndex: 35,
          callout: transitionCallout
        })
      }
    }

    markerToReportRef.current = idMap
    return result
  }, [
    renderedTrackMode,
    liveProximity,
    cards,
    selectedCard,
    activeOverlay,
    activeProfilePoints,
    kmZoomForMarkers,
    locationState,
    userLoc,
    manualLabel
  ])

  const scrollToCardById = useCallback(
    (reportId: string) => {
      const idx = deckCards.findIndex((c) => c.reportId === reportId)
      if (idx < 0) return
      const windowWidth = getMapViewportWidthPx()
      const stridePx = ((560 + 26) * windowWidth) / 750
      setCardScrollLeft(Math.max(0, Math.round(idx * stridePx)))
      setCardScrollNonce((n) => n + 1)
    },
    [deckCards, getMapViewportWidthPx]
  )

  const handleMarkerTap = useCallback<NonNullable<MapProps['onMarkerTap']>>(
    (e) => {
      lastMarkerTapAtRef.current = Date.now()
      clearMapTapCollapseTimer()
      const markerId = Number(e.detail?.markerId)
      const rid = Number.isFinite(markerId) ? markerToReportRef.current[markerId] : ''
      if (rid) {
        commitPreferredReport(rid)
        if (!isDeckExpanded) {
          setDeckLeadReportId(rid)
          setAnimateCardScroll(false)
          setCardScrollLeft(0)
          setCardScrollNonce((n) => n + 1)
          setDeckTransitionMs(300)
          setDeckDragging(false)
          setDeckDragY(0)
          setIsDeckExpanded(true)
        } else {
          setAnimateCardScroll(true)
          scrollToCardById(rid)
        }
      }
    },
    [clearMapTapCollapseTimer, commitPreferredReport, isDeckExpanded, scrollToCardById]
  )

  const clearDeckSnapTimer = useCallback(() => {
    if (deckSnapTimerRef.current) {
      clearTimeout(deckSnapTimerRef.current)
      deckSnapTimerRef.current = null
    }
  }, [])

  const handleMapTap = useCallback(() => {
    if (Date.now() - lastMarkerTapAtRef.current < 300) return
    if (deckInteractingRef.current || Date.now() < deckTouchUntilRef.current) return
    collapseDeckForMapTap()
  }, [collapseDeckForMapTap])

  const isCardDeckVisible = isDeckExpanded && cards.length > 0
  isCardDeckVisibleRef.current = isCardDeckVisible

  const measureDeckHeight = useCallback(() => {
    if (process.env.TARO_ENV === 'h5' && typeof document !== 'undefined') {
      const el = document.getElementById(DECK_ID)
      const h = el?.getBoundingClientRect().height || 0
      if (h > 40) {
        deckHeightRef.current = h
        setDeckHeightPx((prev) => (Math.abs(prev - h) > 2 ? Math.round(h) : prev))
      }
      return
    }
    try {
      Taro.createSelectorQuery()
        .select(`#${DECK_ID}`)
        .boundingClientRect((rect) => {
          const r = Array.isArray(rect) ? rect[0] : rect
          if (r && typeof r.height === 'number' && r.height > 40) {
            deckHeightRef.current = r.height
            setDeckHeightPx((prev) => (Math.abs(prev - r.height) > 2 ? Math.round(r.height) : prev))
          }
        })
        .exec()
    } catch {
      // ignore selector query errors
    }
  }, [])

  useEffect(() => {
    if (!isCardDeckVisible) {
      cancelCardPress()
      deckSwipeRef.current = createIdleDeckSwipe()
      setDeckDragging(false)
      return
    }
    deckSwipeRef.current = createIdleDeckSwipe()
    setDeckDragging(false)
    setDeckDragY(0)
    const t1 = setTimeout(measureDeckHeight, 60)
    const t2 = setTimeout(measureDeckHeight, 280)
    return () => {
      clearTimeout(t1)
      clearTimeout(t2)
    }
  }, [cancelCardPress, isCardDeckVisible, measureDeckHeight])

  const handleRightControlTap = useCallback(
    (action: () => void) => {
      if (isCardDeckVisible) {
        clearDeckSnapTimer()
        setDeckTransitionMs(260)
        setDeckDragging(false)
        setAnimateCardScroll(false)
        setIsDeckExpanded(false)
        return
      }
      action()
    },
    [clearDeckSnapTimer, isCardDeckVisible]
  )

  const handleDeckTouchStart = useCallback(
    (e: ITouchEvent) => {
      e?.stopPropagation?.()
      clearDeckSnapTimer()
      deckInteractingRef.current = true
      deckTouchUntilRef.current = Date.now() + 800
      if (!isCardDeckVisible) return
      if (deckHeightRef.current <= 0) {
        measureDeckHeight()
      }
      const pt = getDeckTouchPoint(e)
      if (!pt) return
      const now = Date.now()
      deckSwipeRef.current = {
        mode: 'pending',
        startX: pt.x,
        startY: pt.y,
        anchorY: pt.y,
        offsetY: 0,
        lastRenderTs: 0,
        lastRenderedY: 0,
        samples: [{ y: pt.y, t: now }]
      }
    },
    [clearDeckSnapTimer, isCardDeckVisible, measureDeckHeight]
  )

  const handleDeckTouchMove = useCallback(
    (e: ITouchEvent) => {
      e?.stopPropagation?.()
      deckInteractingRef.current = true
      deckTouchUntilRef.current = Date.now() + 800

      const g = deckSwipeRef.current
      if (g.mode === 'idle' || g.mode === 'rejected') return

      const pt = getDeckTouchPoint(e)
      if (!pt) return

      const dx = pt.x - g.startX
      const dy = pt.y - g.startY

      if (g.mode === 'pending') {
        if (Math.abs(dx) < DECK_DRAG_SLOP_PX && Math.abs(dy) < DECK_DRAG_SLOP_PX) {
          return
        }
        cancelCardPress()
        // Match BounceHorizontalScroll's 1.08 axis threshold for clean mutual exclusion
        if (dy <= 0 || dy < Math.abs(dx) * 1.08) {
          g.mode = 'rejected'
          return
        }
        const lockTs = Date.now()
        g.mode = 'dragging'
        g.anchorY = pt.y
        g.offsetY = 0
        g.lastRenderedY = 0
        g.lastRenderTs = 0
        g.samples = [{ y: pt.y, t: lockTs }]
        setDeckDragging(true)
      }

      if (g.mode !== 'dragging') return

      const now = Date.now()
      const nextOffset = Math.max(0, Math.round(pt.y - g.anchorY))
      g.offsetY = nextOffset
      g.samples.push({ y: pt.y, t: now })
      const cutoff = now - DECK_VELOCITY_WINDOW_MS
      while (g.samples.length > 2 && g.samples[0].t < cutoff) {
        g.samples.shift()
      }

      if (
        now - g.lastRenderTs >= DECK_RENDER_THROTTLE_MS &&
        Math.abs(nextOffset - g.lastRenderedY) >= 1
      ) {
        g.lastRenderTs = now
        g.lastRenderedY = nextOffset
        setDeckDragY(nextOffset)
      }
    },
    [cancelCardPress]
  )

  const finishDeckSwipe = useCallback(
    (e: ITouchEvent, cancelled: boolean) => {
      e?.stopPropagation?.()
      clearDeckSnapTimer()
      deckInteractingRef.current = false
      deckTouchUntilRef.current = Date.now() + 180

      const g = deckSwipeRef.current
      deckSwipeRef.current = createIdleDeckSwipe()
      if (g.mode !== 'dragging') return

      deckDragClickUntilRef.current = Date.now() + 260

      if (cancelled) {
        setDeckTransitionMs(300)
        setDeckDragging(false)
        setDeckDragY(0)
        return
      }

      const endPt = getDeckTouchPoint(e)
      const now = Date.now()
      const finalOffset = endPt ? Math.max(0, Math.round(endPt.y - g.anchorY)) : g.offsetY

      const oldest = g.samples[0]
      const lastSample = g.samples[g.samples.length - 1]
      const endY = endPt ? endPt.y : lastSample?.y ?? g.anchorY
      const velocityY = oldest ? (endY - oldest.y) / Math.max(16, now - oldest.t) : 0

      const deckHeight = Math.max(120, deckHeightRef.current || DECK_DEFAULT_HEIGHT_PX)
      const halfDeckPx = Math.round(deckHeight * 0.5)
      const dismissTargetPx = Math.round(Math.max(240, deckHeight + 80))
      const shouldDismiss =
        finalOffset >= halfDeckPx ||
        (finalOffset >= DECK_FLICK_MIN_PX && velocityY >= DECK_FLICK_VELOCITY_PX_PER_MS)

      const needsFinalPaint = Math.abs(finalOffset - g.lastRenderedY) > 2

      if (shouldDismiss) {
        const remainingRatio = Math.max(
          0.35,
          Math.min(1, (dismissTargetPx - finalOffset) / dismissTargetPx)
        )
        const durMs = Math.round(260 * remainingRatio)
        const runDismiss = () => {
          setDeckTransitionMs(durMs)
          setDeckDragging(false)
          setAnimateCardScroll(false)
          setIsDeckExpanded(false)
        }
        if (needsFinalPaint) {
          setDeckDragY(finalOffset)
          deckSnapTimerRef.current = setTimeout(() => {
            deckSnapTimerRef.current = null
            runDismiss()
          }, 24)
        } else {
          runDismiss()
        }
        return
      }

      const runSnapBack = () => {
        setDeckTransitionMs(300)
        setDeckDragging(false)
        setDeckDragY(0)
      }
      if (needsFinalPaint) {
        setDeckDragY(finalOffset)
        deckSnapTimerRef.current = setTimeout(() => {
          deckSnapTimerRef.current = null
          runSnapBack()
        }, 24)
      } else {
        runSnapBack()
      }
    },
    [clearDeckSnapTimer]
  )

  const handleDeckTouchEnd = useCallback(
    (e: ITouchEvent) => {
      finishDeckSwipe(e, false)
    },
    [finishDeckSwipe]
  )

  const handleDeckTouchCancel = useCallback(
    (e: ITouchEvent) => {
      finishDeckSwipe(e, true)
    },
    [finishDeckSwipe]
  )

  const handleDeckInteractChange = useCallback(
    (interacting: boolean) => {
      deckInteractingRef.current = interacting
      if (interacting) {
        cancelCardPress()
        clearDeckSnapTimer()
        deckSwipeRef.current.mode = 'rejected'
        setDeckDragging(false)
        setDeckDragY(0)
        deckTouchUntilRef.current = Date.now() + 800
        deckDragClickUntilRef.current = Date.now() + 800
      } else {
        deckTouchUntilRef.current = Date.now() + 180
        deckDragClickUntilRef.current = Date.now() + 240
      }
    },
    [cancelCardPress, clearDeckSnapTimer]
  )

  const handleResetCompass = useCallback(() => {
    if (compassResetTimerRef.current) {
      clearTimeout(compassResetTimerRef.current)
      compassResetTimerRef.current = null
    }
    markProgrammaticMove(600)
    liveMapRotateRef.current = 0
    if (process.env.TARO_ENV === 'h5') {
      setLiveMapRotate(0)
      setMapRotate(0)
      return
    }
    const seedRotate = Math.abs(liveMapRotate) > 0.5 ? liveMapRotate : 0.1
    setMapRotate(seedRotate)
    setLiveMapRotate(0)
    compassResetTimerRef.current = setTimeout(() => {
      setMapRotate(0)
      compassResetTimerRef.current = null
      scheduleScaleSync()
    }, 32)
  }, [liveMapRotate, markProgrammaticMove, scheduleScaleSync])

  const scaleBar = useMemo(
    () => computeScaleBar(liveScaleZoom, liveScaleLat),
    [liveScaleZoom, liveScaleLat]
  )

  const handleRegionChange = useCallback<NonNullable<MapProps['onRegionChange']>>(
    (e) => {
      const evt = e as unknown as {
        type?: string
        causedBy?: string
        detail?: {
          type?: string
          causedBy?: string
          scale?: number
          rotate?: number
          region?: RawMapRegionLike
          centerLocation?: { latitude?: number; longitude?: number }
          detail?: {
            type?: string
            causedBy?: string
            scale?: number
            rotate?: number
            region?: RawMapRegionLike
            centerLocation?: { latitude?: number; longitude?: number }
          }
        }
      }
      const inner = evt.detail?.detail || evt.detail
      const phase = inner?.type || evt.detail?.type || evt.type
      const causedBy = inner?.causedBy || evt.detail?.causedBy || evt.causedBy
      const rawScale =
        typeof inner?.scale === 'number'
          ? inner.scale
          : typeof evt.detail?.scale === 'number'
            ? evt.detail.scale
            : undefined
      const rawRotate =
        typeof inner?.rotate === 'number'
          ? inner.rotate
          : typeof evt.detail?.rotate === 'number'
            ? evt.detail.rotate
            : undefined
      const rawLat =
        typeof inner?.centerLocation?.latitude === 'number'
          ? inner.centerLocation.latitude
          : typeof evt.detail?.centerLocation?.latitude === 'number'
            ? evt.detail.centerLocation.latitude
            : undefined

      if (rawScale !== undefined || rawLat !== undefined) {
        if (rawScale !== undefined) {
          lastGetScaleRef.current = rawScale
        }
        updateLiveScale(rawScale, rawLat)
      }

      if (typeof rawRotate === 'number' && Number.isFinite(rawRotate)) {
        liveMapRotateRef.current = rawRotate
        setLiveMapRotate((prev) => (Math.abs(prev - rawRotate) > 0.5 ? rawRotate : prev))
      }

      if (phase === 'begin') {
        isRegionChangingRef.current = true
        regionChangeBeginAtRef.current = Date.now()
        regionDirtyRef.current = true
        const isProgrammatic =
          Date.now() < programmaticMoveUntilRef.current || causedBy === 'update'
        if (!isProgrammatic) {
          framingOverlayRef.current = null
          startScalePolling()
        }
      } else {
        isRegionChangingRef.current = false
        const regionFromEvt = parseRegionBounds(inner?.region || evt.detail?.region)
        if (regionFromEvt) {
          lastRegionBoundsRef.current = regionFromEvt
          lastRegionBoundsAtRef.current = Date.now()
          if (!mapTouchRef.current?.moved) {
            regionDirtyRef.current = false
          }
        }
        stopScalePolling()
        scheduleScaleSync()
      }
    },
    [scheduleScaleSync, startScalePolling, stopScalePolling, updateLiveScale]
  )

  const clearTrackModeSyncTimer = useCallback(() => {
    if (trackModeSyncTimerRef.current) {
      clearTimeout(trackModeSyncTimerRef.current)
      trackModeSyncTimerRef.current = null
    }
  }, [])

  const commitRenderedTrackMode = useCallback((nextMode: MapTrackMode) => {
    if (renderedTrackModeRef.current === nextMode) return
    renderedTrackModeRef.current = nextMode
    setRenderedTrackMode(nextMode)
  }, [])

  const showModeSwitchToast = useCallback((nextMode: MapTrackMode) => {
    if (modeToastTimerRef.current) {
      clearTimeout(modeToastTimerRef.current)
      modeToastTimerRef.current = null
    }
    setModeToastText(nextMode === 'elevation' ? '显示公里和海拔' : '显示通行风险')
    setModeToastVisible(true)
    modeToastTimerRef.current = setTimeout(() => {
      setModeToastVisible(false)
      modeToastTimerRef.current = null
    }, 1500)
  }, [])

  const applyTabModeUi = useCallback(
    (nextMode: MapTrackMode, syncMapImmediately: boolean) => {
      const modeChanged = nextMode !== mapTrackModeRef.current
      clearTrackModeSyncTimer()
      if (modeChanged) {
        mapTrackModeRef.current = nextMode
        setMapTrackMode(nextMode)
        showModeSwitchToast(nextMode)
      }
      if (syncMapImmediately || process.env.TARO_ENV === 'h5') {
        commitRenderedTrackMode(nextMode)
      } else if (renderedTrackModeRef.current !== nextMode) {
        // Keep Frame-0 camera+tab setData tiny; commit heavier polyline/markers diff right after
        trackModeSyncTimerRef.current = setTimeout(() => {
          trackModeSyncTimerRef.current = null
          commitRenderedTrackMode(nextMode)
        }, TRACK_MODE_DEFER_MS)
      }
    },
    [clearTrackModeSyncTimer, commitRenderedTrackMode, showModeSwitchToast]
  )

  const measureTabTrackWidth = useCallback(() => {
    if (tabTrackMeasuredRef.current && tabTrackWidthRef.current > 60) return
    const vpW = getMapViewportWidthPx()
    const fallbackW = Math.round((420 * vpW) / 750)
    if (!tabTrackMeasuredRef.current && fallbackW > 0) {
      tabTrackWidthRef.current = fallbackW
      tabTrackLeftRef.current = (vpW - fallbackW) * 0.5
    }
    if (process.env.TARO_ENV === 'h5' && typeof document !== 'undefined') {
      const el = document.getElementById(TAB_TRACK_ID)
      const rect = el?.getBoundingClientRect()
      if (rect && rect.width > 60) {
        tabTrackWidthRef.current = rect.width
        tabTrackLeftRef.current = rect.left
        tabTrackMeasuredRef.current = true
      }
      return
    }
    try {
      Taro.createSelectorQuery()
        .select(`#${TAB_TRACK_ID}`)
        .boundingClientRect((rect) => {
          const r = Array.isArray(rect) ? rect[0] : rect
          if (r && typeof r.width === 'number' && r.width > 60) {
            tabTrackWidthRef.current = r.width
            if (typeof r.left === 'number' && Number.isFinite(r.left)) {
              tabTrackLeftRef.current = r.left
            }
            tabTrackMeasuredRef.current = true
          }
        })
        .exec()
    } catch {
      // fallback width/left already set
    }
  }, [getMapViewportWidthPx])

  const requestLiveTabRegion = useCallback(
    (onResolved?: (bounds: MapRegionBounds | null) => void) => {
      if (process.env.TARO_ENV === 'h5') {
        onResolved?.(null)
        return
      }
      const existing = inFlightTabRegionRef.current
      if (existing) {
        if (onResolved) existing.pending.push(onResolved)
        return
      }
      stopScalePolling()
      clearScaleSettleTimers()
      const reqId = ++tabRegionReqSeqRef.current
      const entry = {
        id: reqId,
        pending: onResolved ? [onResolved] : []
      }
      inFlightTabRegionRef.current = entry

      const settle = (bounds: MapRegionBounds | null) => {
        if (inFlightTabRegionRef.current?.id === reqId) {
          inFlightTabRegionRef.current = null
        }
        if (bounds) {
          lastRegionBoundsRef.current = bounds
          lastRegionBoundsAtRef.current = Date.now()
          const regionActive =
            isRegionChangingRef.current && Date.now() - regionChangeBeginAtRef.current < 1800
          if (!regionActive && !mapTouchRef.current?.moved) {
            regionDirtyRef.current = false
          }
        }
        const callbacks = entry.pending.splice(0, entry.pending.length)
        for (const cb of callbacks) {
          cb(bounds)
        }
      }

      try {
        const ctx = getMapContext()
        if (typeof ctx.getRegion !== 'function') {
          settle(null)
          return
        }
        ctx.getRegion({
          success: (res) => settle(parseRegionBounds(res)),
          fail: () => settle(null)
        })
      } catch {
        settle(null)
      }
    },
    [clearScaleSettleTimers, getMapContext, stopScalePolling]
  )

  const handleTabAction = useCallback(
    (targetMode: MapTrackMode) => {
      const seq = ++tabActionSeqRef.current
      if (tabRegionFallbackTimerRef.current) {
        clearTimeout(tabRegionFallbackTimerRef.current)
        tabRegionFallbackTimerRef.current = null
      }
      const targetOverlay = activeOverlay
      const targetGeom = activeOverlayGcjGeom

      if (process.env.TARO_ENV === 'h5' || !targetOverlay || !targetGeom) {
        applyTabModeUi(targetMode, true)
        return
      }

      // Already mid-flight framing this exact route: only switch mode, avoid interrupting flight
      const activeFlight = framingOverlayRef.current
      if (
        activeFlight &&
        activeFlight.overlay === targetOverlay &&
        Date.now() < activeFlight.until
      ) {
        applyTabModeUi(targetMode, false)
        return
      }

      const executeWithBounds = (bounds: MapRegionBounds | null) => {
        if (tabActionSeqRef.current !== seq) return
        if (tabRegionFallbackTimerRef.current) {
          clearTimeout(tabRegionFallbackTimerRef.current)
          tabRegionFallbackTimerRef.current = null
        }
        if (bounds && !hasOverlayVisibleInRegion(targetGeom, bounds)) {
          // Zero points/segments of the selected track are on screen:
          // batch declarative mapCenter/mapScale jump into the exact same Frame-0 setData as tab UI.
          frameOverlayOnMap(targetOverlay, false)
          applyTabModeUi(targetMode, false)
        } else {
          // Track already has at least one visible point/segment on screen: switch mode in place.
          applyTabModeUi(targetMode, true)
        }
      }

      const now = Date.now()
      const cachedBounds = lastRegionBoundsRef.current
      const regionChangingActive =
        isRegionChangingRef.current && now - regionChangeBeginAtRef.current < 1800
      const touchStartTs = tabTouchStartAtRef.current
      tabTouchStartAtRef.current = 0
      const prewarmedThisTouch =
        touchStartTs > 0 && lastRegionBoundsAtRef.current >= touchStartTs
      const canUseCachedBounds = Boolean(
        cachedBounds &&
          ((!regionDirtyRef.current && !regionChangingActive) || prewarmedThisTouch)
      )

      if (canUseCachedBounds && cachedBounds) {
        executeWithBounds(cachedBounds)
        return
      }

      // Ultra-fast tap while touchstart getRegion prewarm is still in flight:
      // piggyback on the already in-flight request with a 120 ms safety cap.
      let handled = false
      const finishOnce = (bounds: MapRegionBounds | null) => {
        if (handled) return
        handled = true
        executeWithBounds(bounds)
      }
      tabRegionFallbackTimerRef.current = setTimeout(() => {
        tabRegionFallbackTimerRef.current = null
        finishOnce(lastRegionBoundsRef.current)
      }, TAB_REGION_FALLBACK_MS)
      requestLiveTabRegion(finishOnce)
    },
    [activeOverlay, activeOverlayGcjGeom, applyTabModeUi, frameOverlayOnMap, requestLiveTabRegion]
  )

  const handleTabClick = useCallback(
    (nextMode: MapTrackMode, e?: { stopPropagation?: () => void }) => {
      e?.stopPropagation?.()
      if (
        Date.now() < tabDragClickUntilRef.current ||
        Date.now() - lastFastTabTapAtRef.current < 400
      ) {
        return
      }
      handleTabAction(nextMode)
    },
    [handleTabAction]
  )

  const handleTabTouchStart = useCallback(
    (e: ITouchEvent) => {
      e?.stopPropagation?.()
      measureTabTrackWidth()
      const now = Date.now()
      tabTouchStartAtRef.current = now
      if (process.env.TARO_ENV !== 'h5' && activeOverlayGcjGeom) {
        const regionChangingActive =
          isRegionChangingRef.current && now - regionChangeBeginAtRef.current < 1800
        if (!lastRegionBoundsRef.current || regionDirtyRef.current || regionChangingActive) {
          // Pre-warm live viewport bounds on finger-down (~80-130 ms ahead of touchend)
          requestLiveTabRegion()
        }
      }
      const pt = getDeckTouchPoint(e)
      if (!pt) return
      const startProgress = mapTrackModeRef.current === 'elevation' ? 1 : 0
      tabSwipeRef.current = {
        mode: 'pending',
        startX: pt.x,
        startProgress,
        currentProgress: startProgress,
        lastRenderTs: 0,
        lastRenderedProgress: startProgress,
        samples: [{ x: pt.x, t: now }]
      }
    },
    [activeOverlayGcjGeom, measureTabTrackWidth, requestLiveTabRegion]
  )

  const handleTabTouchMove = useCallback((e: ITouchEvent) => {
    e?.stopPropagation?.()
    const g = tabSwipeRef.current
    if (g.mode === 'idle') return

    const pt = getDeckTouchPoint(e)
    if (!pt) return

    const dx = pt.x - g.startX
    if (g.mode === 'pending') {
      const tappedTarget = tabTapTargetRef.current
      const slopPx =
        tappedTarget && tappedTarget !== mapTrackModeRef.current
          ? TAB_INACTIVE_DRAG_SLOP_PX
          : TAB_DRAG_SLOP_PX
      if (Math.abs(dx) < slopPx) return
      g.mode = 'dragging'
      g.lastRenderTs = 0
      setTabThumbDragging(true)
    }

    const halfW = Math.max(60, tabTrackWidthRef.current * 0.5)
    const nextProgress = Math.max(0, Math.min(1, g.startProgress + dx / halfW))
    g.currentProgress = nextProgress

    const now = Date.now()
    g.samples.push({ x: pt.x, t: now })
    const cutoff = now - TAB_VELOCITY_WINDOW_MS
    while (g.samples.length > 2 && g.samples[0].t < cutoff) {
      g.samples.shift()
    }

    if (
      now - g.lastRenderTs >= TAB_RENDER_THROTTLE_MS &&
      Math.abs(nextProgress - g.lastRenderedProgress) >= 0.005
    ) {
      g.lastRenderTs = now
      g.lastRenderedProgress = nextProgress
      setTabThumbProgress(nextProgress)
    }
  }, [])

  const finishTabSwipe = useCallback(
    (e: ITouchEvent, cancelled: boolean) => {
      e?.stopPropagation?.()
      const g = tabSwipeRef.current
      tabSwipeRef.current = createIdleTabThumbGesture()
      const tappedTarget = tabTapTargetRef.current
      tabTapTargetRef.current = null

      if (g.mode === 'pending') {
        const trackW = tabTrackWidthRef.current
        const resolvedTarget: MapTrackMode | null =
          tappedTarget ||
          (trackW > 0
            ? g.startX < tabTrackLeftRef.current + trackW * 0.5
              ? 'risk'
              : 'elevation'
            : null)
        if (!cancelled && resolvedTarget) {
          lastFastTabTapAtRef.current = Date.now()
          handleTabAction(resolvedTarget)
        }
        return
      }

      if (g.mode !== 'dragging') return

      tabDragClickUntilRef.current = Date.now() + 260

      if (cancelled) {
        setTabThumbDragging(false)
        setTabThumbProgress(mapTrackModeRef.current === 'elevation' ? 1 : 0)
        return
      }

      const endPt = getDeckTouchPoint(e)
      const halfW = Math.max(60, tabTrackWidthRef.current * 0.5)
      const finalDx = endPt
        ? endPt.x - g.startX
        : (g.currentProgress - g.startProgress) * halfW
      const finalProgress = Math.max(0, Math.min(1, g.startProgress + finalDx / halfW))

      const now = Date.now()
      const oldest = g.samples[0]
      const lastSample = g.samples[g.samples.length - 1]
      const endX = endPt ? endPt.x : lastSample?.x ?? g.startX
      const vx = oldest ? (endX - oldest.x) / Math.max(16, now - oldest.t) : 0

      let targetMode: MapTrackMode = g.startProgress >= 0.5 ? 'elevation' : 'risk'
      if (g.startProgress < 0.5) {
        if (
          finalProgress >= 0.45 ||
          (finalDx >= TAB_FLICK_MIN_PX && vx >= TAB_FLICK_VELOCITY_PX_PER_MS)
        ) {
          targetMode = 'elevation'
        }
      } else {
        if (
          finalProgress <= 0.55 ||
          (finalDx <= -TAB_FLICK_MIN_PX && vx <= -TAB_FLICK_VELOCITY_PX_PER_MS)
        ) {
          targetMode = 'risk'
        }
      }

      setTabThumbDragging(false)
      setTabThumbProgress(targetMode === 'elevation' ? 1 : 0)
      handleTabAction(targetMode)
    },
    [handleTabAction]
  )

  const handleTabTouchEnd = useCallback(
    (e: ITouchEvent) => {
      finishTabSwipe(e, false)
    },
    [finishTabSwipe]
  )

  const handleTabTouchCancel = useCallback(
    (e: ITouchEvent) => {
      finishTabSwipe(e, true)
    },
    [finishTabSwipe]
  )

  const handleOpenFullReport = useCallback(
    async (card: NearbyReportCardItem, e?: { stopPropagation?: () => void }) => {
      if (e?.stopPropagation) e.stopPropagation()
      if (Date.now() < deckDragClickUntilRef.current) return
      if (openingReportId) return

      const openOverMap = async (report: RiskReport, overlayOverride?: RouteMapOverlay | null) => {
        const targetOverlay =
          report.mapOverlay || overlayOverride || card.mapOverlay || overlayCache[card.reportId] || null
        let focusOptions:
          | { segmentId?: string; focusKm?: number; autoScroll?: boolean }
          | undefined

        if (userLoc && targetOverlay) {
          let zoneLevelById: Record<string, string> | undefined
          if (report.viewAZones?.length) {
            zoneLevelById = {}
            for (const seg of report.viewAZones) {
              if (seg.id && seg.road?.level) {
                zoneLevelById[seg.id] = seg.road.level
              }
            }
          }
          const prevKm =
            lastMatchedProgressRef.current?.reportId === card.reportId
              ? lastMatchedProgressRef.current.projectedKm
              : undefined
          const prox = evaluateLiveProximity(
            userLoc.wgsLat,
            userLoc.wgsLon,
            targetOverlay,
            zoneLevelById,
            {
              headingDeg: userLoc.headingDeg,
              previousProjectedKm: prevKm
            }
          )
          if (prox.status === 'on_track') {
            focusOptions = {
              segmentId: prox.currentZone?.zoneId,
              focusKm: prox.projectedKm,
              autoScroll: true
            }
          }
        }

        returningFromReportRef.current = true
        setReport(report, focusOptions)
        await Taro.navigateTo({ url: '/pages/report/index' })
      }

      if (card.fullReport) {
        await openOverMap(card.fullReport)
        return
      }

      const fallbackOverlay = card.mapOverlay || overlayCache[card.reportId] || null

      if (isOpenGeoBackendAvailable()) {
        setOpeningReportId(card.reportId)
        Taro.showLoading({ title: '读取报告中…' })
        let reportToOpen: RiskReport
        try {
          reportToOpen = await fetchMiniappReportById(card.reportId)
        } catch (err) {
          console.warn('[LiveMap] failed to fetch full report, using offline card summary', err)
          reportToOpen = buildOfflineFallbackReport(card, fallbackOverlay)
        } finally {
          Taro.hideLoading()
          setOpeningReportId('')
        }
        await openOverMap(reportToOpen, fallbackOverlay)
        return
      }

      await openOverMap(buildOfflineFallbackReport(card, fallbackOverlay), fallbackOverlay)
    },
    [openingReportId, overlayCache, setReport, userLoc]
  )

  const handleSelectCard = useCallback(
    (card: NearbyReportCardItem) => {
      if (Date.now() < deckDragClickUntilRef.current) return
      commitPreferredReport(card.reportId)
      if (card.reportId === selectedReportId) {
        const ov = card.mapOverlay || overlayCache[card.reportId] || null
        frameOverlayOnMap(ov, true)
      }
    },
    [commitPreferredReport, selectedReportId, overlayCache, frameOverlayOnMap]
  )

  const handleExpandDeck = useCallback(() => {
    clearDeckSnapTimer()
    const leadId = selectedCard?.reportId || selectedReportId || cards[0]?.reportId || ''
    setDeckLeadReportId(leadId)
    setAnimateCardScroll(false)
    setCardScrollLeft(0)
    setCardScrollNonce((n) => n + 1)
    setDeckTransitionMs(300)
    setDeckDragging(false)
    setDeckDragY(0)
    setIsDeckExpanded(true)
  }, [cards, clearDeckSnapTimer, selectedCard?.reportId, selectedReportId])

  const handleLocateButton = useCallback(async () => {
    if (userLoc) {
      if (process.env.TARO_ENV !== 'h5') {
        stopScalePolling()
        clearScaleSettleTimers()
        markProgrammaticMove(900)
        try {
          getMapContext().moveToLocation({
            latitude: userLoc.gcjLat,
            longitude: userLoc.gcjLon
          })
        } catch {
          setMapCenter({ latitude: userLoc.gcjLat, longitude: userLoc.gcjLon })
        }
        updateLiveScale(undefined, userLoc.gcjLat)
        scheduleScaleSync(true)
      }
      await loadReports(userLoc.wgsLat, userLoc.wgsLon)
      return
    }

    if (locationState === 'denied' && process.env.TARO_ENV !== 'h5') {
      try {
        const res = await Taro.openSetting()
        if (res.authSetting?.['scope.userLocation']) {
          const ok = await locateAndRefresh(true)
          if (ok) return
        }
      } catch {
        // fall through to retry
      }
    }

    const ok = await locateAndRefresh(true)
    if (!ok) {
      if (SHOW_MANUAL_LOCATION_CONTROL) {
        Taro.showToast({
          title: '暂无法获取真实定位，可手动指定位置',
          icon: 'none',
          duration: 2200
        })
        openManualLocationSheet()
      } else {
        Taro.showToast({
          title: '暂无法获取当前定位，请检查定位权限',
          icon: 'none',
          duration: 2200
        })
      }
    }
  }, [
    clearScaleSettleTimers,
    getMapContext,
    locationState,
    userLoc,
    locateAndRefresh,
    loadReports,
    markProgrammaticMove,
    openManualLocationSheet,
    scheduleScaleSync,
    stopScalePolling,
    updateLiveScale
  ])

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
    const userDotSvg = userLoc
      ? (() => {
          const [ux, uy] = toXY(userLoc.wgsLat, userLoc.wgsLon)
          const transition = !isEleMode ? liveProximity?.highRiskTransition : undefined
          const bubbleSvg = transition
            ? (() => {
                const bg =
                  transition.action === 'enter'
                    ? transition.targetTone === 'extreme'
                      ? RISK_TONE_HEX.extreme
                      : RISK_TONE_HEX.critical
                    : '#28483d'
                const w = Math.max(196, transition.label.length * 18 + 34)
                const h = 44
                const bx = ux - w * 0.5
                const by = uy - 24 - h - 10
                const tipY = by + h + 9
                return `<g><rect x="${bx.toFixed(1)}" y="${by.toFixed(1)}" width="${w}" height="${h}" rx="14" fill="${bg}" stroke="#ffffff" stroke-width="3"/><polygon points="${(ux - 8).toFixed(1)},${(by + h - 1).toFixed(1)} ${(ux + 8).toFixed(1)},${(by + h - 1).toFixed(1)} ${ux.toFixed(1)},${tipY.toFixed(1)}" fill="${bg}"/><text x="${ux.toFixed(1)}" y="${(by + 28).toFixed(1)}" text-anchor="middle" font-size="20" font-weight="700" fill="#ffffff" font-family="system-ui, sans-serif">${transition.label}</text></g>`
              })()
            : ''
          return `<circle cx="${ux.toFixed(1)}" cy="${uy.toFixed(1)}" r="26" fill="rgba(37,99,235,0.22)"/><circle cx="${ux.toFixed(1)}" cy="${uy.toFixed(1)}" r="12" fill="#2563eb" stroke="#ffffff" stroke-width="4"/>${bubbleSvg}`
        })()
      : ''
    const svgUri = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(
      `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${viewW} ${viewH}"><defs><filter id="trackShadow" x="-15%" y="-15%" width="130%" height="130%"><feDropShadow dx="0" dy="2" stdDeviation="2.5" flood-color="#14221c" flood-opacity="0.16"/></filter></defs><g filter="url(#trackShadow)">${linesSvg}</g>${kmMilestonesSvg}${markersSvg}${userDotSvg}</svg>`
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

  const manualStatusText =
    locationState === 'manual'
      ? `当前已手动指定${manualLabel ? ` · ${manualLabel}` : ''}`
      : locationState === 'locked'
        ? '当前使用实时 GPS 定位'
        : '真实定位暂不可用，可手动指定位置'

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
          rotate={mapRotate}
          showLocation={locationState === 'locked'}
          enableSatellite={isSatellite}
          showCompass={false}
          showScale={false}
          enableZoom
          enableScroll
          enableRotate
          polyline={polylines}
          markers={markers}
          onTap={handleMapTap}
          onMarkerTap={handleMarkerTap}
          onRegionChange={handleRegionChange}
          onTouchStart={handleMapTouchStart}
          onTouchMove={handleMapTouchMove}
          onTouchEnd={handleMapTouchEnd}
          onTouchCancel={handleMapTouchCancel}
          onUpdated={handleMapUpdated}
          onError={() => {}}
        />
      )}

      {/* 右上角自定义指北标，与右侧功能按钮列严格居中对齐；点击重置地图正北 */}
      <View className={styles.compassWrap}>
        <View
          className={`${styles.compassBtn} ${
            pressedMapBtnKey === 'compass' ? styles.compassBtnPressed : ''
          }`}
          hoverClass={styles.compassBtnPressed}
          hoverStartTime={0}
          hoverStayTime={40}
          {...bindMapTap('compass', handleResetCompass, { stopPropagation: true })}
        >
          <Image
            className={styles.compassNeedle}
            src={ctrlCompassIcon}
            mode='aspectFit'
            style={{ transform: `rotate(${(-liveMapRotate).toFixed(1)}deg)` }}
          />
        </View>
      </View>

      {/* 居中悬浮比例尺，固定在风险标签上方，卡片组展开时原位淡隐不改变位置 */}
      <View
        className={`${styles.scaleBarWrap} ${
          isDeckExpanded && cards.length > 0 ? styles.scaleBarWrapHidden : ''
        }`}
      >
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

      {/* 右侧悬浮地图工具（纯 Icon：图层切换、定位；原手动指定位置按钮已隐藏，图层切换自然落入其位置）；卡片组展开时禁止触发功能，点按先收起卡片组 */}
      <View
        className={`${styles.mapControls} ${isCardDeckVisible ? styles.mapControlsBlocked : ''}`}
      >
        <View
          className={`${styles.ctrlBtn} ${isSatellite ? styles.ctrlBtnActive : ''} ${
            !isCardDeckVisible && pressedMapBtnKey === 'ctrl-layers' ? styles.ctrlBtnPressed : ''
          }`}
          hoverClass={isCardDeckVisible ? 'none' : styles.ctrlBtnPressed}
          hoverStartTime={0}
          hoverStayTime={40}
          {...bindMapTap(
            'ctrl-layers',
            () => handleRightControlTap(() => setIsSatellite((prev) => !prev)),
            { stopPropagation: true }
          )}
        >
          <Image
            className={styles.ctrlIconImg}
            src={isSatellite ? ctrlLayersActiveIcon : ctrlLayersIcon}
            mode='aspectFit'
          />
        </View>

        {SHOW_MANUAL_LOCATION_CONTROL && (
          <View
            className={`${styles.ctrlBtn} ${locationState === 'manual' ? styles.ctrlBtnActive : ''} ${
              !isCardDeckVisible && pressedMapBtnKey === 'ctrl-manual' ? styles.ctrlBtnPressed : ''
            }`}
            hoverClass={isCardDeckVisible ? 'none' : styles.ctrlBtnPressed}
            hoverStartTime={0}
            hoverStayTime={40}
            {...bindMapTap('ctrl-manual', () => handleRightControlTap(openManualLocationSheet), {
              stopPropagation: true
            })}
          >
            <Image
              className={styles.ctrlIconImg}
              src={locationState === 'manual' ? ctrlPinActiveIcon : ctrlPinIcon}
              mode='aspectFit'
            />
          </View>
        )}

        <View
          className={`${styles.ctrlBtn} ${
            !isCardDeckVisible && pressedMapBtnKey === 'ctrl-locate' ? styles.ctrlBtnPressed : ''
          }`}
          hoverClass={isCardDeckVisible ? 'none' : styles.ctrlBtnPressed}
          hoverStartTime={0}
          hoverStayTime={40}
          {...bindMapTap('ctrl-locate', () => handleRightControlTap(handleLocateButton), {
            stopPropagation: true
          })}
        >
          <Image className={styles.ctrlIconImg} src={ctrlLocateIcon} mode='aspectFit' />
        </View>
      </View>

      {/* 切换风险/公里海拔 Tab 提示：与右侧「定位」按钮同高且垂直/水平居中 */}
      <View className={styles.modeToastWrap}>
        <View
          className={`${styles.modeToast} ${modeToastVisible ? styles.modeToastVisible : ''}`}
        >
          <Text className={styles.modeToastText}>{modeToastText}</Text>
        </View>
      </View>

      {/* 底部卡片组白底渐变遮罩（仅在有报告且卡片展开时柔和托底；跟随卡片组下滑实时淡出） */}
      <View
        className={styles.bottomGradientMask}
        style={
          !isCardDeckVisible
            ? {
                opacity: 0,
                transform: 'translate3d(0, 42px, 0)',
                transition: `opacity ${deckTransitionMs}ms ease, transform ${deckTransitionMs}ms cubic-bezier(0.22, 1, 0.36, 1)`
              }
            : deckDragging
              ? {
                  opacity: Number(
                    Math.max(
                      0.08,
                      1 - Math.min(1, deckDragY / Math.max(120, deckHeightPx)) * 0.85
                    ).toFixed(3)
                  ),
                  transform: `translate3d(0, ${Math.round(deckDragY * 0.45)}px, 0)`,
                  transition: 'none'
                }
              : {
                  opacity: 1,
                  transform: 'translate3d(0, 0px, 0)',
                  transition: `opacity ${deckTransitionMs}ms ease, transform ${deckTransitionMs}ms cubic-bezier(0.22, 1, 0.36, 1)`
                }
        }
      />

      {/* 收起态底部悬浮栏：居中 Liquid Glass iOS 胶囊切换 Tab（风险 / 公里海拔），右侧纯白圆形「▲数量」按钮（无报告时不显示） */}
      {cards.length > 0 && (
        <View
          className={`${styles.collapsedDock} ${isDeckExpanded ? styles.collapsedDockHidden : ''}`}
        >
          {selectedCard &&
            (() => {
              const displayProgress = tabThumbDragging
                ? tabThumbProgress
                : mapTrackMode === 'elevation'
                  ? 1
                  : 0
              const isRiskVisual = displayProgress < 0.5
              const isOnTrack = liveProximity?.status === 'on_track'
              const tabRiskLabel =
                (isOnTrack ? liveProximity?.riskLabel : '') ||
                selectedCard.overallLevel ||
                RISK_TONE_SHORT_LABEL[selectedCard.overallTone] ||
                '通行风险'
              const tabBaseTone =
                isOnTrack && liveProximity ? liveProximity.tone : selectedCard.overallTone
              const toneKey = tabRiskLabel.startsWith('极高风险') ? 'extreme' : tabBaseTone
              const activeThumbToneClass = styles[`thumb_${toneKey}`] || styles.thumb_unknown
              const riskTextToneClass = styles[`riskText_${toneKey}`] || styles.riskText_unknown
              const tabKmText =
                isOnTrack && liveProximity
                  ? `${liveProximity.projectedKm.toFixed(1)} km`
                  : `${selectedCard.distanceKm.toFixed(1)} km`
              const isLiveDotActive = isOnTrack && isNetworkOnline
              return (
                <View
                  className={`${styles.proximityBanner} ${
                    isSatellite ? styles.proximityBannerSat : ''
                  }`}
                  hoverClass={styles.proximityBannerPressed}
                  hoverStartTime={0}
                  hoverStayTime={40}
                  catchMove
                  onClick={(e) => e.stopPropagation()}
                  onTouchStart={handleTabTouchStart}
                  onTouchMove={handleTabTouchMove}
                  onTouchEnd={handleTabTouchEnd}
                  onTouchCancel={handleTabTouchCancel}
                >
                  <View id={TAB_TRACK_ID} className={styles.proximityTabTrack}>
                    <View
                      className={`${styles.proximityTabThumb} ${
                        tabThumbDragging ? styles.proximityTabThumbDragging : ''
                      } ${isRiskVisual ? activeThumbToneClass : styles.proximityTabThumbKm}`}
                      style={{
                        transform: `translate3d(${(displayProgress * 100).toFixed(2)}%, 0, 0)`
                      }}
                    />
                    <View
                      className={styles.proximityTabBtn}
                      onTouchStart={() => {
                        tabTapTargetRef.current = 'risk'
                      }}
                      onClick={(e) => handleTabClick('risk', e)}
                    >
                      <Text
                        className={`${styles.proximityTabText} ${riskTextToneClass} ${
                          isRiskVisual ? '' : styles.proximityTabTextIdle
                        }`}
                      >
                        {tabRiskLabel}
                      </Text>
                    </View>
                    <View
                      className={styles.proximityTabBtn}
                      onTouchStart={() => {
                        tabTapTargetRef.current = 'elevation'
                      }}
                      onClick={(e) => handleTabClick('elevation', e)}
                    >
                      <View className={styles.proximityLiveDotWrap}>
                        {isLiveDotActive && <View className={styles.proximityLiveHalo} />}
                        <View
                          className={`${styles.proximityLiveDot} ${
                            isLiveDotActive ? '' : styles.proximityLiveDotOffline
                          }`}
                        />
                      </View>
                      <Text
                        className={`${styles.proximityTabText} ${styles.proximityKmText} ${
                          isRiskVisual
                            ? styles.proximityKmTextIdle
                            : styles.proximityKmTextActive
                        }`}
                      >
                        {tabKmText}
                      </Text>
                    </View>
                  </View>
                </View>
              )
            })()}

          <View
            className={`${styles.collapsedCountBtn} ${
              pressedMapBtnKey === 'expand-deck' ? styles.collapsedCountBtnPressed : ''
            }`}
            hoverClass={styles.collapsedCountBtnPressed}
            hoverStartTime={0}
            hoverStayTime={40}
            {...bindMapTap('expand-deck', handleExpandDeck, { stopPropagation: true })}
          >
            <Text className={styles.collapsedCountChevron}>▲</Text>
            <Text className={styles.collapsedCountNum}>{cards.length}</Text>
          </View>
        </View>
      )}

      {/* 底部横向滑动报告卡片组：左右滑动不收起；向下滑动跟随手指，超过一半或快速下滑则从当前位置顺势下滑收起，否则回弹归位 */}
      {cards.length > 0 && (
        <View
          id={DECK_ID}
          className={`${styles.bottomDeck} ${!isDeckExpanded ? styles.bottomDeckHidden : ''}`}
          style={
            !isCardDeckVisible
              ? {
                  transform: `translate3d(0, ${Math.round(Math.max(240, deckHeightPx + 80))}px, 0)`,
                  transition: `transform ${deckTransitionMs}ms cubic-bezier(0.22, 1, 0.36, 1)`
                }
              : deckDragging
                ? {
                    transform: `translate3d(0, ${deckDragY}px, 0)`,
                    transition: 'none'
                  }
                : {
                    transform: 'translate3d(0, 0px, 0)',
                    transition: `transform ${deckTransitionMs}ms cubic-bezier(0.22, 1, 0.36, 1)`
                  }
          }
          catchMove
          onClick={(e) => e.stopPropagation()}
          onTouchStart={handleDeckTouchStart}
          onTouchMove={handleDeckTouchMove}
          onTouchEnd={handleDeckTouchEnd}
          onTouchCancel={handleDeckTouchCancel}
        >
          <View className={styles.deckCaption}>
            <Text className={styles.deckCaptionText}>
              {`附近 ${DEFAULT_RADIUS_KM} 公里内的已上传轨迹`}
            </Text>
          </View>
          <BounceHorizontalScroll
            className={styles.cardScroll}
            trackClassName={styles.cardTrack}
            scrollWithAnimation={animateCardScroll}
            scrollLeft={cardScrollLeft}
            scrollResetNonce={cardScrollNonce}
            showScrollbar={false}
            measureKey={`${deckCards.length}-${isDeckExpanded ? 1 : 0}-${deckLeadReportId}`}
            onInteractChange={handleDeckInteractChange}
            onMoveCancel={cancelCardPress}
          >
            {deckCards.map((card) => {
              const isActive = selectedCard?.reportId === card.reportId
              const isPressed = pressedCardId === card.reportId
              return (
                <View
                  key={card.reportId}
                  id={`card-${card.reportId}`}
                  className={`${styles.historyCard} ${isActive ? styles.historyCardActive : ''} ${
                    isPressed ? styles.historyCardPressed : ''
                  }`}
                  onTouchStart={() => {
                    if (ignoreNextCardPressRef.current) {
                      ignoreNextCardPressRef.current = false
                      return
                    }
                    handleCardPressStart(card.reportId)
                  }}
                  onTouchEnd={handleCardPressEnd}
                  onTouchCancel={cancelCardPress}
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
                      onTouchStart={() => {
                        ignoreNextCardPressRef.current = true
                      }}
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
          </BounceHorizontalScroll>
        </View>
      )}

      {/* 手动指定位置底部弹窗（零额外权限，兼容游客模式 / 模拟器 / 真机 / H5） */}
      {manualSheetMounted && (
        <View
          className={`${styles.manualOverlay} ${
            manualSheetClosing ? styles.manualOverlayClosing : ''
          }`}
          catchMove
        >
          <View
            className={`${styles.manualScrim} ${
              manualSheetClosing ? styles.manualScrimClosing : ''
            }`}
            onClick={manualSheetClosing ? undefined : closeManualLocationSheet}
          />
          <View
            className={`${styles.manualSheet} ${
              manualSheetClosing ? styles.manualSheetClosing : ''
            }`}
          >
            <View className={styles.manualGrabBar} />

            <View className={styles.manualHead}>
              <View className={styles.manualHeadCopy}>
                <Text className={styles.manualTitle}>手动指定位置</Text>
                <Text className={styles.manualSubtitle}>{manualStatusText}</Text>
              </View>
              <View
                className={styles.manualCloseBtn}
                onClick={manualSheetClosing ? undefined : closeManualLocationSheet}
              >
                <Text className={styles.manualCloseText}>×</Text>
              </View>
            </View>

            <ScrollView scrollY showScrollbar={false} className={styles.manualBody}>
              <View className={styles.manualContent}>
                <View className={styles.manualQuickRow}>
                  <View className={styles.manualPrimaryBtn} onClick={handleUseMapCenter}>
                    <Text className={styles.manualPrimaryBtnText}>设为当前地图中心</Text>
                  </View>
                  <View className={styles.manualSecondaryBtn} onClick={handleRestoreAutoLocation}>
                    <Text className={styles.manualSecondaryBtnText}>恢复实时定位</Text>
                  </View>
                </View>

                <View className={styles.manualSection}>
                  <Text className={styles.manualSectionLabel}>实测路线快捷位置</Text>
                  <View className={styles.presetList}>
                    {MANUAL_LOCATION_PRESETS.map((preset) => {
                      const isPicked =
                        locationState === 'manual' && manualLabel === preset.name
                      return (
                        <View
                          key={preset.id}
                          className={`${styles.presetCard} ${
                            isPicked ? styles.presetCardActive : ''
                          }`}
                          onClick={() =>
                            applyManualLocation(preset.wgsLat, preset.wgsLon, preset.name)
                          }
                        >
                          <View className={styles.presetTopRow}>
                            <Text className={styles.presetName}>{preset.name}</Text>
                            <Text className={styles.presetRegion}>{preset.region}</Text>
                          </View>
                          <Text className={styles.presetHint}>{preset.hint}</Text>
                        </View>
                      )
                    })}
                  </View>
                </View>

                <View className={styles.manualSection}>
                  <Text className={styles.manualSectionLabel}>自定义 WGS-84 经纬度</Text>
                  <View className={styles.coordInputRow}>
                    <View className={styles.coordField}>
                      <Text className={styles.coordFieldLabel}>纬度 Lat</Text>
                      <Input
                        className={styles.coordInput}
                        type='text'
                        value={manualLatInput}
                        placeholder='如 39.9977'
                        placeholderClass={styles.coordPlaceholder}
                        onInput={(e) => setManualLatInput(e.detail.value)}
                      />
                    </View>
                    <View className={styles.coordField}>
                      <Text className={styles.coordFieldLabel}>经度 Lon</Text>
                      <Input
                        className={styles.coordInput}
                        type='text'
                        value={manualLonInput}
                        placeholder='如 116.1879'
                        placeholderClass={styles.coordPlaceholder}
                        onInput={(e) => setManualLonInput(e.detail.value)}
                      />
                    </View>
                  </View>
                  <View className={styles.coordApplyBtn} onClick={handleApplyManualCoords}>
                    <Text className={styles.coordApplyBtnText}>应用坐标</Text>
                  </View>
                </View>

                {locationState === 'manual' && (
                  <View className={styles.clearLinkWrap} onClick={handleClearManualLocation}>
                    <Text className={styles.clearLinkText}>清除定位，查看全部实测路线</Text>
                  </View>
                )}
              </View>
            </ScrollView>
          </View>
        </View>
      )}
    </View>
  )
}

export default LiveRiskMapPage
