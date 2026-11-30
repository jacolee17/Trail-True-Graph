# UI 版本备份：2026-11-30 黄金分割报告页定稿 v1

- **备份时间**：2026-11-30
- **源 Commit**：`e3e0a35`
- **Git Tag**：`ui-backup-2026-11-30-v1`
- **独立交互预览**：[`preview.html`](./preview.html)

## 设计系统快照

### 1. 配色体系（低饱和哑光山林灰绿）
- 页面底色：`#f3f5f1`
- 卡片底色：`#ffffff`，辅助底色：`#edf1ed`
- 主色：`#28483d` / `#477363`
- 风险强调色：安全 `#4d7d66` · 谨慎 `#b58b3c` · 不确定 `#bc6c4d` · 高危 `#a64b42` · 未知 `#6d726e`
- 文本层级：主文 `#1d2924` · 次文 `#52615a` · 辅助 `#7f8b85` · 里程纯灰 `#8c8c8c`

### 2. 黄金分割三级字号（`1 : 1.618 : 2.618`）
- 大（Display）：`62rpx` / `31px`（核心风险判定，如「高风险」）
- 中（Title）：`38rpx` / `19px`（路线名、分段里程、状态块）
- 小（Body / Meta）：`24rpx` / `12px`（结论正文、指标行、证据条目、刻度、免责声明）

### 3. 黄金分割三级间距（`1 : 1.618 : 2.618`）
- 小（`$space-sm`）：`16rpx` / `8px`
- 中（`$space-md`）：`26rpx` / `13px`
- 大（`$space-lg`）：`42rpx` / `21px`

### 4. 核心交互与视觉特征
- 顶部直接展示路线名与总里程/累计爬升，下方直接落在底板上的放大风险等级与结论正文。
- 全宽无缝风险区间海拔剖面（按连续风险等级自动合并切分、左右及底部不留白边、带阴影起终点圆点贴合轨迹、透明背景里程刻度）+ 双向联动带边距 Minimap。
- 下方纯白分段详情卡（纯灰里程、左对齐小圆角矩形状态块、加深加字间距的分段结论、单行 `·` 地形指标、垂直居中彩色圆点证据列表）+ 左对齐免责声明。

## 备份文件清单
- `preview.html` — 可在浏览器直接打开的完整交互预览
- `src/pages/report/index.tsx` & `index.module.scss`
- `src/components/ElevationProfileWorkbench/index.tsx` & `index.module.scss`
- `src/styles/theme.scss` & `variables.scss`
- `src/app.config.ts`

## 一键回滚方式
```bash
# 方式一：检出 Git Tag 查看或创建回滚分支
git checkout ui-backup-2026-11-30-v1

# 方式二：仅恢复本备份中的 UI 文件到当前分支
cp -r docs/ui-backups/2026-11-30-report-golden-ratio-v1/src/* src/
```
