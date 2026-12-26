# ComplianceRAG v0.1.1 交付终验报告（`DELIVERY_REPORT.md`）

## 1. 交付概览与核心承诺兑现

`ComplianceRAG`（v0.1.1）已完成单机全离线多体裁合规知识库引擎（Track A）、物理只读 KB 边界与引证核验 MCP 服务（Track B）、四面板离线 Web 工作台（Track C）以及黑盒真语料评测靶场（`bench/`）的全量总装封板：

- **100% 宽松开源协议合规（零 AGPL）**：运行时与 `.venv`（Python 3.12.14）物理卸载 `pymupdf`（`fitz`），全仓 AST 扫描 `0` 处 `pymupdf/fitz` 导入；PDF 渲染切图与合成统一采用 `pypdfium2` + `pypdf` + `betteroffice-docx`（Apache-2.0 / BSD / MIT）。
- **零伪哈希向量与零静默兜底**：全仓物理清除 `_hash_embed_one` 与硬编码双语词对表，默认在 **`NVIDIA GeForce RTX 4080 SUPER`（16GB CUDA GPU）** 上按需唤醒 **GPU 三核（`RAG-OCR` + CUDA `Qwen3-Embedding-0.6B` + CUDA `Qwen3-Reranker-0.6B`）**，并在 `$env:COMPLIANCE_RAG_REQUIRE_REAL_ENGINES="1"` 反作弊门禁下通过全量 `pytest` 与 `bench/`（`0 failed, 0 skipped`）。
- **Win32 Job Object + 空闲 TTL `0.0 MB` 显存归零**：所有 GPU 推理子进程均绑定 Win32 Job Object（`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` + `CREATE_NO_WINDOW`）与 60 秒空闲 TTL（及 `close()` 立即回收），退出后经 `nvidia-smi` 与 Windows WDDM PDH（`\GPU Process Memory(*)\Dedicated Usage`）双通道核验显存残留严格为 **`0.0 MB`**、孤儿进程数为 **`0`**；全程严禁触碰本机 Hindsight（`:8888 / :8082`）。

---

## 2. 系统架构与四大上游引擎利旧对照表

```
                 +-------------------------------------------------------+
                 |        packages/integration_server (FastAPI)          |
                 |  /workbench/* (SPA) | /api/v1/* (22) | /mcp & stdio   |
                 +-----------+-------------------+---------------+-------+
                             |                   |               |
              读写生命周期管理 |                   | mode=ro 只读   | 无状态引证核验
                             v                   v               v
                 +-----------------------+   +-------+   +-------------------------------+
                 | Track A: CoreKbService|   |ReadOnly|   | Track B: TrackBAuditEngine    |
                 | kb_store.db (WAL)     |<--+CoreKb |   | CitationPostChecker           |
                 | lance_store/ (1024-d) |   +-------+   | 3只读工具 + compliance_qa     |
                 | vault/<doc_id>/       |               +-------------------------------+
                 +---+-------+-------+---+
                     |       |       |
        +------------+       |       +---------------+
        v                    v                       v
  +-----------+      +---------------+       +-------------------------------+
  | omega-ir  |      |   RAG-OCR     |       |   RAG-Retrieval + RAG-Office  |
  | v1.2 契约 |      | 常驻热 GPU 桥 |       | CUDA Qwen3-Embed-0.6B (1024d) |
  | 双哈希底座|      | 附图0误报/切图|       | CUDA Qwen3-Reranker-0.6B      |
  +-----------+      +---------------+       | docx-scalpel / Rust Excel 审计|
                                             +-------------------------------+
```

