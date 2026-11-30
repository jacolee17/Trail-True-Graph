# 修改记录 (Changelog)

本文件记录 Trail-True-Graph 的重要功能变更、Bug 修复与仓库维护记录。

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
