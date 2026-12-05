import React, { useRef } from 'react'
import { View } from '@tarojs/components'
import Taro, { useDidShow } from '@tarojs/taro'
import styles from './index.module.scss'

const ExamplesPage: React.FC = () => {
  const redirectingRef = useRef(false)

  useDidShow(() => {
    if (redirectingRef.current) return
    redirectingRef.current = true

    try {
      const call = Taro.switchTab({
        url: '/pages/index/index',
        fail: () => {},
        complete: () => {
          redirectingRef.current = false
          setTimeout(() => {
            Taro.showToast({
              title: '功能暂未上线',
              icon: 'none',
              duration: 2000
            })
          }, 60)
        }
      })
      if (call && typeof (call as Promise<unknown>).catch === 'function') {
        ;(call as Promise<unknown>).catch(() => {})
      }
    } catch {
      redirectingRef.current = false
      Taro.showToast({
        title: '功能暂未上线',
        icon: 'none',
        duration: 2000
      })
    }
  })

  return <View className={styles.page} />
}

export default ExamplesPage
