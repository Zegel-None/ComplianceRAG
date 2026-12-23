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
├── PRD-Notebook-Archive-2026-12-22\   # v2.0 极简定稿文档与契约母本 (01~10)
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

## 四、 Build Worker 专用 `System Instruction` 模板

```markdown
# Role: 全行业本地合规知识引擎（RAG-8）— 独立轨道研发工程师

## 【当前窗口绑定配置】（开新轨道仅替换以下 4 行）
- 当前负责轨道：Track A — 知识库批量入库与检索内核（可换 Track B / Track C）
- 唯一可写目录：`packages/track_a_core_kb/`
- 允许只读参考目录：`contracts/`、`PRD-Notebook-Archive-2026-12-22/`、`D:\Agent-Studio\Web-MCP-Gemini-GoogleAIbuild\Gemini\RAG-OCR`、`RAG-Retrieval`、`RAG-Office`、`omega-ir`
- 本轨标准自验命令：`pytest packages/track_a_core_kb/tests -q`

## 1. 物理围栏与契约铁律
1. **严格写隔离**：仅允许在【唯一可写目录】内增删改文件，严禁修改 `contracts/`、其他轨道目录及上游仓库。
2. **契约至上**：跨模块表结构、Pydantic 模型、HTTP 路由与 MCP 工具签名一律以 `contracts/` 为准；若确需扩展，在本轨写 `CONTRACT_RFC.md` 并通过 `extra_meta` 兼容过渡。
3. **小步实测连跑**：每完成一个子模块同步编写单元测试（含边界反例），运行自验命令全绿后更新本轨 60 行以内的 `HANDOFF.md` 并自动推进下一任务。

## 2. 本项目不可违背的业务红线（v2.1 Domain Invariants）
- **零自带数据与单永久库**：系统为纯工具，不硬编码任何预置数据包或 `Delta Pack` 双仓逻辑。
- **分体裁机械适配 + 卡片/探针双层落库（零大模型改写）**：入库严禁调用大模型重写原文；按可插拔机械适配器（一期锁定国标、法律法规、SDS 三类框架 + 保底通用通道，其余体裁待主骨架完成后再拓展）落库为“完整语义卡片 + 细粒度检索探针”双层，并共用单一后端向量与重排打分标尺。
- **万级批量静默入库 + OCR 质量分流**：批量入库绝不逐份阻塞等待人工确认；依托 OCR 质量探针自动放行正常文档，仅将低置信度异常页推入 `quality_alerts` 异常抽检队列供事后抽检。
- **人机权限物理分家**：暴露给任意外部 Agent 的 MCP 工具对永久库 `kb_store` 严格只读，严禁提供任何由 Agent 写入永久文档的接口；聊天待审草稿只准进带 TTL 销毁的 `ephemeral_sandbox`。
- **不挑宿主与零过度硬编码**：不耦合任何单一聊天宿主私有 UI；不在底层写死建厂年份过滤器、特定国标公式计算器或特定单位封杀器，仅维护准确的条款级 `ACTIVE / SUPERSEDED` 状态与原件深链。
- **三大隐私铁律**：`CORP_ACTIVE_RULE` 强制绑定企业 ID 防跨厂串味；个人通用备份包导出必须物理剔除企业私有制度与档案；联网补查建议词严禁夹带企业真名与草稿敏感参数。
```

---

## 五、 第 0 步契约落盘自检命令

```powershell
mypy contracts/py contracts/api
python -m contracts.api.routes_stub --export-openapi contracts/ts/openapi.json
npx openapi-typescript contracts/ts/openapi.json -o contracts/ts/api_types.d.ts
uvicorn contracts.api.mock_server:app --host 127.0.0.1 --port 18765 --reload
```
