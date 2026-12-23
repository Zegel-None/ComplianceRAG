# 全行业本地合规知识引擎（RAG-8）— 多轨并行施工总纲与 System Instruction 模板（v2.1 极简版）

> **文档用途**：面向多窗口并行编码的顶层目录拓扑、三轨任务切分与直接可复制的 `System Instruction` 模板。工作区根目录统一锁定为 `D:\Agent-Studio\Web-MCP-Gemini-GoogleAIbuild\Gemini\RAG-8`。

---

## 一、 总体施工策略

1. **第 0 步先锁极简代码契约（`contracts/`）**：将双库 SQL Schema（`schema_kb.sql` + `schema_ephemeral.sql`）、Pydantic v2 数据模型、通用 MCP 6 工具签名与本地 Web 工作台 FastAPI 路由桩一次性落盘并通过静态检查；后续各并行轨道对 `contracts/` 只读。
2. **A / B / C 三轨物理目录隔离并行**：
   - **Track A（`packages/track_a_core_kb/`）**：万级文档批量自动入库、OCR 质量探针自动分流、单一本地知识库混合检索、原地双模热修与分包备份；
   - **Track B（`packages/track_b_audit_mcp/`）**：不挑宿主的通用 MCP Server、临时草稿审稿沙盒（含 TTL 自动擦除）、续审/重审进度账本与输出引证真实性校验；
   - **Track C（`packages/track_c_web_workbench/`）**：独立本地 Web 工作台（4 大管理与 PDF 深链高亮阅读热修面板，直连 `mock_server.py` 并行联调）。

---

## 二、 工程物理目录拓扑

```text
D:\Agent-Studio\Web-MCP-Gemini-GoogleAIbuild\Gemini\RAG-8\
├── PRD-Notebook-Archive-2026-12-22\   # v2.1 极简定稿文档与契约母本 (01~10)
├── contracts\                         # 【第0步单线锁定】全局只读代码契约 + Mock 服务
│   ├── __init__.py
│   ├── sql\
│   │   ├── schema_kb.sql              # 本地永久知识库 DDL (kb_store.db)
│   │   └── schema_ephemeral.sql       # 会话临时审稿沙盒 DDL (ephemeral_sandbox.db, 带 TTL)
│   ├── py\
│   │   ├── __init__.py
│   │   ├── enums.py                   # 全局极简枚举契约
│   │   ├── models.py                  # 入库质检、检索证据束、临时审稿与引证校验 Pydantic 模型
│   │   └── protocols.py               # 跨轨依赖反转 Protocol 接口
│   ├── api\
│   │   ├── __init__.py
│   │   ├── routes_stub.py             # 本地工作台 /api/v1/* FastAPI 路由总桩与 OpenAPI 导出
│   │   ├── mcp_tools_stub.py          # 暴露给任意 Agent 的 6 个通用 MCP Tool 契约桩
│   │   └── mock_server.py             # 供轨道 C 独立联调的有状态 Mock 服务 (127.0.0.1:18765)
│   └── ts\
│       ├── openapi.json
│       └── api_types.d.ts
└── packages\
    ├── track_a_core_kb\               # 【轨道 A 独占可写】批量入库+OCR质检+混合检索+热修+分包备份
    ├── track_b_audit_mcp\             # 【轨道 B 独占可写】通用 MCP Server+临时审稿沙盒+引证护栏
    ├── track_c_web_workbench\         # 【轨道 C 独占可写】独立本地 Web 工作台 4 大面板 (React+pdf.js)
    └── integration_server\            # 【总装联调】一键同时挂载 FastAPI 工作台与 MCP Server
```

---

## 三、 三条并行轨道职责与里程碑切分表

