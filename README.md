# ComplianceRAG 本地合规知识引擎与核查工作台（v0.1.1）

单进程本地服务（纯宽松开源协议，零 AGPL `pymupdf`、零伪哈希向量），同时提供：

| 入口 | 地址 | 说明 |
|---|---|---|
| Web 工作台（Track C） | `http://127.0.0.1:18765/workbench/` | 4 大面板：异步入库·OCR 抽检与 1:1 矢量双栏核对 / 深链阅读·附图灯箱·拖拽画框热修 / 企业与黄灯书签笔记 / 分包脱敏备份导出与还原 |
| 工作台 API（Track A） | `http://127.0.0.1:18765/api/v1/*` | 22 个强类型契约路由（`contracts/api/routes_stub.py`），OpenAPI 文档：`/api/docs` |
| 通用 MCP（Track B） | `POST http://127.0.0.1:18765/mcp` 或 `mcp-stdio` | 3 个只读工具 + 1 个原生 MCP Prompt（`compliance_qa`）+ `initialize.instructions`，**对 `kb_store.db` 物理只读（`mode=ro`）** |
| 健康检查 | `GET http://127.0.0.1:18765/healthz` | 服务健康态与永久知识库路径检查 |

默认运行数据目录 `.runtime/data/`（已被 `.gitignore` 忽略）：
- **单一永久知识库**：`kb_store.db`（SQLite WAL 双层卡片/探针 + 9 张结构化图表/指标/清单表，所有 MCP 路径均通过 `mode=ro` 物理只读访问）+ `lance_store/`（`1024` 维 LanceDB `rag_chunks` + 离线结巴双字段 Tantivy BM25）+ `vault/<doc_id>/`（入库原件硬链接快照与附图/切图资产）。

## 四大本机真引擎架构

1. **`omega-ir v1.2`（契约与双哈希底座）**：
   - 全量委托 `omega_ir` 规范化标准号、AnchorURI v1、内容哈希 `normative_digest` 与状态哈希 `meta_hash`（条款换版 `ACTIVE -> SUPERSEDED` 零向量重算）；落库 `table_assets / table_cells / metrics / page_manifests / artifacts / handoff_manifests / jtms_rev_adj / index_outbox / sync_watermark`，支持跨页纯表格续页自动归属前序条款。
2. **`PaddleOCR-VL-1.8` + 真 Word `.docx` 1:1 重建与九维机械质检盾（兼容 `RAG-OCR`）**：
   - 默认通过 `CREATE_NO_WINDOW` + `KILL_ON_JOB_CLOSE` 常驻托管本机离线 GPU `PaddleOCR-VL-1.8 (0.9B)` + `PP-DocLayoutV4`（原生支持 PDF 与 `.png/.jpg/.jpeg/.bmp/.tif/.tiff/.webp` 单图，内置 NVML 占空比限流预留空闲显存/算力，退出后 WDDM GPU 显存严格 `0.0 MB` 残留；亦可通过 `COMPLIANCE_RAG_OCR_BACKEND=legacy_rag_ocr` 切换同级 `RAG-OCR`）。
   - 识别结果经 `docx_reconstruct.py` 构建 100% 原生可编辑 `.docx`（`<w:framePr>` 定位段落、`<w:tbl>` 合并表格、`<m:oMath>` 公式与真实插图切图）并由无头 LibreOffice 渲染为 `reconstructed_ocr.pdf`，送入 `D1-D9` 九维机械自检盾与三级自动自愈闭环，直接驱动工作台 `1:1 双栏核对` 与低置信度抽检队列。
3. **`RAG-Office`（Word / Excel 原生深度解析）**：
   - `.docx` 走 `docx-scalpel` + OMML 公式转 LaTeX，完整保留 `<w:numPr>` 多级自动编号、`<w:sdt>` 内容控件与跨行合并表头，产出离线 HTML/PNG 阅读预览。
   - `.xlsx / .xls / .xlsb / .ods` 走 Rust 公式重算引擎自动捕获 `CACHE_STALE_DRIFT` 脏公式缓存漂移告警，提取定量指标入 `metrics` 表。
