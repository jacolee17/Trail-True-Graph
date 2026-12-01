import Taro from '@tarojs/taro'
import type { ParsedRoute } from '@/types/route'
import { parseRouteXml } from '@/utils/routeParser'

export interface ImportedRouteFile {
  name: string
  route: ParsedRoute
}

export type RouteImportSource = 'wechat' | 'file'

let pendingRawRouteContent = ''
let pendingImportedRoute: ImportedRouteFile | null = null

export const getPendingRawRouteContent = (): string => pendingRawRouteContent

export const setPendingImportedRoute = (imported: ImportedRouteFile | null): void => {
  pendingImportedRoute = imported
}

export const getPendingImportedRoute = (): ImportedRouteFile | null => pendingImportedRoute

export const clearPendingRawRouteContent = (): void => {
  pendingRawRouteContent = ''
}

export const clearPendingImportedRoute = (): void => {
  pendingImportedRoute = null
  pendingRawRouteContent = ''
}

const chooseRouteInH5 = (): Promise<ImportedRouteFile> =>
  new Promise((resolve, reject) => {
    if (typeof document === 'undefined') {
      reject(new Error('当前环境不支持文件选择'))
      return
    }
    const input = document.createElement('input')
    input.type = 'file'
    input.accept = '.gpx,.kml,application/gpx+xml,application/vnd.google-earth.kml+xml'
    input.onchange = () => {
      const file = input.files?.[0]
      if (!file) {
        reject(new Error('未选择路线文件'))
        return
      }
      const reader = new FileReader()
      reader.onload = () => {
        try {
          const content = String(reader.result || '')
          pendingRawRouteContent = content
          const imported: ImportedRouteFile = {
            name: file.name,
            route: parseRouteXml(content, file.name)
          }
          pendingImportedRoute = imported
          resolve(imported)
        } catch (err) {
          reject(err instanceof Error ? err : new Error('路线文件解析失败'))
        }
      }
      reader.onerror = () => reject(new Error('路线文件读取失败'))
      reader.readAsText(file, 'utf-8')
    }
    input.click()
  })

interface MiniappWxGlobal {
  miniapp?: {
    chooseFile?: (opts: {
      count?: number
      extension?: string[]
      success?: (res: { tempFiles?: Array<{ path: string; name?: string; size?: number }> }) => void
      fail?: (err: { errMsg?: string }) => void
    }) => void
  }
}

const getMiniappWx = (): MiniappWxGlobal | undefined =>
  (globalThis as { wx?: MiniappWxGlobal }).wx

const hasNativeMiniappFilePicker = (): boolean =>
  typeof getMiniappWx()?.miniapp?.chooseFile === 'function'

export const canPickLocalOsFileNatively = (): boolean =>
  process.env.TARO_ENV === 'h5' || hasNativeMiniappFilePicker()

const chooseLocalFileViaMiniappApi = (): Promise<ImportedRouteFile> =>
  new Promise((resolve, reject) => {
    const wxObj = getMiniappWx()
    if (!wxObj?.miniapp?.chooseFile) {
      reject(new Error('当前微信环境不支持直接调用系统文件选择器'))
      return
    }
    wxObj.miniapp.chooseFile({
      count: 1,
      extension: ['gpx', 'kml'],
      success: (res) => {
        try {
          const file = res.tempFiles?.[0]
          if (!file?.path) {
            reject(new Error('未选择路线文件'))
            return
          }
          const name = file.name || file.path.split('/').pop() || 'route.gpx'
          const content = Taro.getFileSystemManager().readFileSync(file.path, 'utf8') as string
          pendingRawRouteContent = content
          const imported: ImportedRouteFile = {
            name,
            route: parseRouteXml(content, name)
          }
          pendingImportedRoute = imported
          resolve(imported)
        } catch (err) {
          reject(err instanceof Error ? err : new Error('路线文件解析失败'))
        }
      },
      fail: (err) => {
        reject(new Error(err?.errMsg || '已取消选择文件'))
      }
    })
  })

export const chooseAndParseRoute = async (
  source: RouteImportSource = 'wechat'
): Promise<ImportedRouteFile> => {
  if (process.env.TARO_ENV === 'h5') {
    return chooseRouteInH5()
  }

  if (source === 'file' && hasNativeMiniappFilePicker()) {
    return chooseLocalFileViaMiniappApi()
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
    const imported: ImportedRouteFile = {
      name: file.name,
      route: parseRouteXml(content, file.name)
    }
    pendingImportedRoute = imported
    return imported
  } catch (error) {
    console.error('[RouteImport] import failed', { error })
    if (error instanceof Error) throw error
    throw new Error('路线文件读取失败')
  }
}