| 上游引擎（同级只读） | ComplianceRAG 对接模块 | 利旧核心能力与工程边界 |
|---|---|---|
| **`omega-ir` v1.2** | `packages/track_a_core_kb/{hashing,extractors,sqlite_kb}.py` | 标准号归一化、`omega://` AnchorURI v1、内容哈希 `normative_digest` 与状态哈希 `meta_hash` 分离（换版 `ACTIVE -> SUPERSEDED` 零向量重算），落库 `table_assets / table_cells / metrics / page_manifests / artifacts / handoff_manifests / jtms_rev_adj` 等 9 张结构化表。 |
| **`PaddleOCR-VL-1.8` / `RAG-OCR`** | `packages/track_a_core_kb/{docx_reconstruct,ocr_self_check_shield,ocr_qa_gate,ocr_qa_visual,twin_manifest}.py`、`bridges/{paddleocr_vl_worker,ocr_worker_bridge,ocr_postprocess}.py` | 默认由 Win32 Job Object + NVML 占空比限流托管本机离线 GPU `PaddleOCR-VL-1.8 (0.9B)` + `PP-DocLayoutV4`（兼容 PDF 与单页图片，亦支持切回 `RAG-OCR`），构建 100% 原生可编辑 `.docx` 经无头 LibreOffice 产出 `reconstructed_ocr.pdf`，通过 `D1-D9` 九维机械自检盾与三级自动自愈闭环（37 篇难题集 + 15 篇五大类靶场全通），退出后释放显存至 `0.0 MB`。 |
| **`RAG-Office`** | `packages/track_a_core_kb/bridges/office_bridge.py` | `.docx` 基于 `docx-scalpel` + OMML->LaTeX 提取 `<w:numPr>` 自动编号、`<w:sdt>` 控件与跨行表格并生成离线 HTML/PNG 预览；`.xlsx` 基于 Rust 公式引擎自动捕获 `CACHE_STALE_DRIFT` 脏缓存漂移（全仓 `0` 处 `xml.etree.ElementTree`）。 |
| **`RAG-Retrieval`** | `packages/track_a_core_kb/{lance_index,search,chemical_aliases}.py`、`bridges/gpu_rerank_{bridge,worker}.py` | 1:1 对齐 23 列 `RAG_CHUNKS_SCHEMA`（`1024` 维）与离线结巴双字段 Tantivy BM25；默认启用 RTX 4080 SUPER CUDA `llama-gpu\llama-server.exe -ngl 99`（`Qwen3-Embedding-0.6B-Q8_0.gguf`）+ 受管 CUDA `Qwen3-Reranker-0.6B`（`bfloat16` `z_yes - z_no` 温度校准融合）+ `table_row_slice` 切片聚合 + 多源防霸榜配额（I-3）+ `AbstainGate` 三重拒答 + 危化品/特气俗称词桥。 |

---

## 3. RTX 4080 SUPER GPU 三核生命周期与实测显存账单

| GPU 子进程引擎 | 运行载体与精度 | 实测吞吐 / 启动耗时 | 运行期显存占用 | 退出 / 空闲 TTL 后残留显存 |
|---|---|---|---|---|
| **`RAG-OCR` 版面与视觉解析** | `RAG-OCR\.venv` `rag_ocr.batch_worker` (`8gb_dgpu`) | 3 份真国标酷刑 PDF 批入库总耗时 **`21.44 s`** | 峰值 **`2977.52 MB`** | 批完成即刻退出 -> **`0.0 MB`** |
| **`Qwen3-Embedding-0.6B`（1024 维）** | `<MODELS_DIR>\llama-gpu\llama-server.exe -ngl 99` (`Q8_0` CUDA 12.4) | 冷启动 `1.10 s`；64 条批编码 **`106.6 ms`**；5 部全本国标 + 13 份外标/SDS/政策全量建库总耗时 **`31.90 s`** | **`~750 MB`** | 60s Idle TTL / `close()` -> **`0.0 MB`** |
| **`Qwen3-Reranker-0.6B`（L2 精排）** | `<RERANK_VENV>` `gpu_rerank_worker.py` (`torch 2.14.1+cu126`, `bfloat16`) | 本地权重 `3843 tensors/s` 离线秒级加载，单次 Top-30 精排毫秒级响应 | **`1136.37 MB`**（Reserved `1160.0 MB`） | 60s Idle TTL / `close()` -> **`0.0 MB`** |

> 无独显环境或显式设置 `COMPLIANCE_RAG_FORCE_CPU=1` 时，系统自动无感回退至 `<MODELS_DIR>\llama-cpu\llama-server.exe` 与确定性结构重排，保持 100% 离线可用。

---

## 4. `bench/` 真语料黑盒评测靶场实测成绩单（Stage 4 + Stage 5）

评测命令：`$env:COMPLIANCE_RAG_REQUIRE_REAL_ENGINES="1"; .venv\Scripts\python.exe -m bench.run_bench --modules a,b,c,d`（全程仅经由公开 HTTP `/api/v1/*`、`/mcp` 与 `mcp-stdio` 黑盒交互，总耗时 **`207.62 s`**，**`overall_passed = True`**）：

