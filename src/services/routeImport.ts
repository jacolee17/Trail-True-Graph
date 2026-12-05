import Taro from '@tarojs/taro'
import type { CompactRoutePayload, ParsedRoute } from '@/types/route'
import {
  cleanAndParseRouteXml,
  MAX_RAW_ROUTE_FILE_BYTES,
  RouteStreamCleaner,
  STREAM_CHUNK_BYTES,
  Utf8ChunkDecoder
} from '@/utils/routeParser'

export interface ImportedRouteFile {
  name: string
  route: ParsedRoute
  compactRoute: CompactRoutePayload
  originalSizeBytes: number
  cleanedSizeBytes: number
}

export type RouteImportSource = 'wechat' | 'file'

// Module-level pending state (never written to 1 MB-capped Taro Storage).
let pendingRawRouteContent = ''
let pendingImportedRoute: ImportedRouteFile | null = null
let memoryWarningBound = false

const bindMemoryWarningGuard = (): void => {
  if (memoryWarningBound) return
  memoryWarningBound = true
  try {
    if (typeof Taro.onMemoryWarning === 'function') {
      Taro.onMemoryWarning((res) => {
        console.warn('[RouteImport] system memory warning, releasing raw buffer', res)
        pendingRawRouteContent = ''
      })
    }
  } catch {
    // ignore in H5 or unsupported runtimes
  }
}

export const getPendingRawRouteContent = (): string => pendingRawRouteContent

export const setPendingImportedRoute = (imported: ImportedRouteFile | null): void => {
  pendingImportedRoute = imported
}

export const getPendingImportedRoute = (): ImportedRouteFile | null => pendingImportedRoute

export const getPendingCompactRoute = (): CompactRoutePayload | null =>
  pendingImportedRoute?.compactRoute || null

export const clearPendingRawRouteContent = (): void => {
  pendingRawRouteContent = ''
}

export const clearPendingImportedRoute = (): void => {
  pendingImportedRoute = null
  pendingRawRouteContent = ''
}

const yieldFrame = (): Promise<void> =>
  new Promise((resolve) => {
    setTimeout(resolve, 0)
  })

const validateSelectedRouteFile = (fileName: string, fileSize?: number): void => {
  const lowerName = (fileName || '').toLowerCase()
  if (!lowerName.endsWith('.gpx') && !lowerName.endsWith('.kml')) {
    throw new Error('请选择 GPX 或 KML 路线文件')
  }
  if (typeof fileSize === 'number') {
    if (fileSize <= 0) {
      throw new Error('路线文件为空')
    }
    if (fileSize > MAX_RAW_ROUTE_FILE_BYTES) {
      throw new Error('文件超过 50 MB，请拆分单条路线后上传')
    }
  }
}

/**
 * Reads a WeChat local temp file in 256 KB binary chunks and streams them into
 * the zero-DOM lossless RouteStreamCleaner, keeping peak JS heap low (< 10 MB)
 * even for 15-50 MB watch recordings.
 */
const streamCleanLocalFile = async (
  filePath: string,
  fileName: string,
  declaredSize?: number,
  onProgress?: (ratio: number) => void
): Promise<ImportedRouteFile> => {
  const fs = Taro.getFileSystemManager()
  let fileSize = declaredSize && declaredSize > 0 ? declaredSize : 0

  if (!fileSize && typeof fs.statSync === 'function') {
    try {
      const stat = fs.statSync(filePath, false) as { size?: number }
      if (stat && typeof stat.size === 'number') {
        fileSize = stat.size
      }
    } catch {
      // Fallback below
    }
  }

  validateSelectedRouteFile(fileName, fileSize || undefined)

  if (fileSize > 0) {
    const decoder = new Utf8ChunkDecoder()
    const cleaner = new RouteStreamCleaner(fileName, fileSize)
    let offset = 0
    let chunkIndex = 0
    let streamedOk = true

    while (offset < fileSize) {
      const readLength = Math.min(STREAM_CHUNK_BYTES, fileSize - offset)
      let rawChunk: string | ArrayBuffer
      try {
        rawChunk = fs.readFileSync(filePath, undefined, offset, readLength) as ArrayBuffer
      } catch (chunkErr) {
        if (offset === 0) {
          streamedOk = false
          console.warn(
            '[RouteImport] positional readFileSync unavailable, falling back to full-text read',
            chunkErr
          )
          break
        }
        throw chunkErr
      }

      if (rawChunk instanceof ArrayBuffer) {
        const textChunk = decoder.decode(new Uint8Array(rawChunk), false)
        cleaner.feed(textChunk)
      } else if (typeof rawChunk === 'string') {
        cleaner.feed(rawChunk)
      } else {
        throw new Error('无法读取轨迹文件数据块')
      }

      offset += readLength
      chunkIndex += 1
      if (onProgress) {
        onProgress(Math.min(0.95, offset / fileSize))
      }
      if (chunkIndex % 4 === 0 && offset < fileSize) {
        await yieldFrame()
      }
    }

    if (streamedOk) {
      const trailing = decoder.decode(new Uint8Array(0), true)
      if (trailing) cleaner.feed(trailing)
      const cleaned = cleaner.finish()
      if (onProgress) onProgress(1)
      return {
        name: fileName,
        route: cleaned.route,
        compactRoute: cleaned.compactRoute,
        originalSizeBytes: fileSize,
        cleanedSizeBytes: cleaned.cleanedSizeBytes
      }
    }
  }

  // Fallback for very old runtimes / simulators that do not support (position, length)
  const content = fs.readFileSync(filePath, 'utf8') as string
  const cleaned = cleanAndParseRouteXml(content, fileName, fileSize || content.length)
  if (onProgress) onProgress(1)
  return {
    name: fileName,
    route: cleaned.route,
    compactRoute: cleaned.compactRoute,
    originalSizeBytes: fileSize || content.length,
    cleanedSizeBytes: cleaned.cleanedSizeBytes
  }
}

