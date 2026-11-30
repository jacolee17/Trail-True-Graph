# Trail-True-Graph

基于 GPX / KML 轨迹前向断崖几何分析、开源地理图层（Copernicus DEM + OSM 空间路网 + OSM 真人历史 GPS 点云 v0.6 + Nominatim 坐标锚定）与跨平台公开路况旁证的徒步路线风险评估工具（Python 标准库后端 + 移动端原型 + Taro 微信小程序/H5 前端）。

## 目录结构

```text
Trail-True-Graph/
├── server/          # Python 标准库后端（轨迹解析、geo_risk 开源地信三层解耦引擎、AI 证据检索与完整性校验）
│   ├── geo_risk/    # Open-Geo v7 零爬虫多图层引擎（GPX/KML 溯源与前向50m断崖、DEM ±60m、OSM、L3真人GPS、三层解耦评分）
│   └── web_evidence/# L1 公开路况分段旁证库
├── prototype/       # 本地可运行的移动端 Web 原型与黄金分割 UI/UX 预览
├── src/             # Taro + React + TypeScript 跨端小程序/H5 前端（黄金分割报告页）
├── scripts/         # 启动、Open-Geo v7 批量实测与黄金分割 UI 预览导出脚本
├── tests/           # Python 单元测试（unittest）与 3 条实测 GPX 样本
├── docs/            # 项目材料库（PRD、修改记录、设计文档、排障记录、UI 备份快照）
│   ├── prd/         # 产品需求文档（PRD）
│   ├── changelog/   # 版本与代码修改记录
│   ├── debug-records/ # 问题排查与复盘记录
│   ├── ui-backups/  # 黄金分割报告页定稿 UI 快照
│   └── superpowers/ # 设计规格（specs）与实施计划（plans）
└── .env.example     # 环境变量配置示例
```

## 快速开始

### 1. 零密钥模式（推荐：Open-Geo v7 开源地信引擎）
> 无需爬取两步路 WAF/验证码、无需配置任何大模型 API Key，仅使用 Python 3 标准库 + 开源地理图层（Open-Meteo Copernicus DEM、OSM Overpass、OSM Public GPS Traces API v0.6、Nominatim）。

```bash
# 启动本地服务，模型菜单选择 open-geo-v7（或设为默认模型）
TRAIL_DEFAULT_MODEL=open-geo-v7 sh scripts/start-prototype.sh

# 一键对 3 条实测 GPX 轨迹跑完整 HTTP 端到端体检
python3 scripts/run_open_geo_analysis.py

# 将体检结果导出为黄金分割小程序 UI/UX 交互预览
python3 scripts/export_golden_ui_preview.py .runtime/three-tracks-live-reports.json prototype/three-tracks-golden-ui-test.html
```

### 2. 配置大模型 API（可选：AI 联网旁证模式）
```bash
cp .env.example .env
# 在终端中导出所需的环境变量，例如：
export ARK_API_KEY="your_ark_api_key"
```

```bash
# 真实 AI 模式（默认 deepseek-v4.1-flash，需配置 ARK_API_KEY）
sh scripts/start-prototype.sh

# 使用 AGY / OpenAI 兼容网关测试（前端下拉可选 agy-custom，也可指定为启动默认模型）
AGY_API_URL="http://127.0.0.1:8045/v1/chat/completions" AGY_MODEL="agy-custom" sh scripts/start-prototype.sh

# 使用 Google Gemini 官方 API 测试（前端下拉可选 gemini-2.5-flash，支持联网搜索）
GEMINI_API_KEY="your_gemini_api_key" sh scripts/start-prototype.sh

# 离线 Mock 模式（无需 API Key，快速体验流程）
TRAIL_AI_MODE=mock sh scripts/start-prototype.sh
```
> 如需切换启动默认模型，可加 `TRAIL_DEFAULT_MODEL=open-geo-v7`、`agy-custom` 或 `gemini-2.5-flash`。
启动后访问 `http://127.0.0.1:4180`。

### 3. 运行后端测试
```bash
python3 -m unittest discover -s tests -v
```

### 4. 前端开发（Taro）
```bash
npm install
npm run dev:h5      # H5 开发
npm run dev:weapp   # 微信小程序开发
```

## 文档与材料索引

所有 PRD、修改记录、设计文档和排障复盘均统一存放在 [`docs/`](./docs/README.md) 目录下：
- PRD 文档：[`docs/prd/`](./docs/prd/README.md)
- 修改记录：[`docs/changelog/CHANGELOG.md`](./docs/changelog/CHANGELOG.md)
- 排障记录：[`docs/debug-records/`](./docs/debug-records/)
- 黄金分割 UI 快照：[`docs/ui-backups/2026-11-30-report-golden-ratio-v1/MANIFEST.md`](./docs/ui-backups/2026-11-30-report-golden-ratio-v1/MANIFEST.md)