4. **`RAG-Retrieval`（Rank-Core v2 + RTX 4080 SUPER CUDA `Qwen3-Embedding-0.6B` & `Qwen3-Reranker-0.6B` + 危化品俗称词桥）**：
   - **GPU 三核按需唤醒与 `0.0 MB` 显存归零**：默认由 Win32 Job Object（`KILL_ON_JOB_CLOSE` + `CREATE_NO_WINDOW`）+ 60 秒空闲 TTL 按需托管本机 CUDA 12.4 `llama-gpu\llama-server.exe`（`-ngl 99`，`Qwen3-Embedding-0.6B-Q8_0.gguf` `1024` 维稠密向量，64 条批耗时 `~106 ms`）与本地离线 CUDA `Qwen3-Reranker-0.6B` 子进程（`gpu_rerank_bridge.py`，`bfloat16`，`~1136 MB` 显存，温度缩放 `z_yes - z_no` 概率校准融合）；空闲超时或 `close()` 后立即销毁子进程，`nvidia-smi` 与 Windows WDDM PDH 显存严格归零 **`0.0 MB`**（无独显或 `COMPLIANCE_RAG_FORCE_CPU=1` 时自动回退 `llama-cpu`）。
   - 融合精确标识/表号 B-Tree 范围索引、离线结巴双字段 Tantivy BM25、FTS5 Trigram、`1024` 维稠密向量、`table_row_slice` 大表行级切片聚焦重排、多文档防霸榜配额（I-3）与 `AbstainGate` 三重域外拒答门禁；内置危化品/半导体特气双向俗称词桥（`片碱 <-> 氢氧化钠`、`笑气 <-> N2O`、`BOE`、`PGMEA`、`TMAH` 及 `白电油` 一词多物歧义提示），同时支持 `COMPLIANCE_RAG_RETRIEVAL_PROFILE=cpu_lexical` 纯词法离线档。

## 一键安装与启动

```powershell
# 1) 创建 Python 3.12 虚拟环境，安装项目依赖、三大同级引擎包及本仓可编辑包（零 pymupdf）
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r pyproject.toml --extra dev
uv pip install --python .venv\Scripts\python.exe `
  -e "..\omega-ir" `
  -e "..\RAG-Office" `
  -e "..\RAG-Retrieval"
uv pip install --python .venv\Scripts\python.exe --no-deps -e .

# 2) 构建离线 Web 工作台前端（产物输出至 packages/track_c_web_workbench/dist，零外部 CDN）
cd packages\track_c_web_workbench; npm ci; npm run build; cd ..\..

# 3) 启动单进程总装服务（默认 http://127.0.0.1:18765）
.venv\Scripts\compliancerag-server.exe serve
# 或使用模块方式启动：
# .venv\Scripts\python.exe -m packages.integration_server serve
```

其他 CLI 子命令：`init`（初始化空 `kb_store.db` 与 `1024` 维 LanceDB 表）、`mcp-stdio`（启动物理只读 KB 的 3 工具 stdio MCP 服务）。

## 关键环境变量

| 变量 | 默认 | 作用 |
|---|---|---|
| `COMPLIANCE_RAG_HOST` / `COMPLIANCE_RAG_PORT` | `127.0.0.1` / `18765` | 监听地址与检索证据包生成的本地阅读器深链端口 |
| `COMPLIANCE_RAG_DATA_DIR` | `.runtime/data` | `kb_store.db`、`lance_store/` 与 `vault/` 根目录 |
| `COMPLIANCE_RAG_WORKBENCH_DIST` | `packages/track_c_web_workbench/dist` | 工作台前端离线静态产物目录 |
| `COMPLIANCE_RAG_REQUIRE_REAL_ENGINES` | `0`（验收置 `1`） | 设为 `1` 时强制启用反作弊死命令：任何真引擎二进制、模型或子进程缺失立即硬报错，严禁静默降级 |
| `COMPLIANCE_RAG_FORCE_CPU` | `0` | 默认 `0` 自动启用本机 NVIDIA CUDA GPU（`llama-gpu -ngl 99` + `Qwen3-Reranker-0.6B`）；设为 `1` 时强制回退 `llama-cpu` |
| `COMPLIANCE_RAG_RETRIEVAL_PROFILE` | 自动（`gpu_dense` / `cpu_dense`） | 可显式指定 `gpu_dense`、`cpu_dense` 或 `cpu_lexical` |
| `COMPLIANCE_RAG_EMBED_IDLE_TTL_SEC` / `COMPLIANCE_RAG_RERANK_IDLE_TTL_SEC` | `60` / `60` | 托管 GPU 向量与重排子进程空闲自动卸载退出秒数（释放全部显存至 `0.0 MB`） |
| `COMPLIANCE_RAG_EMBED_URL` / `COMPLIANCE_RAG_RERANK_URL` | 空（自动托管本机 CUDA `Qwen3-0.6B` 双模） | 可选外部 OpenAI 兼容向量/重排端点（严禁指向 `:8888/:8082`） |
| `COMPLIANCE_RAG_OCR_BACKEND` | `paddleocr_vl_1_8` | 默认启用本机 `PaddleOCR-VL-1.8` + 真 `.docx` 重建与九维机械质检盾；设为 `legacy_rag_ocr` 可切回同级 `RAG-OCR` |
| `COMPLIANCE_RAG_VL_OCR_PYTHON` / `COMPLIANCE_RAG_PADDLEX_CACHE` | `.runtime/paddleocr_vl_env` / `.runtime/paddlex_cache` | 指定 `PaddleOCR-VL-1.8` 独立虚拟环境 `python.exe` 与离线权重缓存目录 |
| `COMPLIANCE_RAG_OCR_REPO` / `COMPLIANCE_RAG_OCR_PYTHON` | 自动探测同级 `RAG-OCR` | `legacy_rag_ocr` 模式下指定本机 `RAG-OCR` 仓库与独立虚拟环境 `python.exe` |
| `COMPLIANCE_RAG_INGEST_SYNC_WAIT_MS` | `25000` | 批量入库首次请求优雅等待窗口（毫秒），超时立即返回 `RUNNING` 由后台单线程池继续入库并增量刷新进度 |
| `COMPLIANCE_RAG_ENABLE_GUI_PICKER` | `0` | 设为 `1` 时允许桌面交互环境下 `POST /api/v1/host/pick-paths` 弹出系统原生选路径对话框 |

## 通用 MCP 与便携宿主技能包（`compliancerag-advisor`）

### 1. 接入 MCP（3 Read-Only Tools + 1 Native Prompt）

- **Streamable HTTP**（服务已启动时推荐）：`http://127.0.0.1:18765/mcp`
  ```bash
  claude mcp add --transport http compliancerag http://127.0.0.1:18765/mcp
  ```
