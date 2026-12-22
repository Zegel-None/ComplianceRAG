DeepSeek Harness 插件桥接与专属 RAG UI 工作台设计方案（本机真实宿主与组件对齐版）

文档定位

：承接《02-PRD-v1.1-核准定稿版》（第 3 章不做红线、第 6 章专属工作台规格及相关交互拷问 

A2 / C / D / 10A / 23B / 28 / 29 / 33 / 34 / 35B / 38.1 / 38.2 / 39.1B / 40 / 42 / 43 / 45 / 49 / 53 / 54 / 57 / 59 / 61 / 62 / 63B / 64B / 65B / 66 / 67 / 68 / 69C / 70 / 71 / 72

），并与 

03

（检索引擎）、

05

（推理审稿引擎）后端数据表精确咬合，专职定义

本机 DeepSeek Harness（Cordis 宿主架构）插件挂载协议、专属 RAG UI 工作台六大核心面板的前后端接口契约，以及本机真实代码资产的复用方案

。

架构克制原则

：

不做臃肿的独立重型桌面客户端外壳

（

拷问 A2 / 43

），直接按本机 

DeepSeek Harness（C 盘 

C:\Users\Zegel\.dsh

 npm 版 Cordis 宿主）

 的标准 

@local/*

 插件包规范寄生运行；所有图形化管理与核验动作全部收敛在 

6 个职责边界清晰的工作台面板

（

拷问 62

），100% 单人单机设计，零账号登录与多人权限审批流负担（

拷问 10A / 45

），遵循 

MIT

 协议将插件代码与 10+ GB 公开底座数据包解耦分发（

拷问 C / 14

）。


--------------------------------------------------------------------------------


1. 本机宿主寄生拓扑与三道核心桥接契约（Host-Plugin Bridge）

遵循本机 

目录分类地图.md

 与 

~\.dsh

 真实运行时约定：DSH 宿主配置与插件挂载位于 C 盘 

C:\Users\Zegel\.dsh

（通过 

cordis.patch.yml

 注册 

@local/dsh-compliance-engine

 插件 Bundle，前端注入 

@deepseek-ai/dsh-client-ui-sidebar

、

@deepseek-ai/dsh-client-ui-slots

、

@deepseek-ai/dsh-client-locale

 插槽，并通过宿主同源代理路由 

/plugins/dsh-compliance/*

 转发至本地 Python FastAPI 合规内核，彻底规避浏览器跨域拦截）；大型只读底座 

public_base

（10+ GB）与个人叠加仓 

private_overlay

 独立存放于本地数据盘（不混入通用 

WeKnora

 容器或 

Hindsight

 会话记忆库，保障单包独立迁移备份 

拷问 72

）。

1.1 双文件入口物理隔离契约（

拷问 59

 楚河汉界）

通道 1：Harness 聊天框拖入/上传附件流（

Ephemeral Chat Stream

）

路由终点

：仅路由至 

05

 号引擎的 

/plugins/dsh-compliance/api/audit/ephemeral-upload

 临时会话沙盒（写入 

ephemeral_audit_frames

），或作为单次追问补充的现场混配药水 SDS 临时上下文。

物理禁令

：接口层无任何通往 

private_overlay

 永久知识库写入函数的调用链，从根源杜绝待审初稿中的违规参数污染正式合规标尺。

通道 2：RAG UI 工作台「入库上传」专属流（

Permanent Ingestion Stream

）

路由终点

：仅允许从工作台 

面板 1

 的「入库上传」按钮触发 

/plugins/dsh-compliance/api/kb/stage-upload

，强制先进入 

staging_inbox

 生成 

1:1

 原样版式回拼确认视图，经工程师点击「正式入库」后才写入 

private_overlay

。

1.2 宿主大模型 API 无感透传契约（

拷问 15A / 16 / 61 / 64B

）

零独立配钥负担

：插件自身不维护任何云端或内网大模型供应商密钥表；10+ GB 知识底座与向量/重排模型在本地运行，所有分叉抽取、整篇审稿裁决与批注双层分流的 LLM 请求，直接复用 DSH 宿主当前会话已激活的模型路由通道（

拷问 61

：“Harness 接了谁家的 API 我们不管”）。

弱模型机械引证兜底（

拷问 64B

）

：无论宿主当前挂载的是旗舰推理模型还是轻量模型，插件输出送达聊天框前均在本地强制执行 

05

 号引擎的 

CitationPostCheck

（引证白名单机械护栏）

，正则拦截任何不在当轮召回池内的虚构标准号、条文号与越界角标 

[n]

。

1.3 基层细则留白时的宿主在线 Search 回调契约（

拷问 53

）

当用户询问具体市/区县基层执行口径而本地 

Slot 1..5

 无该属地细则命中时，插件后端从 

public_base.gov_portal_registry

 查出该省市县委办局的官方域名白名单（如 

site:sthjj.suzhou.gov.cn

、

site:yjglj.suzhou.gov.cn

），向宿主 Agent 返回结构化工具回调载荷，直接驱动宿主在线 

search

 工具定向抓取当地官方网页补位，严禁高频刷无营养的“未收录免责护栏”。


--------------------------------------------------------------------------------


2. 专属「RAG UI 工作台」六大面板架构与接口契约（

拷问 62

）

通过 DSH Web Client Slot 在左侧边栏挂载「合规知识工作台」入口，并在聊天主视图右侧挂载「离线原件对照侧边栏」，6 大面板与后端表结构一一对应：

面板 1：知识入库、

1:1

 原样版式回拼确认台与资产/缺件台账（

拷问 17A / 38.1 / 54 / 57 / 59 / 63B / 67 / 71

）

核心交互流

：

多文种 BYOD 上传（

17A / 38.1 / 54

）

：支持上传商业购买的 

GB/T

、行标、团体标准（

T/XXX

）、设计手册、英文原版 

SEMI / NFPA / FM

 PDF、本公司正式安全管理制度/作业票模板/施工方案、地方线下非公开下发的红头工作方案及机台 OEM 手册（后台自动按文种路由至国标专有解析分支或 

38.1

 通用版面 OCR 分支）。

1:1

 原样版式回拼左右同屏确认台（

拷问 63B

）

：上传后调用本机 

RAG-OCR

 回拼引擎，左屏渲染原始文档版面，右屏按原版面 

1:1

 回拼解析后的文本、黑体强条高亮标记、多级表格及目录条款树与元数据；工程师肉眼核对无误（或顺手热修个别框体）后点「正式入库」转入 

private_overlay

。

资产换版/删库与缺件断链台账（

57 / 67 / 71

）

：

展示已入库私有文档与历次审稿触发的 

BRANCH_BROKEN_MISSING_DOC

 缺件断链清单

（支持一键补传标准或表单唤醒续审）；

支持文档换版替换与彻底物理删除：物理删除后写入 

tombstone_docs

（历史对话点击旧角标时友好提示“该私有源文档已由用户移除”），同时因企业现状批注采用反向指针挂在面板 2 企业节点上，

换版或删书绝不丢失用户历史现状笔记

，仅在受影响的企业现状节点备注自动追加“关联家规/标准已更新或移除，请复核”标记（

拷问 67

）；

外审专家极简资料进出（

拷问 71

）

：不设计任何冗余的“出发前离线备战包”或“审毕冻结封存/净身销毁”状态机——被抽调外审时有参考资料直接在此手动入库，审完不用直接在此手动删掉即可。

后端绑定表

：

private_overlay.staging_inbox

、

private_overlay.canonical_blocks

、

private_overlay.tombstone_docs

。

面板 2：结构化企业 / 项目基本情况表编辑器（

拷问 D / 35B / 36B / 40 / 68 / 69C / 71

）

层级树状清单结构（非散文 

.md

，

拷问 40

）

：

根节点（企业/项目级，支持轻量多受审企业切换 

35B / 68 / 71

）

：属地省/市/区县/园区级联选择（联动激活面板 5 官网订阅）、大行业分类、是否勾选启用 

SEMI / NFPA / FM

 中外双轨对标。切换当前激活的受审企业档案时，该企业的私有现状批注严格隔离不串味，而同属地的跨企业公共执法经验自动随身复用。

子节点（分期车间/设施与物料台账级）

：如“一期 Fab 洁净厂房（2014 建成投产，无改扩建）”“二期特气站（2023 新建）”（支撑 

36B

 新老划断主干自动剪枝）、关键工艺设备节点（反向关联 OEM 手册）、特气与危化品存量台账（支撑 

60B

 重大危险源临界量自动透明试算）。

双通道零阻力冷启动（

拷问 D / 36B / 69C

）

：

极简隐私起步 + 边聊边长

：注重隐私的用户可长期仅填根节点“属地 + 大行业”两项即开干（

拷问 D

）；后续问答追问新老划断年份或审稿识别出车间分期/物料信息时，聊天框提示一键确认写回本表，以后每次直接复用（

36B / 69A

）。

既有报告/台账一键铺底（

69B

）

：提供「从环评 / 安评报告或危化品台账 Excel 一键抽取生成初稿」按钮，解析结果填入树状表单草稿供人工核对保存。

后端绑定表

：

private_overlay.enterprise_profile_nodes

、

private_overlay.chemical_inventory

。

面板 3：论文角标联动右侧「离线原件阅读器」与双模原地 OCR 热修（

拷问 28 / 29 / 33 / 38.2 / 39.1B

）

纯断网离线秒开与图文同屏

：

聊天回答中的知识库引用统一渲染为学术论文式小数字上标角标 

[1]

、

[2]

（绑定 

clause_uri + source_doc_path + page_no + bbox

）。

点击任意角标（纯断网离线可用 

39.1B

），右侧立即滑出原件对照侧边栏：调取 

public_base

 或 

private_overlay

 本地原始版面文件自动翻至对应页码，高亮框选目标条款正文、置顶焊接的《修改单》切页、《条文说明》及关联 

300-DPI 工程构造附图

（附图仅原样放大展示供工程师肉眼识读，不强抽图内几何规则 

拷问 33

）。

双模原地 OCR 热修（

拷问 29 / 38.2 / 纠偏 14

）

：

模式 A（错别字/小数点原地热修 

TEXT_TYPO_FIX

）

：选中文本直接改字保存；

模式 B（局部文字被误切成图片框补录 

MISCUT_IMAGE_TO_TEXT

）

：点击被误识为图片的局部文字框，选择「转为正文并补录文字」，写入 

private_overlay.override_ops

 并毫秒级单条增量更新 FTS5 与 LanceDB 向量，再次查询立即生效且后续合入官方 

Delta Pack

 永不覆盖。

面板 4：双层实战批注、书签标签、熔断复核与负样本调教台（

拷问 34 / 35B / 42 / 49 / 67 / 68

）

全形态标记与 LLM 双层自动分流管理

：

支持对任意条款加

自定义标签（

tags

）、收藏书签（

bookmarks

）、标记“本厂尚未完成”整改待办

及撰写实战批注（

拷问 34

）。

第一层视图（当前企业车间现状/待办/豁免，反向挂载法条指针 

67

）

：集中展示绑定在当前企业基本情况节点上的现状笔记与未完成待办；

置顶标红高亮因底层修法或触碰新版《重大事故隐患判定标准》被自动熔断的旧豁免批注（

FROZEN_BY_LAW_CHANGE

，

拷问 42

）

，以及因法条/家规换版打上“请人工复核”标记的节点。

第二层视图（跨企业属地公共执法经验 

68

）

：集中管理由 

NoteAutoTriageOp

 自动分流至「属地 + 法条锚点」的普适验收口径与条文解读心得（支持手动拖拽调整分流归属，换公司或抽调外审时随身唤醒）。

单条负样本拉黑清单（

拷问 49

）

：聊天引用旁提供极简「此条与当前工艺/场景无关（拉黑）」开关，点击后当次剔除重推并静默写入 

negative_feedback_log

 正负样本对日志，可在本面板查看或撤销误拉黑项。

面板 5：全国省市县官网爬虫订阅与「新规待阅确认箱」（

拷问 54 / 62 / 65B / 66 / 70

）

按需定向激活（

拷问 66

）

：树状展示内置 

gov_portal_registry

 全国两万+省市县委办局（应急、环保、住建、消防、市监、工信、卫健等）官网栏目名录，出厂默认仅激活「国家部委 + 面板 2 企业属地自动匹配项（及用户手动勾选关注项）」，其余两万余个非关注基层源保持休眠；底层抓取、有效性判定、非合规日常行政噪音过滤与磁盘容量管控直接复用本机现成 

dsh-regpulse

 内核（

拷问 54 / 70

）。

按格式与相关性双轨入库（

拷问 65B

）

：基层官网发布的原生 

HTML

 与 

Word

 通知/政务问答直接后台静默解析入库；若抓到排版复杂的 

PDF

 附件且命中用户关注属地/行业范围

，则推送至本面板的**「新规待阅确认箱」**，点击即可调起面板 1 同款 

1:1

 原样版式回拼视图顺手阅读新规并确认入库。

面板 6：

Delta Pack

 增量同步、关联轻提醒中心与个人心血包迁移台（

拷问 23B / D / 72

）

官方 

Delta Pack

 一键合入与关联轻提醒清单（

23B / D

）

：拉取或导入中心化编译的公开底座增量包原子更新 

public_base

 后，自动展示 

law_change_light_alerts

 

关联轻提醒清单

（明确提示哪条更新的外部法标与用户已归档的哪份

企业管理制度或施工方案

存在引用关联，

仅弹轻提醒，绝不在后台静默偷跑大模型全文重审

）。

个人心血增量包一键导出 / 换机挂载还原（

拷问 72

）

：将 

private_overlay

 全量私有购买标准、企业分期档案、双层批注/书签/待办、本地 OCR 双模热修补丁与负样本日志独立打包导出，重装系统或换新电脑时一键挂载无损归位并自动核验底座版本。


--------------------------------------------------------------------------------


3. 本机真实代码资产与成熟开源 UI 组件复用索引

工作台与桥接模块

直接复用的本机真实资产 / 成熟开源组件

需编写的薄对接胶水

DSH 宿主插件 Bundle 与侧边栏/抽屉插槽

本机 

C:\Users\Zegel\.dsh

 Cordis 宿主架构，直接照搬 

D:\Agent-Studio\DSH-Workspace\DSH maintain\plugins\dsh-hindsight-status-light

（

package.json

 

dsh.bundle

/

dsh.client

、

cordis.patch.yml

 同源代理路由、

@deepseek-ai/dsh-client-ui-sidebar

 & 

@deepseek-ai/dsh-client-ui-slots

 插槽挂载）；UI 交互规范参考 

DSH-Workspace\DSH-ZegelUI V2

，节点契约测试参考 

DSH-ZegelUI V3

注册工作台入口插槽、聊天消息上标角标 

[n]

 点击抽屉事件及聊天附件临时沙盒路由钩子（~260 行 JS/TS）

工作台前端骨架与全国省市县官网爬虫管理台

本机 

D:\Agent-Studio\dsh-regpulse

（现成 

React + Vite + Tailwind + Express + better-sqlite3

 前后端组件，含 

server/engine/{channelInspector,crawlAccelerator,decisionTree,enforcementFilter}.ts

、

server/db/{channelDb,policyQaDb,enforcementDb,interpretationDb}.ts

 及 

src/components/sidebar

）

对接 

gov_portal_registry

 属地按需激活队列，增加复杂 

PDF

 附件分流写入 

staging_inbox

 钩子（~200 行 TS/Python）

1:1

 原样版式回拼与左右同屏对比台

本机 

D:\Agent-Studio\Web-MCP-Gemini-GoogleAIbuild\Gemini\RAG-OCR\src\rag_ocr\full_ocr_reconstruct.py

 与 

visual_compare.py

（单测 

tests/test_xray_visual_mode.py

 已跑通）

封装 FastAPI 预览接口返回原页渲染图 + 

1:1

 回拼叠层及确认转正/热修保存接口（~300 行 Python/TSX）

右侧离线 PDF 原件高亮阅读器与双模热修框

开源 

Mozilla 

pdf.js

 / 

react-pdf-highlighter-extended

（基于离线原件 

page_no + bbox

 归一化坐标自动滚页高亮框选与误切图片框点击补录）

对接本地双仓离线原件只读文件流接口与 

override_ops

 双模热修提交表单（~280 行 TSX）

企业情况表树状编辑器与报告/台账一键铺底

本机 

D:\Agent-Studio\Web-MCP-Gemini-GoogleAIbuild\Gemini\RAG-Office\src\rag_office\word\parser.py

 & 

excel/engine.py

、

excel/metrics.py

 + React 树状表单组件

绑定 

enterprise_profile_nodes

 多企业切换/CRUD 接口与冷启动抽取草稿确认弹窗（~320 行 TSX/Python）