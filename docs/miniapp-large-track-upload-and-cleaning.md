# 微信小程序超大轨迹上传上限调查与「零精度损失」端侧清洗落地方案

> **背景**：此前小程序端在 [`src/utils/routeParser.ts`](../src/utils/routeParser.ts) 中硬编码了 `8 MB` / `50,000 点` 上限，导致多日重装或手表 1 秒打点轨迹（如实测 14.90 MB / 58,316 点的伊犁 COROS GPX）无法上传。
>
> **核心结论**：
> 1. `8 MB` 拒收**是项目前端自设限制，不是微信小程序 API 限制**；但真机链路在**内存解析**、**Storage 1 MB 单 key 上限**与 **10 MB 级网络大包**上存在真实物理约束。
> 2. 实测证明：**完全不需要删有效点或四舍五入坐标**——在小程序端做 **256 KB 分片流式无损去冗余**（剥离 `<extensions>`、空白缩进、逐点 `<time>` 并聚合 ~250 B 溯源摘要）+ **轻量 `fflate` 无损 gzip 传输压缩**，即可把 **14.90 MB 轨迹压到 `1.60 MB` 紧凑 JSON（`-89.3%`），再压到 `397 KB` 二进制 gzip 上传体（总降幅 `-97.40%`）**，且里程、平滑累爬/累降、50m 前向最大坡度、断崖事件数、溯源核验与四维风险评分与原始 GPX **100% 比特级零偏差**。

---

## 1. 微信小程序上传全链路 5 层上限调查

| 环节 | 微信官方 / 运行时真实上限 | 改造前痛点 | 改造后状态 |
| --- | --- | --- | --- |
| **1. 选取文件与临时目录**<br>`wx.chooseMessageFile` | API 本身无硬字节上限，受微信聊天单文件上限制约（通常 200 MB～1 GB）；临时文件目录不限容量；本地缓存/用户文件总计上限 **200 MB**。 | 仅选完直接整包读取；取消选择器会误弹错误框。 | 放宽至原始文件 **≤ 50 MB**；前置校验扩展名与大小；超过 2 MB 自动展示读取 Loading；用户主动取消静默返回。 |
| **2. 读取与 XML 解析**<br>`FileSystemManager` + JS 堆 | `readFileSync` 无明文 MB 上限，但 **iOS JSCore 内存敏感**：整包 UTF-8 字符串 + DOM 建树可膨胀 **8～15×**（15 MB XML 峰值易超 150 MB 触发 `onMemoryWarning`/闪退）。<br>基础库 `≥2.10.0` 支持按 `(position, length)` 分片读取。 | [`routeImport.ts`](../src/services/routeImport.ts) 整包 `readFileSync` + `fast-xml-parser` DOM 建树；[`routeParser.ts`](../src/utils/routeParser.ts) 硬拦 `8 MB` / `50,000 点`。 | **256 KB 分片流式状态机**（`RouteStreamCleaner` + `Utf8ChunkDecoder`），零 DOM 建树，峰值内存 `< 10 MB`，每 4 片让出主线程防动画卡顿；监听 `onMemoryWarning` 释放缓冲。 |
| **3. 本地 Storage**<br>`wx.setStorageSync` | 官方硬上限：**单个 key 最大 1 MB，总计 10 MB**。 | 早期版本依赖 `Storage` 传递 `pendingRoute`，>5,000 点即爆 1 MB 限制。 | 改为模块内存态传递（`getPendingImportedRoute()`），**全链路严禁将全量 `points` 写入 Storage**。 |
| **4. 网络上传通道**<br>`wx.request` / `wx.uploadFile` | 微信官方 `miniprogram-file-uploader` 指出 `wx.uploadFile` 存在约 **10 MB** 单次瓶颈；`wx.request` 传未清洗 XML 会因 JSON 转义再膨胀 15%+，且易触发反向代理默认 `client_max_body_size`（Nginx 默认 `1m`）。 | [`openGeoApi.ts`](../src/services/openGeoApi.ts) 将未清洗原始 XML 整包塞进 JSON Body。 | 改传无损 **`compact-route/1.0`** 紧凑 JSON，并在 `≥ 32 KB` 时经 [`gzipUpload.ts`](../src/utils/gzipUpload.ts) 调用 `fflate.gzipSync`（`level: 1`）发送 `ArrayBuffer` + `Content-Encoding: gzip`（14.90 MB → `1.60 MB` → **`397 KB`**）；若中间网关拒收 gzip 自动回退明文 JSON；POST 超时 `30s`、轮询放宽至 `120` 次。 |
| **5. 后端接收与离线兜底** | 自建后端可控；但前端离线兜底 `analyzeRoute` 需能承载 150,000 点不卡死。 | 离线 [`routeAnalyzer.ts`](../src/utils/routeAnalyzer.ts) 对每 5 km 段重复 `points.filter`（`O(段数 × 点数)`）。 | 后端保留 `MAX_BODY_BYTES = 32 MB` 与 200,000 点上限，支持 `gzip`/`x-gzip` 有界解压与 `compact_route` 免 XML 解析直通；离线 `routeAnalyzer.ts` 优化为**单遍 `O(n)` 线性扫描**（58,316 点仅 78 ms）。 |

