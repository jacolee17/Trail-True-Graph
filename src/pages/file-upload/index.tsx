import React from 'react'
import { Text, View, WebView } from '@tarojs/components'
import { getOpenGeoApiBase } from '@/services/openGeoApi'

const FileUploadPage: React.FC = () => {
  const apiBase = getOpenGeoApiBase()

  if (!apiBase) {
    return (
      <View style={{ padding: '48rpx 32rpx', color: '#2b3a34', fontSize: '28rpx' }}>
        <Text>尚未配置后端 HTTPS 地址（TARO_APP_API_BASE），暂无法拉起系统文件选择器。</Text>
      </View>
    )
  }

  return <WebView src={`${apiBase}/miniapp-upload`} />
}

export default FileUploadPage
