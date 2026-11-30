# 修改记录 (Changelog)

本文件记录 Trail-True-Graph 的重要功能变更、Bug 修复与仓库维护记录。

---

## 2026-11-30 — 接入 Open-Geo v7 零爬虫多图层风控引擎 & 3 条实测轨迹黄金分割 UI/UX 验证

### 后端与算法升级（按「两步路轨迹数据抓取调研」`track-risk-mvp` v7 方案）
- **零爬虫多图层风控引擎**（[`server/geo_risk/`](../../server/geo_risk/__init__.py)）：
  - **GPX/KML 溯源体检与前向断崖扫描**（[`gpx_parser.py`](../../server/geo_risk/gpx_parser.py)）：统一 25m 等距重采样与 3m 死区平滑累爬、50m 前向急坎/断崖扫描、100m 坡度分位数、时间戳/心率/跳点溯源体检、路标里程投影，并放宽单文件上限至 `32 MB` / `200,000` 点以支持长线多日 COROS 实测轨迹（如 15 MB / 58,316 点伊犁长线）。
  - **开源地理空间图层**（[`geo_layers.py`](../../server/geo_risk/geo_layers.py)）：接入 Copernicus DEM（Open-Meteo ±60m 横切侧坡与海拔 MAE 核验）、OSM Overpass `out geom`（空间路网贴合、最近可通车公路下撤距离、水系、350m 崖壁节点与地标锚点）、OSM Public GPS Traces API v0.6（L3 真人历史 GPS 点云分片拉取，严格隔离实名/带年份独立轨迹与无年份匿名点云）、Nominatim 坐标逆地理编码（零文件名猜测）与本地磁盘缓存（`.runtime/geo-cache`）。
  - **三层正交解耦评分模型**（[`scorer.py`](../../server/geo_risk/scorer.py)，`candidate-recent3y-discount-v7`）：
    1. **① 主风险：固有通险度 (`route_hazard`)**：由路况找路 × 前进地形（48% 前向50m断崖 + 40% 100m持续坡度 + 12% DEM侧坡辅助 + OSM崖壁）驱动，严格作为主评级与视图 A 切分依据；仅当近 3 年（`≥2024`）有 `≥2` 条独立真人 GPS 轨迹重合 `≥35%` 时触发降险（最高 `-2.0`），单条/老轨迹/匿名点云/0% 匹配降分与扣分均严格为 `0.0`。
    2. **② 相对体能层 (`relative_physical`)**：基于 ITRA/Naismith 等效做功输出相对全程均值的四色三角提示（`🔺`/`⚠️`/`🔼`/`🔽`），不计入主通险分。
    3. **③ 封山管控 & 季节错配 Warning**：严格 `0.0` 影响地形/通险分，仅作独立预警输出。
- **HTTP API 与报告适配**（[`server/app.py`](../../server/app.py)、[`server/geo_risk/report_adapter.py`](../../server/geo_risk/report_adapter.py)）：
  - 在 `MODEL_PROVIDERS` 注册零密钥模型 `open-geo-v7`（并在 [`prototype/core-mobile-flow.html`](../../prototype/core-mobile-flow.html) 模型菜单暴露选项），输出通过 `validate_report_integrity` 校验的完整报告，同时支持 `GET /api/reports/<id>?format=miniapp` 直出黄金分割小程序结构。

### 前端 UI/UX 同步（保持黄金分割视觉规范）
- **Taro 小程序/H5 报告页与剖面工作台**（[`src/types/route.ts`](../../src/types/route.ts)、[`src/pages/report/index.tsx`](../../src/pages/report/index.tsx)、[`src/components/ElevationProfileWorkbench/index.tsx`](../../src/components/ElevationProfileWorkbench/index.tsx)）：
  - 保留 `24/38/62rpx` 黄金分割字号、`16/26/42rpx` 三级间距与低饱和哑光山林灰绿配色；支持视图 A（按通险等级合并且区分 `🔴`/`🔴🔴`）与视图 B（每 5km 切片）切换、分段地标锚点、相对体能三角标、独立预警卡及 L3 真人 GPS / 前向断崖 / OSM / L1 旁证圆点列表。
  - 新增 [`src/services/openGeoApi.ts`](../../src/services/openGeoApi.ts) 接入后端 `open-geo-v7` 接口，离线时自动降级本地几何分析。

### 测试与实测验证
- 新增 [`tests/test_geo_risk_engine.py`](../../tests/test_geo_risk_engine.py)（全量 `128/128` 单测通过）与端到端实测脚本 [`scripts/run_open_geo_analysis.py`](../../scripts/run_open_geo_analysis.py)、黄金分割预览导出器 [`scripts/export_golden_ui_preview.py`](../../scripts/export_golden_ui_preview.py)。

---