---

## 2. 实测数据对比：为何选择「零删点无损清洗 + fflate 无损 gzip」

对仓库 3 条真实 GPX 做字节剖析（以 **14.90 MB / 58,316 点伊犁 COROS 实测轨迹** 为例）：
- `<extensions>`（心率、实时累计距离等传感器扩展）：**8,423 KB（55.2%）**
- XML 缩进与换行空白：**3,549 KB（23.3%）**
- 逐点 `<time>` 标签文本：**1,879 KB（12.3%）**
- 以上三项合计 **90.8%** 均为风控评分无需逐点存储的冗余载荷。

同时实测表明：**哪怕只做 6 位小数四舍五入或 `< 0.5m` 静止漂移去重，都会轻微改变 25m 等距重采样落点**，引入 10–30 m 累爬偏差或单处陡坎计数抖动；而 **零删点无损去壳 + `fflate` RFC 1952 无损 gzip 压缩** 的误差严格为 `0`：

| 轨迹（原始大小 / 点数） | 端侧流式清洗耗时 | `compact-route/1.0` JSON | `fflate` gzip (`level=1`) / 耗时 | 总体积降幅 | 里程 / 累爬 / 累降 / 50m 最大坡 / 断崖数误差 | 溯源体检（心率 / 天数 / 移动时长） |
| --- | --- | --- | --- | --- | --- | --- |
| **伊犁长线**<br>`15,258.0 KB` / `58,316` 点 | `415 ms`（纯JS回退 `587 ms`） | `1,639.7 KB` | **`397.0 KB`** / `136.5 ms` | **`-97.40%`** | **`0.00%` 全等**（`55.76 km` / `3245 m` / `2367 m` / `48.1%` / `2` 处） | **`123.5/160.0` · `3天` · `17.65h` 全等** |
| **麻田岭 B 队**<br>`447.9 KB` / `5,838` 点 | `37 ms` | `160.2 KB` | **`39.8 KB`** / `11.6 ms` | **`-91.10%`** | **`0.00%` 全等**（`38.94 km` / `2397 m` / `2815 m` / `80.0%` / `21` 处） | 15 个路标全数无损保留 |
| **香山 SN 线**<br>`374.0 KB` / `4,960` 点 | `34 ms` | `138.6 KB` | **`35.8 KB`** / `7.7 ms` | **`-90.42%`** | **`0.00%` 全等**（`16.15 km` / `990 m` / `990 m` / `51.2%` / `1` 处） | 规划/无时间戳全等，去 30 个全等重复点 |

### 2.1 `fflate` gzip 上传为什么「绝对不影响」分析结果？

