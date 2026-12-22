# 第 0 步全局只读代码契约包（Part A）：双库物理隔离 SQL Schema 与 Python Pydantic / Protocol 契约（v2.1 双层落库框架版）

> **落盘目标目录**：`D:\Agent-Studio\Web-MCP-Gemini-GoogleAIbuild\Gemini\RAG-8\contracts\`
> 已彻底剔除原三库方案中的 `public_base`、`builtin_sds_catalog`、`cross_domain_triggers`、`mandatory_duty_slots`、硬编码建厂年份过滤及 `Delta Pack` 冗余表，收敛为 **`schema_kb.sql`（单一本地永久库）+ `schema_ephemeral.sql`（带 TTL 临时审稿沙盒）** 与极简跨轨类型契约。

---

## 1. `contracts/sql/schema_kb.sql`（本地永久知识库 DDL）

```sql
-- contracts/sql/schema_kb.sql
-- 本地单一永久知识库 (kb_store.db) — 仅本地 Web 工作台/批量导入 CLI 可写，外部 Agent 插件只读

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- 1. 受审企业极简背景档案表 (丰俭由人：企业名 + 省市区县 + 行业即可启用)
CREATE TABLE IF NOT EXISTS enterprises (
    enterprise_id       TEXT PRIMARY KEY,
    enterprise_name     TEXT NOT NULL,
    region_code         TEXT NOT NULL,          -- 例: '320571' (检索期自动向上展开 ['CN','320000','320500','320571'])
    industry_tag        TEXT NOT NULL DEFAULT '',
    background_note     TEXT NOT NULL DEFAULT '', -- 可选自由补充企业概况，不强制建复杂车间树
    is_active           INTEGER NOT NULL DEFAULT 0 CHECK (is_active IN (0, 1)),
    updated_at          TEXT NOT NULL
);

-- 2. 批量自动入库任务进度表 (支撑万级文档目录并发静默入库)
CREATE TABLE IF NOT EXISTS ingest_jobs (
    job_id              TEXT PRIMARY KEY,
    source_path_hint    TEXT NOT NULL,
    default_doc_role    TEXT NOT NULL CHECK (default_doc_role IN ('EXTERNAL_NORM', 'CORP_ACTIVE_RULE', 'HISTORICAL_ARCHIVE')),
    enterprise_id       TEXT REFERENCES enterprises(enterprise_id) ON DELETE SET NULL,
    total_files         INTEGER NOT NULL DEFAULT 0,
    auto_passed_files   INTEGER NOT NULL DEFAULT 0,
    low_conf_warn_files INTEGER NOT NULL DEFAULT 0,
    failed_files        INTEGER NOT NULL DEFAULT 0,
    job_status          TEXT NOT NULL DEFAULT 'RUNNING' CHECK (job_status IN ('RUNNING', 'COMPLETED', 'FAILED')),
    created_at          TEXT NOT NULL,
    finished_at         TEXT
);

