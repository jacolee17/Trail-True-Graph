# 项目材料与文档中心 (`docs/`)

本目录集中存放 **Trail-True-Graph** 的所有产品需求文档（PRD）、代码修改记录、设计规格、实施计划、验证报告与问题排查记录。

## 目录规范

| 目录 / 文件 | 用途 |
| --- | --- |
| [`prd/`](./prd/README.md) | 产品需求文档（PRD）、功能范围与交互说明 |
| [`changelog/`](./changelog/CHANGELOG.md) | 每次迭代与重要改动的修改记录（Changelog） |
| [`ui-backups/`](./ui-backups/) | 里程碑 UI 版本源码与交互预览快照备份 |
| [`debug-records/`](./debug-records/) | 线上/本地问题排查过程与根因复盘记录 |
| [`superpowers/specs/`](./superpowers/specs/) | 历史技术与交互设计规格文档 |
| [`superpowers/plans/`](./superpowers/plans/) | 分阶段实施计划文档 |
| [`first-ai-prototype.md`](./first-ai-prototype.md) | 初版 AI 原型说明 |
| [`flash-v41-verification.md`](./flash-v41-verification.md) | DeepSeek V4.1 Flash 验证报告 |
| [`method-integrity-verification.md`](./method-integrity-verification.md) | 方法完整性校验报告 |
| [`report-detail-script-vs-llm-architecture.md`](./report-detail-script-vs-llm-architecture.md) | 报告详情页「固定脚本 + 按需轻量模型」低成本混合架构方案 |
| [`miniapp-large-track-upload-and-cleaning.md`](./miniapp-large-track-upload-and-cleaning.md) | 小程序超大轨迹上传上限调查与零精度损失端侧流式清洗方案 |
| [`live-risk-map-architecture.md`](./live-risk-map-architecture.md) | 实时地图（原生腾讯地图 + GPS 定位 + 附近报告横滑 + 通险风险 Overlay）Phase 1+2 架构与落地文档 |

## 新增材料命名建议

- **PRD**：放在 `docs/prd/` 下，建议命名 `YYYY-MM-DD-<feature>-prd.md`
- **修改记录**：追加到 `docs/changelog/CHANGELOG.md`，重大改动也可在 `docs/changelog/` 下单独建 `YYYY-MM-DD-<topic>.md`
- **排障记录**：放在 `docs/debug-records/` 下，建议命名 `YYYY-MM-DD-<issue>.md`
