import { execSync } from 'node:child_process'
import fs from 'node:fs'
import path from 'node:path'

const rootDir = process.cwd()
const outputDir = path.resolve(rootDir, process.env.TARO_OUTPUT_DIR || 'dist')
const baseConfigPath = path.join(rootDir, 'project.config.json')
const distConfigPath = path.join(outputDir, 'project.config.json')

const baseConfig = JSON.parse(fs.readFileSync(baseConfigPath, 'utf8'))
const appid = (process.env.WEAPP_APPID || '').trim() || baseConfig.appid || 'touristappid'

const apiBase = (process.env.TARO_APP_API_BASE || '').trim()
const isPlainHttpApi = /^http:\/\//i.test(apiBase)

let buildTag = (process.env.WEAPP_BUILD_TAG || '').trim()
if (!buildTag) {
  try {
    buildTag = execSync('git rev-parse --short HEAD', { cwd: rootDir, encoding: 'utf8' }).trim()
  } catch {
    buildTag = ''
  }
}
const baseProjectName = baseConfig.projectname || 'trail-true-graph'
const projectname = buildTag ? `${baseProjectName}-${buildTag}` : baseProjectName

const distConfig = {
  ...baseConfig,
  projectname,
  miniprogramRoot: './',
  appid,
  setting: {
    ...(baseConfig.setting || {}),
    urlCheck: isPlainHttpApi ? false : (baseConfig.setting?.urlCheck ?? true)
  }
}

if (fs.existsSync(outputDir)) {
  fs.writeFileSync(distConfigPath, `${JSON.stringify(distConfig, null, 2)}\n`, 'utf8')
  console.log(
    `[prepare-weapp-config] wrote ${path.relative(rootDir, distConfigPath)} (projectname=${projectname}, appid=${appid}, urlCheck=${distConfig.setting.urlCheck})`
  )
} else {
  console.warn(`[prepare-weapp-config] output dir not found: ${outputDir}`)
}