const streamCleanWithLoading = async (
  filePath: string,
  fileName: string,
  fileSize?: number,
  onProgress?: (ratio: number) => void
): Promise<ImportedRouteFile> => {
  const showLargeFileLoading = typeof fileSize === 'number' && fileSize > 2 * 1024 * 1024
  if (showLargeFileLoading) {
    try {
      Taro.showLoading({ title: '正在读取轨迹...', mask: true })
    } catch {
      // ignore in unsupported runtimes
    }
  }

  try {
    const imported = await streamCleanLocalFile(filePath, fileName, fileSize, onProgress)
    pendingImportedRoute = imported
    pendingRawRouteContent = '' // Never retain multi-MB raw XML string in memory
    console.info('[RouteImport] file streamed and cleaned losslessly', {
      name: fileName,
      originalSizeBytes: imported.originalSizeBytes,
      cleanedSizeBytes: imported.cleanedSizeBytes,
      rawPoints: imported.compactRoute.provenance.raw_point_count,
      cleanedPoints: imported.compactRoute.provenance.cleaned_point_count
    })
    return imported
  } finally {
    if (showLargeFileLoading) {
      try {
        Taro.hideLoading()
      } catch {
        // ignore
      }
    }
  }
}

const chooseRouteInH5 = (onReadProgress?: (ratio: number) => void): Promise<ImportedRouteFile> =>
  new Promise((resolve, reject) => {
    if (typeof document === 'undefined') {
      reject(new Error('当前环境不支持文件选择'))
      return
    }
    const input = document.createElement('input')
    input.type = 'file'
    input.accept = '.gpx,.kml,application/gpx+xml,application/vnd.google-earth.kml+xml'
    input.onchange = async () => {
      const file = input.files?.[0]
      if (!file) {
        reject(new Error('未选择路线文件'))
        return
      }
      try {
        validateSelectedRouteFile(file.name, file.size)
        const decoder = new Utf8ChunkDecoder()
        const cleaner = new RouteStreamCleaner(file.name, file.size)
        let offset = 0
        let chunkIndex = 0
        while (offset < file.size) {
          const end = Math.min(file.size, offset + STREAM_CHUNK_BYTES)
          const buf = await file.slice(offset, end).arrayBuffer()
          cleaner.feed(decoder.decode(new Uint8Array(buf), false))
          offset = end
          chunkIndex += 1
          if (onReadProgress) onReadProgress(Math.min(0.95, offset / file.size))
          if (chunkIndex % 4 === 0 && offset < file.size) {
            await yieldFrame()
          }
        }
        const trailing = decoder.decode(new Uint8Array(0), true)
        if (trailing) cleaner.feed(trailing)
        const cleaned = cleaner.finish()
        if (onReadProgress) onReadProgress(1)
        const imported: ImportedRouteFile = {
          name: file.name,
          route: cleaned.route,
          compactRoute: cleaned.compactRoute,
          originalSizeBytes: file.size,
          cleanedSizeBytes: cleaned.cleanedSizeBytes
        }
        pendingImportedRoute = imported
        pendingRawRouteContent = ''
        resolve(imported)
      } catch (err) {
        reject(err instanceof Error ? err : new Error('路线文件解析失败'))
      }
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

const chooseLocalFileViaMiniappApi = (
  onReadProgress?: (ratio: number) => void
): Promise<ImportedRouteFile> =>
  new Promise((resolve, reject) => {
    const wxObj = getMiniappWx()
    if (!wxObj?.miniapp?.chooseFile) {
      reject(new Error('当前微信环境不支持直接调用系统文件选择器'))
      return
    }
    wxObj.miniapp.chooseFile({
      count: 1,
      extension: ['gpx', 'kml'],
      success: async (res) => {
        try {
          const file = res.tempFiles?.[0]
          if (!file?.path) {
            reject(new Error('未选择路线文件'))
            return
          }
          const name = file.name || file.path.split('/').pop() || 'route.gpx'
          validateSelectedRouteFile(name, file.size)
          const imported = await streamCleanWithLoading(file.path, name, file.size, onReadProgress)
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
  source: RouteImportSource = 'wechat',
  onReadProgress?: (ratio: number) => void
): Promise<ImportedRouteFile> => {
  if (process.env.TARO_ENV === 'h5') {
    return chooseRouteInH5(onReadProgress)
  }

  bindMemoryWarningGuard()

  if (source === 'file' && hasNativeMiniappFilePicker()) {
    return chooseLocalFileViaMiniappApi(onReadProgress)
  }

  try {
    const result = await Taro.chooseMessageFile({
      count: 1,
      type: 'file',
      extension: ['gpx', 'kml']
    })
    const file = result.tempFiles[0]
    if (!file) throw new Error('未选择路线文件')

    validateSelectedRouteFile(file.name, file.size)
    return await streamCleanWithLoading(file.path, file.name, file.size, onReadProgress)
  } catch (error) {
    const errMsg =
      typeof error === 'object' && error !== null && 'errMsg' in error
        ? String((error as { errMsg?: string }).errMsg || '')
        : ''
    if (/cancel/i.test(errMsg)) {
      throw new Error(errMsg)
    }
    console.error('[RouteImport] import failed', { error })
    if (error instanceof Error) throw error
    throw new Error('路线文件读取失败')
  }
}
