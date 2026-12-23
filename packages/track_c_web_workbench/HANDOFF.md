# HANDOFF — Track C 本地 Web 工作台（packages/track_c_web_workbench）

## 技术栈
React 19 + TypeScript 7 + Vite 8 + Tailwind 4 + Vitest 5 + pdfjs-dist 6（worker/CMaps/字体全部本地打包，零 CDN）。
契约类型只读引用 `contracts/ts/api_types.d.ts`（别名 `@contracts/*`），未复制、未改动契约。

## 命令（在本目录执行）
- `npm install` → `npm run typecheck && npm run build && npx vitest run`
- 开发：`npm run dev` → http://127.0.0.1:5173/workbench/（`/api` 代理到 `RAG8_DEV_PROXY_TARGET`，默认 `http://127.0.0.1:18765`）
- 静态门禁：`node D:\Agent-Studio\gemigravity-mcp-harness\local-runtime\engines\stage-gate.mjs --target . --profile ts,sec`

## 构建产物
- 目录：`dist/`（`index.html`、`assets/*`、`pdfjs/cmaps/*`、`pdfjs/standard_fonts/*`），约 4 MB。
- `base` 固定为 `/workbench/`：integration_server 须把 `dist/` 挂载在 `/workbench/`，并对 `/workbench/*` 未命中静态文件的请求回退 `index.html`（SPA 路由：`/workbench/`、`/workbench/reader`、`/workbench/enterprise`、`/workbench/backup`）。
- `.mjs`（pdf.worker）须以 `text/javascript` MIME 返回。

## API baseURL / 环境变量
| 变量 | 作用 | 默认 |
|---|---|---|
| `VITE_RAG8_API_BASE`（构建期） | API 源，如 `http://127.0.0.1:18765` | 空 = 同源（推荐：与 `/api/v1/*` 同进程托管） |
| `RAG8_DEV_PROXY_TARGET`（dev/preview） | `/api` 代理目标 | `http://127.0.0.1:18765` |

## 深链入口（面板 2）
`/workbench/reader?clause_id=…` | `?anchor_uri=omega://…` | `?doc_id=…&page=41&bbox=0.1,0.2,0.88,0.35`（bbox 也接受 JSON 数组）| 可选 `&highlight=文本`。
优先级：URL 显式 page/bbox > `clause.locator` > anchor_uri 内 `loc=` > 第 1 页；`coord_origin` 支持 TOPLEFT/BOTTOMLEFT，归一化或 PDF 点坐标。
`SOURCE_REMOVED_BY_USER` → 友好降级卡片（不请求原件）；404 → 未找到卡片。

## 端点绑定
`src/api/client.ts` 绑定全部 **17** 个 operation（任务单写 15，口径差异见 `CONTRACT_RFC.md` RFC-C00）。
`client.test.ts` 用 `openapi.json` 双向全等 + 类型层穷尽校验；契约变更会直接让 typecheck/测试失败。

## 联调
- Python mock：在仓库根执行 `python -m uvicorn contracts.api.mock_server:app --host 127.0.0.1 --port 18765`，再 `npm run dev`。
- 真实 mock 冒烟（17 路由）：`$env:RAG8_LIVE_BASE="http://127.0.0.1:18765"; npx vitest run src/api/live.contract.test.ts`（未设变量时自动 skip；会改 mock 内存状态，跑完重启 mock）。

## 目录
`src/api`（客户端/类型）· `src/lib`（深链、bbox、笔记提醒、pdf.js 懒加载）· `src/panels/{ingest,reader,enterprise,backup}` · `src/test`（TS 版 mock_server 状态机 + pdf 桩）。

## 已知缺口（详见 CONTRACT_RFC.md）
文档启停端点缺失（按钮置灰）；沙盒会话数/TTL 无查询端点；笔记小黄灯由前端逐书签查 `reader/clause` 推导；裁剪图无取图端点；`dict[str, Any]` 响应按 mock 实测字段声明本地类型。
