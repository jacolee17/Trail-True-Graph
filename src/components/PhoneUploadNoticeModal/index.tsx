import React from 'react'
import { Text, View } from '@tarojs/components'
import { useTolerantTap } from '@/hooks/useTolerantTap'
import styles from './index.module.scss'

interface PhoneUploadNoticeModalProps {
  visible: boolean
  onClose: () => void
}

const PhoneUploadNoticeModal: React.FC<PhoneUploadNoticeModalProps> = ({
  visible,
  onClose
}) => {
  const { pressedKey, bindTap } = useTolerantTap<'confirm'>({ slopPx: 22 })

  if (!visible) return null

  const confirmHandlers = bindTap('confirm', onClose, { stopPropagation: true })

  return (
    <View className={styles.overlay} catchMove>
      <View className={styles.scrim} onClick={onClose} />
      <View className={styles.dialog} onClick={(e) => e.stopPropagation()}>
        <Text className={styles.title}>努力支持中</Text>
        <Text className={styles.message}>
          可在微信聊天里，选择使用本小程序打开轨迹
        </Text>
        <View
          className={`${styles.confirmBtn} ${
            pressedKey === 'confirm' ? styles.confirmBtnPressed : ''
          }`}
          hoverClass={styles.confirmBtnPressed}
          hoverStartTime={0}
          hoverStayTime={40}
          {...confirmHandlers}
        >
          <Text className={styles.confirmText}>我知道了</Text>
        </View>
      </View>
    </View>
  )
}

export default PhoneUploadNoticeModal
