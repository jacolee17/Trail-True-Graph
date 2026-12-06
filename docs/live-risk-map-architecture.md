# 实时地图功能架构与落地文档（Phase 1 + Phase 2）

> **定位**：在小程序第二 Tab「实时地图」（[`src/pages/examples/index.tsx`](../src/pages/examples/index.tsx)）落地**免费原生腾讯地图（标准 + 卫星图切换）+ 前台实时 GPS 定位 + 附近报告卡片横滑选择 + 通险度风险颜色分段 Overlay + 实时位置临近高危段提醒**。
>
> **数据源范围**：前期融合**服务端公开/实测报告库**（首批内置香山 SN、麻田岭 B 队、伊犁 5 天重装 3 条 `open-geo-v7` 实测种子 + 运行时新分析入库报告）与**用户自己分析过的本地历史报告**，离线亦可预览。

---

## 1. 整体数据流与坐标系分层

```mermaid
flowchart LR
  A["手表/GPX 轨迹 (WGS-84)"] --> B["Open-Geo v7 引擎 / 离线几何兜底"]
  B --> C["mapOverlay (map-overlay/1.0, WGS-84, RDP <=360点)"]
  C --> D["后端 ReportGeoIndex + public_reports_seed.json"]
  C --> E["前端本地历史 reportHistory (<=10条, <450KB)"]
  F["微信前台 GPS (GCJ-02)"] -->|"gcj02ToWgs84"| G["GET /api/reports/nearby + 本地历史融合去重"]
  D --> G
  E --> G
  G --> H["底部 Swiper 横滑卡片组"]
  H -->|"选中卡片 -> 按需拉取 map-overlay"| I["wgs84ToGcj02 -> 分段风险色 Polyline + 标注"]
  I --> J["原生腾讯 Map (标准/卫星切换 + includePoints)"]
  F -->|"实时位置投影"| K["Phase 2 临近高危段 / 偏航状态横幅"]
```

### 坐标系红线（避免国内 100–600m 偏移）
- **后端存储、空间距离、风控引擎**：全部统一 **WGS-84**（与 GPX / Copernicus DEM / OSM 对齐）；
- **微信原生 `<Map>` 渲染层**：前端 [`src/utils/geoMap.ts`](../src/utils/geoMap.ts) 内置零依赖纯数学 `wgs84ToGcj02()` / `gcj02ToWgs84()`（带中国边界判断，海外路线不做偏移）；
- **定位 API**：`Taro.getLocation` / `Taro.startLocationUpdate` 显式指定 `type: 'gcj02'`，保证蓝点与轨迹完全重合。

---

## 2. 核心模块落地清单

| 模块 | 文件 | 职责 |
| --- | --- | --- |
| **后端地图叠加与空间索引** | [`server/geo_risk/map_overlay.py`](../server/geo_risk/map_overlay.py) | 迭代栈式 RDP 抽稀（每线 `≤ 360` 点、`~6 KB`）、相邻风险区间共享衔接点防断线、起终点与高危断崖点提取、`distanceToTrackKm`（点到轨迹线段最近距离）与 `ReportGeoIndex` 去重空间检索。 |
| **公开实测种子库** | [`server/public_reports_seed.json`](../server/public_reports_seed.json) | 由 3 条真实 GPX 通过 `open-geo-v7` 生成并全部通过完整性校验，容器冷启动即有可交互实测报告。 |
| **报告适配器 & API 网关** | [`server/geo_risk/report_adapter.py`](../server/geo_risk/report_adapter.py)<br>[`server/app.py`](../server/app.py) | 生成报告自动附带 `mapOverlay` 并实时写入索引；新增 `GET /api/reports/nearby`、`GET /api/reports/{id}/map-overlay`，`/api/reports/{id}` 同步支持种子报告查询。 |
| **前端坐标与临近引擎** | [`src/utils/geoMap.ts`](../src/utils/geoMap.ts) | `wgs84ToGcj02` / `gcj02ToWgs84`、离线分析 `buildLocalMapOverlay`、按风险区拆分 `buildWeappRiskPolylines`（纯色主线、`unknown` 虚线、`level: 'abovelabels'`）、Phase 2 `evaluateLiveProximity` 实时贴合/偏航/前方高危段预警。 |
| **本地历史与融合检索** | [`src/services/reportHistory.ts`](../src/services/reportHistory.ts)<br>[`src/store/reportStore.ts`](../src/store/reportStore.ts)<br>[`src/pages/index/index.tsx`](../src/pages/index/index.tsx) | 自动将用户分析完成的报告持久化到 Storage（限 10 条 / `< 450 KB` 安全界内）；地图页实时融合服务端公开库与本地历史，按 `reportId` 去重，已获取实时定位时严格过滤距当前位置 `> 50 km` 的报告并按距轨迹距离升序排序；首页「历史查询」同步展示真实记录。 |
| **API 客户端与离线兜底** | [`src/services/openGeoApi.ts`](../src/services/openGeoApi.ts)<br>[`src/data/mapSeedReports.ts`](../src/data/mapSeedReports.ts) | 新增 `fetchNearbyReports`、`fetchReportMapOverlay`（内存缓存）、`fetchMiniappReportById`；无网或未配后端时回退至仅 `22.6 KB` 的精选离线地图卡片。 |
| **地图标点与图标静态拷贝** | [`src/assets/map/`](../src/assets/map/)<br>[`config/index.ts`](../config/index.ts) | 8 枚轨迹标点 PNG + 地图控件与卡片纯图标 PNG 通过 Taro `copy.patterns` 原样拷贝至 `dist/assets/map/`，彻底规避微信原生 `<Map>` 不支持 base64 `iconPath` 的真机坑。 |
| **实时地图页（Phase 1 + 2）** | [`src/pages/examples/index.tsx`](../src/pages/examples/index.tsx)<br>[`src/pages/examples/index.module.scss`](../src/pages/examples/index.module.scss) | 对齐 `main` 视觉规范：免费原生腾讯地图 + 固定位置纯图标悬浮工具栏（图层切换、定位）、前台 GPS 跟踪（切后台自动 `stopLocationUpdate` 省电）、居中悬浮动态比例尺、底部带白色渐变遮罩的横向 `<ScrollView>` 卡片组（选中卡片以底色区分无边框，标题左侧风险色圆点 + 单行省略，第三行左对齐定位图标与「距 xx m」，右侧独立大尺寸纯报告图标按钮；拖动/缩放或点击地图时卡片与渐变遮罩向下收起，底部居中展示临近风险提示，右侧与定位按钮居中对齐展示同圆角「▲·数量」按钮，点击重新升起卡片组）。 |
| **权限配置** | [`src/app.config.ts`](../src/app.config.ts) | 声明 `permission['scope.userLocation']` 与 `requiredPrivateInfos: ['getLocation', 'startLocationUpdate', 'onLocationChange']`（不申请后台定位）。 |

---

## 3. 微信上线前合规核对清单

1. **公众平台接口申请**：在「小程序后台 → 开发管理 → 接口设置」中申请开通 `wx.getLocation`、`wx.startLocationUpdate`、`wx.onLocationChange`（提交实时地图页带定位与附近路线展示的录屏；类目建议包含「体育/户外」或「旅游/出行」）。
2. **用户隐私保护指引**：在 MP 后台补充「收集你的位置信息」用途说明，与 [`src/app.config.ts`](../src/app.config.ts) 保持一致。
3. **无定位权限降级已就绪**：若用户拒绝授权或审核未通过，页面自动加载精选实测库与本地历史卡片并支持点击切换风险叠加，不会白屏或阻塞。
