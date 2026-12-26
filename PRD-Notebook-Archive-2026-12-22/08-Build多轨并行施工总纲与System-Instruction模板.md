# 全行业本地合规知识引擎（ComplianceRAG）— 多轨并行施工总纲与 System Instruction 模板（v2.1 极简版）

> **文档用途**：面向多窗口并行编码的顶层目录拓扑、三轨任务切分与直接可复制的 `System Instruction` 模板。工作区根目录统一锁定为 `D:\Agent-Studio\Web-MCP-Gemini-GoogleAIbuild\Gemini\ComplianceRAG`。

---

## 一、 总体施工策略

1. **第 0 步先锁极简代码契约（`contracts/`）**：将单一永久库 SQL Schema（`schema_kb.sql`）、Pydantic v2 数据模型、通用只读 MCP 3 工具签名（+ `compliance_qa` Prompt）与本地 Web 工作台 22 个 FastAPI `/api/v1/*` 路由桩一次性落盘并通过静态检查；后续各并行轨道对 `contracts/` 只读。
2. **A / B / C 三轨物理目录隔离并行**：
   - **Track A（`packages/track_a_core_kb/`）**：万级文档批量自动入库、OCR 质量探针自动分流、单一本地知识库混合检索、原地双模热修与分包备份；
   - **Track B（`packages/track_b_audit_mcp/`）**：不挑宿主的通用只读 MCP Server（`mode=ro` 挂载 `kb_store.db`，暴露 3 个只读工具与 `compliance_qa` Prompt）与输出引证真实性校验（`CitationPostCheck`）；
   - **Track C（`packages/track_c_web_workbench/`）**：独立本地 Web 工作台（4 大管理与 PDF 深链高亮阅读热修面板，绑定 22 个 REST 端点，直连 `mock_server.py` 并行联调）。

---

## 二、 工程物理目录拓扑

```text
D:\Agent-Studio\Web-MCP-Gemini-GoogleAIbuild\Gemini\ComplianceRAG\
├── PRD-Notebook-Archive-2026-12-22\   # v2.1 极简定稿文档与契约母本 (01~10)
├── contracts\                         # 【第0步单线锁定】全局只读代码契约 + Mock 服务
│   ├── __init__.py
│   ├── sql\
│   │   └── schema_kb.sql              # 本地唯一永久知识库 DDL (kb_store.db)
│   ├── py\
│   │   ├── __init__.py
│   │   ├── enums.py                   # 全局极简枚举契约
│   │   ├── models.py                  # 入库质检、检索证据束与引证校验 Pydantic 模型
│   │   └── protocols.py               # 跨轨依赖反转 Protocol 接口
│   ├── api\
│   │   ├── __init__.py
│   │   ├── routes_stub.py             # 本地工作台 22 个 /api/v1/* FastAPI 路由总桩与 OpenAPI 导出
│   │   ├── mcp_tools_stub.py          # 暴露给任意 Agent 的 3 个只读 MCP Tool 契约桩
│   │   └── mock_server.py             # 供轨道 C 独立联调的有状态 Mock 服务 (127.0.0.1:18765)
│   └── ts\
│       ├── openapi.json
│       └── api_types.d.ts
└── packages\
    ├── track_a_core_kb\               # 【轨道 A 独占可写】批量入库+OCR质检+混合检索+热修+分包备份
    ├── track_b_audit_mcp\             # 【轨道 B 独占可写】3-Tool 只读 MCP Server+引证护栏
    ├── track_c_web_workbench\         # 【轨道 C 独占可写】独立本地 Web 工作台 4 大面板 (React+pdf.js)
    └── integration_server\            # 【总装联调】一键同时挂载 FastAPI 工作台与 MCP Server
```

---

## 三、 三条并行轨道职责与里程碑切分表