1. **严格比特级无损（RFC 1952 DEFLATE）**：`gzip` 属于传输层无损压缩，只改变 HTTP 报文在线路上的字节编码，不修改任何坐标精度、点序或 JSON 字段；后端 [`server/app.py`](../server/app.py) 在 `json.loads()` 之前通过 Python 标准库 `gzip.GzipFile` 完整解压，还原出的 UTF-8 字节流与前端压缩前 **100% 逐字节相等**（已通过 `Buffer.compare === 0` 与 live `open-geo-v7` 评分校验）。
2. **仅同步压缩、零 Worker 依赖、树摇极小**：只按需导入 `import { gzipSync } from 'fflate'`（Webpack 5 树摇后约 4–5 KB minified），不依赖浏览器 `Worker`/`Blob`，UTF-8 编码内置原生 `TextEncoder` + 兼容老 iOS 的纯 JS 代理对回退（[`encodeUtf8`](../src/utils/gzipUpload.ts)）。
3. **选用 `level: 1` 的工程原因**：实测对坐标数组 JSON，`level=1`（`397.0 KB / 136.5 ms`）比 `level=6`（`401.2 KB / 233.3 ms`）**更快近 1 倍且体积还略小**，降低真机主线程占用。
4. **严格边界保护 + 自动明文回退**：
   - `Uint8Array` 转 `ArrayBuffer` 时严格按 `byteOffset` / `byteLength` 精确切片，防止携带底层多余字节导致服务端 `INVALID_GZIP`；
   - 小于 `32 KB` 的轨迹直接明文发送，跳过压缩开销；
   - 若上游网关/WAF 拒收压缩请求体（返回 `415`/`501`/`400 INVALID_GZIP`/`400 INVALID_JSON` 或非超时传输异常），[`openGeoApi.ts`](../src/services/openGeoApi.ts) 自动静默回退一次明文 JSON 重试，确保线上零回归。

---

## 3. 保守清洗规则与 `compact-route/1.0` 协议

### 3.1 清洗边界（绝不牺牲准确性）

1. **安全剥离（逐点级）**：`<extensions>` 全部传感器节点、XML 缩进/换行/注释、KML `<Style>` / `<StyleMap>` 样式块、逐点 `<time>` 字符串。
2. **仅去数学绝对无影响重复点**：仅跳过前后**经度、纬度、海拔完全相等**（`lat === prevLat && lon === prevLon && ele === prevEle`）的相邻死点；**不做坐标舍入、不做空间距离抽稀、不做 RDP 简化**。
3. **完整保留所有业务与溯源信息**：
   - 原始浮点精度的 `[lat, lon, ele]` 坐标序列；
   - 全部路标 `<wpt>` / KML `<Point>`（含名称与海拔）；
   - 流式扫描实时聚合的 **`provenance` 溯源摘要（~250 B）**：`raw_point_count`、`cleaned_point_count`、`duplicate_points_removed`、`has_trackpoint_timestamps`、`timestamp_ratio`、`start_time_utc`、`end_time_utc`、`elapsed_hours`、`moving_hours`、`days_spanned`、`speed_p95_kmh`、`high_speed_segments_gt25kmh`、`has_hr`、`hr_avg`、`hr_max`、`source_classification`。
4. **极端异常文件保守拦截（不偷偷抽稀变形）**：
   - 原始文件上限：**`50 MB`**（[`MAX_RAW_ROUTE_FILE_BYTES`](../src/utils/routeParser.ts)）；
   - 无损有效点数上限：**`150,000` 点**（[`MAX_CLEANED_ROUTE_POINTS`](../src/utils/routeParser.ts)）；
   - 紧凑 JSON 上传上限：**`8 MB`**（[`MAX_COMPACT_UPLOAD_BYTES`](../src/utils/routeParser.ts)）；
   - 超出以上阈值（通常为整年/几十条路线合集导出文件）直接友好提示用户拆分单条路线，避免暗中抽稀造成断崖漏检或里程失真。

### 3.2 `compact-route/1.0` 传输数据结构

```json
{
  "schema": "compact-route/1.0",
  "file_name": "伊犁哈萨克自治州徒步20260610094727.gpx",
  "track_name": "伊犁哈萨克自治州徒步20260610094727",
  "track_type": "gpx",
  "creator": "COROS",
  "metadata_time": "2026-06-10T01:47:28Z",
  "original_size_bytes": 15624161,
  "provenance": {
    "raw_point_count": 58316,
    "cleaned_point_count": 58316,
    "duplicate_points_removed": 0,
    "has_trackpoint_timestamps": true,
    "timestamp_ratio": 1.0,
    "start_time_utc": "2026-06-10T01:47:28.000Z",
    "end_time_utc": "2026-06-12T10:15:00.000Z",
    "elapsed_hours": 56.46,
    "moving_hours": 17.65,
    "days_spanned": 3,
    "speed_p95_kmh": 5.42,
    "high_speed_segments_gt25kmh": 0,
    "has_hr": true,
    "hr_avg": 123.5,
    "hr_max": 160.0,
    "source_classification": "real_recorded_activity"
  },
  "wpts": [[44.2121723, 81.2876702, 1290, "起点"]],
  "pts": [[44.2121723, 81.2876702, 1290], [44.2121811, 81.2876790, 1290]]
}
```

