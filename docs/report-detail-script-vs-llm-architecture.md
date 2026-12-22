# 报告详情页「固定脚本 + 按需轻量模型」混合架构方案

> **目标**：在不劣化详情页核心信息质量（回答清楚 **1. 路是否有**、**2. 路是否能走通**）的前提下，将绝大部分计算下沉为确定性脚本，把模型推理压减到 **0 次或按需最多 1 次轻量结构化抽取**，实现成本降低 95%+、零核心指标幻觉、任意异常无感降级。
>
> **适用范围**：黄金分割版小程序报告详情页（[`src/pages/report/index.tsx`](../src/pages/report/index.tsx) + [`src/components/ElevationProfileWorkbench/index.tsx`](../src/components/ElevationProfileWorkbench/index.tsx)）及后端 `open-geo-v7` 引擎（[`server/geo_risk/`](../server/geo_risk/)）。

---

## 1. 设计原则与整体架构

### 1.1 五条核心原则

1. **确定性优先（Script-First）**：几何指标、地形陡坡/断崖、OSM 路网、OSM 公开真人轨迹（L3）、风险打分、区间切分与颜色全部由本地脚本确定性产出，**绝不交给模型估算**。
2. **门控按需触发（Gated LLM）**：只有当开源地信出现真实信息盲区（如国内 OSM 底图稀疏且 L3 为 0、或中高风险段需核实国内公开路况）时，才触发 **最多 1 次**轻量级模型调用；证据已充分的路线 **0 次调用**。
3. **模型只做抽取，不做裁决**：模型仅负责从已清洗的公开文本片段中抽取有限枚举（`corroboration`、`latest_year`）与短事实句，以及辅助规范路线名；**不输出分数、不切分段、不修改等级**。
4. **本地强校验 + 溯源绑定**：模型返回的每一条“有人走过/路况正常”判断必须绑定本次输入的 `source_ids`；无有效引用或格式越界时本地自动拦截降级，杜绝模型凭训练记忆编造。
5. **永不阻塞出报告（Graceful Degradation）**：联网检索或模型调用发生超时、限流、JSON 损坏、校验失败时，静默退回纯地信脚本报告，不报 500、不阻塞前端渲染。

### 1.2 端到端数据流

```mermaid
flowchart TD
    A["用户上传 GPX / KML"] --> B["确定性几何解析 gpx_parser.py\n(25m重采样 · 50m前向断崖扫描 · 累爬/坡度)"]
    B --> C["开源地信图层 geo_layers.py\n(Copernicus DEM · OSM路网/崖壁 · OSM L3轨迹 · Nominatim)"]
    C --> D["初版确定性评分与分区 scorer.py\n(viewAZones 风险区间 + 初步证据)"]
    D --> E{"门控决策器 Gatekeeper\n是否命中信息盲区?"}

    E -- "否: 路网清晰且证据充分\n(约 50%–70% 路线)" --> J["0 Token 直接生成报告\nreport_adapter.py"]
    E -- "是: 存在争议段\n(OSM稀疏 / L3=0 / 橙红段)" --> F{"几何指纹缓存命中?"}

    F -- "命中 (TTL 30天)" --> I["合并校验后的 L1 旁证\n重新执行 scorer.py 有限校准"]
    F -- "未命中" --> G["仅针对争议段拉取公开文本\n本地去噪 + 地标关键词截断 (Top 3-5)"]
    G --> H["单次轻量模型结构化抽取\n(Flash 级模型 · JSON 模式 · ~1k in / 250 out)"]
    H --> K{"本地 5 步强校验\nSchema · 白名单 · source_ids · 净化"}

    K -- "校验通过" --> L["写入几何指纹缓存"] --> I
    K -- "超时 / 解析失败 / 越界" --> M["静默降级: L1 置空\n保留纯脚本结果"] --> J
    I --> J
    J --> N["小程序详情页渲染\n(黄金分割卡片 · 记录/路况/路网胶囊 · 底部*说明)"]
```

### 1.3 与旧版全链路 LLM 方案对比