## 2026-11-30 — 微信小程序报告页设计系统收敛（黄金分割字号/间距 + 风险区间剖面 + 极简细节）

### 交互与视觉收敛（`6f6b2bd` → `98cc2a1`）
- **按风险区间切分海拔剖面**：[`ElevationProfileWorkbench`](../../src/components/ElevationProfileWorkbench/index.tsx) 新增 `mergeSegmentsByRisk`，自动合并相邻同风险段，虚线与里程刻度仅出现在风险等级变化边界；剖面铺满全宽、支持左右滑动并实时联动下方带左右边距的 Minimap（去除 Minimap 后方白色底板与多余标题留白）。
- **黄金分割三级字号与三级间距**：
  - 全页字号严格统一为 `24rpx / 38rpx / 62rpx`（`12px / 19px / 31px`，比例 `1 : 1.618 : 2.618`），去掉「综合结论」标签，直接以 `62rpx` 风险等级（「高风险」）作为视觉锚点写在 `#f3f5f1` 底板上。
  - 全局间距在 [`src/styles/variables.scss`](../../src/styles/variables.scss) 收敛为 `16rpx / 26rpx / 42rpx`（`8px / 13px / 21px`，比例 `1 : 1.618 : 2.618`）。
- **哑光低饱和强调色与细节净化**：
  - 强调色优化为低饱和哑光色系（`#4d7d66` / `#b58b3c` / `#bc6c4d` / `#a64b42` / `#6d726e`）。
  - 去掉顶部「已分析 X 条轨迹线索 ›」入口、去掉下方面板带色上描边与「证据库」标题、隐藏「结构化示例」占位来源。
  - 分段详情卡改为纯灰里程（`#8c8c8c`）+ 左对齐小圆角矩形状态块 + 加深加字间距的分段结论 + 单行 `最大坡度 · 爬升 · 下降` + 极简彩色圆点证据列表。
  - 去除剖面里程标签区域的白色背景底板（直接透出 `#f3f5f1` 底色），底部免责声明改为左对齐。
  - 去除剖面图底边与左右两侧白边（就近填充风险色与地形延伸），起终点圆点加阴影并定位在轨迹起止点，底部面板圆点与文字垂直居中对齐。
  - 备份定稿 UI 快照至 [`docs/ui-backups/2026-11-30-report-golden-ratio-v1/`](../ui-backups/2026-11-30-report-golden-ratio-v1/MANIFEST.md)，并打 Git Tag `ui-backup-2026-11-30-v1`。

---

## 2026-11-30 — 微信小程序报告页融合优化（低饱和配色 + 清晰卡片层级 + 刻度对齐）

### 视觉与排版微调
- **低饱和山林配色**：底色由暖黄 `#f4f0e6` 调整为低饱和山林灰绿 `#f3f5f1`，恢复 `#28483d` 主色与风险色体系。
- **综合结论卡**：改为克制白卡样式（顶部「综合结论」+ 风险等级胶囊徽章），替代高饱和红底块。
- **剖面里程刻度对齐**：将里程刻度移至 Canvas 正下方独立区域，并与画布内分段虚线和基线刻度逐一精确对齐。
- **底部分段详情面板**：改为白卡 + 顶部风险色条 + 浅灰绿 3 列指标卡 + 胶囊标签证据库样式，保留同屏联动。

---

## 2026-11-30 — 微信小程序报告页 1:1 对齐最新版原型 (`flash-risk-result.html`)

### 界面与交互重构
- **视觉色系对齐**：[`src/styles/theme.scss`](../../src/styles/theme.scss) 与 [`src/app.config.ts`](../../src/app.config.ts) 切换为暖纸山林色系（`#f4f0e6` 背景、`#173e32` 山林绿、`#bd3c2f` 警示红、`#c38a24` 琥珀黄）及宋体标题层级。
- **报告页极简工作台重构**：[`src/pages/report/index.tsx`](../../src/pages/report/index.tsx) 去除早期多卡片冗余堆叠，改为「顶部下划线轨迹证据入口 + 路线名与里程爬升 + 不对称圆角决策结论卡（含 `!` 水印）+ 全宽剖面工作台 + 底部轨迹证据上拉抽屉（支持半屏/全屏切换）」。
- **同屏分段证据卡**：[`src/components/ElevationProfileWorkbench/index.tsx`](../../src/components/ElevationProfileWorkbench/index.tsx) 对齐 `184px` 海拔剖面、`55px` Minimap（含 `60px` 外溢视口框）及同屏分段证据卡（4px 风险左边框、3 列地形指标、`×`/`?`/`✓` 事实证据列表），无需跳转二级页。

---

## 2026-11-29 — 微信小程序样式修复 & 移植可横滑海拔剖面 + 缩略导航 Minimap

