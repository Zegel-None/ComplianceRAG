# HANDOFF — Track C 本地 Web 工作台（packages/track_c_web_workbench）

> **[2026-12-26 状态同步 · 1:1 双栏核对已接入 PaddleOCR-VL-1.8 + Word `.docx` 渲染后端]**
> - Track A 后端已将默认 OCR 引擎升级为本机 GPU `PaddleOCR-VL-1.8 (0.9B)`，并经由真 Word `.docx` -> 无头 LibreOffice 渲染产出 `reconstructed_ocr.pdf` 与 `reconstructed_ocr.docx`；Track C 前端 22 个契约端点与 1:1 双栏核对视图零改动直接复用。

## 1. 视觉规范与技术栈边界
- **架构定位**：Google Workspace / Material 3 右侧伴生工作台（Right-Sidebar Companion UI，规范见同目录 `DESIGN.md`），适配 `360px–680px` 窄侧栏至桌面全屏视口。
- **技术栈**：React 19 + TypeScript 7 + Vite 8 + Tailwind CSS 4 + Vitest 5 + `pdfjs-dist` 6 + `diff-match-patch` + `katex`（worker/CMaps/标准字体/KaTeX `.woff2`/SVG 图标 100% 本地打包，**零外部 CDN / 零 Google Fonts 远程请求**）。
- **契约只读**：`src/api/types.ts` 与 `src/api/client.ts` 只读绑定 `contracts/ts/api_types.d.ts` 与 `contracts/ts/openapi.json` 全部 **22** 个强类型端点（严禁修改 `contracts/`，严禁渲染未接线假按钮）。

## 2. 模块化文件地图（Google Workspace M3 重构版）

### 全局壳层与基础组件
- `src/index.css`：`--cr-*` Google Workspace 浅色表面 Token、系统无衬线 + `tabular-nums` 等宽字体栈、窄栏细滚动条。
- `src/App.tsx`：**32px 顶部极简上下文条**（当前激活企业胶囊 `active-enterprise` 一键跳企业页）+ **36px Google Workspace 凸起文件夹四标签栏**（`知识库` | `预览器` | `企业与笔记` 含变动黄灯角标 | `备份`）。
- `src/app/router.tsx` & `src/app/providers.tsx`：`/workbench/*` History 路由与 `ApiClient` / `EnterpriseProvider` 上下文。
- `src/lib/shellSync.ts`：跨面板轻量事件通知（笔记消灯、企业切换、备份还原后即时同步顶部壳层胶囊与角标）。
- `src/components/icons.tsx`：纯本地离线 SVG 图标集（含标志性 `2:1` `#D93025` Google Red 实心右指条款定位红箭头 `RedLocatingArrow`，支持 `0.35` 透明度次级引用箭头）。
- `src/components/ui.tsx`：M3 `Button`（`primary`/`secondary`/`tonal`/`danger`/`ghost`）、`Card`、`Notice`、`Badge`（含 `superseded` 删除线态）与 `inputCls`。
- `src/components/PdfPageView.tsx` & `src/components/PdfExtraPageCanvas.tsx`：离线 `pdf.js` 渲染画布、页面左缘 `#D93025` 条款定位红箭头（`pdf-red-arrow`）与次级箭头（`pdf-sibling-red-arrow`）、`单页 / 连续` 瀑布流邻页画布、以及 `IMAGE_TO_TEXT` Google Blue `#0B57D0` 拖拽框选层。

