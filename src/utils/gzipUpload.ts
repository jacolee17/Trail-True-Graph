import { gzipSync } from 'fflate'

export const GZIP_UPLOAD_MIN_BYTES = 32 * 1024 // Compress JSON uploads >= 32 KB
export const GZIP_UPLOAD_LEVEL = 1 as const // Fastest & best ratio on compact coordinate arrays

export interface PreparedJsonUpload {
  data: ArrayBuffer | string
  compressed: boolean
  rawByteLength: number
  wireByteLength: number
}

/**
 * Pure UTF-8 encoder with native TextEncoder fast path and spec-compliant
 * JS fallback (including surrogate pairs) for older iOS WeChat runtimes.
 */
export const encodeUtf8 = (input: string, forceFallback = false): Uint8Array => {
  if (!forceFallback && typeof TextEncoder !== 'undefined') {
    return new TextEncoder().encode(input)
  }

  const len = input.length
  const out = new Uint8Array(len * 3 + 4)
  let pos = 0

  for (let i = 0; i < len; i += 1) {
    let code = input.charCodeAt(i)
    if (code < 0x80) {
      out[pos++] = code
    } else if (code < 0x800) {
      out[pos++] = 0xc0 | (code >> 6)
      out[pos++] = 0x80 | (code & 0x3f)
    } else if (code >= 0xd800 && code <= 0xdbff && i + 1 < len) {
      const next = input.charCodeAt(i + 1)
      if (next >= 0xdc00 && next <= 0xdfff) {
        code = 0x10000 + (((code - 0xd800) << 10) | (next - 0xdc00))
        i += 1
        out[pos++] = 0xf0 | (code >> 18)
        out[pos++] = 0x80 | ((code >> 12) & 0x3f)
        out[pos++] = 0x80 | ((code >> 6) & 0x3f)
        out[pos++] = 0x80 | (code & 0x3f)
      } else {
        // Unpaired high surrogate -> U+FFFD
        out[pos++] = 0xef
        out[pos++] = 0xbf
        out[pos++] = 0xbd
      }
    } else if (code >= 0xdc00 && code <= 0xdfff) {
      // Unpaired low surrogate -> U+FFFD
      out[pos++] = 0xef
      out[pos++] = 0xbf
      out[pos++] = 0xbd
    } else {
      out[pos++] = 0xe0 | (code >> 12)
      out[pos++] = 0x80 | ((code >> 6) & 0x3f)
      out[pos++] = 0x80 | (code & 0x3f)
    }
  }

  return out.subarray(0, pos)
}

/**
 * Serializes a JSON request body and losslessly compresses it with RFC 1952 gzip
 * when the UTF-8 payload exceeds minBytes. Returns an exact-length ArrayBuffer
 * suitable for wx.request / Taro.request with `Content-Encoding: gzip`, or falls
 * back to plain JSON text when small, incompressible, or unsupported.
 */
export const prepareGzipJsonUpload = (
  body: Record<string, unknown>,
  minBytes = GZIP_UPLOAD_MIN_BYTES
): PreparedJsonUpload => {
  const jsonText = JSON.stringify(body)
  if (typeof Uint8Array === 'undefined' || typeof ArrayBuffer === 'undefined') {
    return {
      data: jsonText,
      compressed: false,
      rawByteLength: jsonText.length,
      wireByteLength: jsonText.length
    }
  }

  const rawBytes = encodeUtf8(jsonText)
  const rawByteLength = rawBytes.byteLength
  if (rawByteLength < minBytes) {
    return {
      data: jsonText,
      compressed: false,
      rawByteLength,
      wireByteLength: rawByteLength
    }
  }

  try {
    const gzipped = gzipSync(rawBytes, { level: GZIP_UPLOAD_LEVEL })
    if (gzipped.byteLength >= rawByteLength) {
      return {
        data: jsonText,
        compressed: false,
        rawByteLength,
        wireByteLength: rawByteLength
      }
    }

    const exactBuffer =
      gzipped.byteOffset === 0 && gzipped.byteLength === gzipped.buffer.byteLength
        ? gzipped.buffer
        : gzipped.buffer.slice(gzipped.byteOffset, gzipped.byteOffset + gzipped.byteLength)

    return {
      data: exactBuffer,
      compressed: true,
      rawByteLength,
      wireByteLength: gzipped.byteLength
    }
  } catch (error) {
    console.warn('[GzipUpload] fflate gzipSync failed, falling back to plain JSON', { error })
    return {
      data: jsonText,
      compressed: false,
      rawByteLength,
      wireByteLength: rawByteLength
    }
  }
}
