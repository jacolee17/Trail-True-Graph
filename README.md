# Trail-True-Graph

基于 GPX / KML 轨迹几何分析与跨平台公开路况证据的徒步路线风险评估工具（Python 后端 + 移动端原型 + Taro 前端）。

## 目录结构

```text
Trail-True-Graph/
├── server/          # Python 标准库后端（轨迹解析、几何分段、AI 证据检索、地名归段与风险评分）
├── prototype/       # 本地可运行的移动端 Web 原型
├── src/             # Taro + React + TypeScript 跨端小程序/H5 前端
├── scripts/         # 启动、离线分析与预览导出脚本
├── tests/           # Python 单元测试（unittest）
├── docs/            # 项目材料库（PRD、修改记录、设计文档、排障记录、验证报告）
│   ├── prd/         # 产品需求文档（PRD）
│   ├── changelog/   # 版本与代码修改记录
│   ├── debug-records/ # 问题排查与复盘记录
│   └── superpowers/ # 设计规格（specs）与实施计划（plans）
└── .env.example     # 环境变量配置示例
```

## 快速开始

### 1. 配置环境变量
```bash
cp .env.example .env
# 在终端中导出所需的环境变量，例如：
export ARK_API_KEY="your_ark_api_key"
```

### 2. 启动本地服务与原型
> Python 后端仅使用 Python 3 标准库，无需额外安装第三方依赖。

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
> 如需切换启动默认模型，可加 `TRAIL_DEFAULT_MODEL=agy-custom` 或 `TRAIL_DEFAULT_MODEL=gemini-2.5-flash`。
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
