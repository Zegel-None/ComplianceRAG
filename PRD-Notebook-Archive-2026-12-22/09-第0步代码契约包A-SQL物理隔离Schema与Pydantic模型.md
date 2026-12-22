第 0 步全局只读代码契约包（Part A）：三库物理隔离 SQL Schema 与 Python Pydantic / Protocol 契约

文档用途

：直接解压落盘至 

D:\Agent-Studio\dsh-compliance-engine\contracts\

 目录下的数据库建表脚本与跨轨 Python 类型契约。包含 

schema_public.sql

、

schema_private.sql

、

schema_ephemeral.sql

、

enums.py

、

models_retrieval.py

、

models_reasoning.py

 与 

protocols.py

 共 7 份核心文件。


--------------------------------------------------------------------------------


1. 

contracts/sql/schema_public.sql

（只读公开底座仓 DDL）

-- contracts/sql/schema_public.sql
-- 只读公开底座仓 (public_base.db)，运行时以 URI ?mode=ro 挂载

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS meta_manifest (
    public_base_version TEXT PRIMARY KEY,   -- 例: '2026.12.01-r1'，供心血包还原与 Delta Pack 校验
    schema_version      TEXT NOT NULL,      -- 例: '1.0.0'
    built_at            TEXT NOT NULL
);

-- 1. 统一入库同构块主表 (Zone A / B / D；稠密向量存只读 LanceDB，以 clause_uri 主键对齐)
CREATE TABLE IF NOT EXISTS canonical_blocks (
    clause_uri          TEXT PRIMARY KEY,   -- 全局唯一法源锚点，例: 'GB50016-2014(2018)#3.2.1'
    doc_id              TEXT NOT NULL,
    doc_title           TEXT NOT NULL,
    std_family          TEXT NOT NULL,      -- 标准族，例: 'GB 50016'
    -- Zone A: 纯净检索文本面
    search_text         TEXT NOT NULL,
    bm25_body           TEXT NOT NULL,
    bm25_crumb          TEXT NOT NULL DEFAULT '',
    -- Zone B: 强类型标量过滤面 (同步镜像至 LanceDB BITMAP/BTREE 标量索引)
    stratum             TEXT NOT NULL CHECK (stratum IN (
                            'S1_MANDATORY_REDLINES', 'S2_ENTERPRISE_PERMITS',
                            'S3_DOMESTIC_TECH_STDS', 'S4_INTL_DUAL_TRACK',
                            'S5_GOV_PRACTICE_NOTES', 'S6_COLD_ARCHIVE_CASES'
                        )),
    authority_level     TEXT NOT NULL CHECK (authority_level IN ('L1','L2','L3','L4','L5','L6','L7','L8')),
    clause_role         TEXT NOT NULL CHECK (clause_role IN (
                            'SCOPE_ENTRY', 'GRADING_PIVOT', 'DUTY_NORM', 'PENALTY'
                        )),
    effective_from_year INTEGER NOT NULL,
    effective_to_year   INTEGER NOT NULL DEFAULT 9999,
    is_retroactive      INTEGER NOT NULL DEFAULT 0 CHECK (is_retroactive IN (0, 1)),
    clause_nature       TEXT NOT NULL DEFAULT 'OPERATION_MGMT' CHECK (clause_nature IN (
                            'HARDWARE_DESIGN', 'OPERATION_MGMT'
                        )),
    clause_status       TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (clause_status IN (
                            'ACTIVE', 'AMENDED', 'PARTIALLY_ABOLISHED', 'REPEALED'
                        )),                 -- 拷问 50: 独立于整本书状态的条款级效力列
    track_type          TEXT NOT NULL DEFAULT 'CN_DOMESTIC' CHECK (track_type IN (
                            'CN_DOMESTIC', 'INTL_DUAL_TRACK'
                        )),
    region_code         TEXT NOT NULL DEFAULT 'CN-ALL', -- 国家部委 'CN-ALL' 或省市县级联码 '320571'
    dept_tags_json      TEXT NOT NULL DEFAULT '[]',     -- JSON 数组: ["SAFETY","FIRE","ENV","OHS"]
    wake_mode           TEXT NOT NULL DEFAULT 'ALWAYS' CHECK (wake_mode IN (
                            'ALWAYS', 'ON_DEMAND_GAP_FILL', 'ON_DEMAND_DEVICE',
                            'ON_DEMAND_CASE', 'ON_DEMAND_ORIGIN'
                        )),
    -- Zone D: 原文溯源与离线附图指针面
    raw_display_text    TEXT NOT NULL,
    normative_digest    TEXT NOT NULL DEFAULT '',
    source_doc_path     TEXT NOT NULL,      -- 相对离线原件包路径，纯断网可读 (拷问 39.1B)
    page_no             INTEGER NOT NULL DEFAULT 1,
    bbox_json           TEXT NOT NULL DEFAULT '[]',     -- [x0, y0, x1, y1] 归一化坐标
    figure_assets_json  TEXT NOT NULL DEFAULT '[]',     -- 关联 300-DPI 附图列表 (仅展示不强抽规则 拷问 33)
    qa_date             TEXT,                           -- 仅 GovQA 填写，用于顺边核验引法换版 (拷问 22)
    diff_parent_doc_id  TEXT                            -- 仅红头套娃差分块填写上级母本 ID (拷问 37B)
);

CREATE INDEX IF NOT EXISTS idx_pub_blocks_filter
    ON canonical_blocks (stratum, clause_status, wake_mode, region_code);
CREATE INDEX IF NOT EXISTS idx_pub_blocks_bitemporal
    ON canonical_blocks (clause_nature, is_retroactive, effective_from_year, effective_to_year);
CREATE INDEX IF NOT EXISTS idx_pub_blocks_role
    ON canonical_blocks (std_family, clause_role);