| 轨道 | 独占可写目录 | 只读复用本机仓库 | 核心里程碑（`TASK_QUEUE.md`） | 自验命令 |
| :--- | :--- | :--- | :--- | :--- |
| **Track A**<br>知识库与检索内核 | `packages/track_a_core_kb/` | `RAG-OCR`<br>`RAG-Retrieval`<br>`RAG-Office`<br>`omega-ir` | **A1.** `kb_store.db`（完整卡片 + 检索探针双层表、内容/状态双哈希）+ LanceDB 初始化、企业属地向上级联与分包备份/还原<br>**A2.** 万级目录批量无阻塞入库 + 可插拔机械适配器骨架（一期仅实现**国标 `NAT_STANDARD`、法律法规 `STATUTE_LAW`、说明书 `SDS_16SEC`** 三类框架 + `GENERIC_FALLBACK` 保底通道，零 LLM 改写）+ `alerts_gate` 异常页异步入队<br>**A3.** 单一标尺探针混合检索与母卡片归并装配、`ACTIVE/SUPERSEDED` 条款双态开关、`doc_role` 三分类闸门与原地双模热修 | `pytest packages/track_a_core_kb/tests -q` |
| **Track B**<br>通用只读 MCP 与引证护栏 | `packages/track_b_audit_mcp/` | `RAG-Retrieval` | **B1.** `ReadOnlyCoreKb` 对 `kb_store.db` 的 SQLite `mode=ro` 物理只读连接与企业隔离查询<br>**B2.** `CitationPostCheck` 引证核验（校验深链真实性、放行未入库缺件汇报、脱敏检查联网搜索建议词）<br>**B3.** 3-Tool 只读通用 MCP Server（`get_active_enterprise_context`、`search_compliance_kb`、`verify_output_citations` + `compliance_qa` Prompt）封装 | `pytest packages/track_b_audit_mcp/tests -q` |
| **Track C**<br>本地 Web 工作台 | `packages/track_c_web_workbench/` | `contracts/ts/` | **C1.** 面板 1：文件夹/多文件批量入库进度监控台 + `quality_alerts` 异常页 `1:1` 左右版式回拼抽检与文档管理<br>**C2.** 面板 2：承接跨宿主深链的离线 `pdf.js` 原件定位高亮阅读器与双模原地热修抽屉<br>**C3.** 面板 3 & 4：极简企业背景切换、书签式双层笔记与变动轻提醒、分包脱敏导出与一键还原 UI | `npm run typecheck && npx vitest run` |

---

## 四、 Build Worker 专用 `System Instruction` 模板（适配 Local MCP + 代码图谱工作流）

> **使用说明**：将下方代码块完整粘贴至 AI Studio Build Worker 的 `System Instruction`（总长已严格压控在 `< 1500` 字符零告警预算内，且与 `supervisor_mcp.py` 防自杀护栏 100% 对齐）。切换轨道时仅替换【窗口绑定】4 行。

```markdown
[BUILD WORKER RULES — LOCAL MCP]
1. Local-Only: Mounted local MCP tools ONLY. NEVER call AI Studio remote tools, kill MCP children, or stop/restart edge-3006 (emit [[SUPERVISOR_BLOCKED: need host to restart edge-3006]]).
2. Graph & AST First: Batch calls. Use `codebase_map`/`locate_symbol`/`inspect_symbol_and_callers`/`file_skeleton`/`ast_search` BEFORE `read_lines`. Edit via `edit_file`/`write_file` (clear `[LINT-GUARD]`); run cmds via `ctx_execute`, spills via `ctx_search`.
3. Pre-Commit & Sentinel: Before EVERY `git commit`, pass `stage-gate.mjs --target . --profile quick`, run `codegraph sync --no-color && srclight index --no-embed`, and call `codebase_map({"focus_repo":"ComplianceRAG"})` (no `git push`). End with [[SUPERVISOR_DONE]] (or [[SUPERVISOR_BLOCKED: reason]]).

=== ACTIVE_PROJECT: ComplianceRAG (D:\Agent-Studio\Web-MCP-Gemini-GoogleAIbuild\Gemini) ===
- 轨道：Track A（可换 B/C/Integration）
- 可写：`ComplianceRAG\packages\track_a_core_kb\`
- 只读：`ComplianceRAG\{contracts,PRD-Notebook-Archive-2026-12-22}`、`omega-ir`/`RAG-OCR`/`RAG-Retrieval`/`RAG-Office`
- 自验：`pytest packages/track_a_core_kb/tests -q`
红线：1)禁改`contracts/`、他轨及上游仓；表(`documents`/`clauses`/`search_probes`/`quality_alerts`/`override_ops`)与接口依`contracts/`，扩展写`CONTRACT_RFC.md`，补单测更<=60行`HANDOFF.md`。2)零预置数据、零LLM改写；一期`3+1`机械适配(`NAT_STANDARD`/`STATUTE_LAW`/`SDS_16SEC`+`GENERIC_FALLBACK`)双层落库(`normative_digest`/`meta_hash`双哈希)单标尺检索，异常页入`quality_alerts`。3)MCP对`kb_store.db`全程`mode=ro`物理只读（3只读工具+`compliance_qa` Prompt）；`CORP_ACTIVE_RULE`必绑`enterprise_id`；通用备份与搜索词脱敏。
```

---

## 五、 契约自检与每次 Git 提交前标准门禁命令

```bash
# 1. 跑通对应轨道单测 + 统一静态/类型/安全门禁 (ruff + ty + biome + gitleaks)
pytest contracts/tests/test_phase0_contracts.py -q
node /d/Agent-Studio/gemigravity-mcp-harness/local-runtime/engines/stage-gate.mjs --target . --profile quick

# 2. 【每次 git commit 前必做】同步更新本地 AST 代码图谱与符号索引（并在 MCP 中调用 codebase_map({"focus_repo": "ComplianceRAG"}) 核验新鲜度）
codegraph sync --no-color && srclight index --no-embed

# 3. 确认 .codegraph/ 与 .srclight/ 未进入暂存区后提交
git status -s
git commit -m "<type>(<scope>): <summary>"
```
