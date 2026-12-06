import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Image, Map as WeappMap, Swiper, SwiperItem, Text, View } from '@tarojs/components'
import type { MapProps } from '@tarojs/components'
import Taro, { useDidHide, useDidShow } from '@tarojs/taro'
import { OFFLINE_PUBLIC_MAP_CARDS } from '@/data/mapSeedReports'
import { sampleReport } from '@/data/sampleReport'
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
import type { NearbyReportCardItem, RiskTone, RouteMapOverlay } from '@/types/route'
import {
  buildWeappRiskPolylines,
  evaluateLiveProximity,
  formatDistanceShort,
  gcj02ToWgs84,
  getOverlayGcj02FramePoints,
  haversineKm,
  RISK_TONE_HEX,
  RISK_TONE_SHORT_LABEL,
  wgs84ToGcj02
} from '@/utils/geoMap'
import styles from './index.module.scss'

const MAP_ID = 'trail-live-map'
const DEFAULT_RADIUS_KM = 50
// Default center: Beijing Xiangshan (GCJ-02) before first GPS lock
const DEFAULT_CENTER_GCJ02 = { latitude: 39.985, longitude: 116.173 }

const TONE_PIN_ICON: Record<RiskTone, string> = {
  safe: '/assets/map/pin-safe.png',
  caution: '/assets/map/pin-caution.png',
  uncertain: '/assets/map/pin-uncertain.png',
  critical: '/assets/map/pin-critical.png',
  unknown: '/assets/map/pin-unknown.png'
}

type SourceFilter = 'all' | 'public' | 'local'
type LocationState = 'locating' | 'locked' | 'denied' | 'manual'

interface UserGpsLocation {
  gcjLat: number
  gcjLon: number
  wgsLat: number
  wgsLon: number
}

const LEGEND_ITEMS: Array<{ tone: RiskTone; label: string }> = [
  { tone: 'critical', label: '高危' },
  { tone: 'caution', label: '注意' },
  { tone: 'safe', label: '可控' },
  { tone: 'unknown', label: '待核验' }
]

