import React from 'react'
import { Image, Text, View } from '@tarojs/components'
import app2buluIcon from '@/assets/apps/2bulu.png'
import appCorosIcon from '@/assets/apps/coros.png'
import appFooooootIcon from '@/assets/apps/foooooot.png'
import appGarminIcon from '@/assets/apps/garmin.png'
import appStravaIcon from '@/assets/apps/strava.png'
import { useTolerantTap } from '@/hooks/useTolerantTap'
import styles from './index.module.scss'

interface PhoneUploadNoticeModalProps {
  visible: boolean
  onClose: () => void
  onPickWechat?: () => void
}

const CLOSE_ICON_URI =
  'data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCIgZmlsbD0ibm9uZSIgc3Ryb2tlPSIjNmQ3Yjc0IiBzdHJva2Utd2lkdGg9IjIuMSIgc3Ryb2tlLWxpbmVjYXA9InJvdW5kIiBzdHJva2UtbGluZWpvaW49InJvdW5kIj48cGF0aCBkPSJNMTcuNSA2LjVMNi41IDE3LjVNNi41IDYuNWwxMSAxMSIvPjwvc3ZnPg=='

const SUPPORTED_APP_ICONS = [
  { id: '2bulu', src: app2buluIcon },
  { id: 'coros', src: appCorosIcon },
  { id: 'garmin', src: appGarminIcon },
  { id: 'foooooot', src: appFooooootIcon },
  { id: 'strava', src: appStravaIcon }
] as const

const PhoneUploadNoticeModal: React.FC<PhoneUploadNoticeModalProps> = ({
  visible,
  onClose,
  onPickWechat
}) => {
  const { pressedKey, bindTap } = useTolerantTap<'confirm' | 'close'>({ slopPx: 22 })

  if (!visible) return null

  const confirmAction = onPickWechat || onClose
  const confirmHandlers = bindTap('confirm', confirmAction, { stopPropagation: true })
  const closeHandlers = bindTap('close', onClose, { stopPropagation: true })

  return (
    <View className={styles.overlay} catchMove>
      <View className={styles.scrim} onClick={onClose} />
      <View className={styles.dialog} onClick={(e) => e.stopPropagation()}>
        <View
          className={`${styles.closeBtn} ${
            pressedKey === 'close' ? styles.closeBtnPressed : ''
          }`}
          hoverClass={styles.closeBtnPressed}
          hoverStartTime={0}
          hoverStayTime={40}
          {...closeHandlers}
        >
          <Image className={styles.closeBtnIcon} src={CLOSE_ICON_URI} mode='aspectFit' />
        </View>

        <View className={styles.steps}>
          <View className={styles.stepItem}>
            <View className={styles.stepRail}>
              <View className={styles.stepBadge}>
                <Text className={styles.stepBadgeText}>1</Text>
              </View>
              <View className={styles.stepLine} />
            </View>
            <View className={styles.stepBody}>
              <Text className={`${styles.stepTitle} ${styles.stepTitleFirst}`}>导出轨迹文件</Text>
              <Text className={styles.stepDesc}>
                在两步路、高驰、佳明、六只脚、Strava 等路线页，导出或分享轨迹文件。
              </Text>
              <View className={styles.stepMetaRow}>
                <View className={styles.appIconStack}>
                  {SUPPORTED_APP_ICONS.map((app, idx) => (
                    <View
                      key={app.id}
                      className={`${styles.appIconItem} ${
                        idx === 0 ? styles.appIconItemFirst : ''
                      }`}
                      style={{ zIndex: SUPPORTED_APP_ICONS.length - idx }}
                    >
                      <Image className={styles.appIconImg} src={app.src} mode='aspectFill' />
                    </View>
                  ))}
                </View>
                <View className={styles.formatPill}>
                  <Text className={styles.formatPillText}>.gpx / .kml</Text>
                </View>
              </View>
            </View>
          </View>

          <View className={styles.stepItem}>
            <View className={styles.stepRail}>
              <View className={styles.stepBadge}>
                <Text className={styles.stepBadgeText}>2</Text>
              </View>
              <View className={styles.stepLine} />
            </View>
            <View className={styles.stepBody}>
              <Text className={styles.stepTitle}>转发到微信</Text>
              <View className={styles.stepDesc}>
                <Text>将文件发给微信</Text>
                <Text className={styles.stepHighlight}>「文件传输助手」</Text>
                <Text>或任意聊天窗口。</Text>
              </View>
            </View>
          </View>

          <View className={styles.stepItem}>
            <View className={styles.stepRail}>
              <View className={styles.stepBadge}>
                <Text className={styles.stepBadgeText}>3</Text>
              </View>
            </View>
            <View className={`${styles.stepBody} ${styles.stepBodyLast}`}>
              <Text className={styles.stepTitle}>一键导入分析</Text>
              <View className={styles.stepDesc}>
                <Text>在聊天中点开文件选</Text>
                <Text className={styles.stepHighlight}>「用有路么分析」</Text>
                <Text>，或点下方按钮直接从聊天记录选取。</Text>
              </View>
            </View>
          </View>
        </View>

        <View
          className={`${styles.confirmBtn} ${
            pressedKey === 'confirm' ? styles.confirmBtnPressed : ''
          }`}
          hoverClass={styles.confirmBtnPressed}
          hoverStartTime={0}
          hoverStayTime={40}
          {...confirmHandlers}
        >
          <Text className={styles.confirmText}>
            {onPickWechat ? '已发到微信，立即选取' : '我知道了'}
          </Text>
        </View>
      </View>
    </View>
  )
}

export default PhoneUploadNoticeModal