| 维度 | 旧版方案（[`server/app.py`](../server/app.py) 多轮 AI 链路） | 本方案（`open-geo-v7` + 按需 0～1 次 Flash 抽取） |
| --- | --- | --- |
| **单条轨迹 LLM 调用次数** | 3～4 次（联网搜索 + 地名归段 + 网页文本风险 + 综合编辑打分） | **0 次**（常规成熟线）或 **1 次**（仅含争议段的路线） |
| **平均单次输入/输出 Token** | ~8,000–20,000 in / ~2,500 out | 跳过时 `0`；触发时 **~700–1,300 in / ~180–300 out** |
| **风险分与分段一致性** | 易受模型随机性影响，偶发分段遗漏或分数漂移 | **100% 确定性复现**，由 `scorer.py` 公式锁定 |
| **幻觉风险** | 可能凭记忆臆测路线状况或年份 | 硬指标 0 幻觉；L1 旁证强制绑定 `source_ids` |
| **失败可用性** | 归段或搜索失败常导致报告降级/报错 | 任何 AI 异常均静默回退纯地信完整报告 |
| **预估成本降幅** | 基准（100%） | **降低 95% 以上**（详见第 7 节测算） |

---

## 2. 详情页全字段拆解：固定脚本 vs 模型推理边界

以下按最新报告详情页自上而下的 11 个可见元素逐一划定职责边界：

| # | 详情页可见元素 | UI 位置 | 产出方式 | 详细说明与代码锚点 |
| --- | --- | --- | --- | --- |
| 1 | **顶部路线名** (`routeName`) | 顶部标题 | **脚本兜底 + 按需模型优化** | 默认优先级：`缓存/已识别路线名` > `清洗后 GPX 路线名/文件名` > `Nominatim 起终地名拼接`。仅在触发单次模型抽取时顺带规范简称，**绝不为起名单独调模型**。 |
| 2 | **总里程 · 累计爬升** | 顶部副标题 | **100% 固定脚本** | [`gpx_parser.py`](../server/geo_risk/gpx_parser.py) 25m 重采样 + 3m 死区平滑累爬。 |
| 3 | **整体风险等级 & 颜色** (`overallLevel` / `overallTone`) | 结论大字 | **100% 固定脚本** | [`scorer.py`](../server/geo_risk/scorer.py) + [`_overall_display_label`](../server/geo_risk/report_adapter.py)。 |
| 4 | **整体一句话结论** (`conclusion`) | 结论正文 | **100% 固定脚本模板** | 严格只回答 **“1. 路是否有 2. 路是否能走通”**（[`build_miniapp_report`](../server/geo_risk/report_adapter.py)）。无需模型自由改写。 |
| 5 | **海拔剖面图、风险分段着色、缩略图** | 剖面工作台 | **100% 固定脚本** | 等距抽稀 `profilePoints` + `viewAZones` 风险等级合并边界 + Canvas 渲染。 |
| 6 | **单段里程标题**（如 `10–15 km`） | 详情卡标题 | **100% 固定脚本** | [`_fmt_range`](../server/geo_risk/report_adapter.py) 格式化，只保留里程。 |
| 7 | **单段风险胶囊**（如 `局部较陡`、`高风险`） | 详情卡胶囊 | **100% 固定脚本** | 由 `viewAZones` 最高 `hazardBadge` 与 `coupledDanger` 映射。 |
| 8 | **单段一句话结论** (`segment.conclusion`) | 详情卡正文 | **100% 固定脚本模板** | [`_zone_plain_conclusion`](../server/geo_risk/report_adapter.py)，严格限定两要素（有无路 + 能否走通）。 |
| 9 | **最大坡度 · 爬升 · 下降** | 详情卡灰字行 | **100% 固定脚本** | 50m 前向最大坡度 + 平滑累爬/累降，维持原 UI 样式。 |
| 10a | **证据胶囊 `[● 记录]`** | 详情卡证据区 | **脚本为主 + 争议段按需模型补齐** | 优先展示 OSM Public GPS Traces v0.6 真实记录；仅当 `L3 = 0` 且触发门控并拿到校验通过的 L1 `record_fact` 时，补充展示公开记录摘要（不覆盖真实 L3 数据）。 |
| 10b | **证据胶囊 `[● 路况]`** | 详情卡证据区 | **脚本为主 + 争议段按需模型补充** | 优先展示 GPX 50m 前向急坎/断崖扫描 + OSM 崖壁节点；仅在脚本无断崖但 L1 校验出明确阻断/塌方/明确路况事实时附加简短补充。 |
| 10c | **证据胶囊 `[● 路网]`** | 详情卡证据区 | **100% 固定脚本** | OSM Overpass 路网贴合度（`min_osm_match`）。 |
| 11 | **底部两条 `*` 小字说明** | 页面底部 | **100% 前端静态文案** | 固定写明 OpenStreetMap / Copernicus DEM / 公开轨迹库来源与免责声明。 |

### 严禁模型参与的红线清单