-- 2. Pint 归一化物理量纲区间子表 (拷问 48 / 60B)
CREATE TABLE IF NOT EXISTS metric_intervals (
    interval_id         TEXT PRIMARY KEY,
    clause_uri          TEXT NOT NULL REFERENCES canonical_blocks(clause_uri),
    metric_name         TEXT NOT NULL,      -- 例: '防火间距', '排风量', '动火中断重测间隔'
    dimension_tag       TEXT NOT NULL,      -- 例: 'length', 'volumetric_flow', 'pressure', 'time'
    si_unit             TEXT NOT NULL,      -- 例: 'm', 'm**3/h', 'kPa', 'min'
    min_val             REAL,               -- 无下限为 NULL
    min_inclusive       INTEGER NOT NULL DEFAULT 1,
    max_val             REAL,               -- 无上限为 NULL
    max_inclusive       INTEGER NOT NULL DEFAULT 1,
    raw_value_text      TEXT NOT NULL,      -- 原文数值与单位原貌，例: '250 cfm', '10 mg/m³'
    forbid_gas_eos_conv INTEGER NOT NULL DEFAULT 1 CHECK (forbid_gas_eos_conv IN (0, 1)), -- ppm<->mg/m³ 禁代算锁
    condition_note      TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_pub_metrics_dim ON metric_intervals (dimension_tag, metric_name);

-- 3. 有界 1~2 跳类型化引用图边表 (Zone C)
CREATE TABLE IF NOT EXISTS norm_graph (
    edge_id             TEXT PRIMARY KEY,
    src_clause_uri      TEXT NOT NULL,
    dst_clause_uri      TEXT NOT NULL,
    edge_type           TEXT NOT NULL CHECK (edge_type IN (
                            'AMENDS', 'REPLACES', 'EXPLAINS', 'ATTACHES_FIG', 'REFERS_TO', 'CITES'
                        )),
    edge_note           TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_pub_graph_src ON norm_graph (src_clause_uri, edge_type);
CREATE INDEX IF NOT EXISTS idx_pub_graph_dst ON norm_graph (dst_clause_uri, edge_type);

-- 4. 《第 X 号修改单》与通用规范单条废止前置焊接补丁表 (拷问 46 / 50)
CREATE TABLE IF NOT EXISTS write_ahead_patches (
    patch_id                TEXT PRIMARY KEY,
    target_clause_uri       TEXT NOT NULL REFERENCES canonical_blocks(clause_uri),
    patch_type              TEXT NOT NULL CHECK (patch_type IN ('AMENDMENT_SLIP', 'PARTIAL_ABOLISH_NOTICE')),
    patch_title             TEXT NOT NULL,      -- 例: '《GB 50016》第1号修改单'
    effective_date          TEXT NOT NULL,
    patched_display_text    TEXT NOT NULL,
    replacement_clause_uri  TEXT,               -- 活书废强条导向的新通用规范条款 URI
    source_doc_path         TEXT NOT NULL,
    page_no                 INTEGER NOT NULL DEFAULT 1,
    bbox_json               TEXT NOT NULL DEFAULT '[]'
);

CREATE INDEX IF NOT EXISTS idx_pub_patches_target ON write_ahead_patches (target_clause_uri);

-- 5. 系统出厂内置大厂 SDS 基础库与危化品俗称字典 (拷问 51B / 55 / 58 / 纠偏 1)
CREATE TABLE IF NOT EXISTS builtin_sds_catalog (
    cas_no                  TEXT PRIMARY KEY,
    un_no                   TEXT,
    cn_std_name             TEXT NOT NULL,
    en_std_name             TEXT NOT NULL DEFAULT '',
    phys_explosion_json     TEXT NOT NULL,      -- 闪点、LFL/UFL、自燃点、不相容混存禁忌
    oel_cn_domestic_json    TEXT NOT NULL,      -- 中国 GBZ 2.1 法定限值槽 (默认唯一激活)
    oel_intl_foreign_json   TEXT NOT NULL DEFAULT '{}', -- 欧美 OSHA/ACGIH 槽 (默认加锁屏蔽 拷问 58)
    gb18218_critical_tons   REAL                -- GB 18218 重大危险源临界量 Q_i (吨)
);

CREATE TABLE IF NOT EXISTS chemical_aliases (
    alias_term                  TEXT PRIMARY KEY,   -- 例: '片碱', '白电油', 'BOE', '双氧水'
    is_ambiguous_substance      INTEGER NOT NULL DEFAULT 0 CHECK (is_ambiguous_substance IN (0, 1)),
    mapped_cas_no               TEXT REFERENCES builtin_sds_catalog(cas_no),
    mapped_cn_std_name          TEXT,
    candidate_substances_json   TEXT NOT NULL DEFAULT '[]', -- 一词多物候选集 (如白电油 -> 正己烷/石脑油/溶剂油)
    requires_conc_clarification INTEGER NOT NULL DEFAULT 0 CHECK (requires_conc_clarification IN (0, 1)),
    conc_threshold_hint         TEXT NOT NULL DEFAULT ''    -- 法定浓度分界说明
);

-- 6. 法定必填要素骨架表 (支撑反向查沉默漏项 拷问 11B)
CREATE TABLE IF NOT EXISTS mandatory_duty_slots (
    duty_slot_id        TEXT PRIMARY KEY,
    topic_code          TEXT NOT NULL,      -- 例: 'HOT_WORK', 'CONFINED_SPACE', 'SPECIAL_GAS'
    duty_title          TEXT NOT NULL,      -- 例: '特级动火连续气体监测与视频采集'
    anchor_clause_uri   TEXT NOT NULL,
    match_keywords_json TEXT NOT NULL DEFAULT '[]'
);

CREATE INDEX IF NOT EXISTS idx_pub_duty_topic ON mandatory_duty_slots (topic_code);

-- 7. 跨专业“按下葫芦浮起瓢”连带与正面冲突触发规则表 (拷问 32 / 纠偏 12)
CREATE TABLE IF NOT EXISTS cross_domain_triggers (
    trigger_id              TEXT PRIMARY KEY,
    trigger_keywords_json   TEXT NOT NULL,      -- 例: ["RTO", "蓄热式焚烧"] 或 ["洁净室回风", "正压"]
    sds_condition_expr      TEXT NOT NULL DEFAULT '', -- 例: 'flash_point_c < 28 OR has_toxic_gas == true'
    src_domain              TEXT NOT NULL,      -- 例: 'ENV'
    target_domain           TEXT NOT NULL,      -- 例: 'FIRE_SAFETY'
    is_direct_conflict      INTEGER NOT NULL DEFAULT 0 CHECK (is_direct_conflict IN (0, 1)),
    severity_level          TEXT NOT NULL CHECK (severity_level IN ('HIGH_REDLINE', 'FATAL_CONFLICT', 'ADVISORY')),
    fact_summary_template   TEXT NOT NULL,
    counter_clause_uris_json TEXT NOT NULL      -- 暂存种子，供下一轮秒级展开
);

-- 8. 全国两万+省市县委办局官网名录双用表 (后台爬虫订阅 + 基层留白在线 Search 域名补位 拷问 53 / 66)
CREATE TABLE IF NOT EXISTS gov_portal_registry (
    portal_id           TEXT PRIMARY KEY,
    region_code         TEXT NOT NULL,      -- 省/市/区县行政区划码，国家部委为 'CN-ALL'
    dept_type           TEXT NOT NULL,      -- 'EMERGENCY', 'ECOLOGY_ENV', 'HOUSING', 'FIRE', 'MARKET_REG', 'MIIT', 'NHC'
    org_name            TEXT NOT NULL,
    domain_whitelist    TEXT NOT NULL,      -- 例: 'yjglj.suzhou.gov.cn'
    list_url            TEXT NOT NULL,
    is_national_default INTEGER NOT NULL DEFAULT 0 CHECK (is_national_default IN (0, 1))
);

CREATE INDEX IF NOT EXISTS idx_pub_portal_region ON gov_portal_registry (region_code, dept_type);

-- 9. 六域独立 IDF 词法统计 FTS5 虚拟表 (防长篇案例/手册稀释短促强条 BM25 权重)
CREATE VIRTUAL TABLE IF NOT EXISTS fts_s1 USING fts5(clause_uri UNINDEXED, bm25_crumb, bm25_body, tokenize='unicode61');
CREATE VIRTUAL TABLE IF NOT EXISTS fts_s2 USING fts5(clause_uri UNINDEXED, bm25_crumb, bm25_body, tokenize='unicode61');
CREATE VIRTUAL TABLE IF NOT EXISTS fts_s3 USING fts5(clause_uri UNINDEXED, bm25_crumb, bm25_body, tokenize='unicode61');
CREATE VIRTUAL TABLE IF NOT EXISTS fts_s4 USING fts5(clause_uri UNINDEXED, bm25_crumb, bm25_body, tokenize='unicode61');
CREATE VIRTUAL TABLE IF NOT EXISTS fts_s5 USING fts5(clause_uri UNINDEXED, bm25_crumb, bm25_body, tokenize='unicode61');
CREATE VIRTUAL TABLE IF NOT EXISTS fts_s6 USING fts5(clause_uri UNINDEXED, bm25_crumb, bm25_body, tokenize='unicode61');


sql


--------------------------------------------------------------------------------


2. 

contracts/sql/schema_private.sql

（个人心血叠加仓 DDL）

-- contracts/sql/schema_private.sql
-- 读写私有叠加仓 (private_overlay.db)，独立打包即可完成个人心血迁移 (拷问 72)

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS overlay_manifest (
    overlay_id                  TEXT PRIMARY KEY,
    bound_public_base_version   TEXT NOT NULL,
    schema_version              TEXT NOT NULL,
    exported_at                 TEXT
);

-- 1. 企业/项目档案主根 (支持轻量切换受审企业，兼容极简两项隐私画像 拷问 D / 35B / 71)
CREATE TABLE IF NOT EXISTS enterprise_profiles (
    enterprise_id           TEXT PRIMARY KEY,
    enterprise_name         TEXT NOT NULL,
    is_active_context       INTEGER NOT NULL DEFAULT 0 CHECK (is_active_context IN (0, 1)),
    region_code             TEXT NOT NULL,      -- 省/市/区县码，自动联动激活官网爬虫订阅
    industry_code           TEXT NOT NULL,      -- 例: 'SEMICONDUCTOR', 'FINE_CHEMICAL'
    enable_intl_dual_track  INTEGER NOT NULL DEFAULT 0 CHECK (enable_intl_dual_track IN (0, 1)), -- SEMI/NFPA/FM 开关
    privacy_mode            TEXT NOT NULL DEFAULT 'MINIMAL' CHECK (privacy_mode IN ('MINIMAL', 'STRUCTURED_FULL')),
    updated_at              TEXT NOT NULL
);

-- 2. 结构化分期厂房/车间/设备树节点 (宇宙中心：反向挂载外部法条与内部家规指针 拷问 36B / 40 / 67)
CREATE TABLE IF NOT EXISTS enterprise_profile_nodes (
    node_id                 TEXT PRIMARY KEY,
    enterprise_id           TEXT NOT NULL REFERENCES enterprise_profiles(enterprise_id) ON DELETE CASCADE,
    parent_node_id          TEXT REFERENCES enterprise_profile_nodes(node_id) ON DELETE CASCADE,
    node_type               TEXT NOT NULL CHECK (node_type IN (
                                'PHASE_FAB', 'WORKSHOP', 'WAREHOUSE', 'GAS_STATION', 'PROCESS_TOOL', 'ENV_FACILITY'
                            )),
    node_name               TEXT NOT NULL,      -- 例: '一期光刻洁净厂房', '2号特气柜'
    built_year              INTEGER,            -- 建成投产年份，驱动 36B 新老划断双时间窗
    last_expansion_year     INTEGER,            -- 最近改扩建年份 (无改扩建则为 NULL)
    has_expansion           INTEGER NOT NULL DEFAULT 0 CHECK (has_expansion IN (0, 1)),
    bound_oem_doc_id        TEXT,               -- 关联私有 OEM 设备手册 ID
    reverse_clause_uris_json TEXT NOT NULL DEFAULT '[]', -- 反向挂载的外部法条与内部家规 URI 列表
    change_recheck_remark   TEXT NOT NULL DEFAULT ''     -- 底层法条/家规换版或删除时自动追加的复核提示 (拷问 67)
);

CREATE INDEX IF NOT EXISTS idx_priv_nodes_ent ON enterprise_profile_nodes (enterprise_id);

-- 3. 企业危化品与特气存量台账表 (支撑 60B 法定分级门槛透明试算与 69C Excel 一键铺底)
CREATE TABLE IF NOT EXISTS chemical_inventory (
    inventory_id            TEXT PRIMARY KEY,
    enterprise_id           TEXT NOT NULL REFERENCES enterprise_profiles(enterprise_id) ON DELETE CASCADE,
    node_id                 TEXT REFERENCES enterprise_profile_nodes(node_id) ON DELETE SET NULL,
    cas_no                  TEXT,
    material_name           TEXT NOT NULL,
    concentration_pct       REAL,               -- 质量或体积浓度百分比 (未知则为 NULL)
    max_storage_tons        REAL NOT NULL,      -- 现场最大存量 q_i (折算为吨)
    raw_qty_display         TEXT NOT NULL,      -- 台账原始记录，例: '50L 钢瓶 × 4 瓶'
    critical_qty_tons       REAL,               -- 对应标准临界量 Q_i (吨)
    ledger_source_note      TEXT NOT NULL DEFAULT ''
);

-- 4. 入库 1:1 回拼待阅确认与爬虫复杂 PDF 暂存表 (拷问 63B / 65B)
CREATE TABLE IF NOT EXISTS staging_inbox (
    staging_id              TEXT PRIMARY KEY,
    source_channel          TEXT NOT NULL CHECK (source_channel IN ('WORKBENCH_UPLOAD', 'CRAWLER_PDF_REVIEW')),
    doc_category            TEXT NOT NULL,      -- 'BYOD_STD', 'ENTERPRISE_RULE', 'CONSTRUCTION_PLAN', 'OFFLINE_RED_HEADER', 'GOV_PDF'
    ocr_branch              TEXT NOT NULL CHECK (ocr_branch IN ('GB_SEMANTIC', 'GENERIC_LAYOUT')), -- 拷问 38.1 双分支
    doc_title               TEXT NOT NULL,
    raw_file_path           TEXT NOT NULL,
    reconstruct_preview_path TEXT NOT NULL,     -- 1:1 原样版式回拼预览包路径
    staged_blocks_json      TEXT NOT NULL,
    review_status           TEXT NOT NULL DEFAULT 'PENDING' CHECK (review_status IN ('PENDING', 'APPROVED', 'DISCARDED')),
    created_at              TEXT NOT NULL
);

-- 5. 私有正式入库文档登记表、同构块表与物理删库墓碑表 (拷问 17A / 52B / 67 / 71)
CREATE TABLE IF NOT EXISTS private_docs (
    doc_id                  TEXT PRIMARY KEY,
    enterprise_id           TEXT,               -- 家规/批复/方案绑定具体企业；通用购买外标/团标可为 NULL 全局共享
    doc_title               TEXT NOT NULL,
    doc_category            TEXT NOT NULL CHECK (doc_category IN (
                                'BYOD_TECH_STD', 'INTL_STD', 'GROUP_STD_MANUAL', 'EIA_PERMIT',
                                'ENTERPRISE_RULE', 'CONSTRUCTION_PLAN', 'WORK_PERMIT_TPL',
                                'OFFLINE_RED_HEADER', 'CRAWLER_GOV_DOC', 'OEM_MANUAL'
                            )),
    version_tag             TEXT NOT NULL DEFAULT 'v1',
    source_doc_path         TEXT NOT NULL,
    ingested_at             TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tombstone_docs (
    doc_id                  TEXT PRIMARY KEY,
    doc_title               TEXT NOT NULL,
    doc_category            TEXT NOT NULL,
    deleted_at              TEXT NOT NULL       -- 历史角标点击时返回 PRIVATE_SOURCE_REMOVED_BY_USER
);

CREATE TABLE IF NOT EXISTS canonical_blocks (
    clause_uri              TEXT PRIMARY KEY,
    doc_id                  TEXT NOT NULL REFERENCES private_docs(doc_id) ON DELETE CASCADE,
    enterprise_id           TEXT,               -- 企业私有家规/批复隔离键
    doc_title               TEXT NOT NULL,
    std_family              TEXT NOT NULL,
    search_text             TEXT NOT NULL,
    bm25_body               TEXT NOT NULL,
    bm25_crumb              TEXT NOT NULL DEFAULT '',
    stratum                 TEXT NOT NULL,
    authority_level         TEXT NOT NULL,
    clause_role             TEXT NOT NULL DEFAULT 'DUTY_NORM',
    effective_from_year     INTEGER NOT NULL DEFAULT 1970,
    effective_to_year       INTEGER NOT NULL DEFAULT 9999,
    is_retroactive          INTEGER NOT NULL DEFAULT 0,
    clause_nature           TEXT NOT NULL DEFAULT 'OPERATION_MGMT',
    clause_status           TEXT NOT NULL DEFAULT 'ACTIVE',
    track_type              TEXT NOT NULL DEFAULT 'CN_DOMESTIC',
    region_code             TEXT NOT NULL DEFAULT 'CN-ALL',
    dept_tags_json          TEXT NOT NULL DEFAULT '[]',
    wake_mode               TEXT NOT NULL DEFAULT 'ALWAYS',
    bound_asset_node_id     TEXT REFERENCES enterprise_profile_nodes(node_id) ON DELETE SET NULL,
    raw_display_text        TEXT NOT NULL,
    normative_digest        TEXT NOT NULL DEFAULT '',
    source_doc_path         TEXT NOT NULL,
    page_no                 INTEGER NOT NULL DEFAULT 1,
    bbox_json               TEXT NOT NULL DEFAULT '[]',
    figure_assets_json      TEXT NOT NULL DEFAULT '[]'
);

-- 私有制度/施工方案对外部法标的引用边 (支撑 Delta Pack 变法 O(1) 反向扫描轻提醒 拷问 23B / D)
CREATE TABLE IF NOT EXISTS private_norm_graph (
    edge_id                 TEXT PRIMARY KEY,
    src_doc_id              TEXT NOT NULL REFERENCES private_docs(doc_id) ON DELETE CASCADE,
    src_clause_uri          TEXT NOT NULL,
    dst_external_std_family TEXT NOT NULL,      -- 例: 'GB 30871'
    dst_external_clause_uri TEXT,               -- 例: 'GB30871-2022#5.4.2'
    edge_type               TEXT NOT NULL DEFAULT 'CITES'
);

CREATE INDEX IF NOT EXISTS idx_priv_graph_ext ON private_norm_graph (dst_external_clause_uri, dst_external_std_family);

-- 6. 本地 OCR 双模原地热修补丁表 (官方底座升级不覆盖 拷问 29 / 38.2 / 纠偏 14)
CREATE TABLE IF NOT EXISTS override_ops (
    op_id                   TEXT PRIMARY KEY,
    target_clause_uri       TEXT NOT NULL UNIQUE,
    target_store            TEXT NOT NULL CHECK (target_store IN ('PUBLIC_BASE', 'PRIVATE_OVERLAY')),
    op_type                 TEXT NOT NULL CHECK (op_type IN ('TEXT_TYPO_FIX', 'MISCUT_IMAGE_TO_TEXT')),
    miscut_crop_bbox_json   TEXT NOT NULL DEFAULT '[]', -- 保留原误切图片框坐标备查
    patched_display_text    TEXT NOT NULL,
    patched_search_text     TEXT NOT NULL,
    fts_and_vec_synced      INTEGER NOT NULL DEFAULT 0 CHECK (fts_and_vec_synced IN (0, 1)),
    updated_at              TEXT NOT NULL
);

-- 7. 双层实战批注、书签收藏、标签与历史豁免熔断表 (拷问 34 / 35B / 42 / 67 / 68)
CREATE TABLE IF NOT EXISTS dual_layer_notes (
    note_id                 TEXT PRIMARY KEY,
    triage_layer            TEXT NOT NULL CHECK (triage_layer IN (
                                'LAYER1_ENTERPRISE_NODE',   -- 绑定具体企业车间现状/待办，切企业严格隔离
                                'LAYER2_REGIONAL_PUBLIC'    -- 绑定属地+法条通用执法经验，换公司/外审随身复用
                            )),
    enterprise_id           TEXT REFERENCES enterprise_profiles(enterprise_id) ON DELETE CASCADE,
    node_id                 TEXT REFERENCES enterprise_profile_nodes(node_id) ON DELETE CASCADE,
    region_code             TEXT NOT NULL DEFAULT 'CN-ALL',
    linked_clause_uris_json TEXT NOT NULL,      -- 反向关联的法条/家规 URI 数组
    note_content            TEXT NOT NULL,
    is_bookmarked           INTEGER NOT NULL DEFAULT 0 CHECK (is_bookmarked IN (0, 1)),
    tags_json               TEXT NOT NULL DEFAULT '[]',
    rectification_status    TEXT NOT NULL DEFAULT 'NONE' CHECK (rectification_status IN (
                                'NONE', 'TODO_UNFINISHED', 'COMPLETED'
                            )),
    is_exemption_note       INTEGER NOT NULL DEFAULT 0 CHECK (is_exemption_note IN (0, 1)),
    exemption_state         TEXT NOT NULL DEFAULT 'NORMAL' CHECK (exemption_state IN (
                                'NORMAL', 'FROZEN_BY_LAW_CHANGE', 'NEEDS_MANUAL_RECHECK'
                            )),                 -- 拷问 42: 底层修法或撞重大隐患时自动熔断冻结
    freeze_reason           TEXT NOT NULL DEFAULT '',
    updated_at              TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_priv_notes_ent ON dual_layer_notes (triage_layer, enterprise_id);
CREATE INDEX IF NOT EXISTS idx_priv_notes_reg ON dual_layer_notes (triage_layer, region_code);

-- 8. 官网按需激活订阅表、变法关联轻提醒表与单条负样本拉黑表 (拷问 23B / 49 / 66)
CREATE TABLE IF NOT EXISTS portal_subscriptions (
    portal_id               TEXT PRIMARY KEY,
    activation_source       TEXT NOT NULL CHECK (activation_source IN ('AUTO_PROFILE_REGION', 'USER_MANUAL')),
    is_active               INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1))
);

CREATE TABLE IF NOT EXISTS law_change_light_alerts (
    alert_id                TEXT PRIMARY KEY,
    enterprise_id           TEXT,
    affected_target_type    TEXT NOT NULL CHECK (affected_target_type IN (
                                'ENTERPRISE_RULE', 'CONSTRUCTION_PLAN', 'PROFILE_NODE_NOTE'
                            )),
    affected_target_id      TEXT NOT NULL,
    affected_target_title   TEXT NOT NULL,
    changed_clause_uri      TEXT NOT NULL,
    change_summary          TEXT NOT NULL,      -- 仅弹轻提醒，不在后台静默跑全文重审
    is_acknowledged         INTEGER NOT NULL DEFAULT 0 CHECK (is_acknowledged IN (0, 1)),
    created_at              TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS negative_feedback_log (
    feedback_id             TEXT PRIMARY KEY,
    query_hash              TEXT NOT NULL,
    query_text              TEXT NOT NULL,
    industry_code           TEXT NOT NULL DEFAULT '',
    rejected_clause_uri     TEXT NOT NULL,
    positive_clause_uris_json TEXT NOT NULL DEFAULT '[]',
    is_revoked              INTEGER NOT NULL DEFAULT 0 CHECK (is_revoked IN (0, 1)),
    created_at              TEXT NOT NULL
);


sql


--------------------------------------------------------------------------------


3. 

contracts/sql/schema_ephemeral.sql

（聊天临时审稿沙盒与防压缩账本 DDL）

-- contracts/sql/schema_ephemeral.sql
-- 会话级临时审稿沙盒 (ephemeral_session.db)，严禁与 private_overlay 产生任何写入通道

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS ephemeral_uploads (
    ephemeral_doc_id        TEXT PRIMARY KEY,
    session_id              TEXT NOT NULL,
    filename                TEXT NOT NULL,
    upload_purpose          TEXT NOT NULL CHECK (upload_purpose IN (
                                'AUDIT_DRAFT', 'SUPPLEMENT_ATTACHMENT', 'TEMP_MIXTURE_SDS'
                            )),
    review_mode             TEXT NOT NULL DEFAULT 'SUBORDINATE_PLAN' CHECK (review_mode IN (
                                'SUBORDINATE_PLAN',     -- 依家规审下级方案/承包商初稿
                                'SELF_RULE_REVISION'    -- 审本公司家规自身换版修订稿 (旧家规移入对比槽 拷问 56)
                            )),
    matched_archived_doc_id TEXT,
    created_at              TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ephemeral_audit_frames (
    frame_id                TEXT PRIMARY KEY,
    session_id              TEXT NOT NULL,
    ephemeral_doc_id        TEXT NOT NULL REFERENCES ephemeral_uploads(ephemeral_doc_id) ON DELETE CASCADE,
    seq_no                  INTEGER NOT NULL,
    chapter_label           TEXT NOT NULL,
    clause_heading          TEXT NOT NULL DEFAULT '',
    frame_text              TEXT NOT NULL,
    cited_doc_titles_json   TEXT NOT NULL DEFAULT '[]', -- 抽取文中《XX制度》《XX作业票》
    cited_std_codes_json    TEXT NOT NULL DEFAULT '[]'
);

CREATE INDEX IF NOT EXISTS idx_eph_frames_doc ON ephemeral_audit_frames (session_id, ephemeral_doc_id, seq_no);

-- 防超长多文件上下文压缩账本 (拷问 73 / PRD 9.2 确定性 5 要素落盘)
CREATE TABLE IF NOT EXISTS audit_handoff_ledger (
    session_id                  TEXT PRIMARY KEY,
    active_ephemeral_doc_id     TEXT NOT NULL,
    review_mode                 TEXT NOT NULL,
    topic_codes_json            TEXT NOT NULL DEFAULT '[]',
    confirmed_premises_json     TEXT NOT NULL DEFAULT '{}', -- 1. Pre-Scan 已确认全局阻塞前提
    chapter_progress_json       TEXT NOT NULL DEFAULT '[]', -- 2. 已审章节与发现问题摘要
    verified_linked_docs_json   TEXT NOT NULL DEFAULT '[]', -- 3. 已跨文档调取核销的归档家规映射
    broken_branches_json        TEXT NOT NULL DEFAULT '[]', -- 4. 未传附件/缺件标准断链锚点
    covered_duty_slot_ids_json  TEXT NOT NULL DEFAULT '[]', -- 5. 已覆盖法定/企业必填要素 ID 集合
    updated_at                  TEXT NOT NULL
);

-- 顾问式树状追问与跨专业冲突种子会话表 (第 9 轮 / 拷问 31 / 32)
CREATE TABLE IF NOT EXISTS tree_session_state (
    session_id                      TEXT PRIMARY KEY,
    enterprise_id                   TEXT,
    resolved_variables_json         TEXT NOT NULL DEFAULT '{}',
    pending_questions_json          TEXT NOT NULL DEFAULT '[]',
    stashed_counter_clause_uris_json TEXT NOT NULL DEFAULT '[]', -- Turn 2 秒级展开跨专业冲突的种子
    updated_at                      TEXT NOT NULL
);


sql


--------------------------------------------------------------------------------


4. 

contracts/py/enums.py

（全局共用枚举契约）

# contracts/py/enums.py
from __future__ import annotations
from enum import StrEnum


class Stratum(StrEnum):
    S1_MANDATORY_REDLINES = "S1_MANDATORY_REDLINES"
    S2_ENTERPRISE_PERMITS = "S2_ENTERPRISE_PERMITS"
    S3_DOMESTIC_TECH_STDS = "S3_DOMESTIC_TECH_STDS"
    S4_INTL_DUAL_TRACK = "S4_INTL_DUAL_TRACK"
    S5_GOV_PRACTICE_NOTES = "S5_GOV_PRACTICE_NOTES"
    S6_COLD_ARCHIVE_CASES = "S6_COLD_ARCHIVE_CASES"


class AuthorityLevel(StrEnum):
    L1 = "L1"
    L2 = "L2"
    L3 = "L3"
    L4 = "L4"
    L5 = "L5"
    L6 = "L6"
    L7 = "L7"
    L8 = "L8"


class ClauseRole(StrEnum):
    SCOPE_ENTRY = "SCOPE_ENTRY"
    GRADING_PIVOT = "GRADING_PIVOT"
    DUTY_NORM = "DUTY_NORM"
    PENALTY = "PENALTY"


class ClauseStatus(StrEnum):
    ACTIVE = "ACTIVE"
    AMENDED = "AMENDED"
    PARTIALLY_ABOLISHED = "PARTIALLY_ABOLISHED"
    REPEALED = "REPEALED"


class ClauseNature(StrEnum):
    HARDWARE_DESIGN = "HARDWARE_DESIGN"
    OPERATION_MGMT = "OPERATION_MGMT"


class WakeMode(StrEnum):
    ALWAYS = "ALWAYS"
    ON_DEMAND_GAP_FILL = "ON_DEMAND_GAP_FILL"
    ON_DEMAND_DEVICE = "ON_DEMAND_DEVICE"
    ON_DEMAND_CASE = "ON_DEMAND_CASE"
    ON_DEMAND_ORIGIN = "ON_DEMAND_ORIGIN"


class GovQaStamp(StrEnum):
    ACTIVE_VERIFIED = "ACTIVE_VERIFIED"
    VALID_COMPLEMENT = "VALID_COMPLEMENT"
    SUPERSEDED_FROZEN = "SUPERSEDED_FROZEN"


class OverrideOpType(StrEnum):
    TEXT_TYPO_FIX = "TEXT_TYPO_FIX"
    MISCUT_IMAGE_TO_TEXT = "MISCUT_IMAGE_TO_TEXT"


class AuditReviewMode(StrEnum):
    SUBORDINATE_PLAN = "SUBORDINATE_PLAN"
    SELF_RULE_REVISION = "SELF_RULE_REVISION"


class AuditVerdict(StrEnum):
    COMPLIANT = "COMPLIANT"
    STATUTE_VIOLATION = "STATUTE_VIOLATION"
    ENTERPRISE_RULE_BELOW = "ENTERPRISE_RULE_BELOW"
    ARCHIVED_RULE_OUTDATED = "ARCHIVED_RULE_OUTDATED"
    VERIFIED_VIA_LINKED_DOC = "VERIFIED_VIA_LINKED_DOC"
    BRANCH_BROKEN_MISSING_DOC = "BRANCH_BROKEN_MISSING_DOC"
    CONFIRMED_SILENT_OMISSION = "CONFIRMED_SILENT_OMISSION"


class BehaviorSignal(StrEnum):
    ALIAS_EXPLICIT_NOTICE = "ALIAS_EXPLICIT_NOTICE"
    WAIT_CLARIFICATION = "WAIT_CLARIFICATION"
    PARALLEL_FAN_OUT = "PARALLEL_FAN_OUT"
    STATUTE_VIOLATION = "STATUTE_VIOLATION"
    ENTERPRISE_RULE_BELOW = "ENTERPRISE_RULE_BELOW"
    ARCHIVED_RULE_OUTDATED = "ARCHIVED_RULE_OUTDATED"
    VERIFIED_VIA_LINKED_DOC = "VERIFIED_VIA_LINKED_DOC"
    BRANCH_BROKEN_MISSING_DOC = "BRANCH_BROKEN_MISSING_DOC"
    CONFIRMED_SILENT_OMISSION = "CONFIRMED_SILENT_OMISSION"
    CROSS_DOMAIN_ALERT = "CROSS_DOMAIN_ALERT"
    FROZEN_BY_LAW_CHANGE = "FROZEN_BY_LAW_CHANGE"
    LIGHT_ALERT_ONLY = "LIGHT_ALERT_ONLY"
    ONLINE_SEARCH_WHITELIST_TRIGGER = "ONLINE_SEARCH_WHITELIST_TRIGGER"


python


--------------------------------------------------------------------------------


5. 

contracts/py/models_retrieval.py

（轨道 A → 轨道 B 五槽证据束契约）

# contracts/py/models_retrieval.py
from __future__ import annotations
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field
from .enums import (
    AuditReviewMode,
    AuthorityLevel,
    BehaviorSignal,
    ClauseNature,
    ClauseRole,
    ClauseStatus,
    GovQaStamp,
    Stratum,
)


class FacilityPhaseContext(BaseModel):
    """企业分期厂房/车间快照，驱动 36B 新老划断双时态 Bitmap 预过滤"""
    model_config = ConfigDict(extra="forbid")

    node_id: str
    node_name: str
    built_year: int | None = None
    last_expansion_year: int | None = None
    has_expansion: bool = False
    bound_oem_doc_id: str | None = None


class EnterpriseContextSnapshot(BaseModel):
    """面板 2 当前激活受审企业的检索上下文快照"""
    model_config = ConfigDict(extra="forbid")

    enterprise_id: str
    region_code: str = "CN-ALL"
    industry_code: str = "GENERAL"
    enable_intl_dual_track: bool = False
    unlock_foreign_sds_oel: bool = False  # 默认 False: 锁定国内 GBZ 2.1 口径 (拷问 58)
    target_facility: FacilityPhaseContext | None = None
    extra_meta: dict[str, Any] = Field(default_factory=dict)


class RetrievalQueryPlan(BaseModel):
    """轨道 B 下发给轨道 A 的检索请求契约"""
    model_config = ConfigDict(extra="forbid")

    query_text: str
    mode: Literal["QUERY_MODE", "AUDIT_BATCH_MODE"] = "QUERY_MODE"
    enterprise_ctx: EnterpriseContextSnapshot
    audit_review_mode: AuditReviewMode = AuditReviewMode.SUBORDINATE_PLAN
    exclude_archived_doc_id_to_diff: str | None = None  # 审家规自身换版时挪入对比槽的旧家规 ID
    explicit_case_inquiry: bool = False                 # 显式问事故案例才唤醒事故调查报告 (拷问 B)
    explicit_gap_fill_allowed: bool = True              # 国内法标留白时允许二阶段唤醒团标/手册 (拷问 41A)
    current_eval_year: int = 2026
    seed_clause_uris: list[str] = Field(default_factory=list)
    extra_meta: dict[str, Any] = Field(default_factory=dict)


class AliasBridgeNotice(BaseModel):
    """俗称显式过桥记录 (拷问 51B: 回答首次提及处须显式声明)"""
    model_config = ConfigDict(extra="forbid")

    raw_alias: str
    mapped_cn_std_name: str
    cas_no: str | None = None


class SubstanceAmbiguityHit(BaseModel):
    """一词多物或跨法定浓度门槛拦截信号 (拷问 55 / 纠偏 4)"""
    model_config = ConfigDict(extra="forbid")

    raw_term: str
    ambiguity_kind: Literal["AMBIGUOUS_SUBSTANCE", "AMBIGUOUS_THRESHOLD_CONCENTRATION"]
    candidate_substances: list[str] = Field(default_factory=list)
    concentration_threshold_hint: str = ""


class ThresholdCalcItem(BaseModel):
    """重大危险源等法定分级门槛单物料取值明细 (拷问 60B)"""
    model_config = ConfigDict(extra="forbid")

    material_name: str
    cas_no: str | None = None
    actual_qty_tons: float
    raw_ledger_source: str
    critical_qty_tons: float
    critical_std_clause_uri: str
    ratio_value: float


class ThresholdCalcBreakdown(BaseModel):
    """决定主干走向的法定门槛透明试算单 (严禁黑盒只给结论)"""
    model_config = ConfigDict(extra="forbid")

    rule_name: str                      # 例: 'GB 18218-2018 危险化学品重大危险源辨识'
    formula_latex: str                  # 例: 'R = \\sum (q_i / Q_i)'
    items: list[ThresholdCalcItem]
    total_ratio: float
    exceeds_threshold: bool


class MetricConversionNote(BaseModel):
    """Pint 纯物理量纲公制参考附注 (拷问 48: 严禁代算 ppm <-> mg/m³)"""
    model_config = ConfigDict(extra="forbid")

    raw_text: str                       # 例: '250 cfm'
    si_reference_text: str | None = None  # 例: '约 424.75 m³/h'；若命中气体状态方程禁区则为 None
    blocked_gas_eos_conversion: bool = False


class Slot1FactsAndPermits(BaseModel):
    """Slot 1: 免过 Reranker 的精确关系代数事实、国内口径 SDS 与批复上限"""
    model_config = ConfigDict(extra="forbid")

    alias_notices: list[AliasBridgeNotice] = Field(default_factory=list)
    ambiguity_hits: list[SubstanceAmbiguityHit] = Field(default_factory=list)
    sds_cn_facts: list[dict[str, Any]] = Field(default_factory=list)
    permit_caps: list[dict[str, Any]] = Field(default_factory=list)
    threshold_calcs: list[ThresholdCalcBreakdown] = Field(default_factory=list)
    metric_conversions: list[MetricConversionNote] = Field(default_factory=list)


class FigureAssetPointer(BaseModel):
    """关联 300-DPI 离线工程构造附图指针 (拷问 28 / 33)"""
    model_config = ConfigDict(extra="forbid")

    figure_id: str
    caption: str
    source_doc_path: str
    page_no: int
    bbox: list[float] = Field(default_factory=list)


class ActiveNoteInjection(BaseModel):
    """跟随条款自动带出的双层活批注与熔断状态 (拷问 35B / 42 / 68)"""
    model_config = ConfigDict(extra="forbid")

    note_id: str
    triage_layer: Literal["LAYER1_ENTERPRISE_NODE", "LAYER2_REGIONAL_PUBLIC"]
    content: str
    rectification_status: Literal["NONE", "TODO_UNFINISHED", "COMPLETED"] = "NONE"
    exemption_state: Literal["NORMAL", "FROZEN_BY_LAW_CHANGE", "NEEDS_MANUAL_RECHECK"] = "NORMAL"
    freeze_reason: str = ""


class WeldedPatchHeader(BaseModel):
    """置顶焊接的《第 X 号修改单》或单条废止公告头 (拷问 46 / 50)"""
    model_config = ConfigDict(extra="forbid")

    patch_id: str
    patch_type: Literal["AMENDMENT_SLIP", "PARTIAL_ABOLISH_NOTICE"]
    patch_title: str
    effective_date: str
    patched_display_text: str
    replacement_clause_uri: str | None = None
    source_doc_path: str
    page_no: int
    bbox: list[float] = Field(default_factory=list)


class WeldedClauseClosure(BaseModel):
    """DeterministicWeldOp 焊接后的原子证据闭包 (供聊天论文角标 [n] 与右侧离线阅读器消费)"""
    model_config = ConfigDict(extra="forbid")

    citation_index: int                 # 对应聊天回答上标角标 [1], [2]...
    clause_uri: str
    doc_title: str
    std_family: str
    stratum: Stratum
    authority_level: AuthorityLevel
    clause_role: ClauseRole
    clause_nature: ClauseNature
    clause_status: ClauseStatus
    track_type: Literal["CN_DOMESTIC", "INTL_DUAL_TRACK"] = "CN_DOMESTIC"
    rerank_score: float = 0.0
    used_base_reranker_for_en: bool = False  # 记录 S4 英文域是否切回 Base 权重防 LoRA 退化
    has_local_ocr_hotfix: bool = False
    patch_headers: list[WeldedPatchHeader] = Field(default_factory=list)
    display_text: str
    explanation_text: str = ""          # 死绑同进同出的《条文说明》
    figure_assets: list[FigureAssetPointer] = Field(default_factory=list)
    gov_qa_stamp: GovQaStamp | None = None
    lower_than_statute_flag: bool = False       # 旧家规滞后低于现行上位法标记 (拷问 56)
    non_mandatory_reference_badge: str = ""     # 团标/手册补位时显著标注“非强制性技术参考” (拷问 41A)
    active_notes: list[ActiveNoteInjection] = Field(default_factory=list)
    source_doc_path: str
    page_no: int = 1
    bbox: list[float] = Field(default_factory=list)
    extra_meta: dict[str, Any] = Field(default_factory=dict)


class OnlineSearchFallbackPayload(BaseModel):
    """基层市/区县细则本地留白时吐给宿主在线 search 工具的官网域名白名单 (拷问 53)"""
    model_config = ConfigDict(extra="forbid")

    region_code: str
    suggested_query: str
    domain_whitelist: list[str]
    matched_org_names: list[str]


class AllowedCitationWhitelist(BaseModel):
    """64B 输出侧引证机械拦截白名单"""
    model_config = ConfigDict(extra="forbid")

    allowed_citation_indices: list[int]
    allowed_std_families: list[str]
    allowed_clause_uris: list[str]


class CrossDomainTriggerHit(BaseModel):
    """检索期顺带命中的跨专业冲突/连带原始信号 (交由轨道 B 组装克制提醒)"""
    model_config = ConfigDict(extra="forbid")

    trigger_id: str
    src_domain: str
    target_domain: str
    is_direct_conflict: bool
    severity_level: Literal["HIGH_REDLINE", "FATAL_CONFLICT", "ADVISORY"]
    fact_summary: str
    counter_clause_uris: list[str]


class TypedEvidenceBundle(BaseModel):
    """轨道 A 核心交付物：五槽位有类型证据束"""
    model_config = ConfigDict(extra="forbid")

    slot1_facts: Slot1FactsAndPermits
    slot2_redlines: list[WeldedClauseClosure] = Field(default_factory=list)
    slot3_tech_closures_cn: list[WeldedClauseClosure] = Field(default_factory=list)
    slot3_tech_closures_intl: list[WeldedClauseClosure] = Field(default_factory=list)
    slot4_calibrated_practice: list[WeldedClauseClosure] = Field(default_factory=list)
    slot5_on_demand_archive: list[WeldedClauseClosure] = Field(default_factory=list)
    baseline_diff_slot: list[WeldedClauseClosure] = Field(default_factory=list)  # 修规模式旧家规对比槽
    gap_fill_triggered: bool = False
    online_search_fallback: OnlineSearchFallbackPayload | None = None
    cross_domain_hits: list[CrossDomainTriggerHit] = Field(default_factory=list)
    citation_whitelist: AllowedCitationWhitelist
    emitted_signals: list[BehaviorSignal] = Field(default_factory=list)
    extra_meta: dict[str, Any] = Field(default_factory=dict)


python


--------------------------------------------------------------------------------


6. 

contracts/py/models_reasoning.py

（轨道 B → 网关与前端契约）

# contracts/py/models_reasoning.py
from __future__ import annotations
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator
from .enums import AuditReviewMode, AuditVerdict, BehaviorSignal
from .models_retrieval import OnlineSearchFallbackPayload, WeldedClauseClosure


class ClarificationQuestion(BaseModel):
    """树状追问问题项：区分主干大分叉、顺手探路小枝干与主干落定后的树叶集中收口 (第 9 轮 / 36B)"""
    model_config = ConfigDict(extra="forbid")

    variable_key: str
    tree_tier: Literal["TRUNK_PIVOT", "ADJACENT_TWIG", "LEAF_DETAIL_BATCH"]
    question_text: str
    candidate_options: list[str] = Field(default_factory=list)
    profile_writeback_field: str | None = None  # 若答复如建成年代可回写企业情况表，标注目标字段名


class ParallelPathBranch(BaseModel):
    """用户答“现场还没定/不清楚”时的多分支并行推演卡片 (拷问 31)"""
    model_config = ConfigDict(extra="forbid")

    branch_title: str                   # 例: '路径 A：洁净室内设昼夜需用量暂存柜'
    assumed_premises: dict[str, str]
    compliance_requirements_md: str
    engineering_cost_or_risk_note: str
    cited_indices: list[int] = Field(default_factory=list)


class CrossDomainAlert(BaseModel):
    """跨专业“按下葫芦浮起瓢”与规范正面冲突末尾提醒钩子 (拷问 32 / 纠偏 12)"""
    model_config = ConfigDict(extra="forbid")

    src_domain: str
    target_domain: str
    is_direct_norm_conflict: bool
    severity_level: Literal["HIGH_REDLINE", "FATAL_CONFLICT", "ADVISORY"]
    objective_fact_notice: str          # 先答透本职问题，末尾清晰点明冲突事实与严重性
    follow_up_prompt: str               # 询问工程师是否展开关联领域细则
    stashed_counter_clause_uris: list[str]


class ProfileWritebackSuggestion(BaseModel):
    """边聊边长：从对话追问或审稿中捕获到新老划断年份/设备事实后的非侵入式写回建议 (36B / 69C)"""
    model_config = ConfigDict(extra="forbid")

    target_node_name: str
    suggested_patch: dict[str, Any]
    confirm_prompt_text: str


class OutputContractCheckReport(BaseModel):
    """输出侧四大硬契约机械自检报告 (拷问 44 / 48 / 60B / 64B)"""
    model_config = ConfigDict(extra="forbid")

    zero_hallucinated_citations: bool
    blocked_unknown_citations: list[str] = Field(default_factory=list)
    abbr_preserved_and_fullname_translated: bool = True
    illegal_ppm_conversion_detected: bool = False
    engineering_formula_stopped_properly: bool = True


class TreeTurnRequest(BaseModel):
    """顾问式单问与多轮分叉对话请求"""
    model_config = ConfigDict(extra="forbid")

    session_id: str
    enterprise_id: str
    user_message: str
    user_marked_uncertain: bool = False  # 用户表达“还不确定/都列出来看看”
    ephemeral_sds_doc_id: str | None = None


class TreeTurnResponse(BaseModel):
    """顾问式合规推理单轮交付载荷"""
    model_config = ConfigDict(extra="forbid")

    session_id: str
    turn_state: Literal["WAIT_CLARIFICATION", "ANSWER_DELIVERED", "PARALLEL_FAN_OUT", "ONLINE_SEARCH_CALLBACK"]
    answer_markdown: str                # 含显式俗称声明、公制括号参考与上标角标 [1][2]
    clarification_questions: list[ClarificationQuestion] = Field(default_factory=list)
    parallel_branches: list[ParallelPathBranch] = Field(default_factory=list)
    cross_domain_alert: CrossDomainAlert | None = None
    profile_writeback_suggestion: ProfileWritebackSuggestion | None = None
    online_search_callback: OnlineSearchFallbackPayload | None = None
    citations_drawer_index: list[WeldedClauseClosure] = Field(default_factory=list)
    behavior_signals: list[BehaviorSignal] = Field(default_factory=list)
    contract_check: OutputContractCheckReport
    extra_meta: dict[str, Any] = Field(default_factory=dict)

    @field_validator("clarification_questions")
    @classmethod
    def _cap_questions_per_turn(cls, v: list[ClarificationQuestion]) -> list[ClarificationQuestion]:
        # 主干拦截 + 顺手小枝干单轮总提问数严控不超过 3 问 (仅树叶最终批量核对除外)
        non_leaf = [q for q in v if q.tree_tier != "LEAF_DETAIL_BATCH"]
        if len(non_leaf) > 3:
            raise ValueError("单轮主干与顺手小枝干追问总数不得超过 3 个")
        return v


# ==================== 整篇长文档双向挑刺与防压缩账本契约 ====================

class AuditPreScanResult(BaseModel):
    """开审前全局预扫描与阻塞前提集中盘问单 (拷问 13)"""
    model_config = ConfigDict(extra="forbid")

    ephemeral_doc_id: str
    detected_review_mode: AuditReviewMode
    matched_archived_rule_title: str | None = None
    detected_topics: list[str] = Field(default_factory=list)
    has_blocking_missing_premises: bool = False
    blocking_questions: list[ClarificationQuestion] = Field(default_factory=list)


class LinkedDocVerificationRecord(BaseModel):
    """已归档家规跨文档自动联动核销记录 (防假漏项 拷问 57 / 纠偏 13)"""
    model_config = ConfigDict(extra="forbid")

    in_text_reference: str              # 例: '按本公司《劳动防护用品管理制度》执行'
    archived_doc_id: str
    verified_clause_uris: list[str]
    cleared_duty_slot_ids: list[str]


class BrokenBranchAnchor(BaseModel):
    """未传附件或未收录商业标准的逻辑树支线断链锚点 (拷问 5A / 57)"""
    model_config = ConfigDict(extra="forbid")

    branch_id: str
    chapter_label: str
    clause_heading: str
    missing_target_title: str           # 例: '附件《动火安全作业票》' 或 'GB/T XXXX'
    missing_kind: Literal["UNUPLOADED_ATTACHMENT", "UNINGESTED_EXTERNAL_STD"]
    suspended_duty_slot_ids: list[str] = Field(default_factory=list)


class AuditHandoffState(BaseModel):
    """AuditHandoffLedger 内存/SQLite 双向映射结构 (拷问 73 防上下文压缩 5 要素)"""
    model_config = ConfigDict(extra="forbid")

    session_id: str
    active_ephemeral_doc_id: str
    review_mode: AuditReviewMode
    confirmed_premises: dict[str, Any] = Field(default_factory=dict)
    chapter_progress: list[dict[str, Any]] = Field(default_factory=list)
    verified_linked_docs: list[LinkedDocVerificationRecord] = Field(default_factory=list)
    broken_branches: list[BrokenBranchAnchor] = Field(default_factory=list)
    covered_duty_slot_ids: list[str] = Field(default_factory=list)


class AuditFinding(BaseModel):
    """单条挑刺发现项（涵盖正向违规、低于家规、家规滞后告警、沉默漏项与支线断链）"""
    model_config = ConfigDict(extra="forbid")

    finding_id: str
    chapter_label: str
    target_excerpt: str                 # 沉默漏项时填 '[全文缺失该法定必填要素]'
    verdict: AuditVerdict
    reasoning_cot: str                  # 实时向工程师展示的分章合规推理思维链 (拷问 13)
    statute_or_rule_basis: str
    cited_indices: list[int] = Field(default_factory=list)
    outdated_archived_rule_warning: str = ""  # 发现本厂旧家规低于现行强标时的标红反哺提醒 (拷问 56)
    revision_suggestion: str = ""


class AuditTurnResponse(BaseModel):
    """整篇审稿 / 补传作业票增量续审输出契约"""
    model_config = ConfigDict(extra="forbid")

    session_id: str
    stage: Literal["WAIT_PRE_SCAN_PREMISES", "STREAMING_CHAPTER_AUDIT", "AUDIT_COMPLETED", "INCREMENTAL_BRANCH_RESUMED"]
    pre_scan: AuditPreScanResult | None = None
    findings: list[AuditFinding] = Field(default_factory=list)
    handoff_snapshot: AuditHandoffState
    annotated_docx_export_path: str | None = None  # 对接 RAG-Office word/review.py 导出的批注版文档
    citations_drawer_index: list[WeldedClauseClosure] = Field(default_factory=list)
    behavior_signals: list[BehaviorSignal] = Field(default_factory=list)
    contract_check: OutputContractCheckReport
    extra_meta: dict[str, Any] = Field(default_factory=dict)


# ==================== 两条资产沉淀与冷启动辅助契约 ====================

class NoteTriageResult(BaseModel):
    """NoteAutoTriageOp 随手笔记双层自动分流输出 (拷问 34 / 67 / 68)"""
    model_config = ConfigDict(extra="forbid")

    triage_layer: Literal["LAYER1_ENTERPRISE_NODE", "LAYER2_REGIONAL_PUBLIC"]
    target_node_id: str | None = None
    region_code: str = "CN-ALL"
    linked_clause_uris: list[str]
    rectification_status: Literal["NONE", "TODO_UNFINISHED", "COMPLETED"] = "NONE"
    is_exemption_claim: bool = False
    triage_rationale: str


class EnterpriseProfileDraft(BaseModel):
    """ProfileBootstrapOp 从环评/安评/危化台账 Excel 一键抽取的情况表草稿 (拷问 69C)"""
    model_config = ConfigDict(extra="forbid")

    enterprise_name: str
    region_code: str
    industry_code: str
    facility_nodes: list[dict[str, Any]] = Field(default_factory=list)
    chemical_inventory_rows: list[dict[str, Any]] = Field(default_factory=list)
    source_filename: str


python


--------------------------------------------------------------------------------


7. 

contracts/py/protocols.py

（跨轨依赖反转 Protocol 接口）

# contracts/py/protocols.py
from __future__ import annotations
from typing import Protocol
from .models_reasoning import (
    AuditTurnResponse,
    EnterpriseProfileDraft,
    NoteTriageResult,
    TreeTurnRequest,
    TreeTurnResponse,
)
from .models_retrieval import RetrievalQueryPlan, TypedEvidenceBundle


class RetrievalEngineProtocol(Protocol):
    """轨道 A 实现、轨道 B 消费的唯一检索接口协议（轨道 B 单测期注入 MockRetrievalEngine）"""

    async def retrieve_evidence_bundle(self, plan: RetrievalQueryPlan) -> TypedEvidenceBundle: ...

    async def lookup_mandatory_duty_slots(self, topic_codes: list[str], enterprise_id: str) -> list[dict]: ...


class ReasoningEngineProtocol(Protocol):
    """轨道 B 实现、联调网关消费的推理与双向审稿接口协议"""

    async def run_interactive_tree_turn(self, req: TreeTurnRequest) -> TreeTurnResponse: ...

    async def triage_user_note(
        self, enterprise_id: str, region_code: str, linked_clause_uris: list[str], note_content: str
    ) -> NoteTriageResult: ...

    async def extract_profile_draft_from_file(self, filename: str, raw_bytes: bytes) -> EnterpriseProfileDraft: ...


python