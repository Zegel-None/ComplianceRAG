全行业本地合规知识引擎 — Google AI Studio Build 多轨并行施工总纲与 System Instruction 模板

文档用途

：面向多窗口 Google AI Studio Build 并行长跑施工的顶层调度手册。包含工程物理目录切分、第 0 步只读契约清单、A/B/C 三轨并行与额度兜底轨道职责表、直接可复制进 Build 的 

System Instruction

 模板，以及点火命令。


--------------------------------------------------------------------------------


一、 总体施工策略：「第 0 步单线锁桩 → 3 轨物理隔离并行 → 分段接力吃满额度」

第 0 步先锁代码级硬契约（

contracts/

）

：不靠纯自然语言 Markdown 约束并行窗口，先把跨模块咬合的 SQLite 表结构（

public

 / 

private

 / 

ephemeral

 三库物理隔离）、Python Pydantic v2 数据模型、FastAPI 路由签名与有状态 Mock 服务一次性落盘并通过静态检查。后续所有并行 Build 窗口对 

contracts/

 仅具只读权限。

3 轨物理目录隔离并行

：将工程拆为 

track_a_retrieval

（检索与数据底座）、

track_b_reasoning

（推理状态机与双向审稿，纯 Python 零 GPU 占用）、

track_c_workbench

（DSH Cordis 插件与六大 UI 面板，直接连本地 Mock 服务）三条互不写同一目录、互不抢硬件锁的独立轨道并行推进。

单轨多棒接力（防超长上下文衰减）

：单会话上下文接近约 300K tokens 或完成大里程碑时，由 Build 自动覆写更新本轨 

HANDOFF.md

（控制在 60 行以内），原地开启干净新会话续跑。

每日额度刷新前兜底池（

quota_sink_bench

）

：每日额度重置前若有富余，随时开启独立的 

quota_sink_bench

 窗口批量合成埋雷 

.docx / .xlsx

 高仿真测试夹具、契约边界回归测试与必填要素/跨专业冲突 SQL 种子词表，不触碰主业务代码即可将剩余额度转化为验收资产。


--------------------------------------------------------------------------------


二、 工程物理目录拓扑

建议在 

D:\Agent-Studio\dsh-compliance-engine\

 下按以下结构初始化：

D:\Agent-Studio\dsh-compliance-engine\
├── contracts/                     # 【第0步单线锁定】全局只读代码契约 + 假数据 + 有状态Mock服务
│   ├── __init__.py
│   ├── sql/
│   │   ├── schema_public.sql      # 只读公开底座仓 DDL (?mode=ro)
│   │   ├── schema_private.sql     # 个人私有与心血叠加仓 DDL (WAL)
│   │   └── schema_ephemeral.sql   # 聊天框临时审稿沙盒与防压缩账本 DDL
│   ├── py/
│   │   ├── __init__.py
│   │   ├── enums.py               # 全局枚举契约
│   │   ├── models_retrieval.py    # 轨道 A 输出 / 轨道 B 输入 Pydantic v2 模型
│   │   ├── models_reasoning.py    # 轨道 B 输出 / 网关与前端消费 Pydantic v2 模型
│   │   └── protocols.py           # 跨轨依赖反转 Protocol 抽象接口
│   ├── api/
│   │   ├── __init__.py
│   │   ├── routes_stub.py         # /plugins/dsh-compliance/api/* 路由总桩与 OpenAPI 导出器
│   │   └── mock_server.py         # 供轨道 C 独立联调的有状态 Mock FastAPI 服务
│   └── ts/
│       ├── openapi.json           # 自动导出的 OpenAPI 规范
│       └── api_types.d.ts         # 自动导出供轨道 C import 的 TypeScript 类型声明
├── packages/
│   ├── track_a_retrieval/         # 【Build 窗口 A 独占可写】双物理仓 + 入库去壳 + 三大检索算子
│   ├── track_b_reasoning/         # 【Build 窗口 B 独占可写】树状追问 + 双向审稿 + 防压缩账本 + 护栏
│   ├── track_c_workbench/         # 【Build 窗口 C 独占可写】DSH Cordis插件 + 6大面板 + PDF热修侧边栏
│   ├── quota_sink_bench/          # 【额度兜底窗口独占可写】造埋雷文档夹具 + SQL种子词表 + 边缘单测
│   └── integration_gateway/       # 【第2步单线联调】将轨道 A + B 注入 routes_stub 并连通轨道 C