### ① `知识库`（`/workbench/`，`src/panels/ingest/*`）
- `IngestPanel.tsx`：顶部可折叠批量入库台 + 下方 `知识库文档列表` / `OCR 抽检队列`（含待处置计数徽标）/ `1:1 双栏核对` 子视图切换器。
- `IngestConsole.tsx` & `IngestJobTelemetry.tsx`：可折叠批量入库表单、本机路径选择辅助（`POST /host/pick-paths` + 不支持时优雅降级手填）、`IngestJobStatus` 实时进度条与显存/耗时遥测。
- `DocsManager.tsx` & `DocRowItem.tsx`：`~172px` 左侧分面筛选栏（企业 / 文档角色 / 体裁适配器 / 启停状态）+ 右侧 `#F0F4F9` 胶囊搜索栏 + **无前置文件图标的 52px 双行高密度文档行**（首行标题+状态徽标，次行等宽 `norm_std_code · corpus_layer · genre_adapter`），支持任一文档一键进入 `双栏核对`、`PATCH /docs/{id}` 启停、行内 `replace_doc_id` 换版替旧（旧条款转 `SUPERSEDED`）与墓碑软删。
- `OcrTwinPageCompare.tsx`、`OcrTwinToolbar.tsx`、`OcrTwinSemanticCanvas.tsx`、`OcrSemanticPalette.ts`、`OcrHotfixInspector.tsx` & `OcrCandidateDiffList.tsx`：50%:50% 同步滚动与缩放（`75%~250%`）的 1:1 原件 PDF vs `reconstructed_ocr.pdf` 矢量重建双栏工作台（复用 `{doc_id}::reconstructed_pdf` 与 `{doc_id}::ocr_twin_manifest` 现有读取端点，零契约变更），提供 8 类语义色板 + 强条黑体红边、`全部色块 / 仅结构骨架 / 纯排版` 三态切换、`J`/`K` 跨页存疑瞬移、左图 `MISSED_INK` 框选补录、`diff-match-patch` 多引擎候选一键填入与离线 `KaTeX` 公式实时预览。
- `OcrReviewBoard.tsx` & `OcrDiagnosticBar.tsx`：覆盖全部上游与五路机械质检原因码（`MISSED_INK`、`GLYPH_MISMATCH`、`NUMERIC_DISAGREEMENT`、`TABLE_GRID_DRIFT`、`UNIT_DIMENSION_ANOMALY`、`CLAUSE_SEQUENCE_GAP`、`BROKEN_INTERNAL_REF` 等），支持行内抽检或直跳 `1:1 双栏核对`。

### ② `预览器`（`/workbench/reader`，`src/panels/reader/*`）
- `ReaderPanel.tsx`：全高 `#EDF2FA` 联动阅读舞台、`SOURCE_REMOVED_BY_USER` 墓碑友好降级、非 PDF（Word/Excel）沙盒 HTML / PNG 预览切换与 `ResizeObserver` 自适应窗口宽度计算。
- `ReaderToolbar.tsx`：40px 顶栏（`导览侧列` 开关、`#F0F4F9` 等宽深链胶囊输入、页码步进器、`记入书签笔记` 携 `?bookmark_uri=` 跳笔记台、`屏蔽此噪音条款/恢复检索`、`原地热修`）。
- `FloatingClauseNav.tsx`：左缘可折叠浮动条款与附图导览层（标准号、效力徽标、迷你 `#D93025` 红箭头标定当前 `clause_path`、保留强条加粗的正文与条文说明、`FigureGallery` 全屏缩放灯箱、交叉引用与当前企业书签锚点快跳）。
- `HotfixDrawer.tsx`：停靠式双模热修抽屉（`TEXT_FIX` / `IMAGE_TO_TEXT` + 4 格 `crop_bbox` 与 PDF 画布拖拽双向联动）。
- `PdfBottomBar.tsx`：32px 底部常驻控制栏（`单页 / 连续` 切换、`10%–500%` 连续缩放滑块、上弹式 `25%..150%` 预设与 `自适应窗口` 菜单）。

### ③ `企业与笔记`（`/workbench/enterprise`，`src/panels/enterprise/*`）
- `EnterprisePanel.tsx` & `EnterpriseSwitcher.tsx`：企业背景档案卡片列表与一键激活（`POST /enterprises/{id}/activate`）。
- `NotesBoard.tsx` & `NoteCard.tsx`：`企业私有 / 个人通用` 与 `OPEN_TODO / DONE` 双重分段筛选、接收预览器 `?bookmark_uri=` 自动预填、服务端直出 `has_doc_change_alert` 黄灯笔记自动置顶（零 `/reader/clause` N+1 请求）、一键 `ack_change_alert: true` 消灯与 `#0B57D0` 等宽锚点深链回跳。

### ④ `备份`（`/workbench/backup`，`src/panels/backup/*`）
- `BackupPanel.tsx`、`BackupWizard.tsx`、`BackupRestore.tsx`：模式 A（纯个人通用零企业残留）/ 模式 B（含指定或全部企业私有资产）分包导出向导 + `.zip` 虚线上传区一键挂载还原与 4 项重放回执。

## 3. 构建与门禁命令
```powershell
cd packages/track_c_web_workbench
npm run typecheck
npm run build
npx vitest run
node D:/Agent-Studio/gemigravity-mcp-harness/local-runtime/engines/stage-gate.mjs --target . --profile ts
cd ../..
.venv/Scripts/python.exe scripts/verify_fullstack_sync.py
```
