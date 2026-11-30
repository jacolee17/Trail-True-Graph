# 修改记录 (Changelog)

本文件记录 Trail-True-Graph 的重要功能变更、Bug 修复与仓库维护记录。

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