| 轨道 | 独占可写目录 | 只读复用本机仓库 | 核心里程碑（`TASK_QUEUE.md`） | 自验命令 |
| :--- | :--- | :--- | :--- | :--- |
| **Track A**<br>知识库与检索内核 | `packages/track_a_core_kb/` | `RAG-OCR`<br>`RAG-Retrieval`<br>`RAG-Office`<br>`omega-ir` | **A1.** `kb_store.db`（完整卡片 + 检索探针双层表、内容/状态双哈希）+ LanceDB 初始化、企业属地向上级联与分包备份/还原<br>**A2.** 万级目录批量无阻塞入库 + 可插拔机械适配器骨架（一期仅实现**国标 `NAT_STANDARD`、法律法规 `STATUTE_LAW`、说明书 `SDS_16SEC`** 三类框架 + `GENERIC_FALLBACK` 保底通道，零 LLM 改写）+ `alerts_gate` 异常页异步入队<br>**A3.** 单一标尺探针混合检索与母卡片归并装配、`ACTIVE/SUPERSEDED` 条款双态开关、`doc_role` 三分类闸门与原地双模热修 | `pytest packages/track_a_core_kb/tests -q` |
| **Track B**<br>通用 MCP 与审稿沙盒 | `packages/track_b_audit_mcp/` | `RAG-Retrieval`<br>`RAG-Office` | **B1.** `ephemeral_sandbox.db` 临时草稿切片（Word/PDF）、TTL 到期物理擦除与一键清理<br>**B2.** `AuditHandoffLedger` 会话进度账本（严格区分 `SUPPLEMENT_ATTACHMENT` 续审与 `NEW_OR_FULL_REVISION` 重置）及带批注 `.docx` 导出<br>**B3.** `CitationPostCheck` 引证核验（校验深链真实性、放行未入库缺件汇报、脱敏检查联网搜索建议词）与 6-Tool 通用 MCP Server 封装 | `pytest packages/track_b_audit_mcp/tests -q` |
| **Track C**<br>本地 Web 工作台 | `packages/track_c_web_workbench/` | `contracts/ts/` | **C1.** 面板 1：文件夹/多文件批量入库进度监控台 + `quality_alerts` 异常页 `1:1` 左右版式回拼抽检与文档管理<br>**C2.** 面板 2：承接跨宿主深链的离线 `pdf.js` 原件定位高亮阅读器与双模原地热修抽屉<br>**C3.** 面板 3 & 4：极简企业背景切换、书签式双层笔记与变动轻提醒、分包脱敏导出与临时沙盒清理 UI | `npm run typecheck && npx vitest run` |

---

## 四、 Build Worker 专用 `System Instruction` 模板（适配 Local MCP + 代码图谱工作流）

> **使用说明**：将下方代码块完整粘贴至 AI Studio Build Worker 的 `System Instruction`（长度已控制在推荐预算内）。切换轨道时仅需替换【当前窗口绑定配置】4 行。

