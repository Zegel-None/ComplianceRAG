# HANDOFF — Track C 本地 Web 工作台（packages/track_c_web_workbench）

## 技术栈与边界
React 19 + TypeScript 7 + Vite 8 + Tailwind 4 + Vitest 5 + pdfjs-dist 6（worker/CMaps/字体全量本地打包，零外部 CDN）。
契约类型只读引用 `contracts/ts/api_types.d.ts`（别名 `@contracts/*`），严禁复制或改动 `contracts/`。

## 构建与质量门禁（在本目录执行）
- 依赖与测试：`npm ci && npm run typecheck && npm run build && npx vitest run`
- 本地开发：`npm run dev` → `http://127.0.0.1:5173/workbench/`（`/api` 代理至 `COMPLIANCE_RAG_DEV_PROXY_TARGET`，默认 `http://127.0.0.1:18765`）
- 静态门禁：`node D:\Agent-Studio\gemigravity-mcp-harness\local-runtime\engines\stage-gate.mjs --target . --profile ts`（`biome` + `knip` 0 fail）
- 实测 mock 冒烟（24 路由）：`$env:COMPLIANCE_RAG_LIVE_BASE="http://127.0.0.1:18765"; npx vitest run src/api/live.contract.test.ts`

## 构建产物与 SPA 挂载
- 产物：`dist/`（`index.html`、`assets/*`、`pdfjs/cmaps/*`、`pdfjs/standard_fonts/*`），`base` 固定 `/workbench/`。
- `integration_server` 将 `dist/` 挂载于 `/workbench/`，未命中静态文件回退 `index.html`（`.mjs` 以 `text/javascript` 返回）。
- 构建期环境变量：`VITE_COMPLIANCE_RAG_API_BASE`（默认空 = 同源）。

## v2.2 全量 24 端点与 4 面板闭环能力
`src/api/client.ts` 全量绑定 `contracts/ts/openapi.json` 全部 **24** 个强类型端点（`client.test.ts` 双向全等 + 类型穷尽校验）：

1. **① 批量入库与 OCR 抽检（`/workbench/`，`src/panels/ingest/*`）**
   - 异步批量入库进度轮询（`POST /ingest/batch` + `GET /ingest/jobs/{job_id}`）：实时进度条/计数/耗时/显存，完成后自动刷新文档表与异常队列，卸载清理定时器。
   - 本机选路径辅助（`POST /host/pick-paths`）：支持文件夹/文件追加，`supported=false` 优雅降级保留多行粘贴。
   - OCR 抽检台（`GET /ocr-review/queue`, `/reconstruct`, `/crop.png`, `POST /resolve`）：展示未去章原图切片（404 静默隐藏）、左原件高亮 + 右 1:1 `overlays` 置信度色阶与 `reconstructed_image_url` 视图切换；热修提交后依赖 `POST /reader/hotfix` 自动置 `FIXED` 不重复调 `/resolve`。
   - 文档资产管理（`GET/PATCH/DELETE /docs`）：启用中/已停用切换、单文档换版替旧（`replace_doc_id` 继承角色/企业，旧条款转 `SUPERSEDED`）、墓碑软删。

2. **② 离线原件阅读与热修（`/workbench/reader`，`src/panels/reader/*`, `src/components/PdfPageView.tsx`）**
   - 跨宿主深链：`?clause_id=` | `?anchor_uri=` | `?doc_id=&page=&bbox=` | `&highlight=`；`SOURCE_REMOVED_BY_USER` 友好降级。
   - 工程附图卡片与全屏缩放灯箱（`GET /reader/artifacts/{artifact_id}`），无切片时支持一键跳至 PDF 对应页高亮框。
   - 非 PDF（Word/Excel）HTML/PNG 预览视图（沙盒 `iframe` / 图片回退）。
   - `IMAGE_TO_TEXT` 画布鼠标拖拽框选：像素坐标实时换算为 TOPLEFT 归一化 `[x0,y0,x1,y1]`（4 位小数）回填 4 格数字框并支持双向微调。
   - 单条噪音条款屏蔽/恢复检索开关（`PATCH /clauses/{clause_id}/mute`）。

3. **③ 企业档案与零 N+1 书签笔记（`/workbench/enterprise`，`src/panels/enterprise/*`）**
   - 企业极简档案维护与一键激活（`GET/PUT /enterprises`, `POST /enterprises/{id}/activate`）。
   - 双层书签笔记（`GET/PUT /notes`）：彻底移除前端 N+1 轮询，直读 `has_doc_change_alert` 与 `change_alert_hint` 亮黄灯，支持「已复核·消除黄灯」（`ack_change_alert: true`）。

4. **④ 脱敏备份、一键还原与沙盒倒计时（`/workbench/backup`，`src/panels/backup/*`）**
   - 分包脱敏导出向导（`POST /backup/export`）+ `.zip` 一键挂载还原与重放统计展示（`POST /backup/restore`）。
   - 临时审稿沙盒状态与秒级 TTL 倒计时（`GET /sandbox/status`），物理清空（`POST /sandbox/purge`）后自动归零刷新。
