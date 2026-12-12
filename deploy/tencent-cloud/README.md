# Trail-True-Graph 腾讯云服务器生产部署指南

本目录提供一套直接适配 `feat/open-geo-v7-engine` 后端的 Docker + Nginx HTTPS 生产部署配置，无需改动任何业务代码。

---

## 一、腾讯云服务器选购与基础准备

1. **推荐机型**：腾讯云**轻量应用服务器（Lighthouse）**
   - 规格：`2核 4G`（最稳妥，Open-Geo 多图层并发分析充裕）或 `2核 2G`（个人早期足够），系统盘 `40GB+` SSD。
   - 镜像：**Ubuntu 24.04 LTS**（或 Ubuntu 22.04 LTS）。
   - 地域：中国大陆地域（上海/广州/北京，方便 ICP 备案）。
2. **防火墙放行端口**：在腾讯云控制台 → 轻量服务器 → 防火墙，仅放行 `22`（SSH）、`80`（HTTP 跳转/证书签发）、`443`（HTTPS）；**不要**对外放行 `4180`。
3. **域名与备案**：
   - 在腾讯云 DNSPod 添加一条 `A` 记录，将子域名（如 `api.yourdomain.com`）指向服务器公网 IP。
   - 确保该主域名已完成 **ICP 备案**（微信小程序 `request 合法域名` 强制要求已备案 HTTPS 域名）。

---

## 二、服务器环境安装（首次执行一次）

SSH 登录服务器后执行：

```bash
sudo apt-get update
sudo apt-get install -y git curl nginx ca-certificates

# 安装 Docker 与 Compose 插件（如购买的是腾讯云 Docker 应用镜像可跳过）
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER"
# 重新登录 SSH 使 docker 组权限生效，或临时执行 newgrp docker
```

---

## 三、拉取代码并启动后端容器

```bash
sudo mkdir -p /opt/trail-true-graph
sudo chown "$USER:$USER" /opt/trail-true-graph

git clone -b feat/open-geo-v7-engine https://github.com/jacolee17/Trail-True-Graph.git /opt/trail-true-graph
cd /opt/trail-true-graph

# 1. 创建生产环境配置（可选填入 ARK_API_KEY；留空也可运行纯开源 Open-Geo v7）
cp deploy/tencent-cloud/server.env.example deploy/tencent-cloud/server.env
nano deploy/tencent-cloud/server.env

# 2. 一键构建启动并验证健康检查
chmod +x deploy/tencent-cloud/deploy.sh
SKIP_GIT_PULL=1 ./deploy/tencent-cloud/deploy.sh
```

看到 JSON 输出且包含 `"status": "ok"` 即表示后端已在宿主机 `127.0.0.1:4180` 正常运行，数据持久化在 `deploy/tencent-cloud/runtime/`。

---

## 四、配置 Nginx HTTPS 反向代理

### 方案 A：使用 Certbot 自动签发并自动续期免费证书（最省心）

```bash
sudo apt-get install -y certbot python3-certbot-nginx
sudo mkdir -p /var/www/certbot /var/www/wechat-verify

# 1. 先签发证书（把 api.yourdomain.com 换为你的域名）
sudo certbot certonly --nginx -d api.yourdomain.com

# 2. 复制并修改 Nginx 配置
sudo cp /opt/trail-true-graph/deploy/tencent-cloud/nginx.conf.template /etc/nginx/sites-available/trail-true-graph
sudo nano /etc/nginx/sites-available/trail-true-graph
```

把配置中的 `api.yourdomain.com` 替换为你的真实域名，并把两行证书路径改为：

```nginx
ssl_certificate     /etc/letsencrypt/live/api.yourdomain.com/fullchain.pem;
ssl_certificate_key /etc/letsencrypt/live/api.yourdomain.com/privkey.pem;
```

### 方案 B：使用腾讯云控制台免费 SSL 证书

在腾讯云「SSL 证书」申请免费证书，下载 **Nginx 版本**压缩包，将 `.crt` 与 `.key` 上传到 `/etc/nginx/ssl/` 并按 `nginx.conf.template` 里的文件名对应即可。

### 启用配置并验证 HTTPS