- **严禁**模型直接输出或篡改 `trail_risk`、`terrain_risk`、`primary_hazard_risk`、`overallLevel`、`hazardBadge`。
- **严禁**模型重新切分路段起止里程或新增不存在的 `zone_id`。
- **严禁**模型输出体能强度、装备清单、天气预测、风景点评或“建议携带登山杖/注意防滑”等发散性建议（产品规范已明确详情页只回答“路是否有”与“路能否走通”）。
- **严禁**仅凭 L1 网页文本将 `coupled_danger = True`（无路 + 断崖级陡坡）的分段降级为 `安全可通`（绿段）。

---

## 3. 按需触发门控规则（Gatekeeper）

要真正把成本压低，关键不是换更便宜的模型，而是**让绝大多数轨迹根本不调用模型**。

### 3.1 争议段判定与整线门控条件

先由纯脚本完成全量地信计算和初版 `viewAZones` 切分，再执行确定性门控函数 `select_disputed_zones(track, eval_res)`：

```python
def select_disputed_zones(eval_res: dict, max_zones: int = 4) -> list[dict]:
    """筛选真正存在开源地信盲区、需要 L1 公开文本旁证核实的争议段。"""
    disputed = []
    for z in eval_res["risk_zone_cards"]:
        min_osm_pct = round((z.get("min_osm_match") or 0.0) * 100, 1)
        recent_3y = z.get("max_recent_3y_distinct", 0)
        has_recent_discount = (z.get("max_trace_discount") or 0.0) > 0
        hazard = z.get("max_hazard", 0.0)
        coupled = bool(z.get("coupled_danger"))

        # 规则 1：近 3 年已有 >=2 条真人 GPS 重合 >=35% 触发降险 -> 已有最高等级客观证据，无需模型
        if has_recent_discount and not coupled:
            continue

        # 规则 2：OSM 路网清晰 (>=75%) 且风险低 (绿/黄，hazard < 5.0) 且无耦合断崖 -> 无需模型
        if min_osm_pct >= 75.0 and hazard < 5.0 and not coupled:
            continue

        # 触发条件 A：国内 OSM 稀疏盲区（贴合 < 60% 且无近 3 年 L3 真人实证）
        reason = None
        if min_osm_pct < 60.0 and recent_3y == 0:
            reason = "osm_sparse_no_l3"
        # 触发条件 B：中高通险 / 耦合断崖段且缺近 3 年 L3 真人实证，需核实是否真断路
        elif (hazard >= 5.0 or coupled) and not has_recent_discount:
            reason = "high_hazard_unverified"

        if reason:
            disputed.append({
                "zone_id": f"zone-{z['zone_id']}",
                "start_km": z["start_km"],
                "end_km": z["end_km"],
                "hazard": hazard,
                "min_osm_pct": min_osm_pct,
                "recent_3y": recent_3y,
                "coupled": coupled,
                "gap_reason": reason,
                "anchor_title": z.get("anchor_title", ""),
                "max_fwd_grade": z.get("max_fwd_grade", 0.0),
                "cliff_events": z.get("cliff_events", [])[:2],
            })

    # 按风险严重度倒序，单次最多送检 4 个核心争议段，封顶 Token
    disputed.sort(key=lambda x: (x["coupled"], x["hazard"], -x["min_osm_pct"]), reverse=True)
    return disputed[:max_zones]
```

**整线是否调用模型的最终决策**：

- 若 `len(disputed_zones) == 0`：**直接返回纯脚本报告，LLM 调用次数 = `0`**。
- 若 `len(disputed_zones) > 0`：先查路线几何指纹缓存；未命中时，仅对这 `1～4` 个争议段做公开检索 + **1 次**轻量模型结构化抽取（顺带检查是否需要清洗 `route_name`）。

### 3.2 三条实测轨迹的门控命中实测推演

| 实测轨迹 | 开源地信初算特征 | 门控结果 | 实际模型调用 |
| --- | --- | --- | --- |
| **北京香山 SN 线** (`16.2 km`) | 全程 OSM 100%，近 3 年 L3 有 2 条重合，最高 `3.49 🟡`，无耦合断崖 | 全部段命中豁免规则 1/2 | **0 次（0 Token）** |
| **伊犁牧道长线** (`55.8 km`) | `0–5 km` 等段 OSM 35% 且 L3=0%；中后段存在橙色段 | 仅挑出 2–3 个争议段核实国内路况 | **1 次 Flash（~950 in / 220 out）** |
| **麻田岭—东甸子梁 B 队** (`38.9 km`) | `20–30 km` 存在无路+陡坡耦合红段且近 3 年 L3=0 | 仅挑出 `20–30 km` 与 `30–38.9 km` 2 段核实 | **1 次 Flash（~850 in / 200 out）** |