| 靶场模块 | 测试语料与规模 | 核心门禁指标 | 实测结果 | 结论 |
|---|---|---|---|---|
| **Module A：真 PDF 版面与 `RAG-OCR` 酷刑关**（`34.33 s`） | `RAG-OCR\难题集` 3 部真 PDF（`GB/T 48167-2026` 矢量带附图、`GB/T 686-2023` 扫描化学试剂、`GB/T 20206-2006_已废止`） | 电子矢量正常附图误报数 = `0`；异常页真 PNG `crop.png` + `overlays`；条款/表限值召回与深链；`Range: bytes=0-1023` `206`；批后显存 `0.0 MB` | 误报 **`0`**；切图与 `overlays` `100%` 有效；4 组召回与深链 **`4/4`**；`Range 206` **`3/3`**；批后与退出显存 **`0.0 MB`** | **PASS（7/7）** |
| **Module B：5 部真 EHS 国标全文 + 外标 + 16 节 SDS 混合召回与拒答关**（`99.58 s`） | `<BENCH_CORPUS_DIR>\domain_gb_ocr_corpus` 5 部完整真国标（`GB 30871-2022`、`GB 15603-2022`、`GB 39800.1-2020`、`GB 2894-2025`、`GB 18597-2023`）+ `SEMI S2 / NFPA 318` + 5 份 16 节 SDS + 修改单 + 4 级属地政策，共 **28 道考题** | `Recall@5 >= 0.90`；SDS 8/9 节跨化学品串味率 `== 0.0%`；4 道库外虚构标准/无关问题 `negative_fpr == 0.0`；外部 handoff `figures/*` & `alerts/*` 入 `vault/` 真 PNG 可读；GPU 向量+重排双激活且退出显存 `0.0 MB` | **`Recall@5 = 1.0000`（`28/28` 全中）**；SDS 串味率 **`0.0000`（`0/24`）**；拒答误报率 **`0.0000`（`4/4` 拒答）**；建库耗时 **`31.90 s`**；`embed_device=cuda`、`rerank_device=cuda:0`；退出显存 **`0.0 MB`** | **PASS（8/8）** |
| **Module C：多企业租户隔离 + 只读 MCP 引证护栏 + 分包备份还原闭环** | 虚构企业 A（`320571`）与企业 B（`320500`）+ 带 `<w:numPr>` 家规 `.docx` + 历史归档 | 租户隔离 `100%`；现行家规召回与历史归档默认静默；`CitationPostCheck` 拦假 `100%` / 缺件误杀 `0%`；`kb_store.db` 物理只读零污染；`PERSONAL_GENERAL_ONLY` 零泄密且空实例还原成功 | 隔离 **`100%`**；现行家规精准召回、历史归档零误混入；`CitationPostCheck` 伪造条文 `100%` 拦截、缺件汇报 `0%` 误杀；`kb_store.db` 指纹零变化；新实例还原热修重放通过 | **PASS（8/8）** |
| **Module D：Stage 5 真实独立进程与双通道 MCP 冒烟终验** | `subprocess.Popen` 独立启动 `python -m packages.integration_server serve` + 独立 `mcp-stdio` 子进程 | `/healthz`；4 个 `/workbench/*` SPA 路由与 JS/CSS/`pdf.worker` 静态资源；OpenAPI 22 路由 1:1 全等；HTTP `/mcp` + `mcp-stdio` 握手/`compliance_qa`/3 只读工具全通；关停后 `0` 残留进程与 `0.0 MB` 显存 | 4 个 SPA 路由与离线静态包全 `200`；OpenAPI **22/22** 全等；HTTP `/mcp` 与 `mcp-stdio` 3 只读工具 + 1 Prompt 全通；关停后残留 PID **`0`**、残留显存 **`0.0 MB`** | **PASS（7/7）** |

---

## 5. 锁定接口清单（22 路由 + 3 只读工具契约 1:1 对齐）

### 5.1 Web 工作台 REST API（22 个强类型端点，前缀 `/api/v1`）

