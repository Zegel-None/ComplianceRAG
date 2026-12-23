# RAG-8 本地合规知识引擎（总装版）

单进程本地服务，同时提供：

| 入口 | 地址 | 说明 |
|---|---|---|
| Web 工作台（Track C） | `http://127.0.0.1:18765/workbench/` | 入库与 OCR 抽检 / 深链阅读与热修 / 企业与笔记 / 备份与沙盒 |
| 工作台 API（Track A） | `http://127.0.0.1:18765/api/v1/*` | 24 个契约路由（`contracts/api/routes_stub.py` v2.2），文档：`/api/docs` |
| 通用 MCP（Track B） | `POST http://127.0.0.1:18765/mcp` 或 stdio | 6 个工具，**对 `kb_store.db` 物理只读** |
| 健康检查 | `/healthz` | |

数据（默认 `.runtime/data/`，已被 gitignore）：`kb_store.db` + `lance_store/`（永久知识库）与 `ephemeral_sandbox.db`（临时审稿沙盒，TTL 自动擦除）物理分库。

## 一键启动

```powershell
# 1) Python 依赖（统一在根 pyproject.toml；需 uv，Python 3.12）
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r pyproject.toml --extra dev

# 2) 构建工作台前端（产物 packages/track_c_web_workbench/dist，由服务托管在 /workbench）
cd packages\track_c_web_workbench; npm ci; npm run build; cd ..\..

# 3) 启动（默认 127.0.0.1:18765）
.venv\Scripts\python.exe -m packages.integration_server serve
```

其他子命令：`init`（只建空库）、`mcp-stdio`（stdio MCP，只读）。`serve`/`init` 支持 `--data-dir`、`--port`，`serve` 另支持 `--host`、`--workbench-dist`。

## 环境变量

| 变量 | 默认 | 作用 |
|---|---|---|
| `RAG8_HOST` / `RAG8_PORT` | `127.0.0.1` / `18765` | 监听地址；端口同时写入检索结果里的阅读器深链 |
| `RAG8_DATA_DIR` | `.runtime/data` | 两个库与 LanceDB 目录 |
| `RAG8_WORKBENCH_DIST` | `packages/track_c_web_workbench/dist` | 工作台静态产物 |
| `RAG8_SANDBOX_TTL_SECONDS` | `86400` | 临时审稿草稿 TTL |
| `RAG8_SANDBOX_SWEEP_SECONDS` | `300` | 后台 TTL 清扫周期 |
| `RAG8_INGEST_SYNC_WAIT_MS` | `2500` | 后台批量入库首次请求优雅等待窗口（超时立即返回 `RUNNING` 后台继续） |
| `RAG8_ALLOWED_ORIGINS` | 空 | 额外允许的浏览器 Origin（逗号分隔）；默认仅本服务与 Vite dev `:5173` |
| `RAG8_EMBED_URL` / `RAG8_RERANK_URL` | 空 | 可选外部向量/重排服务；为空走离线内置标尺（Track A） |

## 通用 MCP 接入示例

**HTTP（服务已启动时，推荐）**——支持 Streamable HTTP 的客户端：

```json
{ "mcpServers": { "rag8-compliance": { "type": "http", "url": "http://127.0.0.1:18765/mcp" } } }
```

Claude Code：`claude mcp add --transport http rag8-compliance http://127.0.0.1:18765/mcp`

**stdio（无需常驻服务；首次需先 `init` 或启动过一次 `serve`）**——Cursor / Cline / Cherry Studio / Claude Desktop 等：

```json
{
  "mcpServers": {
    "rag8-compliance": {
      "command": "D:\\Agent-Studio\\Web-MCP-Gemini-GoogleAIbuild\\Gemini\\RAG-8\\.venv\\Scripts\\python.exe",
      "args": ["-m", "packages.integration_server", "mcp-stdio"],
      "env": {
        "PYTHONPATH": "D:\\Agent-Studio\\Web-MCP-Gemini-GoogleAIbuild\\Gemini\\RAG-8",
        "RAG8_DATA_DIR": "D:\\Agent-Studio\\Web-MCP-Gemini-GoogleAIbuild\\Gemini\\RAG-8\\.runtime\\data"
      }
    }
  }
}
```