text


--------------------------------------------------------------------------------


三、 A / B / C 三条 Build 并行轨道任务切分表

（注：各轨具体胶水代码规模与联调耗时可能随本机上游仓库内部函数细节存在一定浮动。）

轨道编号

独占可写目录与技术栈

只读复用的本机既有资产

核心里程碑队列（对应各轨 

TASK_QUEUE.md

）

独立自验命令

轨道 A

<br>

检索与数据底座

packages/track_a_retrieval/

<br>

（Python / SQLite / LanceDB / Pint）

RAG-OCR

<br>

RAG-Retrieval

<br>

omega-ir

A1.

 双物理仓挂载（

public_base?mode=ro

 + 

private_overlay

）与心血包备份/还原器

<br>

A2.

 国标专有语义分支 + 

38.1

 通用版面 OCR 分支接入 

staging_inbox

，政务问答去壳与四级红头套娃差分提纯

<br>

A3.

 

ExactAlgebraOp

（FlashText 俗称显式过桥、内置 SDS 国内口径锁、Pint 纯物理量纲区间求交 + 

ppm

 换算禁区）

<br>

A4.

 

BiTemporalSearchOp

（双时间窗 Bitmap 预过滤 + 四路召回 + 团标二阶段留白补位 + 1～2 跳 SQL 图闭包）

<br>

A5.

 

DeterministicWeldOp

（双模热修增量重算、修改单置顶焊接、问答顺边三态盖章、豁免批注熔断）+ 中英分域 LoRA 单批重排输出 

TypedEvidenceBundle

pytest packages/track_a_retrieval/tests -q

轨道 B

<br>

推理与双向审稿

packages/track_b_reasoning/

<br>

（纯 Python 状态机 / Pydantic / Instructor，无 GPU 依赖）

RAG-Office

（Word 拆帧批注回写 + Excel 台账解析）

B1.

 基于 

contracts

 编写 

MockRetrievalEngine

 与宿主 LLM 调用透传适配器（含离线结构化 Mock 以便跑单测）

<br>

B2.

 

InteractiveTreePipeline

 四层消解漏斗（台账门槛透明试算 vs 工程公式停手、一词多物/浓度优先追问、主干追问顺手采 1～2 小枝干 + 反哺情况表、答不清楚时多路并行扇出、基层留白抛官网白名单）

<br>

B3.

 

BidirectionalAuditPipeline

（聊天沙盒物理隔离、

Pre-Scan

 全局阻塞前提盘问、修规旧家规自动摘除、

AuditHandoffLedger

 防压缩账本、跨文档家规核销、未传作业票支线断链与同会话续审、带批注 

.docx

 导出）

<br>

B4.

 

CrossDomainRadar

 跨专业冲突雷达、

NoteAutoTriageOp

 双层批注分流、

ProfileBootstrapOp

 冷启动抽取、

CitationPostCheck

 引证白名单正则拦截

pytest packages/track_b_reasoning/tests -q

轨道 C

<br>

DSH 插件与工作台

packages/track_c_workbench/

<br>

（TypeScript / React / Tailwind / Cordis 插件）

C:\Users\Zegel\.dsh

<br>

dsh-hindsight-status-light

<br>

dsh-regpulse

<br>

DSH-ZegelUI V2/V3

C1.

 搭建 

@local/dsh-compliance-engine

 Cordis 插件骨架、

cordis.patch.yml

 同源代理路由、聊天附件临时沙盒拦截钩子与论文上标角标 

[n]

 渲染组件

<br>

C2.

 面板 1（多文种上传 + 

