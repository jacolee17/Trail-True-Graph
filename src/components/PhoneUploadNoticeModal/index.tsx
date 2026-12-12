import React from 'react'
import { Text, View } from '@tarojs/components'
import styles from './index.module.scss'

interface PhoneUploadNoticeModalProps {
  visible: boolean
  onClose: () => void
}

const PhoneUploadNoticeModal: React.FC<PhoneUploadNoticeModalProps> = ({
  visible,
  onClose
}) => {
  if (!visible) return null

  return (
    <View className={styles.overlay} catchMove>
      <View className={styles.scrim} onClick={onClose} />
      <View className={styles.dialog} onClick={(e) => e.stopPropagation()}>
        <Text className={styles.title}>从手机上传</Text>
        <Text className={styles.message}>
          努力支持中，也可在微信聊天里选择使用本小程序打开轨迹
        </Text>
        <View
          className={styles.confirmBtn}
          hoverClass={styles.confirmBtnPressed}
          hoverStartTime={0}
          hoverStayTime={40}
          onClick={onClose}
        >
          <Text className={styles.confirmText}>我知道了</Text>
        </View>
      </View>
    </View>
  )
}

export default PhoneUploadNoticeModal
