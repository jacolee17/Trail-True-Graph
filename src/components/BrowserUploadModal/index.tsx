import React, { useCallback, useEffect, useRef, useState } from 'react'
import { Text, View } from '@tarojs/components'
import Taro from '@tarojs/taro'
import {
  cancelBrowserUploadSession,
  createBrowserUploadSession,
  fetchBrowserUploadSession,
  type BrowserUploadSession
} from '@/services/openGeoApi'
import styles from './index.module.scss'

interface BrowserUploadModalProps {
  visible: boolean
  resumeTick: number
  onCancel: () => void
  onFallbackWechat: () => void
  onUploadReceived: (jobId: string, fileName?: string) => void
}

const POLL_INTERVAL_MS = 2000

const formatMMSS = (seconds: number): string => {
  const clamped = Math.max(0, Math.floor(seconds))
  const mins = Math.floor(clamped / 60)
  const secs = clamped % 60
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`
}

const formatDisplayUrl = (url: string): string => url.replace(/^https?:\/\//i, '')

const BrowserUploadModal: React.FC<BrowserUploadModalProps> = ({
  visible,
  resumeTick,
  onCancel,
  onFallbackWechat,
  onUploadReceived
}) => {
  const [phase, setPhase] = useState<'loading' | 'waiting' | 'expired' | 'error'>('loading')
  const [session, setSession] = useState<BrowserUploadSession | null>(null)
  const [remainingSec, setRemainingSec] = useState(0)
  const [copied, setCopied] = useState(false)
  const [errorMsg, setErrorMsg] = useState('')
  const [sessionNonce, setSessionNonce] = useState(0)

  const sessionRef = useRef<BrowserUploadSession | null>(null)
  const cancelledRef = useRef(false)
  const deliveredRef = useRef(false)
  const pollingInFlightRef = useRef(false)
  const onUploadReceivedRef = useRef(onUploadReceived)
  onUploadReceivedRef.current = onUploadReceived

  const copyUploadUrl = useCallback(async (url: string, silentToast = false) => {
    if (!url) return
    try {
      await Taro.setClipboardData({ data: url })
      setCopied(true)
      if (!silentToast) {
        Taro.showToast({
          title: '链接已复制，请到浏览器粘贴打开',
          icon: 'none',
          duration: 2200
        })
      }
    } catch {
      setCopied(false)
    }
  }, [])

  const pollOnce = useCallback(async () => {
    const active = sessionRef.current
    if (!active || !active.token || cancelledRef.current || deliveredRef.current) return
    if (pollingInFlightRef.current) return
    pollingInFlightRef.current = true
    try {
      const latest = await fetchBrowserUploadSession(active.token)
      if (cancelledRef.current || deliveredRef.current) return
      if (sessionRef.current?.token !== active.token) return

      if (latest.status === 'uploaded' && latest.jobId) {
        deliveredRef.current = true
        sessionRef.current = latest
        setSession(latest)
        onUploadReceivedRef.current(latest.jobId, latest.fileName || undefined)
        return
      }
      if (latest.status === 'expired' || latest.status === 'cancelled') {
        sessionRef.current = latest
        setSession(latest)
        setRemainingSec(0)
        setPhase('expired')
        return
      }
      if (typeof latest.expiresIn === 'number' && latest.expiresIn >= 0) {
        setRemainingSec(latest.expiresIn)
      }
    } catch {
      // 网络短暂波动时静默等待下次轮询
    } finally {
      pollingInFlightRef.current = false
    }
  }, [])

  useEffect(() => {
    if (!visible) {
      cancelledRef.current = true
      sessionRef.current = null
      setSession(null)
      setCopied(false)
      setErrorMsg('')
      return
    }

    cancelledRef.current = false
    deliveredRef.current = false
    pollingInFlightRef.current = false
    setPhase('loading')
    setSession(null)
    setCopied(false)
    setErrorMsg('')

    let pollTimer: ReturnType<typeof setInterval> | null = null
    let countdownTimer: ReturnType<typeof setInterval> | null = null
    let appShowHandler: (() => void) | null = null

    const stopTimers = () => {
      if (pollTimer !== null) {
        clearInterval(pollTimer)
        pollTimer = null
      }
      if (countdownTimer !== null) {
        clearInterval(countdownTimer)
        countdownTimer = null
      }
      if (appShowHandler && typeof Taro.offAppShow === 'function') {
        try {
          Taro.offAppShow(appShowHandler)
        } catch {
          // ignore
        }
        appShowHandler = null
      }
    }

    const bootstrap = async () => {
      try {
        const created = await createBrowserUploadSession()
        if (cancelledRef.current) {
          cancelBrowserUploadSession(created.token)
          return
        }
        sessionRef.current = created
        setSession(created)
        setRemainingSec(created.expiresIn || 900)
        setPhase('waiting')
        copyUploadUrl(created.uploadUrl, true)

        countdownTimer = setInterval(() => {
          setRemainingSec((prev) => {
            if (prev <= 1) {
              setPhase((cur) => (cur === 'waiting' ? 'expired' : cur))
              return 0
            }
            return prev - 1
          })
        }, 1000)

        pollTimer = setInterval(() => {
          pollOnce()
        }, POLL_INTERVAL_MS)

        if (typeof Taro.onAppShow === 'function') {
          appShowHandler = () => {
            pollOnce()
          }
          try {
            Taro.onAppShow(appShowHandler)
          } catch {
            appShowHandler = null
          }
        }
      } catch (err) {
        if (cancelledRef.current) return
        const raw =
          err instanceof Error
            ? err.message
            : typeof err === 'object' && err !== null && 'errMsg' in err
              ? String((err as { errMsg?: string }).errMsg || '')
              : ''
        let friendly = raw || '生成临时上传链接失败，请检查网络后重试'
        if (/url not in domain list|not in domain/i.test(raw)) {
          friendly =
            '微信拦截了测试地址：请先点右上角「···」→「打开调试」（看到绿色 vConsole 后）再点重新生成。'
        } else if (/timeout|timed out/i.test(raw)) {
          friendly =
            '连接服务器超时：请确认腾讯云防火墙已放行 TCP 4180，且 server.env 已配置 TRAIL_BIND_HOST=0.0.0.0。'
        } else if (/refused|failed to connect|errno|request:fail/i.test(raw)) {
          friendly = `无法连接后端（${raw}）：请确认服务器已放行端口且后端容器正在运行。`
        }
        setErrorMsg(friendly)
        setPhase('error')
      }
    }

    bootstrap()

    return () => {
      cancelledRef.current = true
      stopTimers()
    }
  }, [visible, sessionNonce, copyUploadUrl, pollOnce])

  useEffect(() => {
    if (!visible || phase !== 'waiting' || resumeTick <= 0) return
    pollOnce()
  }, [visible, phase, resumeTick, pollOnce])

  const cancelActiveSessionIfWaiting = () => {
    const active = sessionRef.current
    if (active?.token && active.status === 'waiting' && !deliveredRef.current) {
      cancelBrowserUploadSession(active.token)
    }
  }

  const handleClose = () => {
    cancelledRef.current = true
    cancelActiveSessionIfWaiting()
    onCancel()
  }

  const handleFallback = () => {
    cancelledRef.current = true
    cancelActiveSessionIfWaiting()
    onFallbackWechat()
  }

  const handleRegenerate = () => {
    cancelActiveSessionIfWaiting()
    setSessionNonce((prev) => prev + 1)
  }

  if (!visible) return null

  return (
    <View className={styles.overlay} catchMove>
      <View className={styles.scrim} onClick={handleClose} />
      <View className={styles.dialog}>
        <View className={styles.header}>
          <Text className={styles.title}>浏览器临时上传</Text>
          {phase === 'waiting' && (
            <View className={styles.statusPill}>
              <View className={styles.liveDot} />
              <Text className={styles.statusPillText}>等待上传 · {formatMMSS(remainingSec)}</Text>
            </View>
          )}
          {(phase === 'expired' || phase === 'error') && (
            <View className={`${styles.statusPill} ${styles.statusPillError}`}>
              <View className={`${styles.liveDot} ${styles.liveDotError}`} />
              <Text className={`${styles.statusPillText} ${styles.statusPillTextError}`}>
                {phase === 'expired' ? '链接已过期' : '生成失败'}
              </Text>
            </View>
          )}
        </View>

        {phase === 'loading' && (
          <View className={styles.loadingBlock}>
            <View className={styles.spinner} />
            <Text className={styles.loadingText}>正在生成单次临时上传链接...</Text>
          </View>
        )}

        {phase === 'waiting' && session && (
          <View>
            <View className={styles.steps}>
              <View className={styles.stepRow}>
                <View className={styles.stepBadge}>
                  <Text className={styles.stepBadgeText}>1</Text>
                </View>
                <Text className={styles.stepText}>打开手机浏览器（Safari / Chrome）</Text>
              </View>
              <View className={styles.stepRow}>
                <View className={styles.stepBadge}>
                  <Text className={styles.stepBadgeText}>2</Text>
                </View>
                <Text className={styles.stepText}>粘贴下方临时链接并选取 .gpx / .kml 文件</Text>
              </View>
              <View className={styles.stepRow}>
                <View className={styles.stepBadge}>
                  <Text className={styles.stepBadgeText}>3</Text>
                </View>
                <Text className={styles.stepText}>上传后切回微信，小程序将自动开始分析</Text>
              </View>
            </View>

            <View
              className={styles.linkBox}
              hoverClass={styles.linkBoxPressed}
              hoverStartTime={0}
              hoverStayTime={60}
              onClick={() => copyUploadUrl(session.uploadUrl)}
            >
              <Text className={styles.linkText}>{formatDisplayUrl(session.uploadUrl)}</Text>
              <View className={styles.linkTag}>
                <Text className={styles.linkTagText}>{copied ? '已复制' : '复制'}</Text>
              </View>
            </View>

            <View
              className={styles.primaryBtn}
              hoverClass={styles.btnPressed}
              hoverStartTime={0}
              hoverStayTime={50}
              onClick={() => copyUploadUrl(session.uploadUrl)}
            >
              <Text className={styles.primaryBtnText}>
                {copied ? '再次复制临时链接' : '复制临时上传链接'}
              </Text>
            </View>

            <View className={styles.footerRow}>
              <View className={styles.footerAction} onClick={handleFallback}>
                <Text className={styles.footerActionPrimary}>改从微信聊天选取</Text>
              </View>
              <View className={styles.footerAction} onClick={handleClose}>
                <Text className={styles.footerActionMuted}>取消</Text>
              </View>
            </View>
          </View>
        )}

        {(phase === 'expired' || phase === 'error') && (
          <View>
            <View className={styles.errorBlock}>
              <Text className={styles.errorDesc}>
                {phase === 'expired'
                  ? '临时上传链接已超过 15 分钟有效期，可重新生成新链接继续从手机上传。'
                  : errorMsg || '暂时无法连接后端生成临时链接，请检查网络或改从微信聊天选取。'}
              </Text>
            </View>

            <View
              className={styles.primaryBtn}
              hoverClass={styles.btnPressed}
              hoverStartTime={0}
              hoverStayTime={50}
              onClick={handleRegenerate}
            >
              <Text className={styles.primaryBtnText}>重新生成链接</Text>
            </View>

            <View className={styles.footerRow}>
              <View className={styles.footerAction} onClick={handleFallback}>
                <Text className={styles.footerActionPrimary}>改从微信聊天选取</Text>
              </View>
              <View className={styles.footerAction} onClick={handleClose}>
                <Text className={styles.footerActionMuted}>取消</Text>
              </View>
            </View>
          </View>
        )}
      </View>
    </View>
  )
}

export default BrowserUploadModal