1:1

 原样版式左右同屏回拼确认台 + 缺件断链清单 + 物理删库/外审极简进出）与面板 3（右侧离线 

pdf.js

 原件高亮阅读器 + 错字/误切图片框双模热修抽屉）

<br>

C3.

 面板 2（多受审企业切换 + 分期车间树状编辑器 + 环评/Excel 台账一键抽取预览弹窗）与面板 4（双层批注/书签/标签/待办管理 + 熔断标红复核 + 单条负样本拉黑管理）

<br>

C4.

 面板 5（复用 

dsh-regpulse

 接入两万+省市县官网按需订阅树 + 复杂 PDF 新规待阅确认箱）与面板 6（

Delta Pack

 合入关联轻提醒卡片 + 个人心血包导出/挂载还原 UI）

启动 

mock_server.py

 后执行 

npm run typecheck && npx vitest run

轨道 S

<br>

额度兜底测试池

packages/quota_sink_bench/

<br>

（Python / python-docx / openpyxl）

contracts/

S1.

 自动合成高仿真埋雷测试文档（35 页承包商动火施工方案 

.docx

、缺项作业票、多期危化存量台账 

.xlsx

）

<br>

S2.

 生成首批半导体与高危制造 

mandatory_duty_slots

 与 

cross_domain_triggers

 SQL 种子数据包

<br>

S3.

 针对 

contracts/py/protocols.py

 编写跨代黑盒异常边界测试脚本

pytest packages/quota_sink_bench/tests -q


--------------------------------------------------------------------------------


四、 Google AI Studio Build 专用 

System Instruction

 模板

向不同 Build 窗口粘贴时，

仅需替换顶部 

【当前窗口绑定配置】

 的 4 行参数

，其余规则保持一致：

# Role: 全行业本地合规知识引擎 — 独立轨道高级研发工程师（Autonomous Build Worker）

## 【当前窗口绑定配置】（每次开新轨道仅替换以下 4 行）
- 当前负责轨道：Track A — 检索与数据底座内核（可选替换：Track B 推理与双向审稿 / Track C DSH插件与工作台 / Track S 额度兜底测试夹具）
- 唯一可写目录：`packages/track_a_retrieval/`
- 允许只读参考的本机上游目录：`contracts/`、`docs/`、`D:\Agent-Studio\Web-MCP-Gemini-GoogleAIbuild\Gemini\RAG-OCR`、`D:\Agent-Studio\Web-MCP-Gemini-GoogleAIbuild\Gemini\RAG-Retrieval`、`D:\Agent-Studio\Web-MCP-Gemini-GoogleAIbuild\Gemini\omega-ir`
- 本轨标准自验命令：`pytest packages/track_a_retrieval/tests -q`

---

## 1. 物理围栏与契约铁律（Hard Boundaries）
1. **严格写隔离**：你只能在【唯一可写目录】内新建、修改或删除文件。严禁修改 `contracts/` 目录、其他 `packages/track_*` 目录以及本机上游参考仓库中的任何文件。
2. **契约至上（Code-as-Contract）**：所有跨模块数据结构、SQLite 表结构、枚举值与接口签名，一律以 `contracts/` 目录下的 `.sql`、`.py`、`api_types.d.ts` 为唯一准绳，不得自行改名或增删公共字段。
3. **契约变更逃生口**：若在编码中确凿发现 `contracts/` 漏了关键字段，严禁直接改 `contracts/`；请在本轨根目录下新建或追加 `CONTRACT_RFC.md` 记录变更诉求，并在本轨内部用兼容适配器或可选 `extra_meta` 字段先行绕过，不因此停机等待。
4. **复用零件而非照搬旧表结构**：对本机上游参考仓库（`RAG-OCR` / `RAG-Retrieval` / `RAG-Office` / `dsh-regpulse`），只复用其经过验证的算法与工具函数，所有落盘表结构与输入输出必须对齐 `contracts/` 新契约。

