import Taro from '@tarojs/taro'
import type { ParsedRoute } from '@/types/route'
import { parseRouteXml } from '@/utils/routeParser'

export interface ImportedRouteFile {
  name: string
  route: ParsedRoute
}

let pendingRawRouteContent = ''

export const getPendingRawRouteContent = (): string => pendingRawRouteContent

export const clearPendingRawRouteContent = (): void => {
  pendingRawRouteContent = ''
}

export const chooseAndParseRoute = async (): Promise<ImportedRouteFile> => {
  if (process.env.TARO_ENV === 'h5') {
    throw new Error('Web 预览暂不支持本地文件读取，请使用“查看示例报告”体验完整流程')
  }

  try {
    const result = await Taro.chooseMessageFile({
      count: 1,
      type: 'file',
      extension: ['gpx', 'kml']
    })
    const file = result.tempFiles[0]
    if (!file) throw new Error('未选择路线文件')
    const content = Taro.getFileSystemManager().readFileSync(file.path, 'utf8') as string
    pendingRawRouteContent = content
    console.info('[RouteImport] file selected', { name: file.name, size: file.size })
    return {
      name: file.name,
      route: parseRouteXml(content, file.name)
    }
  } catch (error) {
    console.error('[RouteImport] import failed', { error })
    if (error instanceof Error) throw error
    throw new Error('路线文件读取失败')
  }
}