### 3.3 三层缓存降本机制

1. **L1 底图缓存（已落地）**：`.runtime/geo-cache/` 缓存 DEM、Overpass、OSM Traces、Nominatim（TTL 7–30 天），确保地信脚本冷启动后二次分析 `< 1s`。
2. **L2 路线几何指纹缓存（待新增）**：
   - 指纹生成：`sha256(起点网格_1km | 25%点_1km | 50%点_1km | 75%点_1km | 终点网格_1km | 总里程取整km)`。
   - 热门经典线（如武功山、香山、鳌太、麻田岭）只要有第一个用户触发过 L1 抽取，后续所有同类 GPX（哪怕文件名不同）**直接命中缓存，0 次搜索 + 0 次模型调用**（TTL 30 天）。
3. **L3 检索片段缓存（可复用现有 `SEARCH_CACHE`）**：同一地标组合的公开搜索摘要缓存 7 天，避免重复外部检索费用。

---

## 4. 给模型的最优上下文规范（Context Budget & Prompt）

### 4.1 严格禁入模型上下文的数据

以下内容信噪比极低、极耗 Token 且容易诱发模型瞎编，**禁止进入 Prompt**：

- 原始 GPX / KML XML 文本或全量经纬度坐标点云；
- 全量高程剖面数组（`profilePoints`）；
- 未触发争议的安全分段（绿/黄成熟段）；
- 未清洗的完整网页 HTML、导航栏、评论区水帖、装备清单、广告文案；
- 内部评分公式权重或历史多轮对话。

### 4.2 紧凑结构化输入 JSON（目标总长 700～1,300 tokens）

本地脚本在调用模型前，先将所有事实压缩为如下极简 JSON（约 4 个区块）：

```json
{
  "current_year": 2026,
  "route_skeleton": {
    "raw_file_hint": "伊犁哈萨克自治州徒步20260610094727",
    "distance_km": 55.8,
    "ascent_m": 3294,
    "region": "新疆维吾尔自治区 伊犁哈萨克自治州 伊宁县",
    "osm_anchors": ["巴彦岱", "萨尔布拉克", "河谷营地", "2730营地", "赛里木湖"]
  },
  "disputed_zones": [
    {
      "zone_id": "zone-1",
      "range_km": "0–5 km",
      "anchors": "巴彦岱 → 进山牧道",
      "gap_reason": "osm_sparse_no_l3",
      "facts": { "osm_match_pct": 35, "l3_recent_3y": 0, "max_fwd_slope_pct": 28.4 }
    },
    {
      "zone_id": "zone-6",
      "range_km": "40–55.8 km",
      "anchors": "2730营地 → 垭口 → 赛里木湖",
      "gap_reason": "high_hazard_unverified",
      "facts": { "osm_match_pct": 52, "l3_recent_3y": 0, "max_fwd_slope_pct": 48.2 }
    }
  ],
  "sources": [
    {
      "id": "src_1",
      "date": "2025-07",
      "title": "两步路轨迹分享：伊赛牧道/托赛线巴彦岱至赛里木湖穿越",
      "snippet": "2025年7月实测从巴彦岱牧道进山，前5公里为土路和牧民通道，路迹清晰但地图未全标；2730营地至垭口碎石陡坡可通，无断崖阻断。"
    },
    {
      "id": "src_2",
      "date": "2026-03",
      "title": "地方公告：托乎拉苏及伊赛牧道管控提示",
      "snippet": "6-8月牧道可通，10月起大雪封山且2026年加强违规穿越管控。"
    }
  ]
}
```

#### 本地文本预清洗规则（构建 `sources` 时执行）

1. **源数量上限**：最多保留 `5` 条最相关来源（按地标关键词重合度 + 发布时间新近度排序）。
2. **正文滑窗截取**：每条 `snippet` **严格截断至 ≤180 汉字**——在正文中定位 `osm_anchors` 或路段关键词（如“断崖/塌方/路迹/牧道/走通/封山/断路”），取命中点前后各 90 字，剔除 HTML 标签、URL、Emoji 堆砌、装备列表和攻略寒暄。
3. **日期显式提取**：脚本尽量从页面 meta/标题/正文正则提取 `YYYY-MM` 或 `YYYY` 填入 `date` 字段；提不出来则填 `null`，禁止模型自行猜测年份。

### 4.3 生产级 System Prompt（~180 tokens）