| 面板域 | 方法与路径 | 功能说明 |
|---|---|---|
| **入库与文档管理** | `POST /ingest/batch`、`GET /ingest/jobs/{job_id}`、`GET /docs`、`PATCH /docs/{doc_id}`、`DELETE /docs/{doc_id}` | 异步后台单线程排队入库（支持 `replace_doc_id` 单文件换版自动置 `SUPERSEDED` 与黄灯预警）、实时进度轮询、文档启停开关、软删除墓碑保护 |
| **OCR 1:1 抽检台** | `GET /ocr-review/queue`、`GET /ocr-review/{alert_id}/reconstruct`、`GET /ocr-review/{alert_id}/crop.png`、`POST /ocr-review/{alert_id}/resolve` | 低置信度/误切告警队列、原页切图 PNG 流式读取、强类型 `overlays` 坐标回拼预览、人工核销/忽略闭环 |
| **深链阅读器与热修** | `GET /reader/clause`、`GET /reader/raw-pdf/{doc_id}`、`GET /reader/artifacts/{artifact_id}`、`POST /reader/hotfix`、`PATCH /clauses/{clause_id}/mute` | `anchor_uri/clause_id` 深链定位（已删源文档友好返回 `SOURCE_REMOVED_BY_USER`）、支持 HTTP `Range 206` 的托管原件 PDF 流、附图 PNG / Office HTML 预览流、`TEXT_FIX` 与 `IMAGE_TO_TEXT` 原地热修（保留子探针并单卡增量重算 1024 维向量）、单条款噪音屏蔽 |
| **多企业与黄灯笔记** | `GET /enterprises`、`PUT /enterprises`、`POST /enterprises/{enterprise_id}/activate`、`GET /notes`、`PUT /notes` | 极简企业档案切换（激活态驱动 `GB/T 2260` 属地向上级联）、`PERSONAL_GENERAL` 与 `ENTERPRISE_PRIVATE` 双层隔离书签笔记、零 N+1 文档变更黄灯提示与 `ack_change_alert` 一键消灯 |
| **分包备份还原与宿主桥** | `POST /backup/export`、`POST /backup/restore`、`POST /host/pick-paths` | 分包导出（`PERSONAL_GENERAL_ONLY` 严格剥离全部企业私有资产）与 ZIP 导入热修重放、桌面宿主原生文件选择器安全降级 |

### 5.2 通用 Agent MCP 接口（`POST /mcp` Streamable HTTP & `mcp-stdio`）

- **物理只读隔离**：MCP 侧注入 `ReadOnlyCoreKb`（SQLite `?mode=ro` + `PRAGMA query_only = ON`，LanceDB 写方法硬抛 `PermissionError`），所有 MCP 调用绝对零污染永久库 `kb_store.db`。
- **3 个只读锁定工具**：
  1. `get_active_enterprise_context`：首步加载当前激活企业、属地级联链（如 `320571 -> CN/320000/320500/320571`）、背景备注与未闭环 `OPEN_TODO` 笔记。
  2. `search_compliance_kb`：四路混合召回 + GPU `Qwen3-0.6B` 向量/重排 + 双轨（`CN_ONLY / INTL_ONLY / DUAL_COMPARE`）+ 危化品俗称词桥 + `AbstainGate` 拒答 + 脱敏联网检索词建议。
  3. `verify_output_citations`：输出前确定性引证门禁，100% 拦截未检索编造法条与未知 `anchor_uri`，对已登记缺件汇报零误杀。
- **1 个原生 MCP Prompt + 便携 Skill**：`compliance_qa`（及 `initialize.result.instructions`），配套 [`skills/compliancerag-advisor/SKILL.md`](skills/compliancerag-advisor/SKILL.md)（通过 `agnix --target antigravity` `0 error` 校验）。

---

## 6. 一键启动、宿主接入与复验命令

```powershell
# 1. 启动本地单进程总装服务（同时挂载 /workbench/、/api/v1/* 与 /mcp）
.venv\Scripts\compliancerag-server.exe serve --host 127.0.0.1 --port 18765

# 2. 运行真语料四模块黑盒评测靶场（RTX 4080 SUPER 真 GPU 加速）
$env:COMPLIANCE_RAG_REQUIRE_REAL_ENGINES="1"; .venv\Scripts\python.exe -m bench.run_bench

# 3. 运行全仓真引擎测试（contracts + Track A + Track B + integration + bench，0 failed / 0 skipped）
$env:COMPLIANCE_RAG_REQUIRE_REAL_ENGINES="1"; .venv\Scripts\python.exe -m pytest -q

# 4. 运行前端类型检查、离线生产构建与 Vitest 单测 + 质量门禁
Push-Location packages\track_c_web_workbench; npm run typecheck; npm run build; npx vitest run; Pop-Location
node <PATH_TO_STAGE_GATE_MJS> --target . --profile full
agnix --target antigravity skills/compliancerag-advisor/SKILL.md
```