- **stdio**（Cursor / Cline / Cherry Studio / Claude Desktop / Codex / Antigravity）：
  ```json
  {
    "mcpServers": {
      "compliancerag": {
        "command": "<PATH_TO_COMPLIANCERAG>\\.venv\\Scripts\\python.exe",
        "args": ["-m", "packages.integration_server", "mcp-stdio"],
        "env": {
          "PYTHONPATH": "<PATH_TO_COMPLIANCERAG>",
          "COMPLIANCE_RAG_DATA_DIR": "<PATH_TO_COMPLIANCERAG>\\.runtime\\data"
        }
      }
    }
  }
  ```
- **3 个只读锁定工具**：`get_active_enterprise_context`、`search_compliance_kb`、`verify_output_citations`。
- **1 个原生 MCP Prompt**：`compliance_qa`（顾问式树状合规问答与条款引证核验），并在 `initialize` 握手自动注入 `instructions` 规程（兼容 `2025-06-18` / `2025-03-26` / `2024-11-05`）。

### 2. 挂载宿主技能包 `skills/compliancerag-advisor/SKILL.md`

将 [`skills/compliancerag-advisor/SKILL.md`](skills/compliancerag-advisor/SKILL.md) 复制或软链接至任意 Agent Harness 的技能目录（如 `.agents/skills/compliancerag-advisor/SKILL.md`、`~/.claude/skills/` 或 `~/.gemini/config/skills/`），即可在不支持 MCP `instructions` 的客户端上同步启用属地级联首步加载、中外标准双轨保留缩写、存量老厂房新老划断、俗称首段显式映射、公式查到即停与输出前强制引证核验纪律。

## 全量真引擎验收与质量门禁

```powershell
# 1) 真国标 / 真 PDF / 16 节 SDS / 多租户隔离与引证护栏 / 独立进程黑盒评测靶场（Modules A+B+C+D）
$env:COMPLIANCE_RAG_REQUIRE_REAL_ENGINES="1"; .venv\Scripts\python.exe -m bench.run_bench

# 2) 真引擎反作弊全量 Python 测试（含 contracts + packages + bench，0 failed, 0 skipped）
$env:COMPLIANCE_RAG_REQUIRE_REAL_ENGINES="1"; .venv\Scripts\python.exe -m pytest -q

# 3) Web 工作台类型检查、离线构建与组件/契约单测
cd packages\track_c_web_workbench; npm run typecheck; npm run build; npx vitest run; cd ..\..

# 4) 静态/类型/死代码/安全/架构质量门禁（如已配置本地 stage-gate）与 Skill 规范校验
node <PATH_TO_STAGE_GATE_MJS> --target . --profile full
agnix --target antigravity skills/compliancerag-advisor/SKILL.md
```