---

## 4. 全链路适配核查清单

### 4.1 代码链路已逐环检查并完成适配

| 链路节点 | 文件 | 核查结果与已落地适配 |
| --- | --- | --- |
| **类型定义** | [`src/types/route.ts`](../src/types/route.ts) | 新增 `CompactRouteProvenance` 与 `CompactRoutePayload`。 |
| **流式无损清洗器** | [`src/utils/routeParser.ts`](../src/utils/routeParser.ts) | 彻底移除 `fast-xml-parser` DOM 解析与 `8 MB`/`50,000 点` 拦截；实现 `Utf8ChunkDecoder`（优先原生 `TextDecoder`，老 iOS 批量纯 JS 回退）+ `RouteStreamCleaner`（支持 GPX 与 KML 超长 `<coordinates>` 流式切分）。 |
| **无损 Gzip 上传编码器** | [`src/utils/gzipUpload.ts`](../src/utils/gzipUpload.ts) | 接入轻量 `fflate.gzipSync`（`level: 1`，阈值 `≥ 32 KB`），内置兼容老 iOS 的 `encodeUtf8` 与精确 `ArrayBuffer` 切片。 |
| **分片读取与内存管理** | [`src/services/routeImport.ts`](../src/services/routeImport.ts) | 微信聊天 / 系统文件 / H5 三条通道统一走 256 KB 分片流式清洗 + 每 4 片让出主线程；>2 MB 自动展示读取 Loading；保留取消选文件信号不被吞掉；注册 `Taro.onMemoryWarning`；不保留多 MB 原始 XML。 |
| **上传页取消处理** | [`src/pages/index/index.tsx`](../src/pages/index/index.tsx) | 识别 `chooseMessageFile:fail cancel`，用户取消选文件时不误弹报错弹窗。 |
| **居中分析弹窗** | [`src/components/AnalyzingModal/index.tsx`](../src/components/AnalyzingModal/index.tsx) | 优先读取内存态 `compactRoute` 提交后端，彻底摆脱 `setStorageSync` 1 MB 上限；同时兼容 `/miniapp-upload` 外部 `jobId` 轮询；取消或完成后即时清空内存引用。 |
| **离线兜底几何分析** | [`src/utils/routeAnalyzer.ts`](../src/utils/routeAnalyzer.ts) | 重构为单遍 `O(n)` 线性索引，58,316 点耗时 `78 ms`；输出剖面恒为 `≤ 180` 点。 |
| **API 客户端** | [`src/services/openGeoApi.ts`](../src/services/openGeoApi.ts) | 新增 `analyzeCompactRouteWithOpenGeo()`，自动启用 `Content-Encoding: gzip` 上传并在网关拒收时无缝回退明文 JSON；POST 超时 `30s`，轮询放宽至 `150` 次（`1.2s` 间隔，约 180s）。 |
| **后端 API 网关与桥接页** | [`server/app.py`](../server/app.py) | `POST /api/analyze` 同时兼容原始 `content` XML 与 `compact_route/1.0`；支持 `gzip`/`x-gzip` 有界解压（上限 `32 MB` 防压缩炸弹）、CORS 放行 `Content-Encoding`、不支持压缩格式返回 `415`；WebView `/miniapp-upload` 同步支持浏览器原生 `CompressionStream('gzip')` 压缩上传；旧 LLM 模型与路线库自动经 `compact_route_to_gpx()` 兼容。 |
| **后端地信解析与缓存** | [`server/geo_risk/gpx_parser.py`](../server/geo_risk/gpx_parser.py)<br>[`server/geo_risk/report_adapter.py`](../server/geo_risk/report_adapter.py) | 新增 `parse_and_analyze_compact_route()` 与 `compact_route_to_gpx()`；因 25m 重采样比特级一致，`.runtime/geo-cache/` 与原始 GPX **100% 互通命中**。 |
| **报告渲染与 Store** | [`src/utils/riskEngine.ts`](../src/utils/riskEngine.ts)<br>[`src/store/reportStore.ts`](../src/store/reportStore.ts) | `RiskReport` 只保留 `profilePoints`（`≤180` 点），无 `setData` 体积超标风险。 |

---

## 5. 生产部署：反向代理 / 网关配置指南