工具：`get_active_enterprise_context`、`search_compliance_kb`、`stage_ephemeral_audit_doc`、`get_ephemeral_audit_slices`、`update_ephemeral_audit_ledger`、`verify_output_citations`。
协议版本协商支持 `2025-06-18` / `2025-03-26` / `2024-11-05`。

## 安全与隔离要点

- MCP 侧拿到的是独立的只读知识库视图：SQLite `mode=ro` + `query_only` 连接、LanceDB 只打开不建表；写方法一律 `PermissionError`。入库、热修、删除、备份只能经工作台 `/api/v1`。
- 待审草稿只进 `ephemeral_sandbox.db`（Track B 拒绝以 `kb_store` 为库名打开）；工作台「立即清空」调用 `POST /api/v1/sandbox/purge` 物理擦除。
- 浏览器跨站防护：非安全方法与 `/mcp` 校验 `Origin`（不在白名单直接 403），`/mcp` 要求 `Content-Type: application/json`，不开放 CORS。
- 本地工具语义：`stage_ephemeral_audit_doc` 读取本机路径、`update_ephemeral_audit_ledger.export_docx_path` 写本机路径；仅绑定回环地址使用。

## 测试与本次实测结果（2026-12-23）

```powershell
.venv\Scripts\python.exe -m pytest -q                      # contracts + Track A/B + integration
cd packages\track_c_web_workbench; npm run typecheck; npx vitest run
```

| 项 | 结果 |
|---|---|
| `pytest`（contracts + A + B + integration_server） | 38 passed, 1 skipped（`omega_ir` 上游包未安装，按约不触碰） |
| 其中 integration_server 端到端 | 14 passed：17 路由全挂载、6 工具、MCP HTTP/stdio、双库物理隔离、深链热修闭环、BM-01..BM-08 路径 |
| Track C `typecheck` / `vitest` / `build` | 通过 / 71 passed（6 个 live 用例默认跳过）/ 通过 |
| 真实进程冒烟（`serve` + HTTP 客户端） | 合成目录 5 文件入库（3 通过 / 1 告警 / 1 解析失败），第 12 页 2 条 OCR 告警入队；MCP 握手 + 6 工具；检索深链 → `/workbench/reader` 200 → `reader/clause` OK → 原件 PDF 21 KB；恶意 Origin 403 |
| 浏览器 UI 冒烟 | 真实 PDF 第 1 页中文渲染 + BBox 高亮定位；抽屉提交原地热修后徽章变为 `HUMAN_VERIFIED`，随即经 `/mcp` `search_compliance_kb` 命中新正文；面板 1 第 12 页原始 PDF 与右侧 `1:1` OCR 回拼框体并排展示，控制台 0 报错 |

总装过程中修复的跨轨缺陷：

1. Track A 阅读器深链格式为 `/reader?uri=`，与契约/Track C/Track B 引证校验要求的 `/workbench/reader?anchor_uri=` 不一致 → 已改 `search_assembly.make_reader_deeplink`，服务端保留 `/reader?uri=` 兼容跳转。
2. Track A `lookup_clause_for_reader` 正常路径缺 `d.norm_std_code` 投影，任何有效深链都会失败 → 已补齐与检索一致的列投影。
3. Track A 的 OCR 回拼 `overlays` 字段（`locator.bbox`/`body_text`）与 Track C 渲染字段（`bbox`/`text`）不一致 → 网关层补充别名字段，原字段保留。
4. Track C `PdfPageView` 原使用固定像素宽高，在双栏阅读器中真实 PDF 画布会横向溢出遮挡右侧热修按钮 → 已改为按列宽等比缩放并与百分比 BBox 高亮框同步对齐。

## 已知限制 / 后续

- 批量入库在请求内同步执行（返回即 `COMPLETED`）；万级目录应改为后台任务 + 轮询（契约已支持 `RUNNING`）。
- 无真实外部大文档素材，本次仅为通车冒烟；检索/解析质量调优留待 Bench。
- Track C 契约缺口（文档启停、沙盒会话数/TTL 查询等）见 `packages/track_c_web_workbench/CONTRACT_RFC.md`；Track A 已在 `GET /notes` 返回 `has_doc_change_alert`，后续可替代前端逐书签推导。
- 各轨交接说明：`packages/track_{a_core_kb,b_audit_mcp,c_web_workbench}/HANDOFF.md`；历史设计归档：`PRD-Notebook-Archive-2026-12-22/`（只读）。
