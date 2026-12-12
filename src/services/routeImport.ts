import Taro from '@tarojs/taro'
import { unzipSync } from 'fflate'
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

export interface ForwardMaterialItem {
  type?: string
  name?: string
  path: string
  size?: number
}

// Module-level pending state (never written to 1 MB-capped Taro Storage).
let pendingRawRouteContent = ''
let pendingImportedRoute: ImportedRouteFile | null = null
let pendingForwardMaterial: ForwardMaterialItem | null = null
let lastForwardEnqueueKey = ''
let lastForwardEnqueueAt = 0
const forwardMaterialListeners = new Set<() => void>()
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

export const resolveForwardMaterialFileName = (material: ForwardMaterialItem): string => {
  const rawName = String(material.name || '').trim()
  const rawPath = String(material.path || '').trim()
  const pathBase = rawPath.split('/').pop()?.split('?')[0] || ''
  if (rawName && isSupportedRouteFileName(rawName)) return rawName
  if (pathBase && isSupportedRouteFileName(pathBase)) return pathBase
  return rawName || pathBase || 'route'
}

export const isSupportedRouteFileName = (fileName: string): boolean => {
  const lowerName = (fileName || '').trim().toLowerCase()
  return lowerName.endsWith('.gpx') || lowerName.endsWith('.kml')
}

export const enqueueForwardMaterial = (
  material: ForwardMaterialItem | null | undefined,
  dedupeKey?: string
): boolean => {
  if (!material || !material.path) return false
  const normalized: ForwardMaterialItem = {
    type: material.type,
    name: material.name,
    path: String(material.path).trim(),
    size: typeof material.size === 'number' ? material.size : undefined
  }
  if (!normalized.path) return false
  const now = Date.now()
  const key =
    dedupeKey || `${normalized.path}|${normalized.name || ''}|${normalized.size ?? ''}`
  // Prevent cold-start double dispatch (useLaunch + useDidShow firing back-to-back for the same material)
  if (key === lastForwardEnqueueKey && now - lastForwardEnqueueAt < 2500) {
    return false
  }
  lastForwardEnqueueKey = key
  lastForwardEnqueueAt = now
  pendingForwardMaterial = normalized
  forwardMaterialListeners.forEach((listener) => {
    try {
      listener()
    } catch (err) {
      console.error('[RouteImport] forward material listener failed', err)
    }
  })
  return true
}

export const consumePendingForwardMaterial = (): ForwardMaterialItem | null => {
  const next = pendingForwardMaterial
  pendingForwardMaterial = null
  return next
}

export const subscribeForwardMaterial = (listener: () => void): (() => void) => {
  forwardMaterialListeners.add(listener)
  return () => {
    forwardMaterialListeners.delete(listener)
  }
}

const yieldFrame = (): Promise<void> =>
  new Promise((resolve) => {
    setTimeout(resolve, 0)
  })