### 微信小程序 Bug 修复
- **TabBar 图标转 PNG**：将 `src/assets/tabbar/*.svg` 渲染为 81×81 PNG 图标，并更新 [`src/app.config.ts`](../../src/app.config.ts) 以兼容微信小程序原生 `tabBar`。
- **统一设计稿基准**：[`config/index.ts`](../../config/index.ts) `designWidth` 从 `375` 改为 `750`，与 750rpx 变量体系保持一致。
- **兼容性与视觉修复**：全量移除 `flex + gap` 改为 `margin` / `grid-gap`；非 TabBar 页面增加 `env(safe-area-inset-bottom)` 安全区留白；修复报告页综合评分按风险等级动态配色；修复分段详情页 `dataStatus === 'available'` 误显示“部分评估”问题，并改为基于真实 `profilePoints` 渲染本段海拔柱状图。

### 新增组件
- **可横滑真实海拔剖面 + 缩略导航 Minimap**（[`src/components/ElevationProfileWorkbench/`](../../src/components/ElevationProfileWorkbench/index.tsx)）：使用 Taro `ScrollView` + `Canvas 2D` 实现，支持按分段风险着色、点选分段联动摘要卡与跳转分段详情、上方滑动与下方 Minimap 视口框双向联动（同时兼容 `weapp` 与 `h5`）。

---

## 2026-11-29 — 新增 AGY 网关与 Google Gemini 测试模型选项

### 新增功能
- **AGY / OpenAI 兼容网关 Provider (`AgyOpenAIClient`)**：支持通过 `AGY_API_URL`、`AGY_API_KEY`、`AGY_MODEL` 对接本地或代理的 OpenAI 兼容端点（同时兼容 `/v1/chat/completions` 与 `/v1/responses`）。
- **Google Gemini 官方 API Provider (`GeminiClient`)**：支持通过 `GEMINI_API_KEY`、`GEMINI_MODEL`、`GEMINI_API_URL` 调用 Gemini `generateContent` 接口，并在检索阶段自动启用 Google Search Grounding。
- **前端与启动脚本可选**：保持 `deepseek-v4.1-flash` 为默认模型，在 [`prototype/core-mobile-flow.html`](../../prototype/core-mobile-flow.html) 模型菜单新增 `agy-custom (AGY 网关)` 与 `gemini-2.5-flash (Gemini)`；[`scripts/start-prototype.sh`](../../scripts/start-prototype.sh) 支持 `TRAIL_DEFAULT_MODEL` 覆盖默认模型。
- **测试覆盖**：新增 [`tests/test_agy_gemini_clients.py`](../../tests/test_agy_gemini_clients.py) 覆盖请求转换、联网搜索 Grounding、鉴权头与路由注册。

---

## 2026-11-29 — 仓库首推后的代码修复与文档整理

### Bug 修复
- **跨平台测试修复**：修复 [`tests/test_backend.py`](../../tests/test_backend.py) 中 `RuntimePathTests.test_falls_back_when_project_runtime_is_not_writable` 硬编码 macOS 路径的问题，改为按 `sys.platform` 校验（macOS 与 Linux CI 均可 119/119 全通过）。
- **清理残留本地调试打点**：移除 `server/app.py`、`server/deepseek_client.py`、`server/search_cache.py`、`server/place_node_mapper.py`、`server/editorial_scoring.py`、`server/responses_stream.py` 中向 `http://127.0.0.1:7777/event` / `7778/event` 发送同步请求的 `_debug_event` / `#region debug-point` 调试代码，避免运行时无效阻塞。
- **对齐默认模型配置**：将 [`scripts/start-prototype.sh`](../../scripts/start-prototype.sh) 默认模型从 `deepseek-v4-pro` 更新为与前端一致的 `deepseek-v4.1-flash`。

### 仓库与文档规范化
- 新增项目根 [`README.md`](../../README.md) 与 [`.env.example`](../../.env.example)。
- 建立标准化文档目录结构：`docs/prd/`（PRD）、`docs/changelog/`（修改记录）、`docs/debug-records/`（排障记录）及索引 [`docs/README.md`](../README.md)。
- 将根目录 3 份排障文档迁移归档至 `docs/debug-records/`。
- 更新 [`.gitignore`](../../.gitignore) 忽略 `.DS_Store` 和 `.dbg/`，并清理仓库中误提交的 `.DS_Store`、`.dbg/` 及 9.2MB 历史打包备份 `backups/`。

---

## 历史里程碑（简要）
- **2026-09**：接入 DeepSeek V4.1 Flash 流式响应与方法完整性校验（Method Integrity）。
- **2026-09**：上线地名节点里程账本（Place-Node Mileage Evidence Ledger）与编辑式风险校准。
- **2026-08**：完成 GPX/KML 几何分段引擎、私有轨迹库相似度匹配与移动端原型。