项目 [`Dockerfile`](../Dockerfile) 默认在容器内监听 **`TRAIL_PORT=4180`**。虽然接入 `fflate` gzip 后 15 MB GPX 上传体已降到 `397 KB`，但考虑 **150,000 点极限路线（gzip 约 1–2 MB）** 以及 **网关拒收 gzip 时回退明文 JSON（最高 8 MB）**，反向代理层仍建议按以下标准配置：

### 5.1 Nginx（自建 Linux 服务器最常见）

在对应的 `server { ... }` 块中配置（上游端口与 [`Dockerfile`](../Dockerfile) 的 `4180` 对齐）：

```nginx
server {
    listen 443 ssl http2;
    server_name api.yourdomain.com;

    ssl_certificate     /etc/letsencrypt/live/api.yourdomain.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/api.yourdomain.com/privkey.pem;
    ssl_protocols       TLSv1.2 TLSv1.3;

    # 1. 放宽请求体上限（默认仅 1m，务必调到 16m 或 32m 与后端 MAX_BODY_BYTES 对齐）
    client_max_body_size 16m;
    client_body_buffer_size 512k;
    client_body_timeout 60s;

    # 2. 对响应开启 gzip（加速报告 JSON 下载），不影响请求体透传
    gzip on;
    gzip_types application/json text/plain text/html;
    gzip_min_length 1024;

    # 3. API 与 WebView 文件上传桥接页统一转发至 Python 后端（默认 4180）
    location ~ ^/(api/|miniapp-upload$) {
        proxy_pass http://127.0.0.1:4180;
        proxy_http_version 1.1;

        # 保留原始请求头（Nginx 默认原样透传 Content-Encoding: gzip 与原始二进制 body 给 Python 后端解压）
        proxy_set_header Host              $host;
        proxy_set_header X-Real-IP         $remote_addr;
        proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;

        # 超时设置（冷缓存长线 DEM/OSM 首次抓取时保持足够读取余量）
        proxy_connect_timeout 15s;
        proxy_send_timeout    60s;
        proxy_read_timeout    120s;

        # 关闭响应缓冲利于轮询实时返回
        proxy_buffering off;
    }
}
```

配置完成后执行重载校验：
```bash
sudo nginx -t && sudo systemctl reload nginx
```

> **注意**：Nginx 默认**不会**解压客户端发来的 `Content-Encoding: gzip` 请求体，而是原封不动透传给后端 `server/app.py` 解压——这正是我们期望的行为；**切勿**在 WAF/OpenResty 中误删 `Content-Encoding` 请求头却保留压缩字节（否则会触发后端 `INVALID_JSON`，虽有前端明文回退，但会多一次重试）。

### 5.2 Caddy（自动申请 HTTPS 证书方案）

```caddyfile
api.yourdomain.com {
    request_body {
        max_size 16MB
    }
    encode gzip zstd
    reverse_proxy 127.0.0.1:4180 {
        transport http {
            dial_timeout 15s
            response_header_timeout 120s
        }
    }
}
```

### 5.3 云网关 / 微信云托管注意点

- **阿里云 ALB / SLB、腾讯云 CLB**：默认均透传 `Content-Encoding: gzip` 与二进制 body，只需把「单次请求最大包体」调至 `≥ 16 MB`、「后端读取超时」调至 `≥ 120s`。
- **云 WAF（阿里云 WAF / 腾讯云 WAF / Cloudflare）**：部分 WAF 的「JSON 深度检测」规则若看不懂 `Content-Encoding: gzip` 请求体，可能放行或拦截返回 `400/415`；上线后可用 15 MB 实测轨迹抓包确认 `/api/analyze` 返回 `202`（如被 WAF 误拦，可针对 `/api/analyze` 关闭请求体深度 JSON 规则，或依赖前端已内置的自动明文 JSON 回退）。
- **微信云托管**：公网入口默认支持 HTTPS 与二进制 body；若通过 `wx.cloud.callContainer` 调用，需注意其网关有约 1–2 MB 单次调用体限制——此时 `fflate` gzip（15 MB GPX → `397 KB`）正好落在安全区内。
- **微信公众平台域名白名单**：在「小程序后台 → 开发管理 → 服务器域名 → `request` 合法域名」中配置 `https://api.yourdomain.com`（TLS 1.2+）。
- **`package.json` 依赖说明**：当前 `src/` 已不再引用 `fast-xml-parser`，后续可按需从 [`package.json`](../package.json) 移除以进一步瘦身小程序主包。

