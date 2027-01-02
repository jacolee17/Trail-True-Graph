import React from 'react'
import { Text, View } from '@tarojs/components'
import { useTolerantTap } from '@/hooks/useTolerantTap'
import styles from './index.module.scss'

interface PhoneUploadNoticeModalProps {
  visible: boolean
  onClose: () => void
  onPickWechat?: () => void
}

const IMPORT_STEPS = [
  {
    num: '1',
    title: '导出轨迹文件',
    desc: '在两步路、六只脚或佳明、高驰、Strava 等 App 的路线页，导出或分享 .gpx / .kml 文件。'
  },
  {
    num: '2',
    title: '转发到微信',
    desc: '将轨迹文件发送给微信「文件传输助手」或任意聊天窗口。'
  },
  {
    num: '3',
    title: '一键导入分析',
    desc: '在聊天里直接点开文件选「用有路么分析」，或点下方按钮从微信聊天记录选取。'
  }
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
        <View className={styles.header}>
          <View className={styles.headerCopy}>
            <Text className={styles.title}>如何从手表 / 其他 App 导入</Text>
            <Text className={styles.subtitle}>支持 .gpx 与 .kml 格式轨迹文件</Text>
          </View>
          <View
            className={`${styles.closeBtn} ${
              pressedKey === 'close' ? styles.closeBtnPressed : ''
            }`}
            hoverClass={styles.closeBtnPressed}
            hoverStartTime={0}
            hoverStayTime={40}
            {...closeHandlers}
          >
            <Text className={styles.closeBtnText}>×</Text>
          </View>
        </View>

        <View className={styles.steps}>
          {IMPORT_STEPS.map((step) => (
            <View key={step.num} className={styles.stepItem}>
              <View className={styles.stepBadge}>
                <Text className={styles.stepBadgeText}>{step.num}</Text>
              </View>
              <View className={styles.stepBody}>
                <Text className={styles.stepTitle}>{step.title}</Text>
                <Text className={styles.stepDesc}>{step.desc}</Text>
              </View>
            </View>
          ))}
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
