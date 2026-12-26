# Track C → 契约演进与归档记录（只读对齐 `contracts/`）

> 状态：**全部历史提案（RFC-C00 ~ RFC-C07）已在 v2.2 全栈 22 端点单库强类型契约中 100% 闭环落地**。
> 前端严守「零臆造端点、零假按钮、零待契约占位」红线；`src/api/client.ts` 与 `contracts/ts/openapi.json` 及 `ComplianceRagApiEndpoints`（22 个端点）保持编译期与单测双向全等。

## 历史 RFC 闭环归档表（v0.1 → v2.2）

| 编号 | 早期缺口背景 | 已落地的正式契约端点 / 强类型模型 | Track C 前端接线位置 |
|---|---|---|---|
| RFC-C00 | 早期 15/17 端点口径差异 | OpenAPI 与 `ComplianceRagApiEndpoints` 统一收敛为 **22 个强类型端点** | `src/api/client.ts`、`src/api/client.test.ts` |
| RFC-C01 | 文档启停开关缺失 | `PATCH /api/v1/docs/{doc_id}`（`DocPatchRequest.is_enabled`） | `src/panels/ingest/DocsManager.tsx`、`DocRowItem.tsx` |
| RFC-C02 | 部分响应为弱类型 `dict` | 全部升级为强类型 Pydantic + TS 接口（`DocumentListItem`、`ReconstructPreviewResponse`、`HotfixResponse`、`NoteRecord`、`BackupRestoreResponse` 等） | `src/api/types.ts`（直引 `@contracts/api_types`） |
| RFC-C03 | 笔记变动黄灯存在前端 N+1 查询 | `GET /api/v1/notes` 服务端直出 `has_doc_change_alert` + `change_alert_hint`，`PUT /api/v1/notes` 支持 `ack_change_alert: true` 一键消灯（零 N+1） | `src/panels/enterprise/NotesBoard.tsx`、`NoteCard.tsx`、`src/App.tsx` |
| RFC-C04 | 早期临时草稿子库治理提案 | 已按单库只读架构收敛下线：全栈仅保留唯一永久库 `kb_store.db`（MCP 侧 `mode=ro` 物理只读）与分包备份/一键还原面板 | `src/panels/backup/BackupPanel.tsx`、`src/App.tsx` |
| RFC-C05 | OCR 未去章原图切片与回拼图端点 | `GET /api/v1/ocr-review/{alert_id}/crop.png` + `GET /api/v1/reader/artifacts/{artifact_id:path}` | `src/panels/ingest/OcrReviewBoard.tsx`、`src/panels/reader/FigureGallery.tsx` |
| RFC-C06 | 上传新版替换旧版（旧版置 `SUPERSEDED`） | `POST /api/v1/ingest/batch` 支持 `BatchIngestRequest.replace_doc_id` | `src/panels/ingest/DocsManager.tsx`、`DocRowItem.tsx` |
| RFC-C07 | 本机文件夹 / 多文件对话框选路径 + 备份还原 | `POST /api/v1/host/pick-paths`（不支持弹窗时优雅降级手填路径）+ `POST /api/v1/backup/restore` + `PATCH /api/v1/clauses/{clause_id}/mute` | `IngestConsole.tsx`、`BackupRestore.tsx`、`ReaderPanel.tsx` |

## 后续契约提案准则
- 若未来新增交互在 `contracts/ts/openapi.json` 中尚无对应路由，前端**严禁渲染置灰假按钮或空回调控件**，应省略该控件并在本文件新增开放 RFC 条目交由契约层先行扩充。

## 开放架构演进提案（ADR-001 已拍板 · 待排期进入开发）

| 编号 | 需求来源与目标 | 拟议契约 / 前端联动变更点 | 当前状态 |
|---|---|---|---|
| RFC-C08 | **ADR-001（2026-12-24）**：放弃多宿主私有右侧栏/内嵌 UI，全面统一为「Markdown 蓝字引证 + 单实例本地 Web HTML 管理与阅读工作台」 | ① 后端 `search_compliance_kb` 证据项预拼装标准 Markdown 蓝字锚点 `citation_markdown`（可选配 `/c/{short_id}` 短链跳转路由）并收紧本地写接口同源校验；② Track C `index.html` `<head>` 注入 `<1KB` `BroadcastChannel` 单实例防多开握手脚本，联动 `/workbench/reader` 无刷新切换条款红箭头定位 | **需求已定稿（待开发）** |