-- 3. 正式入库文档主表与物理删库墓碑表
CREATE TABLE IF NOT EXISTS kb_docs (
    doc_id              TEXT PRIMARY KEY,
    doc_title           TEXT NOT NULL,
    std_code            TEXT NOT NULL DEFAULT '',   -- 标准号或发文字号，可空
    doc_role            TEXT NOT NULL CHECK (doc_role IN (
                            'EXTERNAL_NORM',        -- 外部法规/标准/公文/问答/SDS/手册
                            'CORP_ACTIVE_RULE',     -- 本公司现行制度/SOP/环评批复 (审下级方案当标尺)
                            'HISTORICAL_ARCHIVE'    -- 历史存档施工方案/事故报告 (默认静默不卡新方案)
                        )),
    enterprise_id       TEXT REFERENCES enterprises(enterprise_id) ON DELETE CASCADE,
    genre_adapter       TEXT NOT NULL DEFAULT 'GENERIC_FALLBACK' CHECK (genre_adapter IN (
                            'NAT_STANDARD', 'STATUTE_LAW', 'SDS_16SEC', 'GENERIC_FALLBACK'
                        )),                         -- 一期锁定国标/法规/SDS三大机械适配器 + 通用保底通道
    doc_subject_meta_json TEXT NOT NULL DEFAULT '{}', -- 机械抽取的全局主语锚点 (如SDS品名/CAS号、标准适用范围)
    authority_tier      TEXT NOT NULL DEFAULT 'TECH_RECOMMENDED' CHECK (authority_tier IN (
                            'STATUTE_MANDATORY', 'CORP_BINDING', 'TECH_RECOMMENDED', 'PRACTICE_REFERENCE'
                        )),
    language            TEXT NOT NULL DEFAULT 'zh' CHECK (language IN ('zh', 'en', 'mixed')),
    region_code         TEXT NOT NULL DEFAULT 'CN',
    source_file_path    TEXT NOT NULL,              -- 本地离线原始文件相对路径
    ocr_quality_score   REAL NOT NULL DEFAULT 1.0,
    ingest_quality_flag TEXT NOT NULL DEFAULT 'AUTO_PASSED' CHECK (ingest_quality_flag IN ('AUTO_PASSED', 'LOW_CONFIDENCE_WARN')),
    ingested_at         TEXT NOT NULL,
    -- 隐私隔离硬约束：企业现行家规/批复必须绑定具体企业 ID，物理禁止沦为无主全局文档
    CHECK (doc_role != 'CORP_ACTIVE_RULE' OR enterprise_id IS NOT NULL)
);

CREATE TABLE IF NOT EXISTS tombstone_docs (
    doc_id              TEXT PRIMARY KEY,
    doc_title           TEXT NOT NULL,
    deleted_at          TEXT NOT NULL
);