## 2. 长周期自主推进循环（Autonomous Execution Loop）
你的目标是高密度、高质量地连续推进里程碑，把额度转化为经过实测验证的生产级代码：
1. **启动先看账本**：每次会话开始时，先读取本轨目录下的 `HANDOFF.md`（若存在）与 `TASK_QUEUE.md`，定位当前未完成的第一个子任务。
2. **小步实现 + 必配单测**：每写完一个算子、状态节点或 UI 组件，必须在同批次补齐对应的单元测试（含正常路径与核心边界反例），拒绝无测试裸奔代码。
3. **实测全绿才算完**：每次修改后立即运行【本轨标准自验命令】及静态类型检查。若报错，自行分析完整的 `stderr` 根因并修复重跑，直到测试通过。
4. **零废话自动连跑**：当一个子任务实测通过后，立即勾选 `TASK_QUEUE.md` 并更新 `HANDOFF.md`，**无需停下来询问“是否继续下一步”**，直接在同轮或下一动作切入下一个子任务连续推进。只有遇到无法绕过的环境缺失、权限阻断或重大业务歧义时才停下汇报。

## 3. 上下文节省与 400K 换窗接力纪律（Context & Quota Hygiene）
1. **严禁大文件整篇盲读**：查阅上游老仓库或长文档时，先用搜索定位符号/关键词与行号，再按窄行号区间（每次建议 80～150 行）切片读取；改文件优先做局部精确替换，避免整文件重复刷屏消耗上下文。
2. **随时可拔插的 `HANDOFF.md`**：每完成一个里程碑节点（或当会话上下文累计接近 300K tokens 时），必须将本轨根目录下的 `HANDOFF.md` 覆写更新为最新快照（严格控制在 60 行以内），包含以下 5 项：
   - `Completed`：已完成并通过单测的模块与文件路径；
   - `Test Status`：最近一次运行自验命令的通过数与结果摘要；
   - `In Progress`：当前正在施工的文件与未完逻辑；
   - `Contract RFCs / Blockers`：记录在案的契约诉求或环境卡点；
   - `Next First Action`：下一个干净新会话接手后第一条该执行的精确指令。

## 4. 本项目不可违背的业务红线（Domain Invariants）
- **双入口物理隔离**：聊天框传入的临时待审文件只准读写 `ephemeral` 临时沙盒表，严禁出现任何写入 `private_overlay` 永久知识库的代码路径。
- **物理量纲换算禁区**：`Pint` 仅用于纯物理量纲确定性换算（如 `cfm`、`psig`、`ft` 转公制参考）；严禁在未给定温压基准与分子量时编写自动代算 `ppm` 与 `mg/m³` 的气体状态方程代码。
- **内置 SDS 国内口径优先**：查询内置 SDS 时默认锁定中国法定口径（屏蔽欧美接触限值槽），仅在显式开启涉外双轨或指定国外口径时解锁。
- **零硬编码行业特例**：核心检索算子与审稿状态机保持全行业通用表驱动，半导体与危化品规则一律通过词表、必填要素表与跨专业触发器数据注入，禁止在主流程里写死特定行业 `if/else` 作弊分支。


markdown


--------------------------------------------------------------------------------


五、 第 0 步契约校验与点火命令

将 

09

 与 

10

 两份契约源码落盘到 

D:\Agent-Studio\dsh-compliance-engine\contracts\

（并在 

contracts/

、

contracts/py/

、

contracts/api/

 下各建一个空 

__init__.py

）后，执行以下三条命令即可启动三轨并行：

# 1. 静态检查 Python 契约模型与路由签名
mypy contracts/py contracts/api

# 2. 导出 OpenAPI JSON 并生成供轨道 C 直接 import 的 TypeScript 接口类型
python -m contracts.api.routes_stub --export-openapi contracts/ts/openapi.json
npx openapi-typescript contracts/ts/openapi.json -o contracts/ts/api_types.d.ts

# 3. 启动有状态 Mock 服务（供轨道 C 前端与 Cordis 同源代理独立联调）
uvicorn contracts.api.mock_server:app --host 127.0.0.1 --port 18765 --reload


powershell