const LiveRiskMapPage: React.FC = () => {
  const setReport = useReportStore((state) => state.setReport)

  const [mapCenter, setMapCenter] = useState(DEFAULT_CENTER_GCJ02)
  const [mapScale, setMapScale] = useState(12)
  const [isSatellite, setIsSatellite] = useState(false)
  const [locationState, setLocationState] = useState<LocationState>('locating')
  const [userLoc, setUserLoc] = useState<UserGpsLocation | null>(null)

  const [sourceFilter, setSourceFilter] = useState<SourceFilter>('all')
  const [publicCards, setPublicCards] = useState<NearbyReportCardItem[]>([])
  const [localCards, setLocalCards] = useState<NearbyReportCardItem[]>([])
  const [activeBbox, setActiveBbox] = useState<[number, number, number, number] | null>(null)
  const [showSearchArea, setShowSearchArea] = useState(false)
  const [isLoadingNearby, setIsLoadingNearby] = useState(false)

  const [selectedReportId, setSelectedReportId] = useState<string>('')
  const [overlayCache, setOverlayCache] = useState<Record<string, RouteMapOverlay>>({})
  const [loadingOverlayId, setLoadingOverlayId] = useState<string>('')
  const [openingReportId, setOpeningReportId] = useState<string>('')

  const trackingActiveRef = useRef(false)
  const lastLocUpdateAtRef = useRef(0)
  const lastLocRef = useRef<UserGpsLocation | null>(null)
  const markerToReportRef = useRef<Record<number, string>>({})
  const locationHandlerRef = useRef<((res: { latitude: number; longitude: number }) => void) | null>(
    null
  )
  const hasAutoCenteredOnGpsRef = useRef(false)

  const merged = useMemo(
    () =>
      mergeNearbyAndLocalCards(publicCards, localCards, {
        refLat: userLoc?.wgsLat ?? null,
        refLon: userLoc?.wgsLon ?? null,
        radiusKm: DEFAULT_RADIUS_KM,
        bbox: activeBbox,
        sourceFilter
      }),
    [publicCards, localCards, userLoc, activeBbox, sourceFilter]
  )

  const cards = merged.items

  const selectedIndex = useMemo(() => {
    if (!cards.length) return 0
    const idx = cards.findIndex((c) => c.reportId === selectedReportId)
    return idx >= 0 ? idx : 0
  }, [cards, selectedReportId])

  const selectedCard = cards[selectedIndex] || null

  const activeOverlay: RouteMapOverlay | null = useMemo(() => {
    if (!selectedCard) return null
    return selectedCard.mapOverlay || overlayCache[selectedCard.reportId] || null
  }, [selectedCard, overlayCache])

  const frameOverlayOnMap = useCallback((overlay: RouteMapOverlay | null) => {
    if (!overlay || process.env.TARO_ENV === 'h5') return
    const points = getOverlayGcj02FramePoints(overlay)
    if (points.length < 2) return
    try {
      const ctx = Taro.createMapContext(MAP_ID)
      ctx.includePoints({
        points,
        padding: [120, 44, 260, 44]
      })
    } catch {
      const [cLat, cLon] = wgs84ToGcj02(overlay.center[0], overlay.center[1])
      setMapCenter({ latitude: cLat, longitude: cLon })
      setMapScale(13)
    }
  }, [])

  // Keep selectedReportId synced when list changes
  useEffect(() => {
    if (!cards.length) {
      if (selectedReportId) setSelectedReportId('')
      return
    }
    if (!selectedReportId || !cards.some((c) => c.reportId === selectedReportId)) {
      setSelectedReportId(cards[0].reportId)
    }
  }, [cards, selectedReportId])

  // On-demand fetch mapOverlay whenever selected card changes
  useEffect(() => {
    if (!selectedCard) return
    const existing = selectedCard.mapOverlay || overlayCache[selectedCard.reportId]
    if (existing) {
      frameOverlayOnMap(existing)
      return
    }
    if (!isOpenGeoBackendAvailable()) return

    let cancelled = false
    setLoadingOverlayId(selectedCard.reportId)
    fetchReportMapOverlay(selectedCard.reportId)
      .then((ov) => {
        if (cancelled) return
        setOverlayCache((prev) => ({ ...prev, [selectedCard.reportId]: ov }))
        frameOverlayOnMap(ov)
      })
      .catch((err) => {
        console.warn('[LiveMap] failed to load map overlay', {
          reportId: selectedCard.reportId,
          err
        })
      })
      .finally(() => {
        if (!cancelled) setLoadingOverlayId('')
      })

    return () => {
      cancelled = true
    }
  }, [selectedCard, overlayCache, frameOverlayOnMap])

  const loadReports = useCallback(
    async (opts: {
      latWgs?: number | null
      lonWgs?: number | null
      bboxWgs?: [number, number, number, number] | null
    }) => {
      const localHistory = getLocalHistoryMapCards()
      setLocalCards(localHistory)
      setActiveBbox(opts.bboxWgs ?? null)

      if (!isOpenGeoBackendAvailable()) {
        setPublicCards(OFFLINE_PUBLIC_MAP_CARDS)
        return
      }

      setIsLoadingNearby(true)
      try {
        const res = await fetchNearbyReports({
          lat: opts.latWgs ?? null,
          lon: opts.lonWgs ?? null,
          radiusKm: DEFAULT_RADIUS_KM,
          limit: 15,
          bbox: opts.bboxWgs ?? null
        })
        setPublicCards(res.items.length > 0 ? res.items : OFFLINE_PUBLIC_MAP_CARDS)
      } catch (err) {
        console.warn('[LiveMap] nearby API unavailable, using offline curated public catalog', err)
        setPublicCards(OFFLINE_PUBLIC_MAP_CARDS)
      } finally {
        setIsLoadingNearby(false)
      }
    },
    []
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
    if (typeof Taro.startLocationUpdate !== 'function' || typeof Taro.onLocationChange !== 'function') {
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
      setShowSearchArea(false)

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
              loadReports({ latWgs: wgsLat, lonWgs: wgsLon })
            },
            () => {
              setLocationState('manual')
              loadReports({})
            },
            { enableHighAccuracy: true, timeout: 6000 }
          )
          return
        }
        setLocationState('manual')
        await loadReports({})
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
          setMapCenter({ latitude: res.latitude, longitude: res.longitude })
          setMapScale(12)
        }
        startForegroundTracking()
        await loadReports({ latWgs: wgsLat, lonWgs: wgsLon })
      } catch (err) {
        console.warn('[LiveMap] getLocation failed or denied, falling back to catalog mode', err)
        setLocationState('denied')
        await loadReports({})
      }
    },
    [loadReports, startForegroundTracking]
  )

  useEffect(() => {
    locateAndRefresh(true)
    return () => {
      stopForegroundTracking()
    }
  }, [locateAndRefresh, stopForegroundTracking])

  useDidShow(() => {
    // Immediately reflect any report the user just analyzed on Tab 1
    setLocalCards(getLocalHistoryMapCards())
    if (locationState === 'locked') {
      startForegroundTracking()
    }
  })

  useDidHide(() => {
    stopForegroundTracking()
  })

  // Phase 1: Risk-colored GCJ-02 polylines for the active report
  const polylines = useMemo(() => buildWeappRiskPolylines(activeOverlay), [activeOverlay])

  // Map markers: unselected nearby route pins + selected route start/end/hazard markers
  const markers = useMemo(() => {
    const result: NonNullable<MapProps['markers']> = []
    const idMap: Record<number, string> = {}
    let nextId = 1

    // 1. Unselected nearby route pins (tapping selects card & draws its risk overlay)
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

    // 2. Active selected route markers (Start, End, Key Hazard Zones)
    if (activeOverlay?.markers?.length) {
      for (const m of activeOverlay.markers) {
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
            bgColor: isHazard ? '#a64b42' : '#ffffff',
            padding: 6,
            display: isHazard ? 'ALWAYS' : 'BYCLICK'
          }
        })
      }
    }

    markerToReportRef.current = idMap
    return result
  }, [cards, selectedCard, activeOverlay])

  // Phase 2: Real-time GPS x Risk-Zone Proximity status banner
  const liveProximity = useMemo(() => {
    if (!userLoc || !activeOverlay) return null
    return evaluateLiveProximity(userLoc.wgsLat, userLoc.wgsLon, activeOverlay)
  }, [userLoc, activeOverlay])

  const handleSwiperChange = useCallback(
    (e: { detail: { current: number } }) => {
      const idx = e.detail.current
      const card = cards[idx]
      if (card) {
        setSelectedReportId(card.reportId)
      }
    },
    [cards]
  )

  const handleMarkerTap = useCallback(
    (e: { detail: { markerId: number } }) => {
      const rid = markerToReportRef.current[e.detail.markerId]
      if (rid) {
        setSelectedReportId(rid)
      }
    },
    []
  )

  const handleRegionChange = useCallback(
    (e: {
      type?: string
      causedBy?: string
      detail?: { type?: string; causedBy?: string }
    }) => {
      const phase = e.type || e.detail?.type
      const causedBy = e.causedBy || e.detail?.causedBy
      if (phase === 'end' && causedBy === 'drag') {
        setShowSearchArea(true)
      }
    },
    []
  )

  const handleSearchCurrentArea = useCallback(() => {
    setShowSearchArea(false)
    if (process.env.TARO_ENV === 'h5') {
      loadReports({ latWgs: userLoc?.wgsLat ?? null, lonWgs: userLoc?.wgsLon ?? null })
      return
    }
    try {
      const ctx = Taro.createMapContext(MAP_ID)
      ctx.getRegion({
        success: (reg) => {
          const [swLat, swLon] = gcj02ToWgs84(reg.southwest.latitude, reg.southwest.longitude)
          const [neLat, neLon] = gcj02ToWgs84(reg.northeast.latitude, reg.northeast.longitude)
          loadReports({
            latWgs: userLoc?.wgsLat ?? null,
            lonWgs: userLoc?.wgsLon ?? null,
            bboxWgs: [swLon, swLat, neLon, neLat]
          })
        },
        fail: () => {
          loadReports({ latWgs: userLoc?.wgsLat ?? null, lonWgs: userLoc?.wgsLon ?? null })
        }
      })
    } catch {
      loadReports({ latWgs: userLoc?.wgsLat ?? null, lonWgs: userLoc?.wgsLon ?? null })
    }
  }, [loadReports, userLoc])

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
      try {
        Taro.createMapContext(MAP_ID).moveToLocation({
          latitude: userLoc.gcjLat,
          longitude: userLoc.gcjLon
        })
      } catch {
        setMapCenter({ latitude: userLoc.gcjLat, longitude: userLoc.gcjLon })
      }
      await loadReports({ latWgs: userLoc.wgsLat, lonWgs: userLoc.wgsLon })
      return
    }
    await locateAndRefresh(true)
  }, [locationState, userLoc, locateAndRefresh, loadReports])

  const handleOpenFullReport = useCallback(
    async (card: NearbyReportCardItem, e: { stopPropagation?: () => void }) => {
      if (e?.stopPropagation) e.stopPropagation()
      if (openingReportId) return

      if (card.fullReport) {
        setReport(card.fullReport)
        await Taro.navigateTo({ url: '/pages/report/index' })
        return
      }

      if (isOpenGeoBackendAvailable()) {
        setOpeningReportId(card.reportId)
        try {
          const full = await fetchMiniappReportById(card.reportId)
          setReport(full)
          await Taro.navigateTo({ url: '/pages/report/index' })
          return
        } catch (err) {
          console.warn('[LiveMap] failed to fetch full report', err)
          Taro.showToast({ title: '读取完整报告失败，请稍后重试', icon: 'none' })
          return
        } finally {
          setOpeningReportId('')
        }
      }

      setReport(sampleReport)
      await Taro.navigateTo({ url: '/pages/report/index' })
    },
    [openingReportId, setReport]
  )

  const statusHeadline = useMemo(() => {
    if (isLoadingNearby) return '正在检索附近实测报告…'
    if (activeBbox) {
      return merged.matchedNearbyCount > 0
        ? `当前视野发现 ${merged.matchedNearbyCount} 条路线报告`
        : '视野内暂无报告 · 显示最近实测'
    }
    if (locationState === 'locating') return '正在获取 GPS 定位…'
    if (locationState === 'locked') {
      return merged.matchedNearbyCount > 0
        ? `GPS 已定位 · 附近 ${merged.matchedNearbyCount} 条报告`
        : '附近 50km 暂无 · 展示最近实测'
    }
    if (locationState === 'denied') return '定位未开启 · 点此授权或拖图探索'
    return '浏览实测与历史路线报告'
  }, [isLoadingNearby, activeBbox, merged.matchedNearbyCount, locationState])

  // H5 visual SVG projection for web preview (non-weapp)
  const renderH5FallbackMap = () => {
    if (!activeOverlay?.zones?.length) {
      return (
        <View className={styles.h5MapFallback}>
          <Text className={styles.emptyDesc}>H5 预览：请选择下方报告卡片预览通险叠加轨迹</Text>
        </View>
      )
    }
    const [minLon, minLat, maxLon, maxLat] = activeOverlay.bbox
    const padLon = Math.max(0.004, (maxLon - minLon) * 0.18)
    const padLat = Math.max(0.004, (maxLat - minLat) * 0.25)
    const w = Math.max(0.001, maxLon - minLon + padLon * 2)
    const h = Math.max(0.001, maxLat - minLat + padLat * 2)
    const toXY = (lat: number, lon: number) => [
      ((lon - (minLon - padLon)) / w) * 360,
      ((maxLat + padLat - lat) / h) * 520
    ]

    const bgHex = isSatellite ? '#1f2b25' : '#e8efe9'
    const linesSvg = activeOverlay.zones
      .map((z) => {
        const ptsStr = z.points
          .map(([lat, lon]) => {
            const [x, y] = toXY(lat, lon)
            return `${x.toFixed(1)},${y.toFixed(1)}`
          })
          .join(' ')
        const stroke = RISK_TONE_HEX[z.tone] || RISK_TONE_HEX.unknown
        const dash = z.tone === 'unknown' ? ' stroke-dasharray="6 5"' : ''
        return (
          `<polyline points="${ptsStr}" fill="none" stroke="#ffffff" stroke-width="8" stroke-linecap="round" stroke-linejoin="round"/>` +
          `<polyline points="${ptsStr}" fill="none" stroke="${stroke}" stroke-width="5"${dash} stroke-linecap="round" stroke-linejoin="round"/>`
        )
      })
      .join('')
    const markersSvg = activeOverlay.markers
      .map((m) => {
        const [x, y] = toXY(m.lat, m.lon)
        const col = m.kind === 'start' ? '#28483d' : m.kind === 'end' ? '#1d2924' : '#a64b42'
        return `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="7" fill="${col}" stroke="#ffffff" stroke-width="2.5"/>`
      })
      .join('')
    const svgUri = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(
      `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 360 640"><rect x="0" y="0" width="360" height="640" fill="${bgHex}"/>${linesSvg}${markersSvg}</svg>`
    )}`

    return (
      <View className={styles.h5MapFallback}>
        <Image className={styles.h5MapSvg} mode='aspectFit' src={svgUri} />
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
          showScale
          enableZoom
          enableScroll
          enableRotate
          polyline={polylines}
          markers={markers}
          onMarkerTap={handleMarkerTap}
          onRegionChange={handleRegionChange}
        />
      )}

      {/* 顶部同层浮层：状态条 + 筛选 + 搜索此区域 + Phase 2 临近提醒 + 通险色图例 */}
      <View className={styles.topHud}>
        <View className={styles.statusBar}>
          <View className={styles.statusLeft} onClick={handleLocateButton}>
            <View
              className={`${styles.gpsDot} ${
                locationState === 'locked'
                  ? styles.gpsDotActive
                  : locationState === 'denied'
                    ? styles.gpsDotWarn
                    : ''
              }`}
            />
            <Text className={styles.statusText}>{statusHeadline}</Text>
          </View>

          <View className={styles.filterGroup}>
            {(
              [
                { key: 'all', label: '全部' },
                { key: 'public', label: '实测' },
                { key: 'local', label: '我的' }
              ] as Array<{ key: SourceFilter; label: string }>
            ).map((tab) => {
              const active = sourceFilter === tab.key
              return (
                <View
                  key={tab.key}
                  className={`${styles.filterPill} ${active ? styles.filterPillActive : ''}`}
                  onClick={() => setSourceFilter(tab.key)}
                >
                  <Text
                    className={`${styles.filterPillText} ${
                      active ? styles.filterPillTextActive : ''
                    }`}
                  >
                    {tab.label}
                  </Text>
                </View>
              )
            })}
          </View>
        </View>

        {showSearchArea && (
          <View className={styles.searchAreaRow}>
            <View className={styles.searchAreaBtn} onClick={handleSearchCurrentArea}>
              <Text className={styles.searchAreaText}>搜索此区域报告</Text>
            </View>
          </View>
        )}

        {liveProximity && (
          <View className={`${styles.proximityBanner} ${styles[`prox_${liveProximity.tone}`]}`}>
            <Text className={styles.proximityHeadline}>{liveProximity.headline}</Text>
            {liveProximity.subline && (
              <Text className={styles.proximitySubline}>{liveProximity.subline}</Text>
            )}
          </View>
        )}

        <View className={styles.legendRow}>
          <View className={styles.legendPill}>
            {LEGEND_ITEMS.map((item) => (
              <View key={item.tone} className={styles.legendItem}>
                <View
                  className={styles.legendDot}
                  style={{ backgroundColor: RISK_TONE_HEX[item.tone] }}
                />
                <Text className={styles.legendText}>{item.label}</Text>
              </View>
            ))}
          </View>
        </View>
      </View>

      {/* 右侧浮动工具栈：卫星/标准切换、回我的定位、适配全线 */}
      <View className={styles.mapControls}>
        <View
          className={`${styles.ctrlBtn} ${isSatellite ? styles.ctrlBtnActive : ''}`}
          onClick={() => setIsSatellite((prev) => !prev)}
        >
          <Text className={`${styles.ctrlIcon} ${isSatellite ? styles.ctrlIconActive : ''}`}>
            {isSatellite ? '卫' : '图'}
          </Text>
          <Text className={`${styles.ctrlLabel} ${isSatellite ? styles.ctrlLabelActive : ''}`}>
            {isSatellite ? '卫星' : '标准'}
          </Text>
        </View>

        <View className={styles.ctrlBtn} onClick={handleLocateButton}>
          <Text className={styles.ctrlIcon}>◎</Text>
          <Text className={styles.ctrlLabel}>定位</Text>
        </View>

        {activeOverlay && (
          <View className={styles.ctrlBtn} onClick={() => frameOverlayOnMap(activeOverlay)}>
            <Text className={styles.ctrlIcon}>⤢</Text>
            <Text className={styles.ctrlLabel}>全线</Text>
          </View>
        )}
      </View>

      {/* 底部横向滑动报告卡片组 */}
      <View className={styles.bottomDeck}>
        {cards.length > 0 ? (
          <>
            <View className={styles.deckHeader}>
              <Text className={styles.deckHint}>
                {loadingOverlayId
                  ? '正在加载通险叠加层…'
                  : '左右滑动切换路线 · 地图实时叠加通险风险色'}
              </Text>
              <Text className={styles.deckCounter}>
                {selectedIndex + 1} / {cards.length}
              </Text>
            </View>

            <Swiper
              className={styles.cardSwiper}
              current={selectedIndex}
              previousMargin='24rpx'
              nextMargin='56rpx'
              duration={240}
              onChange={handleSwiperChange}
            >
              {cards.map((card, idx) => {
                const isActive = idx === selectedIndex
                const zones =
                  card.zoneColorBar ||
                  (card.mapOverlay?.zones || []).map((z) => ({
                    startKm: z.startKm,
                    endKm: z.endKm,
                    tone: z.tone
                  }))
                const totalSpan = Math.max(0.1, card.distanceKm || 1)
                const scoreLabel =
                  card.overallScore !== undefined
                    ? `${RISK_TONE_SHORT_LABEL[card.overallTone]} ${card.overallScore}`
                    : card.overallLevel

                return (
                  <SwiperItem key={card.reportId} className={styles.swiperItem}>
                    <View
                      className={`${styles.reportCard} ${isActive ? styles.reportCardActive : ''}`}
                      onClick={() => setSelectedReportId(card.reportId)}
                    >
                      <View
                        className={`${styles.cardAccentBar} ${styles[`accent_${card.overallTone}`]}`}
                      />

                      <View>
                        <View className={styles.cardTopRow}>
                          <View className={styles.cardTitleWrap}>
                            <Text
                              className={`${styles.sourceTag} ${
                                card.source === 'local'
                                  ? styles.sourceTagLocal
                                  : styles.sourceTagPublic
                              }`}
                            >
                              {card.source === 'local' ? '我的' : '实测'}
                            </Text>
                            <Text className={styles.cardRouteName}>{card.routeName}</Text>
                          </View>

                          <View className={`${styles.riskPill} ${styles[`pill_${card.overallTone}`]}`}>
                            <Text
                              className={`${styles.riskPillText} ${
                                styles[`text_${card.overallTone}`]
                              }`}
                            >
                              {scoreLabel}
                            </Text>
                          </View>
                        </View>

                        <View className={styles.cardMetaRow}>
                          {card.distanceToTrackKm !== undefined &&
                            card.distanceToTrackKm !== null && (
                              <Text className={styles.cardMetaDist}>
                                距轨迹 {formatDistanceShort(card.distanceToTrackKm)}
                              </Text>
                            )}
                          <Text className={styles.cardMetaItem}>
                            {card.distanceKm.toFixed(1)} km
                          </Text>
                          {card.ascentM !== undefined && (
                            <Text className={styles.cardMetaItem}>
                              ↑{Math.round(card.ascentM)} m
                            </Text>
                          )}
                        </View>

                        <Text className={styles.cardSummary}>
                          {card.topHazardSummary || '已叠加全段通险风险颜色'}
                        </Text>
                      </View>

                      <View className={styles.cardFooter}>
                        <View className={styles.ribbonWrap}>
                          <View className={styles.riskRibbon}>
                            {zones.length > 0 ? (
                              zones.map((z, zIdx) => {
                                const span = Math.max(0.1, (z.endKm ?? 0) - (z.startKm ?? 0))
                                return (
                                  <View
                                    key={`${card.reportId}-z-${zIdx}`}
                                    className={styles.ribbonSeg}
                                    style={{
                                      flexGrow: Math.max(1, Math.round((span / totalSpan) * 100)),
                                      backgroundColor:
                                        RISK_TONE_HEX[z.tone] || RISK_TONE_HEX.unknown
                                    }}
                                  />
                                )
                              })
                            ) : (
                              <View
                                className={styles.ribbonSeg}
                                style={{
                                  flexGrow: 1,
                                  backgroundColor:
                                    RISK_TONE_HEX[card.overallTone] || RISK_TONE_HEX.unknown
                                }}
                              />
                            )}
                          </View>
                          <Text className={styles.ribbonCaption}>
                            {zones.length > 0 ? `全程 ${zones.length} 个风险区间` : '通险区间概览'}
                          </Text>
                        </View>

                        <View
                          className={styles.detailBtn}
                          onClick={(ev) => handleOpenFullReport(card, ev)}
                        >
                          <Text className={styles.detailBtnText}>
                            {openingReportId === card.reportId ? '打开中…' : '完整报告 ›'}
                          </Text>
                        </View>
                      </View>
                    </View>
                  </SwiperItem>
                )
              })}
            </Swiper>
          </>
        ) : (
          <View className={styles.emptyCard}>
            <View className={styles.emptyCopy}>
              <Text className={styles.emptyTitle}>
                {sourceFilter === 'local' ? '还没有本地分析记录' : '当前区域暂无报告'}
              </Text>
              <Text className={styles.emptyDesc}>
                {sourceFilter === 'local'
                  ? '去「评估」页上传一条 GPX/KML 后会自动出现在这里'
                  : '可切换「全部」查看附近实测路线，或拖动地图重新检索'}
              </Text>
            </View>
            <Text
              className={styles.emptyAction}
              onClick={() => {
                if (sourceFilter === 'local') {
                  Taro.switchTab({ url: '/pages/index/index' })
                } else {
                  setSourceFilter('all')
                  setActiveBbox(null)
                }
              }}
            >
              {sourceFilter === 'local' ? '去上传' : '看全部'}
            </Text>
          </View>
        )}
      </View>
    </View>
  )
}

export default LiveRiskMapPage