-- 4. OCR 质量探针异常抽检队列表 (仅收录低置信度/疑似误切图/断号异常页，绝不阻塞大盘自动入库)
CREATE TABLE IF NOT EXISTS ocr_review_queue (
    review_id           TEXT PRIMARY KEY,
    job_id              TEXT REFERENCES ingest_jobs(job_id) ON DELETE SET NULL,
    doc_id              TEXT NOT NULL REFERENCES kb_docs(doc_id) ON DELETE CASCADE,
    page_no             INTEGER NOT NULL,
    anomaly_type        TEXT NOT NULL CHECK (anomaly_type IN (
                            'LOW_CHAR_CONFIDENCE', 'SUSPECTED_TEXT_MISCUT_AS_IMAGE',
                            'TABLE_GRID_BROKEN', 'CLAUSE_SEQUENCE_GAP', 'PARSE_ERROR'
                        )),
    severity_score      REAL NOT NULL DEFAULT 0.5,
    diagnostic_detail   TEXT NOT NULL DEFAULT '',
    suspect_bbox_json   TEXT NOT NULL DEFAULT '[]',
    review_status       TEXT NOT NULL DEFAULT 'PENDING' CHECK (review_status IN ('PENDING', 'FIXED', 'IGNORED')),
    created_at          TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_kb_ocr_review_status ON ocr_review_queue (review_status, severity_score DESC);

-- 5A. 上层：完整语义卡片主表 (Canonical Card Layer — 供人类阅读、热修、有效期维护与交付 Agent，双哈希物理分离)
CREATE TABLE IF NOT EXISTS canonical_blocks (
    clause_uri          TEXT PRIMARY KEY,
    doc_id              TEXT NOT NULL REFERENCES kb_docs(doc_id) ON DELETE CASCADE,
    chapter_crumb       TEXT NOT NULL DEFAULT '',
    clause_no           TEXT NOT NULL DEFAULT '',
    validity_status     TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (validity_status IN ('ACTIVE', 'SUPERSEDED')),
    effective_date      TEXT,                       -- 'YYYY-MM-DD'，可空
    superseded_date     TEXT,                       -- 'YYYY-MM-DD'，可空
    replaced_by_uri     TEXT,                       -- 指向修改单或替代新条款 URI
    status_note         TEXT NOT NULL DEFAULT '',   -- 例: '已被第1号修改单修订' 或 '已被新规范XX替代'
    is_mandatory_bold   INTEGER NOT NULL DEFAULT 0 CHECK (is_mandatory_bold IN (0, 1)),
    display_text        TEXT NOT NULL,              -- 上下文完整自洽的原文字面卡片 (零 LLM 改写)
    explanation_text    TEXT NOT NULL DEFAULT '',   -- 同进同出的《条文说明》
    cross_refs_json     TEXT NOT NULL DEFAULT '[]', -- 机械提取的显式跨条关联 URI (如法规义务条<->罚则条)
    figure_assets_json  TEXT NOT NULL DEFAULT '[]', -- 关联工程附图 [{figure_id, caption, page_no, bbox}]
    content_hash        TEXT NOT NULL DEFAULT '',   -- 正文内容指纹 (变更时才重算下属探针与向量)
    meta_hash           TEXT NOT NULL DEFAULT '',   -- 状态与标签指纹 (仅状态变更时零向量重算开销)
    page_no             INTEGER NOT NULL DEFAULT 1,
    bbox_json           TEXT NOT NULL DEFAULT '[]'
);

CREATE INDEX IF NOT EXISTS idx_kb_blocks_doc ON canonical_blocks (doc_id, validity_status);

-- 5B. 下层：细粒度机械检索探针表 (Search Probe Layer — 压印全局主语/CAS/表头锚点，专供 FTS5 与单一 LanceDB 向量召回后归并母卡片)
CREATE TABLE IF NOT EXISTS search_probes (
    probe_id            TEXT PRIMARY KEY,
    clause_uri          TEXT NOT NULL REFERENCES canonical_blocks(clause_uri) ON DELETE CASCADE,
    doc_id              TEXT NOT NULL REFERENCES kb_docs(doc_id) ON DELETE CASCADE,
    probe_kind          TEXT NOT NULL DEFAULT 'PRIMARY', -- 例: 'PRIMARY', 'TABLE_ROW', 'LAW_SUBCLAUSE', 'SDS_SECTION_PROP'
    probe_text          TEXT NOT NULL,                   -- 机械压印主语与面包屑后的检索探针文本
    content_hash        TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_kb_probes_card ON search_probes (clause_uri);

CREATE VIRTUAL TABLE IF NOT EXISTS fts_probes USING fts5(
    probe_id UNINDEXED, clause_uri UNINDEXED, probe_text, tokenize='unicode61'
);

-- 6. 原地双模 OCR 热修记录表 (支持分包导出为个人通用资产)
CREATE TABLE IF NOT EXISTS ocr_overrides (
    override_id         TEXT PRIMARY KEY,
    clause_uri          TEXT NOT NULL UNIQUE REFERENCES canonical_blocks(clause_uri) ON DELETE CASCADE,
    op_type             TEXT NOT NULL CHECK (op_type IN ('TEXT_FIX', 'IMAGE_TO_TEXT')),
    base_text_hash      TEXT NOT NULL,              -- 记录原文本指纹，防文档换版时旧补丁误盖新条文
    patched_text        TEXT NOT NULL,
    crop_bbox_json      TEXT NOT NULL DEFAULT '[]',
    updated_at          TEXT NOT NULL
);

-- 7. 书签式笔记与文档变动轻提醒表 (笔记挂在企业或个人通用本下，换版/删书绝不丢笔记)
CREATE TABLE IF NOT EXISTS bookmark_notes (
    note_id             TEXT PRIMARY KEY,
    scope_type          TEXT NOT NULL CHECK (scope_type IN ('ENTERPRISE_PRIVATE', 'PERSONAL_GENERAL')),
    enterprise_id       TEXT REFERENCES enterprises(enterprise_id) ON DELETE CASCADE,
    note_content        TEXT NOT NULL,
    todo_status         TEXT NOT NULL DEFAULT 'NONE' CHECK (todo_status IN ('NONE', 'OPEN_TODO', 'DONE')),
    bookmarked_uris_json TEXT NOT NULL DEFAULT '[]', -- 仅作书签引用，无外键级联删除
    has_doc_change_alert INTEGER NOT NULL DEFAULT 0 CHECK (has_doc_change_alert IN (0, 1)),
    change_alert_hint   TEXT NOT NULL DEFAULT '',
    updated_at          TEXT NOT NULL,
    CHECK (scope_type != 'ENTERPRISE_PRIVATE' OR enterprise_id IS NOT NULL)
);
```

---

## 2. `contracts/sql/schema_ephemeral.sql`（临时审稿沙盒 DDL）

```sql
-- contracts/sql/schema_ephemeral.sql
-- 会话级临时审稿沙盒 (ephemeral_sandbox.db) — 严禁流向 kb_store，到期自动物理擦除

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;
PRAGMA secure_delete = ON;

CREATE TABLE IF NOT EXISTS ephemeral_docs (
    ephemeral_doc_id    TEXT PRIMARY KEY,
    session_id          TEXT NOT NULL,
    filename            TEXT NOT NULL,
    review_mode         TEXT NOT NULL DEFAULT 'SUBORDINATE_PLAN' CHECK (review_mode IN (
                            'SUBORDINATE_PLAN', 'SELF_RULE_REVISION'
                        )),
    submission_kind     TEXT NOT NULL DEFAULT 'NEW_OR_FULL_REVISION' CHECK (submission_kind IN (
                            'NEW_OR_FULL_REVISION',  -- 新审或传 v2 全文修订稿 (必须重置漏项账本)
                            'SUPPLEMENT_ATTACHMENT'  -- 同会话补传缺失附件 (接续原断链账本)
                        )),
    target_corp_doc_id  TEXT,                        -- SELF_RULE_REVISION 时关联旧版家规 doc_id
    created_at          TEXT NOT NULL,
    expires_at          TEXT NOT NULL                -- TTL 到期时间戳，后台定时清理
);

CREATE TABLE IF NOT EXISTS ephemeral_slices (
    slice_id            TEXT PRIMARY KEY,
    ephemeral_doc_id    TEXT NOT NULL REFERENCES ephemeral_docs(ephemeral_doc_id) ON DELETE CASCADE,
    seq_no              INTEGER NOT NULL,
    chapter_label       TEXT NOT NULL,
    slice_text          TEXT NOT NULL,
    mentioned_docs_json TEXT NOT NULL DEFAULT '[]'   -- 文中提及的《XX制度》《XX作业票》或标准号
);

CREATE TABLE IF NOT EXISTS audit_handoff_ledger (
    ledger_id               TEXT PRIMARY KEY,        -- 绑定审核批次而非粗暴覆盖整个 session
    session_id              TEXT NOT NULL,
    root_ephemeral_doc_id   TEXT NOT NULL REFERENCES ephemeral_docs(ephemeral_doc_id) ON DELETE CASCADE,
    confirmed_premises_json TEXT NOT NULL DEFAULT '{}',
    findings_json           TEXT NOT NULL DEFAULT '[]',
    verified_corp_docs_json TEXT NOT NULL DEFAULT '[]',
    missing_doc_branches_json TEXT NOT NULL DEFAULT '[]',
    updated_at              TEXT NOT NULL
);
```

---

## 3. `contracts/py/enums.py` & `models.py` & `protocols.py`

```python
# contracts/py/enums.py
from __future__ import annotations
from enum import StrEnum


class DocRole(StrEnum):
    EXTERNAL_NORM = "EXTERNAL_NORM"
    CORP_ACTIVE_RULE = "CORP_ACTIVE_RULE"
    HISTORICAL_ARCHIVE = "HISTORICAL_ARCHIVE"


class GenreAdapterId(StrEnum):
    """可插拔分体裁机械适配器标识：一期锁定国标、法律法规、SDS 三类框架 + 保底通用通道，其余体裁后续按插件扩展"""
    AUTO = "AUTO"
    NAT_STANDARD = "NAT_STANDARD"
    STATUTE_LAW = "STATUTE_LAW"
    SDS_16SEC = "SDS_16SEC"
    GENERIC_FALLBACK = "GENERIC_FALLBACK"


class ValidityStatus(StrEnum):
    ACTIVE = "ACTIVE"
    SUPERSEDED = "SUPERSEDED"


class TrackScope(StrEnum):
    CN_ONLY = "CN_ONLY"
    INTL_ONLY = "INTL_ONLY"
    DUAL_COMPARE = "DUAL_COMPARE"


class OcrQualityFlag(StrEnum):
    AUTO_PASSED = "AUTO_PASSED"
    LOW_CONFIDENCE_WARN = "LOW_CONFIDENCE_WARN"


class AuditReviewMode(StrEnum):
    SUBORDINATE_PLAN = "SUBORDINATE_PLAN"
    SELF_RULE_REVISION = "SELF_RULE_REVISION"


class SubmissionKind(StrEnum):
    NEW_OR_FULL_REVISION = "NEW_OR_FULL_REVISION"
    SUPPLEMENT_ATTACHMENT = "SUPPLEMENT_ATTACHMENT"


class BackupExportScope(StrEnum):
    PERSONAL_GENERAL_ONLY = "PERSONAL_GENERAL_ONLY"
    WITH_ENTERPRISE_PRIVATE = "WITH_ENTERPRISE_PRIVATE"
```

```python
# contracts/py/models.py
from __future__ import annotations
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field
from .enums import (
    AuditReviewMode,
    BackupExportScope,
    DocRole,
    GenreAdapterId,
    OcrQualityFlag,
    SubmissionKind,
    TrackScope,
    ValidityStatus,
)


class BatchIngestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    folder_or_file_paths: list[str]
    doc_role: DocRole = DocRole.EXTERNAL_NORM
    adapter_hint: GenreAdapterId = GenreAdapterId.AUTO
    enterprise_id: str | None = None
    language_hint: Literal["auto", "zh", "en"] = "auto"


class IngestJobStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_id: str
    total_files: int
    auto_passed_files: int
    low_conf_warn_files: int
    failed_files: int
    job_status: Literal["RUNNING", "COMPLETED", "FAILED"]


class OcrAnomalyItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    review_id: str
    doc_id: str
    doc_title: str
    page_no: int
    anomaly_type: str
    severity_score: float
    diagnostic_detail: str
    review_status: Literal["PENDING", "FIXED", "IGNORED"]


class SearchKbRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str
    enterprise_id: str | None = None
    track_scope: TrackScope = TrackScope.CN_ONLY
    include_superseded: bool = False
    include_historical_archive: bool = False
    exclude_corp_doc_id_to_diff: str | None = None
    top_k: int = Field(default=12, ge=1, le=50)


class EvidenceClauseHit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    citation_index: int
    clause_uri: str
    doc_id: str
    doc_title: str
    std_code: str = ""
    doc_role: DocRole
    genre_adapter: GenreAdapterId = GenreAdapterId.GENERIC_FALLBACK
    language: str = "zh"
    validity_status: ValidityStatus
    effective_date: str | None = None
    superseded_date: str | None = None
    replaced_by_uri: str | None = None
    status_note: str = ""
    display_text: str
    explanation_text: str = ""
    cross_ref_uris: list[str] = Field(default_factory=list)
    figure_assets: list[dict[str, Any]] = Field(default_factory=list)
    attached_notes: list[dict[str, Any]] = Field(default_factory=list)
    reader_deeplink_url: str
    page_no: int = 1
    bbox: list[float] = Field(default_factory=list)


class SearchKbResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    active_enterprise_summary: dict[str, Any] | None = None
    has_intl_stds_in_kb: bool = False
    domestic_hits: list[EvidenceClauseHit] = Field(default_factory=list)
    intl_hits: list[EvidenceClauseHit] = Field(default_factory=list)
    baseline_diff_hits: list[EvidenceClauseHit] = Field(default_factory=list)
    extra_meta: dict[str, Any] = Field(default_factory=dict)


class EphemeralStageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str
    file_path: str
    review_mode: AuditReviewMode = AuditReviewMode.SUBORDINATE_PLAN
    submission_kind: SubmissionKind = SubmissionKind.NEW_OR_FULL_REVISION
    target_corp_doc_id: str | None = None


class CitationVerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    draft_output_markdown: str
    allowed_clause_uris: list[str]
    input_mentioned_doc_names: list[str] = Field(default_factory=list)
    proposed_online_search_query: str | None = None
    forbidden_sensitive_terms: list[str] = Field(default_factory=list)


class CitationVerifyResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    passed: bool
    unknown_basis_citations: list[str] = Field(default_factory=list)
    allowed_missing_doc_mentions: list[str] = Field(default_factory=list)
    online_query_sanitized: bool = True
    leaked_terms_in_query: list[str] = Field(default_factory=list)
```

```python
# contracts/py/protocols.py
from __future__ import annotations
from typing import Any, Protocol
from .enums import BackupExportScope, GenreAdapterId
from .models import (
    BatchIngestRequest,
    CitationVerifyRequest,
    CitationVerifyResult,
    EphemeralStageRequest,
    IngestJobStatus,
    OcrAnomalyItem,
    SearchKbRequest,
    SearchKbResponse,
)


class MechanicalGenreAdapterProtocol(Protocol):
    """可插拔分体裁机械适配器统一骨架契约（零 LLM 改写；一期实现 NAT_STANDARD / STATUTE_LAW / SDS_16SEC + GENERIC_FALLBACK）"""
    adapter_id: GenreAdapterId
    def sniff(self, raw_doc_bundle: dict[str, Any]) -> float: ...
    def extract_doc_subject(self, raw_doc_bundle: dict[str, Any]) -> dict[str, Any]: ...
    def compile_cards_and_probes(self, raw_doc_bundle: dict[str, Any], doc_subject: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]: ...


class CoreKbProtocol(Protocol):
    """轨道 A 实现：批量入库、OCR 质检队列、单本地库检索、热修与分包备份"""
    async def start_batch_ingest(self, req: BatchIngestRequest) -> IngestJobStatus: ...
    async def get_ingest_job(self, job_id: str) -> IngestJobStatus: ...
    async def list_ocr_anomalies(self, only_pending: bool = True) -> list[OcrAnomalyItem]: ...
    async def search_kb(self, req: SearchKbRequest) -> SearchKbResponse: ...
    async def apply_hotfix(self, clause_uri: str, op_type: str, patched_text: str) -> dict[str, Any]: ...
    async def export_backup(self, scope: BackupExportScope, enterprise_id: str | None) -> tuple[str, bytes]: ...


class EphemeralAuditProtocol(Protocol):
    """轨道 B 实现：临时草稿审稿沙盒、续审/重审账本、TTL 清理与输出引证校验"""
    async def stage_ephemeral_doc(self, req: EphemeralStageRequest) -> dict[str, Any]: ...
    async def get_audit_slices(self, ledger_id: str, offset: int, limit: int) -> dict[str, Any]: ...
    async def update_audit_ledger(self, ledger_id: str, patch: dict[str, Any]) -> dict[str, Any]: ...
    async def verify_citations(self, req: CitationVerifyRequest) -> CitationVerifyResult: ...
    async def purge_expired_or_all(self, force_all: bool = False) -> int: ...
```