```bash
sudo ln -sf /etc/nginx/sites-available/trail-true-graph /etc/nginx/sites-enabled/trail-true-graph
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t && sudo systemctl reload nginx

# 公网 HTTPS 验证
curl -fsS https://api.yourdomain.com/api/health
```

---

## 五、微信公众平台配置与小程序生产包编译

1. **微信公众平台（`mp.weixin.qq.com`）**
   - 「开发管理 → 开发设置 → 服务器域名」：将 `https://api.yourdomain.com` 加入 **`request 合法域名`** 与 **`uploadFile 合法域名`**。
   - 「开发管理 → 接口设置」：开通 `wx.getLocation`、`wx.startLocationUpdate`、`wx.onLocationChange`。
   - 「设置 → 服务内容声明 → 用户隐私保护指引」：补充位置信息与文件上传用途并提交审核生效。
   - **从手机本地上传说明**：
     - **个人主体小程序（默认推荐）**：无需配置业务域名，默认启用 **「浏览器临时链接上传」**（自动生成 15 分钟单次上传链接 `/u/<token>`，切回微信自动同步分析）以及微信 **「聊天素材打开」**（`supportedMaterials`，聊天内直接用本小程序打开 `.gpx`/`.kml`）。
     - 若为**企业/个体主体**且希望把「从手机上传」改为小程序内嵌 `<WebView>`：在「业务域名」配置 `api.yourdomain.com`，将微信校验文件 `MP_verify_xxxx.txt` 放到 `/var/www/wechat-verify/`，并在打包时显式传入 `TARO_APP_ENABLE_WEBVIEW_UPLOAD=true`。

2. **本地编译正式小程序包并上传**

```bash
# 个人主体小程序（默认启用浏览器临时链接上传 + 聊天素材打开 + 微信聊天选取）
WEAPP_APPID=wx你的正式AppID \
TARO_APP_API_BASE=https://api.yourdomain.com \
npm run build:weapp

# 企业/个体主体（已配置业务域名，启用内嵌 WebView 手机上传）
WEAPP_APPID=wx你的正式AppID \
TARO_APP_API_BASE=https://api.yourdomain.com \
TARO_APP_ENABLE_WEBVIEW_UPLOAD=true \
npm run build:weapp
```

然后用微信开发者工具导入 `dist/` 点击「上传」（或使用内置 `npm run upload:weapp` 上传），在微信公众平台设为体验版真机验证后即可提交审核上线。

---

## 六、日常更新与运维命令

```bash
# 一键拉取最新代码并零配置重建后端（保留 runtime 数据）
cd /opt/trail-true-graph && ./deploy/tencent-cloud/deploy.sh

# 查看实时日志
cd /opt/trail-true-graph/deploy/tencent-cloud && docker compose logs -f --tail=100

# 备份历史报告与空间索引
tar -czf ~/trail-backup-$(date +%F).tar.gz -C /opt/trail-true-graph/deploy/tencent-cloud/runtime reports reports_geo_index.json
```

> **提示（国内原生逆地理编码与加速）**：
> - **替换海外 Nominatim 地名反查（推荐）**：在 `deploy/tencent-cloud/server.env` 中填入 `AMAP_WEB_KEY`（高德 Web 服务 Key，支持单次批量反查 `<60ms`）和/或 `TENCENT_MAP_KEY`（腾讯位置服务 WebService Key），可选 `AMAP_WEB_SECRET` / `TENCENT_MAP_SK` 签名与 `TRAIL_GEOCODE_PROVIDER=auto|amap|tencent`。中国大陆轨迹自动完成 WGS-84 → GCJ-02 纠偏，海外轨迹自动回落 Nominatim / BigDataCloud。
> - **海外 OSM / DEM 加速**：首次分析某条新轨迹时若日志出现 Overpass / Copernicus DEM 请求超时，可在 `server.env` 中配置 `HTTP_PROXY` / `HTTPS_PROXY` + `NO_PROXY=127.0.0.1,localhost,ark.cn-beijing.volces.com,restapi.amap.com,apis.map.qq.com`，再执行 `docker compose up -d` 立即生效；已抓取区域会自动缓存到 `runtime/geo-cache/`，二次分析无需重复拉取。
