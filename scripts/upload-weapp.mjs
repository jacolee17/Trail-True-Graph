import { execSync } from 'node:child_process'
import fs from 'node:fs'
import path from 'node:path'
import ci from 'miniprogram-ci'

const rootDir = process.cwd()
const pkg = JSON.parse(fs.readFileSync(path.join(rootDir, 'package.json'), 'utf8'))
const projectPath = path.resolve(rootDir, process.env.TARO_OUTPUT_DIR || 'dist')
const appid = (process.env.WEAPP_APPID || '').trim()
const privateKeyPath = (process.env.WEAPP_PRIVATE_KEY_PATH || '').trim()

if (!appid || appid === 'touristappid') {
  console.error('[upload-weapp] Missing WEAPP_APPID environment variable.')
  process.exit(1)
}
if (!privateKeyPath || !fs.existsSync(privateKeyPath)) {
  console.error(
    '[upload-weapp] Missing or unreadable WEAPP_PRIVATE_KEY_PATH environment variable.'
  )
  process.exit(1)
}
if (!fs.existsSync(projectPath)) {
  console.error('[upload-weapp] dist/ not found. Run `npm run build:weapp` first.')
  process.exit(1)
}

let gitMeta = ''
try {
  const branch = execSync('git rev-parse --abbrev-ref HEAD', { encoding: 'utf8' }).trim()
  const sha = execSync('git rev-parse --short HEAD', { encoding: 'utf8' }).trim()
  gitMeta = `${branch}@${sha}`
} catch {
  gitMeta = 'manual'
}

const version = (process.env.WEAPP_VERSION || '').trim() || pkg.version || '1.0.0'
const desc =
  (process.env.WEAPP_DESC || '').trim() ||
  `Trail True Graph open-geo-v7 deploy (${gitMeta})`

const project = new ci.Project({
  appid,
  type: 'miniProgram',
  projectPath,
  privateKeyPath,
  ignores: ['node_modules/**/*']
})

const uploadResult = await ci.upload({
  project,
  version,
  desc,
  setting: {
    es6: false,
    minify: true,
    minifyJS: true,
    minifyWXML: true,
    minifyWXSS: true,
    autoPrefixWXSS: false
  },
  onProgressUpdate: (msg) => {
    if (typeof msg === 'string') console.log(msg)
  }
})

console.log('[upload-weapp] Upload succeeded:', JSON.stringify(uploadResult, null, 2))