```text
你是户外路线通行证据结构化抽取器。你只能基于输入 JSON 中 `sources` 给出的文本做事实抽取，严格输出一个 JSON 对象，不输出任何 Markdown 围栏或额外解释。

硬性规则：
1. 严禁使用外部记忆脑补年份、通行记录或路况；若 `sources` 中没有明确对应某 `zone_id` 地标/里程的证据，该段必须返回 `corroboration: "none"` 且 `record_fact`、`condition_fact` 为 `null`。
2. `corroboration` 枚举定义：
   - "strong"：近 3 年（>= current_year - 2）有明确完整走通记录，且路线/地标高度吻合该段。
   - "medium"：近 3 年有区域性走通或局部经过记录，可旁证存在可通行路径。
   - "weak"：仅有超过 3 年的旧记录、信息模糊、或存在争议。
   - "none"：无对应证据，或仅有封山/管控通告而无实地通行证据。
3. `record_fact` 和 `condition_fact` 只回答“路是否有”与“路能否走通”，每条不超过 28 个汉字，禁止写体能、装备、天气、景色、劝退或建议。不要带“记录：”“路况：”前缀。
4. 每一条非 `"none"` 的判断必须在 `source_ids` 中列出实际引用的 `sources[].id`。
5. `route_name` 仅在 `sources` 中出现清晰公认路线名时填写（<=18字），否则填 `null`。
```

### 4.4 推荐模型与采样参数

| 参数 | 推荐配置 | 说明 |
| --- | --- | --- |
| **首选模型** | `deepseek-v4.1-flash` 或 `gemini-2.5-flash` | 结构化 JSON 抽取能力足够，价格比推理/Pro 模型低 10–30 倍 |
| **`temperature`** | `0.0` | 彻底抑制发散改写，提升输出稳定性 |
| **`response_format`** | `{"type": "json_object"}` | 强制语法合法 JSON，降低解析失败率 |
| **`max_tokens`** | `450` | 封顶输出成本，防止异常冗长输出 |
| **`timeout`** | `12s`（单次） | 超时立即触发静默降级，保障整体报告响应速度 |

---

## 5. 模型输出 Schema 与本地解析/强校验流水线

### 5.1 期望输出 JSON Schema

```json
{
  "route_name": "伊赛牧道（巴彦岱—赛里木湖）",
  "zones": [
    {
      "zone_id": "zone-1",
      "corroboration": "medium",
      "latest_year": 2025,
      "record_fact": "2025年公开记录显示有队伍经牧民土路走通",
      "condition_fact": "前段为牧民土路，路迹清晰但底图未全标",
      "source_ids": ["src_1"]
    },
    {
      "zone_id": "zone-6",
      "corroboration": "medium",
      "latest_year": 2025,
      "record_fact": "2025年夏季有穿越队伍翻越垭口走通",
      "condition_fact": "碎石陡坡可通，无断崖阻断",
      "source_ids": ["src_1"]
    }
  ]
}
```

### 5.2 本地 5 步防御式解析与校验流水线

```python
VALID_CORROBORATIONS = {"strong", "medium", "weak", "none"}
FORBIDDEN_ADVICE_RE = re.compile(
    r"(建议|推荐|携带|登山杖|护膝|补水|配速|冲锋衣|防滑鞋|注意安全|量力而行|做好准备|天气|风景|绝美)"
)
PREFIX_STRIP_RE = re.compile(r"^(记录|路况|路网|通行记录|路径情况)\s*[：:]\s*")


def parse_and_validate_llm_output(
    raw_text: str,
    allowed_zone_ids: set[str],
    allowed_source_ids: set[str],
    current_year: int,
) -> dict:
    # Step 1: 容错 JSON 解包（剥离 ```json 围栏 + 首尾大括号兜底）
    payload = _extract_json_object(raw_text)
    if not isinstance(payload, dict):
        return {"valid": False, "reason": "invalid_json", "route_name": None, "zones": {}}

    # Step 2: 校验 route_name（长度、非空、过滤无意义占位词）
    route_name = payload.get("route_name")
    if not isinstance(route_name, str) or not (2 <= len(route_name.strip()) <= 24):
        route_name = None
    else:
        route_name = route_name.strip()

    # Step 3: 逐段白名单 + 枚举 + 年份 + 溯源引用强校验
    validated_zones: dict[str, dict] = {}
    for item in payload.get("zones") or []:
        if not isinstance(item, dict):
            continue
        zid = item.get("zone_id")
        if zid not in allowed_zone_ids:
            continue  # 丢弃模型臆造的分段 ID

        corr = str(item.get("corroboration") or "none").lower().strip()
        if corr not in VALID_CORROBORATIONS:
            corr = "none"

        # 溯源引用硬绑定：无合法 source_id 一律降级为 none
        src_ids = [
            s for s in (item.get("source_ids") or [])
            if isinstance(s, str) and s in allowed_source_ids
        ]
        if not src_ids:
            corr = "none"

        # 年份合法性 & 3 年时效上限硬裁决
        yr = item.get("latest_year")
        if isinstance(yr, int) and 2015 <= yr <= current_year:
            if yr < current_year - 2 and corr in ("strong", "medium"):
                corr = "weak"  # 超过 3 年的旧记录绝不允许给 strong/medium
        else:
            yr = None
            if corr == "strong":
                corr = "medium"  # 缺失明确年份时，最高只给 medium

        # Step 4: 短句净化（去重复前缀、拦截装备/体能/建议废话、硬截断 <=32字）
        rec_fact = _sanitize_fact(item.get("record_fact"), max_len=32) if corr != "none" else None
        cond_fact = _sanitize_fact(item.get("condition_fact"), max_len=32) if src_ids else None

        validated_zones[zid] = {
            "corroboration": corr,
            "latest_year": yr,
            "record_fact": rec_fact,
            "condition_fact": cond_fact,
            "source_ids": src_ids,
        }

    return {"valid": True, "route_name": route_name, "zones": validated_zones}