```markdown
[BUILD WORKER RULES — LOCAL MCP]
1. Local-Only Tools: Read/edit/test ONLY via mounted local MCP tools (`jsonl` calls). NEVER call AI Studio built-in remote workspace tools (`write_to_file`/`run_command`/`view_file`/`compile_applet`).
2. Code-Graph & AST First, Lean & Surgical: Batch parallel calls in ONE turn. Always query `codebase_map` / `locate_symbol` / `inspect_symbol_and_callers` / `file_skeleton` / `ast_search` BEFORE `read_lines` on >200L files or upstream repos (`read_lines` supports `skeletonOnly: true`). Edit via `edit_file` (patch) or `write_file` (new/<=150L) and clear any immediate `[LINT-GUARD]` alerts before moving on; run commands via `ctx_execute` and search spilled logs via `ctx_search`.
3. Pre-Commit Stage-Gate & Code-Graph Sync (MANDATORY): Before EVERY `git commit`, pass `node D:/Agent-Studio/gemigravity-mcp-harness/local-runtime/engines/stage-gate.mjs --target . --profile quick`, then run `codegraph sync --no-color && srclight index --no-embed` in `RAG-8` and call `codebase_map({"focus_repo": "RAG-8"})` so the live symbol graph stays fresh (never commit `.codegraph/` or `.srclight/`). Never manually `Stop-Process` underlying `lean-fs-mcp` / `repo-intel-mcp` child processes (any harness MCP restart must go through `harness-services.ps1`).
4. Autonomous, YAGNI & Verified: Minimal clean code, crisp prose, real test outputs. End final summary with plain [[SUPERVISOR_DONE]] (or [[SUPERVISOR_BLOCKED: reason]]).

=== ACTIVE_PROJECT: RAG-8 ===
# Role: 全行业本地合规知识引擎（RAG-8）— 独立轨道研发工程师

## 【当前窗口绑定配置】（开新轨道仅替换以下 4 行）
- 当前负责轨道：Track A — 知识库批量入库与检索内核（可换 Track B / Track C / Integration）
- 唯一可写目录：`D:\Agent-Studio\Web-MCP-Gemini-GoogleAIbuild\Gemini\RAG-8\packages\track_a_core_kb\`
- 允许只读参考目录：`RAG-8\contracts\`、`RAG-8\PRD-Notebook-Archive-2026-12-22\` 及本机 `omega-ir`、`RAG-OCR`、`RAG-Retrieval`、`RAG-Office`
- 本轨标准自验命令：`pytest packages/track_a_core_kb/tests -q`

## 1. 物理围栏、契约与提交纪律
1. **严格写隔离**：仅允许在【唯一可写目录】内增删改业务与测试文件，严禁修改冻结的 `contracts/`、其他轨道目录及本机上游仓库（`git push` 禁止执行）。
2. **契约至上（兼容 `omega-ir v1.2` & `RAG-Retrieval`）**：表结构（`documents` / `clauses` / `search_probes` / `quality_alerts` / `override_ops`）、Pydantic 模型、`/api/v1/*` 路由与 6-Tool MCP 签名一律以 `contracts/` 为准；若确需扩展，在本轨写 `CONTRACT_RFC.md` 并走 `extensions_json` / `extra_meta` 过渡。
3. **小步实测 + 门禁全绿 + 提交前刷图谱**：每完成一个子模块同步编写单测（含边界反例）、即时清零 `edit_file`/`write_file` 返回的 `[LINT-GUARD]` 告警并跑通自验命令，更新本轨 <=60 行的 `HANDOFF.md`；**每次 `git commit` 前必须依次跑通 `stage-gate.mjs --profile quick` 静态门禁、执行 `codegraph sync --no-color && srclight index --no-embed` 并调用 `codebase_map({"focus_repo": "RAG-8"})` 刷新代码图谱**。

## 2. 不可违背的业务红线（v2.1 Domain Invariants）
- **纯工具零自带数据**：单一本地永久库 `kb_store.db` + LanceDB，无硬编码预置数据包或 `Delta Pack` 双仓逻辑。
- **3+1 机械适配 + 卡片/探针双层落库（零 LLM 改写）**：入库严禁调用大模型改写原文；一期仅实现 `NAT_STANDARD`、`STATUTE_LAW`、`SDS_16SEC` 三类机械适配器 + `GENERIC_FALLBACK` 保底通道，落库为上层 `clauses`（`normative_digest` 内容指纹 + `meta_hash` 状态指纹分离）与下层 `search_probes`，共用单一向量与重排打分标尺。
- **万级静默入库 + OCR 异步抽检**：批量入库零逐份人工卡点，仅将低置信度异常页异步写入 `quality_alerts` 队列供事后 `1:1` 抽检与 `override_ops` 双模热修。
- **人机权限分家与三大隐私铁律**：MCP 工具对 `kb_store` 严格只读，待审草稿只进带 TTL 销毁的 `ephemeral_sandbox.db`；`CORP_ACTIVE_RULE` 强制绑定 `enterprise_id`；个人通用备份包物理剔除企业私有资产；联网搜索建议词严禁夹带企业真名与敏感参数。
```

---

## 五、 契约自检与每次 Git 提交前标准门禁命令

```bash
# 1. 跑通对应轨道单测 + 统一静态/类型/安全门禁 (ruff + ty + biome + gitleaks)
pytest contracts/tests/test_phase0_contracts.py -q
node /d/Agent-Studio/gemigravity-mcp-harness/local-runtime/engines/stage-gate.mjs --target . --profile quick

# 2. 【每次 git commit 前必做】同步更新本地 AST 代码图谱与符号索引（并在 MCP 中调用 codebase_map({"focus_repo": "RAG-8"}) 核验新鲜度）
codegraph sync --no-color && srclight index --no-embed

# 3. 确认 .codegraph/ 与 .srclight/ 未进入暂存区后提交
git status -s
git commit -m "<type>(<scope>): <summary>"
```
