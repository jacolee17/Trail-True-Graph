# Track Risk MVP (户外轨迹分段体检原型 · v7)

零第三方依赖纯 Python 3 本地引擎：无需爬两步路 WAF/验证码、不靠文件名猜山名，直接基于 GPX + 开源地理图层 + 真实人类历史 GPS 点云输出分段体检报告与结构化 JSON（可直接对接微信小程序）。

## 核心策略规范（当前生效版本：`candidate-recent3y-discount-v7`）

### 1. 三层正交解耦评分模型（零串扰）
| 层级 | 组成与权重 | 角色与规则 |
| :--- | :--- | :--- |
| **① 主风险：固有通险度 (`route_hazard`)** | **路况找路**（OSM 路网贴合 + 下撤公路距离 + 水系 + L1常规旁证）× **前进地形**（前进 50m 断崖/急坎 `48%` + 100m 持续坡度 `40%` + DEM ±60m 侧坡辅助 `12%` + OSM 350m 内 `cliff` 节点） | **唯一主评级 & 视图 A 切分依据**；输出 2×2 四象限定性（成熟顺行 / 有路但前方陡崖 / 地形尚可易迷野路 / 无路+陡崖极危探索） |
| **② 相对体能层 (`relative_physical`)** | 基于 ITRA/Naismith 等效做功（里程 + 爬升/100 + 下降/250，叠加高海拔与后程衰减）计算各段相对于**本条轨迹自身均值**的倍率与体力占比 | **不计入主风险**，仅作 `warning / advice`，用四色三角形标出：<br>• `🔺` (`red`, ≥1.25×) 相对高负荷<br>• `⚠️` (`yellow`, 1.05–1.25×) 相对偏高<br>• `🔼` (`blue`, 0.80–1.05×) 相对常规<br>• `🔽` (`green`, <0.80×) 相对轻松恢复 |
| **③ 封山管控 & 季节路况差层 (`hard_alerts` / `seasonal_warnings`)** | 封山/管控通告 + 自动“高海拔夏录冬走”季节错配提示 + ≥8km 深山孤立提示 | **严格 `0.0` 影响地形/路况/通险分**，仅作独立 Warning 提醒 |

### 2. L3 真人历史 GPS 轨迹降险规则（OSM Public GPS Traces API v0.6）
- 自动按 `≤0.22°` 分片翻页拉取公开人类历史 GPS 点云（本地磁盘缓存），严格分离**实名/带时间戳独立轨迹**（过滤 `<2005` 脏时间戳并按文件名+年份跨页去重）与**无年份匿名点云**。
- **强正证据、弱负证据**：
  - 仅当某分段同时满足 **近 3 年（`≥2024`）** + **多条独立重合（`≥2` 条）** + **近 3 年空间重合率 `≥35%`** 时，直接扣减该分段通险分（最高 `-2.0` 分，连续通过额外 `-0.3`）。
  - 单条近 3 年轨迹、超 3 年老轨迹、无年份匿名点云、或 0% 匹配，**降分与扣分均严格为 `0.0`**。

### 3. 双视图分段交付规范
- **首要交付｜视图 A（`risk_zone_cards`）**：严格按**主通险等级**合并连续区段，每段一张独立用户告知卡（含地标起止、通险主结论、相对体能三角提示、L3 真人历史 GPS 实证、前进方向断崖精确公里点位、封山/季节 Warning、行动与下撤建议）。
- **Backup 附录｜视图 B（`km5_cards`）**：按每 5km 均匀切片对照表与逐段提示卡。

---

## 本地文件结构
- `config.py` — 全部可调参数阈值及 `BASELINE_CONFIG` / `CANDIDATE_CONFIG (v7)` 预设
- `gpx_parser.py` — GPX 溯源体检、25m 重采样、前进 50m 断崖扫描、100m 坡度分位数、波峰/波谷与路标投影
- `geo_layers.py` — Copernicus DEM (Open-Meteo)、OSM 矢量路网/崖壁/地标 (Overpass `out geom`)、OSM Public GPS Traces (v0.6)、Nominatim 逆地理编码、L1 网页旁证加载器（均带 `.cache/` 本地缓存）
- `scorer.py` — 三层解耦评分引擎、近 3 年多轨迹降险算法、视图 A/B 卡片与 Markdown/JSON 生成器
- `run_experiment.py` — `jaco-loop` 实验运行器（输出 `run-manifest.json`、`events.jsonl`、`metrics.json` 及每条轨迹的 `_report.md` / `_result.json`）
- `web_evidence/` — L1 公开网页旁证 JSON（按轨迹名索引）
- `tests/test_scorer_regression.py` — 4 项核心回归单测（前向断崖优先于侧坡、分段累爬一致性、封山预警零分影响、近 3 年多条重合降险与单条/老轨迹/匿名点云零降分）
- `artifacts/experiments/exp-001-three-tracks/` — 完整实验计划、8 轮迭代日志 `iterations.jsonl`、复盘 `analysis.md` 及历次运行产出（最新：`run-008-recent3y-discount/`）

---

## 本地运行与复现
```bash
cd /Users/jaco/.gemini/antigravity/scratch/track-risk-mvp

# 1. 运行全部回归单测 (4/4)
python3 -m unittest discover -s tests -v

# 2. 对任意 GPX 文件跑全套体检（自动输出 Markdown 报告与小程序 JSON）
python3 run_experiment.py my-run /path/to/track1.gpx /path/to/track2.gpx
```