def _sanitize_fact(text: object, max_len: int = 32) -> str | None:
    if not isinstance(text, str):
        return None
    s = PREFIX_STRIP_RE.sub("", text.strip())
    if not s or FORBIDDEN_ADVICE_RE.search(s):
        return None  # 包含劝退/装备/体能等越界内容时直接舍弃，退回脚本默认文案
    return s[:max_len]
```

### 5.3 Step 5：校验结果的确定性融合与硬红线保护

校验通过的 `validated_zones` **不会覆盖脚本结果**，而是按确定性规则并入 [`scorer.py`](../server/geo_risk/scorer.py) 与 [`report_adapter.py`](../server/geo_risk/report_adapter.py)：

1. **评分校准权重（复用 `scorer.py` 现有逻辑）**：
   - `strong`：`trail_risk -= 1.2`
   - `medium`：`trail_risk -= 0.6`
   - `weak`：`trail_risk += 0.2`
   - `none`：`0.0`
2. **硬红线保护（安全第一）**：
   - 若某段存在 `coupled_danger == True`（OSM 贴合极低且前方存在断崖级陡坡），L1 网页旁证**最多只能将其从极危/高危提供参考注释，绝不允许将最终等级压低至 `安全可通`（绿段）**；只有真实 L3 近 3 年多条真人 GPS 重合才可触发大幅降险。
3. **详情页三条胶囊证据的展示优先级**：
   - **`[● 记录]`**：
     1. 若存在 L3 近 3 年真人轨迹 → **只显示客观 L3 数据**（`direct` 绿）；
     2. 若 L3 为 0 且 L1 校验通过 `record_fact` → 显示 `record_fact`（`corroboration == strong/medium` 用 `partial` 黄，避免与真实 GPS 混淆）；
     3. 否则 → 脚本默认文案 `暂无公开真人通行轨迹`（`indirect` 灰）。
   - **`[● 路况]`**：
     1. 始终以 GPX 50m 前向急坎/断崖扫描 + OSM 崖壁为主；
     2. 若脚本判定无急坎/断崖，但 L1 校验出明确路况事实 `condition_fact`（如碎石坡/塌方），可附在同句末尾或替换默认平缓句。
   - **`[● 路网]`**：
     - 永远 100% 由 OSM Overpass 贴合度决定，不受模型输出影响。
4. **顶部 `routeName` 融合优先级**：
   - 若用户上传文件名有清晰中文路线名（非纯时间戳/设备号），直接保留；
   - 若文件名无意义且模型返回了合法 `route_name`，采用 `route_name`；
   - 否则退回 Nominatim 地标拼接。

---

## 6. 与现有代码库的改造落地清单

| 模块 / 文件 | 改动类型 | 状态 | 具体职责 |
| --- | --- | --- | --- |
| [`server/geo_risk/llm_gate.py`](../server/geo_risk/llm_gate.py) | **新增** | **已落地** | 实现 `select_disputed_zones()` 门控器、路线几何指纹哈希与 L2 磁盘缓存读写（TTL 30 天）。 |
| [`server/geo_risk/l1_extractor.py`](../server/geo_risk/l1_extractor.py) | **新增** | **已落地** | 实现争议段公开文本预清洗（截断 ≤180 字滑窗）、双通道单次抽取（默认火山方舟经济版 `deepseek-v4-1-flash-economy-261214` 8 折，可一键切换 DeepSeek 官方 `deepseek-flash` 享免费服务端 `deepseek_web_search`）、整线通穿 `route_traversal` 校验、`parse_and_validate_llm_output()` 5 步强校验、防外推地标锚定校验与静默降级。 |
| [`server/geo_risk/scorer.py`](../server/geo_risk/scorer.py) | **微调** | **已落地** | 增加硬红线保护断言：无 L3 实证时，L1 旁证不可清除 `coupled_danger` 或将红段压至绿色安全等级；透传 `web_record_facts` / `web_condition_facts`。 |
| [`server/geo_risk/report_adapter.py`](../server/geo_risk/report_adapter.py) | **微调** | **已落地** | 支持 `l1_mode`（`auto` / `dynamic` / `static` / `none`）实现“静态目录优先 → 门控 → L2 几何指纹缓存 → 按需单次 Flash L1 抽取”；在 [`_build_zone_evidence_items`](../server/geo_risk/report_adapter.py) 中落地 `[记录]`/`[路况]` 优先级融合。 |
| [`server/app.py`](../server/app.py) | **微调** | **已落地** | 注册 `deepseek-v4-1-flash-economy-261214` 路由并在 `open-geo-v7` 执行链路透传门控决策事件与观测日志。 |
| [`tests/test_llm_gate_and_extractor.py`](../tests/test_llm_gate_and_extractor.py) | **新增单测** | **已落地 (全部通过)** | 覆盖：香山类路线 0 次调用断言；非法 JSON 容错；伪造 `zone_id` 拦截；缺 `source_ids` 强制降级 `none`；>3 年旧帖强制封顶 `weak`；禁用建议词过滤；超时静默退回纯脚本报告；`coupled_danger` 硬红线保护；邻近经典线防外推地标锚定校验；方舟经济版 `261214` 默认路由与 DeepSeek 官方免费 `deepseek_web_search` 协议校验。 |

---

## 7. 成本与延迟量化估算

按 2026 年 12 月 21 日各平台实查官方定价（火山方舟经济版闲时 ¥0.8 / ¥3.2，高峰 ¥1.6 / ¥6.4，缓存读 ¥0.016 / ¥0.032，联网资源每月 2 万次免费；DeepSeek 官方闲时 ¥1 / ¥4，高峰 ¥2 / ¥8，服务端 `deepseek_web_search` 工具调用免费）：

| 场景 | 占比预估 | 单次输入 / 输出 Token | 单次模型成本 | 附加延迟 |
| --- | --- | --- | --- | --- |
| **成熟常见线（门控直接跳过）** | ~50% | `0 / 0` | **¥0.0000** | `0 ms` |
| **热门争议线（命中几何指纹缓存）** | ~25% | `0 / 0` | **¥0.0000** | `< 5 ms` |
| **首次上传的野线 / 争议线（外部轻检索 + 无工具 Flash）** | ~25% | `~1,000 / ~250` | **~¥0.0012–¥0.0018**（约 0.15 分钱） | `1.5 – 3.5 s` |
| **首次上传的野线 / 争议线（方舟经济版 1214 内置 `web_search`，≤2 万次/月）** | ~25% | `~8,300–15,700 (缓存 31%–49%) / ~1,060–1,180` | **¥0.0081–¥0.0103（闲时） / ¥0.0162–¥0.0206（高峰）** | `8.3 – 9.6 s` |
| **加权均值（每 10,000 次轨迹评估）** | 100% | 均摊 `~2,100–3,900 in / ~280 out` | **约 ¥20 – ¥50 / 万次**（周末/晚间闲时可低至 ¥20） | 均摊 `< 2.4 s` |

对比旧版每条轨迹 3–4 轮长上下文调用（约 ¥0.08–¥0.20/次，即 ¥800–¥2,000/万次）：

- **模型推理总成本下降约 97%–99%**（核心来自：门控跳过 50% + 几何缓存拦 25% + 非思考经济版 Flash 8 折替代多轮大模型）；
- **核心风险指标与分段 100% 确定性**，无幻觉漂移；
- **信息质量不劣化**：成熟线有 OSM + DEM + L3 真人实证闭环；国内 OSM 稀疏或高危争议线由单次高精度 L1 抽取补齐“近年是否有人走通”与“当年是否封山禁行”的关键盲区。

---

## 8. DeepSeek V4.1 Flash 实测验证与最新调优策略（2026-12-21 更新）

### 8.1 实测锁定的最新推理、检索与双通道路由策略

- **默认模型升级至方舟经济版 1214**：`ARK_L1_FLASH_MODEL=deepseek-v4-1-flash-economy-261214`（与标准版 `deepseek-v4-1-flash-261214` 同权重、能力对齐，价格直接 **8 折**，叠加方舟联网资源每月 2 万次免费额度，是月触发 ≤ 2 万次时的国内正规云最低成本方案）；
- **放量一键切 DeepSeek 官方直连（免搜索费）**：支持 `L1_FLASH_PROVIDER=auto|ark|deepseek`（`auto` 模式下优先走方舟经济版，无 `ARK_API_KEY` 但配了 `DEEPSEEK_API_KEY` 时自动切官方 `https://api.deepseek.com/responses` + `model="deepseek-flash"` + `reasoning: {"effort": "none"}` + 免费服务端工具 `{"type": "deepseek_web_search"}`）。月触发联网超 2 万次时切 `L1_FLASH_PROVIDER=deepseek`，避免方舟超额 ¥4/千次的联网费用；
- **关闭深度思考**：方舟侧传入 `"thinking": {"type": "disabled"}`，官方侧传入 `"reasoning": {"effort": "none"}`，实测 `reasoning_tokens = 0`，避免 Flash 在结构化抽取阶段消耗上万推理 Token；
- **零发散采样**：`"temperature": 0.0`；
- **检索词偏好（过滤软文、提纯实测）**：优先将争议段具体地标与 `两步路` / `六只脚` / `轨迹` / `穿越` 组合检索，**严禁使用 `site:2bulu.com`、`site:foooooot.com` 等站内限定符**；
- **双层防“邻近经典线外推”护栏**：
  1. **Prompt 规则**：明确禁止将“邻近经典短线/常规主线”的走通记录外推到偏离主线的争议段（如总里程明显短于争议段里程，或未提及该段 `anchors` 具体村落/营地/垭口，绝不允许给 `strong`）；
  2. **本地确定性校验**：在 `parse_and_validate_llm_output()` 中强制检查——若 `corroboration == "strong"`，引用来源的 `title + snippet` 必须命中该争议段至少一个具体地标词，否则本地直接封顶降级为 `medium`。