const validateSelectedRouteFile = (fileName: string, fileSize?: number): void => {
  if (!isSupportedRouteFileName(fileName)) {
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

const toUint8Array = (raw: unknown): Uint8Array | null => {
  if (!raw || typeof raw !== 'object') return null
  if (ArrayBuffer.isView(raw)) {
    return new Uint8Array(raw.buffer, raw.byteOffset, raw.byteLength)
  }
  const tag = Object.prototype.toString.call(raw)
  if (
    raw instanceof ArrayBuffer ||
    tag === '[object ArrayBuffer]' ||
    tag === '[object SharedArrayBuffer]' ||
    typeof (raw as { byteLength?: unknown }).byteLength === 'number'
  ) {
    try {
      return new Uint8Array(raw as ArrayBuffer)
    } catch {
      return null
    }
  }
  return null
}

const isZipSignature = (bytes: Uint8Array): boolean =>
  bytes.byteLength >= 4 &&
  bytes[0] === 0x50 &&
  bytes[1] === 0x4b &&
  (bytes[2] === 0x03 || bytes[2] === 0x05 || bytes[2] === 0x07) &&
  (bytes[3] === 0x04 || bytes[3] === 0x06 || bytes[3] === 0x08)

const decodeUtf16 = (bytes: Uint8Array, bigEndian: boolean): string => {
  const start = bytes.byteLength >= 2 && ((bytes[0] === 0xff && bytes[1] === 0xfe) || (bytes[0] === 0xfe && bytes[1] === 0xff)) ? 2 : 0
  const parts: string[] = []
  const units: number[] = []
  for (let i = start; i + 1 < bytes.byteLength; i += 2) {
    const code = bigEndian ? (bytes[i] << 8) | bytes[i + 1] : bytes[i] | (bytes[i + 1] << 8)
    units.push(code)
    if (units.length >= 4096) {
      parts.push(String.fromCharCode.apply(null, units))
      units.length = 0
    }
  }
  if (units.length) parts.push(String.fromCharCode.apply(null, units))
  return parts.join('')
}

const decodeBinaryRouteContent = (bytes: Uint8Array): { text: string; innerName?: string } => {
  if (isZipSignature(bytes)) {
    const entries = unzipSync(bytes)
    const entryNames = Object.keys(entries)
    const targetName =
      entryNames.find((n) => n.toLowerCase().endsWith('.kml')) ||
      entryNames.find((n) => n.toLowerCase().endsWith('.gpx'))
    if (!targetName) {
      throw new Error('压缩包中未找到 KML 或 GPX 轨迹文件')
    }
    const innerBytes = entries[targetName]
    const decoded = decodeBinaryRouteContent(innerBytes)
    return { text: decoded.text, innerName: targetName }
  }
  if (bytes.byteLength >= 2 && bytes[0] === 0xff && bytes[1] === 0xfe) {
    return { text: decodeUtf16(bytes, false) }
  }
  if (bytes.byteLength >= 2 && bytes[0] === 0xfe && bytes[1] === 0xff) {
    return { text: decodeUtf16(bytes, true) }
  }
  const dec = new Utf8ChunkDecoder()
  return { text: dec.decode(bytes, true) }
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
      let rawChunk: unknown
      try {
        rawChunk = fs.readFileSync(filePath, undefined, offset, readLength)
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

      const bytes = toUint8Array(rawChunk)
      if (bytes) {
        // Detect ZIP/KMZ or UTF-16 BOM on the first chunk and handle cleanly
        if (
          offset === 0 &&
          (isZipSignature(bytes) ||
            (bytes.byteLength >= 2 &&
              ((bytes[0] === 0xff && bytes[1] === 0xfe) ||
                (bytes[0] === 0xfe && bytes[1] === 0xff))))
        ) {
          const fullRaw = bytes.byteLength >= fileSize ? bytes : toUint8Array(fs.readFileSync(filePath))
          if (!fullRaw) {
            streamedOk = false
            break
          }
          const { text, innerName } = decodeBinaryRouteContent(fullRaw)
          const cleaned = cleanAndParseRouteXml(text, innerName || fileName, fileSize)
          if (onProgress) onProgress(1)
          return {
            name: fileName,
            route: cleaned.route,
            compactRoute: cleaned.compactRoute,
            originalSizeBytes: fileSize,
            cleanedSizeBytes: cleaned.cleanedSizeBytes
          }
        }

        if (bytes.byteLength === 0) break
        const textChunk = decoder.decode(bytes, false)
        cleaner.feed(textChunk)
        offset += bytes.byteLength
      } else if (typeof rawChunk === 'string') {
        if (!rawChunk.length) break
        cleaner.feed(rawChunk)
        offset += readLength
      } else {
        if (offset === 0) {
          streamedOk = false
          console.warn('[RouteImport] unexpected readFileSync chunk type, falling back to utf8 read', {
            chunkType: typeof rawChunk,
            tag: Object.prototype.toString.call(rawChunk)
          })
          break
        }
        throw new Error('无法读取轨迹文件数据块')
      }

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
      try {
        const cleaned = cleaner.finish()
        if (onProgress) onProgress(1)
        return {
          name: fileName,
          route: cleaned.route,
          compactRoute: cleaned.compactRoute,
          originalSizeBytes: fileSize,
          cleanedSizeBytes: cleaned.cleanedSizeBytes
        }
      } catch (streamParseErr) {
        if (fileSize <= 16 * 1024 * 1024) {
          console.warn(
            '[RouteImport] streamed parse failed, retrying via full utf8 read',
            streamParseErr
          )
        } else {
          throw streamParseErr
        }
      }
    }
  }

  // Fallback for runtimes / simulators where positional binary readFileSync is unsupported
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

export const importRouteFromLocalFile = async (
  filePath: string,
  fileName: string,
  fileSize?: number,
  onReadProgress?: (ratio: number) => void
): Promise<ImportedRouteFile> => {
  bindMemoryWarningGuard()
  validateSelectedRouteFile(fileName, fileSize)
  return streamCleanWithLoading(filePath, fileName, fileSize, onReadProgress)
}