### 8.2 三条真实轨迹同场实测（标准版 `261214` vs 经济版 `economy-261214`）

所有轨迹均通过 `report-integrity/2.0` 校验（`passed`，0 违规），且二次运行均命中 L2 几何指纹缓存（`cache_hit`，0 次模型调用）：

| 轨迹 | 模型版本 | 门控决策 / 调用 | Input (缓存) / Output / Reason | 纯模型耗时 | 单次实算费用（闲时 / 高峰） | 整体风险 & 红段 | 关键 L1 抽取效果 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **北京香山 SN 线** (`16.1 km`) | `261214` 标准版 | `gate_skipped` / `0` | `0 / 0 / 0` | `0.00s` | `¥0 / ¥0` | `3.05 🟢` / `0` | 全程成熟路径 + 近 3 年 L3，0 成本 |
| | **`economy-261214`** | **`gate_skipped` / `0`** | **`0 / 0 / 0`** | **`0.00s`** | **`¥0 / ¥0`** | **`3.05 🟢` / `0`** | 零差异，0 成本 |
| **伊犁徒步长线** (`55.8 km`) | `261214` 标准版 | `llm_extracted` / `1` | `16,664 (8,192) / 1,468 / 0` | `9.51s` | `¥0.01451 / ¥0.02902` | `4.01 🟡` / `0` | 命中 2026 伊宁市禁穿公告与 70km 穿越记录 |
| | **`economy-261214`** | **`llm_extracted` / `1`** | **`15,670 (7,680) / 1,175 / 0`** | **`9.60s`** | **`¥0.01027 / ¥0.02055`**（**-29%**） | **`4.35 🟡` / `0`** | 整线结论一致；精准命中 2026-03 伊宁市禁止在巴彦岱镇山区徒步公告并归入 `zone-1`/`zone-2` |
| **麻田岭—东甸子梁 B 队** (`38.9 km`) | `261214` 标准版 | `llm_extracted` / `1` | `26,875 (16,000) / 1,570 / 0` | `11.69s` | `¥0.01748 / ¥0.03495` | `8.0 🔴` / `4` | 命中两步路 35km 穿越记录，红段硬红线稳固 |
| | **`economy-261214`** | **`llm_extracted` / `1`** | **`8,339 (2,560) / 1,066 / 0`** | **`8.30s`** | **`¥0.00808 / ¥0.01615`**（**-54%**） | **`8.0 🔴` / `4`** | 整线结论一致；命中 2025 两步路 35km 麻田岭—东甸子梁—安全沟梁约伴轨迹；红段硬红线稳固 |
