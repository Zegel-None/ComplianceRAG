# 第 0 步全局只读代码契约包（Part A）：双库物理隔离 SQL Schema 与 Python Pydantic / Protocol 契约（v2.1 兼容 omega-ir v1.2 & RAG-Retrieval 定稿版）

> **落盘目标目录**：`D:\Agent-Studio\Web-MCP-Gemini-GoogleAIbuild\Gemini\ComplianceRAG\contracts\`
> 本契约包已与已落盘并通过自动化实测的 `contracts/` 代码 100% 字节级同步：
> 1. `schema_kb.sql` 100% 增量超集兼容本机 `omega-ir v1.2`（`documents`、`clauses`、`quality_alerts`、`override_ops`、`citations` 等表及 `omega://...` `anchor_uri`）与 `RAG-Retrieval`（`search_probes` 1:1 对齐 `IndexedChunk` / LanceDB `RAG_CHUNKS_SCHEMA`）；
> 2. 锁定一期 `3+1` 分体裁机械适配器框架（`NAT_STANDARD`、`STATUTE_LAW`、`SDS_16SEC` + `GENERIC_FALLBACK`）及“上层完整语义卡片（`clauses`）+ 下层细粒度检索探针（`search_probes`）”双层结构与 `normative_digest` / `meta_hash` 双哈希分离；
> 3. `schema_ephemeral.sql` 物理隔离会话级待审草稿沙盒并内置 TTL 到期销毁字段。

---

## 1. `contracts/sql/schema_kb.sql`（本地永久知识库 DDL）

```sql
-- contracts/sql/schema_kb.sql (kb_store.db)
-- 100% additive-compatible with omega-ir canonical_ir_v1.sql (v1.2) & RAG-Retrieval sqlite_index.py
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS enterprises (
    enterprise_id TEXT PRIMARY KEY,
    enterprise_name TEXT NOT NULL,
    region_code TEXT NOT NULL,
    industry_tag TEXT NOT NULL DEFAULT '',
    background_note TEXT NOT NULL DEFAULT '',
    is_active INTEGER NOT NULL DEFAULT 0 CHECK (is_active IN (0, 1)),
    updated_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS ingest_jobs (
    job_id TEXT PRIMARY KEY,
    source_path_hint TEXT NOT NULL,
    default_doc_role TEXT NOT NULL DEFAULT 'EXTERNAL_NORM' CHECK (default_doc_role IN ('EXTERNAL_NORM','CORP_ACTIVE_RULE','HISTORICAL_ARCHIVE')),
    adapter_hint TEXT NOT NULL DEFAULT 'AUTO',
    enterprise_id TEXT REFERENCES enterprises(enterprise_id) ON DELETE SET NULL,
    total_files INTEGER NOT NULL DEFAULT 0,
    auto_passed_files INTEGER NOT NULL DEFAULT 0,
    low_conf_warn_files INTEGER NOT NULL DEFAULT 0,
    failed_files INTEGER NOT NULL DEFAULT 0,
    peak_gpu_memory_mb REAL NOT NULL DEFAULT 0.0,
    total_elapsed_ms INTEGER NOT NULL DEFAULT 0,
    job_status TEXT NOT NULL DEFAULT 'RUNNING' CHECK (job_status IN ('RUNNING','COMPLETED','FAILED')),
    created_at INTEGER NOT NULL DEFAULT 0,
    finished_at INTEGER
);

-- Superset of omega-ir `documents` (all ComplianceRAG additive columns carry defaults for zero-friction upstream upsert)
CREATE TABLE IF NOT EXISTS documents (
    doc_id TEXT PRIMARY KEY,
    corpus_layer TEXT NOT NULL DEFAULT 'L2' CHECK (length(trim(corpus_layer)) > 0),
    norm_std_code TEXT NOT NULL DEFAULT 'UNKNOWN_STD',
    title TEXT NOT NULL,
    version_tag TEXT NOT NULL DEFAULT 'v1',
    status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (length(trim(status)) > 0),
    effective_from INTEGER DEFAULT 0,
    effective_to INTEGER DEFAULT 9999999999,
    file_sha256 TEXT NOT NULL,
    source_tier TEXT NOT NULL DEFAULT 'LOCAL_CONTROLLED' CHECK (length(trim(source_tier)) > 0),
    canonical_url TEXT,
    updated_at INTEGER NOT NULL,
    extensions_json TEXT NOT NULL DEFAULT '{}',
    std_code_raw TEXT NOT NULL DEFAULT '',
    doc_role TEXT NOT NULL DEFAULT 'EXTERNAL_NORM' CHECK (doc_role IN ('EXTERNAL_NORM','CORP_ACTIVE_RULE','HISTORICAL_ARCHIVE')),
    enterprise_id TEXT REFERENCES enterprises(enterprise_id) ON DELETE CASCADE,
    genre_adapter TEXT NOT NULL DEFAULT 'GENERIC_FALLBACK' CHECK (genre_adapter IN ('NAT_STANDARD','STATUTE_LAW','SDS_16SEC','GENERIC_FALLBACK')),
    doc_subject_meta_json TEXT NOT NULL DEFAULT '{}',
    authority_tier TEXT NOT NULL DEFAULT 'TECH_RECOMMENDED' CHECK (authority_tier IN ('STATUTE_MANDATORY','CORP_BINDING','TECH_RECOMMENDED','PRACTICE_REFERENCE')),
    language TEXT NOT NULL DEFAULT 'zh' CHECK (language IN ('zh','en','mixed')),
    region_code TEXT NOT NULL DEFAULT 'CN',
    source_file_path TEXT NOT NULL DEFAULT '',
    ocr_quality_score REAL NOT NULL DEFAULT 1.0,
    ingest_quality_flag TEXT NOT NULL DEFAULT 'AUTO_PASSED' CHECK (ingest_quality_flag IN ('AUTO_PASSED','LOW_CONFIDENCE_WARN')),
    CHECK (doc_role != 'CORP_ACTIVE_RULE' OR enterprise_id IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS idx_docs_norm_code ON documents(norm_std_code, status);
CREATE INDEX IF NOT EXISTS idx_docs_role_ent ON documents(doc_role, enterprise_id, region_code);

CREATE TABLE IF NOT EXISTS document_families (
    doc_id TEXT PRIMARY KEY REFERENCES documents(doc_id) ON DELETE CASCADE,
    std_family TEXT NOT NULL,
    std_year TEXT,
    authority_rank INTEGER NOT NULL DEFAULT 50
);

CREATE TABLE IF NOT EXISTS tombstone_docs (
    doc_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    norm_std_code TEXT NOT NULL DEFAULT '',
    deleted_at INTEGER NOT NULL
);

-- Upper Layer (Canonical Cards): Superset of omega-ir `clauses` (`normative_digest`=content hash, `meta_hash`=status hash)
CREATE TABLE IF NOT EXISTS clauses (
    clause_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    anchor_uri TEXT NOT NULL UNIQUE,
    clause_path TEXT NOT NULL,
    parent_clause_id TEXT,
    title TEXT,
    body_text TEXT NOT NULL,
    deontic_level INTEGER NOT NULL DEFAULT 0 CHECK (deontic_level BETWEEN 0 AND 4),
    is_mandatory_bold INTEGER NOT NULL DEFAULT 0,
    locator_type TEXT NOT NULL DEFAULT 'pdf_bbox' CHECK (length(trim(locator_type)) > 0),
    locator_json TEXT NOT NULL DEFAULT '{}',
    normative_digest TEXT NOT NULL,
    verification_state TEXT NOT NULL DEFAULT 'AUTO_PARSED' CHECK (length(trim(verification_state)) > 0),
    node_kind TEXT NOT NULL DEFAULT 'clause',
    rich_content TEXT,
    extensions_json TEXT NOT NULL DEFAULT '{}',
    chapter_crumb TEXT NOT NULL DEFAULT '',
    validity_status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (validity_status IN ('ACTIVE','SUPERSEDED')),
    effective_from INTEGER DEFAULT 0,
    effective_to INTEGER DEFAULT 9999999999,
    replaced_by_anchor_uri TEXT,
    status_note TEXT NOT NULL DEFAULT '',
    explanation_text TEXT NOT NULL DEFAULT '',
    meta_hash TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_clauses_doc_path ON clauses(doc_id, clause_path);
CREATE INDEX IF NOT EXISTS idx_clauses_validity ON clauses(doc_id, validity_status);

-- Lower Layer (Search Probes): 1-to-1 field-aligned with RAG-Retrieval `IndexedChunk` & LanceDB `RAG_CHUNKS_SCHEMA`
CREATE TABLE IF NOT EXISTS search_probes (
    chunk_id TEXT PRIMARY KEY,
    clause_id TEXT NOT NULL REFERENCES clauses(clause_id) ON DELETE CASCADE,
    parent_chunk_id TEXT,
    chunk_kind TEXT NOT NULL DEFAULT 'clause',
    doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    corpus_layer TEXT NOT NULL DEFAULT 'L2',
    norm_std_code TEXT NOT NULL DEFAULT 'UNKNOWN_STD',
    std_family TEXT NOT NULL DEFAULT 'UNKNOWN_STD',
    version_tag TEXT NOT NULL DEFAULT 'v1',
    clause_path TEXT NOT NULL DEFAULT '',
    anchor_uri TEXT NOT NULL,
    effective_from INTEGER NOT NULL DEFAULT 0,
    effective_to INTEGER NOT NULL DEFAULT 9999999999,
    status TEXT NOT NULL DEFAULT 'ACTIVE',
    is_mandatory_bold INTEGER NOT NULL DEFAULT 0,
    deontic_level INTEGER NOT NULL DEFAULT 0,
    verification_state TEXT NOT NULL DEFAULT 'AUTO_PARSED',
    text_clean TEXT NOT NULL,
    bm25_body TEXT NOT NULL DEFAULT '',
    bm25_crumb TEXT NOT NULL DEFAULT '',
    normative_digest TEXT NOT NULL DEFAULT '',
    embedding_status TEXT NOT NULL DEFAULT 'PENDING' CHECK (embedding_status IN ('PENDING','READY','FAILED')),
    embedding_model TEXT
);
CREATE INDEX IF NOT EXISTS idx_probes_clause ON search_probes(clause_id);
CREATE INDEX IF NOT EXISTS idx_probes_doc ON search_probes(doc_id, status);

CREATE VIRTUAL TABLE IF NOT EXISTS clauses_fts_trigram USING fts5(
    clause_id UNINDEXED, doc_id UNINDEXED, norm_std_code, clause_path, title, context_text, tokenize='trigram'
);
CREATE VIRTUAL TABLE IF NOT EXISTS probes_fts_trigram USING fts5(
    chunk_id UNINDEXED, clause_id UNINDEXED, doc_id UNINDEXED, norm_std_code, clause_path, text_clean, tokenize='trigram'
);

-- omega-ir v1.2 & RAG-Retrieval compatible graph, asset, outbox, quality_alerts, and override_ops tables
CREATE TABLE IF NOT EXISTS citations (
    src_clause_id TEXT NOT NULL,
    dst_norm_code TEXT NOT NULL,
    dst_clause_path TEXT,
    edge_type TEXT NOT NULL CHECK (length(trim(edge_type)) > 0),
    extensions_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (src_clause_id, dst_norm_code, dst_clause_path, edge_type)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS jtms_rev_adj (
    upstream_norm_code TEXT NOT NULL,
    upstream_clause_path TEXT NOT NULL,
    downstream_clause_id TEXT NOT NULL,
    invalidation_state TEXT NOT NULL DEFAULT 'CLEAN' CHECK (length(trim(invalidation_state)) > 0),
    PRIMARY KEY (upstream_norm_code, upstream_clause_path, downstream_clause_id)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS sync_watermark (
    singleton_id INTEGER PRIMARY KEY CHECK (singleton_id = 1),
    committed_lance_version INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL DEFAULT 0
);
INSERT OR IGNORE INTO sync_watermark(singleton_id, committed_lance_version, updated_at) VALUES (1, 0, 0);

CREATE TABLE IF NOT EXISTS index_outbox (
    batch_id TEXT PRIMARY KEY,
    op_type TEXT NOT NULL CHECK (length(trim(op_type)) > 0),
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING','COMMITTED','FAILED')),
    target_lance_version INTEGER,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS artifacts (
    artifact_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    owner_clause_id TEXT,
    artifact_kind TEXT NOT NULL CHECK (length(trim(artifact_kind)) > 0),
    rel_path TEXT,
    media_type TEXT,
    sha256 TEXT,
    page_no INTEGER,
    locator_json TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_artifacts_doc_kind ON artifacts(doc_id, artifact_kind);

CREATE TABLE IF NOT EXISTS handoff_manifests (
    handoff_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    schema_version TEXT NOT NULL,
    producer_name TEXT NOT NULL,
    producer_version TEXT NOT NULL,
    capabilities_json TEXT NOT NULL DEFAULT '[]',
    telemetry_json TEXT NOT NULL DEFAULT '{}',
    retrieval_hints_json TEXT NOT NULL DEFAULT '{}',
    extensions_json TEXT NOT NULL DEFAULT '{}',
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS table_assets (
    table_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    owner_clause_id TEXT,
    table_number TEXT NOT NULL DEFAULT '',
    caption TEXT NOT NULL DEFAULT '',
    clause_path TEXT NOT NULL DEFAULT '',
    global_conditions_json TEXT NOT NULL DEFAULT '[]',
    spanned_pages_json TEXT NOT NULL DEFAULT '[]',
    page_spans_json TEXT NOT NULL DEFAULT '[]',
    html TEXT NOT NULL DEFAULT '',
    footnotes_json TEXT NOT NULL DEFAULT '[]',
    locator_json TEXT NOT NULL DEFAULT '{}',
    extensions_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS table_cells (
    table_id TEXT NOT NULL REFERENCES table_assets(table_id) ON DELETE CASCADE,
    doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    row_idx INTEGER NOT NULL,
    col_idx INTEGER NOT NULL,
    row_span INTEGER NOT NULL DEFAULT 1,
    col_span INTEGER NOT NULL DEFAULT 1,
    is_header INTEGER NOT NULL DEFAULT 0,
    col_header_path_json TEXT NOT NULL DEFAULT '[]',
    row_header_path_json TEXT NOT NULL DEFAULT '[]',
    parent_category_path_json TEXT NOT NULL DEFAULT '[]',
    text TEXT NOT NULL DEFAULT '',
    footnote_markers_json TEXT NOT NULL DEFAULT '[]',
    embedded_figure_ids_json TEXT NOT NULL DEFAULT '[]',
    confidence_status TEXT NOT NULL DEFAULT 'VERIFIED_CLEAN',
    page_no INTEGER NOT NULL DEFAULT 1,
    bbox_json TEXT NOT NULL DEFAULT '[]',
    smiles TEXT,
    extensions_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (table_id, row_idx, col_idx)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS metrics (
    metric_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    owner_clause_id TEXT,
    raw_span TEXT NOT NULL DEFAULT '',
    operator TEXT NOT NULL DEFAULT '',
    numeric_value REAL NOT NULL DEFAULT 0.0,
    unit TEXT NOT NULL DEFAULT '',
    extensions_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS page_manifests (
    doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    page_no INTEGER NOT NULL,
    width_pt REAL,
    height_pt REAL,
    rotation_deg INTEGER NOT NULL DEFAULT 0,
    deskew_angle_deg REAL NOT NULL DEFAULT 0.0,
    parse_mode TEXT NOT NULL DEFAULT 'UNKNOWN',
    garble_ratio_before REAL NOT NULL DEFAULT 0.0,
    garble_ratio_after REAL NOT NULL DEFAULT 0.0,
    seal_detected INTEGER NOT NULL DEFAULT 0,
    page_image_rel_path TEXT,
    purified_image_rel_path TEXT,
    visual_embeddings_ref TEXT,
    extensions_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (doc_id, page_no)
) WITHOUT ROWID;

-- Superset of omega-ir `quality_alerts` (serves directly as ComplianceRAG OCR anomaly review queue)
CREATE TABLE IF NOT EXISTS quality_alerts (
    alert_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    owner_clause_id TEXT,
    owner_table_id TEXT,
    reason TEXT NOT NULL,
    suspect_text TEXT NOT NULL DEFAULT '',
    confidence_score REAL NOT NULL DEFAULT 0.0,
    page_no INTEGER NOT NULL DEFAULT 1,
    bbox_json TEXT NOT NULL DEFAULT '[]',
    raw_crop_image_rel_path TEXT NOT NULL DEFAULT '',
    extensions_json TEXT NOT NULL DEFAULT '{}',
    job_id TEXT REFERENCES ingest_jobs(job_id) ON DELETE SET NULL,
    severity_score REAL NOT NULL DEFAULT 0.5,
    diagnostic_detail TEXT NOT NULL DEFAULT '',
    review_status TEXT NOT NULL DEFAULT 'PENDING' CHECK (review_status IN ('PENDING','FIXED','IGNORED')),
    created_at INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_quality_alerts_doc ON quality_alerts(doc_id, owner_clause_id);
CREATE INDEX IF NOT EXISTS idx_quality_alerts_review ON quality_alerts(review_status, severity_score DESC);

-- Superset of omega-ir & RAG-Retrieval `override_ops` + `patch_review_queue` (in-place dual-mode OCR hotfix)
CREATE TABLE IF NOT EXISTS override_ops (
    op_id TEXT PRIMARY KEY,
    file_sha256 TEXT NOT NULL,
    doc_id TEXT,
    clause_id TEXT,
    anchor_uri TEXT,
    page_no INTEGER,
    op_type TEXT NOT NULL DEFAULT 'TEXT_FIX' CHECK (op_type IN ('TEXT_FIX','IMAGE_TO_TEXT')),
    locator_fingerprint TEXT NOT NULL DEFAULT '{}',
    crop_bbox_json TEXT NOT NULL DEFAULT '[]',
    prefix_hash TEXT NOT NULL DEFAULT '',
    suffix_hash TEXT NOT NULL DEFAULT '',
    original_normative_digest TEXT,
    patched_text TEXT NOT NULL,
    operator_note TEXT,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_override_sha ON override_ops(file_sha256, page_no);
CREATE INDEX IF NOT EXISTS idx_override_ops_clause ON override_ops(clause_id);

CREATE TABLE IF NOT EXISTS patch_review_queue (
    conflict_id TEXT PRIMARY KEY,
    op_id TEXT NOT NULL,
    doc_id TEXT NOT NULL,
    clause_id TEXT,
    clause_path TEXT,
    reason TEXT NOT NULL,
    patched_text TEXT NOT NULL,
    current_text TEXT,
    status TEXT NOT NULL DEFAULT 'PENDING',
    created_at INTEGER NOT NULL
);

-- Bookmark notes (non-cascading anchor_uri / clause_id bookmarks so doc replacement/deletion never loses notes)
CREATE TABLE IF NOT EXISTS bookmark_notes (
    note_id TEXT PRIMARY KEY,
    scope_type TEXT NOT NULL CHECK (scope_type IN ('ENTERPRISE_PRIVATE','PERSONAL_GENERAL')),
    enterprise_id TEXT REFERENCES enterprises(enterprise_id) ON DELETE CASCADE,
    note_content TEXT NOT NULL,
    todo_status TEXT NOT NULL DEFAULT 'NONE' CHECK (todo_status IN ('NONE','OPEN_TODO','DONE')),
    bookmarked_uris_json TEXT NOT NULL DEFAULT '[]',
    has_doc_change_alert INTEGER NOT NULL DEFAULT 0 CHECK (has_doc_change_alert IN (0, 1)),
    change_alert_hint TEXT NOT NULL DEFAULT '',
    updated_at INTEGER NOT NULL DEFAULT 0,
    CHECK (scope_type != 'ENTERPRISE_PRIVATE' OR enterprise_id IS NOT NULL)
);
```

---

## 2. `contracts/sql/schema_ephemeral.sql`（会话临时审稿沙盒 DDL）

```sql
-- contracts/sql/schema_ephemeral.sql (ephemeral_sandbox.db)
-- Session-scoped temporary draft audit sandbox (physically isolated from kb_store, auto-purged on TTL)
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;
PRAGMA secure_delete = ON;

CREATE TABLE IF NOT EXISTS ephemeral_docs (
    ephemeral_doc_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    filename TEXT NOT NULL,
    file_sha256 TEXT NOT NULL DEFAULT '',
    review_mode TEXT NOT NULL DEFAULT 'SUBORDINATE_PLAN' CHECK (review_mode IN (
        'SUBORDINATE_PLAN',
        'SELF_RULE_REVISION'
    )),
    submission_kind TEXT NOT NULL DEFAULT 'NEW_OR_FULL_REVISION' CHECK (submission_kind IN (
        'NEW_OR_FULL_REVISION',
        'SUPPLEMENT_ATTACHMENT'
    )),
    target_corp_doc_id TEXT,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ephemeral_expires ON ephemeral_docs(expires_at);

CREATE TABLE IF NOT EXISTS ephemeral_slices (
    slice_id TEXT PRIMARY KEY,
    ephemeral_doc_id TEXT NOT NULL REFERENCES ephemeral_docs(ephemeral_doc_id) ON DELETE CASCADE,
    seq_no INTEGER NOT NULL,
    chapter_label TEXT NOT NULL,
    locator_type TEXT NOT NULL DEFAULT 'docx_para',
    locator_json TEXT NOT NULL DEFAULT '{}',
    slice_text TEXT NOT NULL,
    mentioned_docs_json TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_ephemeral_slices_doc ON ephemeral_slices(ephemeral_doc_id, seq_no);

CREATE TABLE IF NOT EXISTS audit_handoff_ledger (
    ledger_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    root_ephemeral_doc_id TEXT NOT NULL REFERENCES ephemeral_docs(ephemeral_doc_id) ON DELETE CASCADE,
    confirmed_premises_json TEXT NOT NULL DEFAULT '{}',
    findings_json TEXT NOT NULL DEFAULT '[]',
    verified_corp_docs_json TEXT NOT NULL DEFAULT '[]',
    missing_doc_branches_json TEXT NOT NULL DEFAULT '[]',
    updated_at INTEGER NOT NULL
);
```

---

## 3. `contracts/py/enums.py`（全局极简枚举契约）

```python
# SPDX-License-Identifier: MIT
"""Core enums & open taxonomy constants compatible with omega-ir v1.2 primitives."""

from __future__ import annotations

from enum import StrEnum


class DocRole(StrEnum):
    EXTERNAL_NORM = "EXTERNAL_NORM"
    CORP_ACTIVE_RULE = "CORP_ACTIVE_RULE"
    HISTORICAL_ARCHIVE = "HISTORICAL_ARCHIVE"


class AuthorityTier(StrEnum):
    STATUTE_MANDATORY = "STATUTE_MANDATORY"      # Maps to omega-ir corpus_layer L1 / L2
    CORP_BINDING = "CORP_BINDING"                # Maps to omega-ir corpus_layer L4
    TECH_RECOMMENDED = "TECH_RECOMMENDED"        # Maps to omega-ir corpus_layer L3
    PRACTICE_REFERENCE = "PRACTICE_REFERENCE"    # Maps to omega-ir corpus_layer L5


class GenreAdapterId(StrEnum):
    """Phase 1 locked 3+1 mechanical adapters; open for future plug-in registration."""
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


# Default mapping from ComplianceRAG (doc_role, authority_tier) -> omega-ir corpus_layer
AUTHORITY_TO_CORPUS_LAYER: dict[AuthorityTier, str] = {
    AuthorityTier.STATUTE_MANDATORY: "L2",
    AuthorityTier.TECH_RECOMMENDED: "L3",
    AuthorityTier.CORP_BINDING: "L4",
    AuthorityTier.PRACTICE_REFERENCE: "L5",
}
```

---

## 4. `contracts/py/models.py`（跨轨 Pydantic v2 数据模型契约）

```python
# SPDX-License-Identifier: MIT
"""Pydantic v2 contract models aligned 1-to-1 with omega-ir v1.2 & RAG-Retrieval."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .enums import (
    AuditReviewMode,
    AuthorityTier,
    DocRole,
    GenreAdapterId,
    OcrQualityFlag,
    SubmissionKind,
    TrackScope,
    ValidityStatus,
)


class _OpenContractModel(BaseModel):
    """Matches omega-ir _OpenModel (`extra='allow'` + `extensions`) for lossless handoff."""
    model_config = ConfigDict(extra="allow")
    extensions: dict[str, Any] = Field(default_factory=dict)


class DocumentMetaRecord(_OpenContractModel):
    """Superset of omega-ir `DocumentRecord` with ComplianceRAG role, adapter, and region tags."""
    doc_id: str
    corpus_layer: str = "L2"
    norm_std_code: str = "UNKNOWN_STD"
    std_code_raw: str = ""
    title: str
    version_tag: str = "v1"
    status: str = "ACTIVE"
    effective_from: int = 0
    effective_to: int = 9999999999
    file_sha256: str
    source_tier: str = "LOCAL_CONTROLLED"
    doc_role: DocRole = DocRole.EXTERNAL_NORM
    enterprise_id: str | None = None
    genre_adapter: GenreAdapterId = GenreAdapterId.GENERIC_FALLBACK
    doc_subject_meta: dict[str, Any] = Field(default_factory=dict)
    authority_tier: AuthorityTier = AuthorityTier.TECH_RECOMMENDED
    language: Literal["zh", "en", "mixed"] = "zh"
    region_code: str = "CN"
    source_file_path: str = ""
    ocr_quality_score: float = 1.0
    ingest_quality_flag: OcrQualityFlag = OcrQualityFlag.AUTO_PASSED


class CanonicalClauseCard(_OpenContractModel):
    """Upper-layer semantic card: superset of omega-ir `ClauseNode` with split hashes."""
    clause_id: str
    doc_id: str
    corpus_layer: str = "L2"
    norm_std_code: str = "UNKNOWN_STD"
    version_tag: str = "v1"
    clause_path: str
    parent_clause_id: str | None = None
    title: str | None = None
    chapter_crumb: str = ""
    node_kind: str = "clause"
    body_text: str
    rich_content: str | None = None
    explanation_text: str = ""
    deontic_level: int = 0
    is_mandatory_bold: bool = False
    locator_type: str = "pdf_bbox"
    locator: dict[str, Any] = Field(default_factory=dict)
    anchor_uri: str
    normative_digest: str  # Content hash (Salsa backdating digest)
    meta_hash: str = ""    # Metadata/status hash (zero embedding recompute on flip)
    verification_state: str = "AUTO_PARSED"
    validity_status: ValidityStatus = ValidityStatus.ACTIVE
    effective_from: int = 0
    effective_to: int = 9999999999
    replaced_by_anchor_uri: str | None = None
    status_note: str = ""


class SearchProbeChunk(_OpenContractModel):
    """Lower-layer mechanical probe: 1-to-1 compatible with RAG-Retrieval `IndexedChunk`."""
    chunk_id: str
    clause_id: str
    parent_chunk_id: str | None = None
    chunk_kind: str = "clause"
    doc_id: str
    corpus_layer: str = "L2"
    norm_std_code: str = "UNKNOWN_STD"
    std_family: str = "UNKNOWN_STD"
    version_tag: str = "v1"
    clause_path: str
    anchor_uri: str
    effective_from: int = 0
    effective_to: int = 9999999999
    status: str = "ACTIVE"  # Mirrors parent card `validity_status` for LanceDB filtering
    is_mandatory_bold: bool = False
    deontic_level: int = 0
    verification_state: str = "AUTO_PARSED"
    text_clean: str
    context_text: str = ""
    bm25_body: str = ""
    bm25_crumb: str = ""
    normative_digest: str = ""
    embedding_status: Literal["PENDING", "READY", "FAILED"] = "PENDING"
    embedding_model: str | None = None
    dense_vec: list[float] | None = None


class BatchIngestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    folder_or_file_paths: list[str]
    doc_role: DocRole = DocRole.EXTERNAL_NORM
    adapter_hint: GenreAdapterId = GenreAdapterId.AUTO
    authority_tier: AuthorityTier = AuthorityTier.TECH_RECOMMENDED
    enterprise_id: str | None = None
    region_code: str = "CN"
    language_hint: Literal["auto", "zh", "en"] = "auto"


class IngestJobStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_id: str
    total_files: int
    auto_passed_files: int
    low_conf_warn_files: int
    failed_files: int
    peak_gpu_memory_mb: float = 0.0
    total_elapsed_ms: int = 0
    job_status: Literal["RUNNING", "COMPLETED", "FAILED"]


class OcrAnomalyItem(_OpenContractModel):
    """Compatible superset of omega-ir `QualityAlert` + review workflow fields."""
    alert_id: str
    doc_id: str
    doc_title: str = ""
    owner_clause_id: str | None = None
    owner_table_id: str | None = None
    page_no: int = Field(default=1, ge=1)
    reason: str
    suspect_text: str = ""
    confidence_score: float = 0.0
    severity_score: float = 0.5
    diagnostic_detail: str = ""
    bbox: list[float] = Field(default_factory=list)
    raw_crop_image_rel_path: str = ""
    review_status: Literal["PENDING", "FIXED", "IGNORED"] = "PENDING"


class SearchKbRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str
    enterprise_id: str | None = None
    track_scope: TrackScope = TrackScope.CN_ONLY
    as_of_ts: int | None = None
    include_superseded: bool = False
    include_historical_archive: bool = False
    exclude_corp_doc_id_to_diff: str | None = None
    rerank_tier: Literal["auto", "0.6b", "4b", "none"] = "auto"
    top_k: int = Field(default=12, ge=1, le=50)


class EvidenceClauseHit(_OpenContractModel):
    """Compatible superset of RAG-Retrieval `SearchHit` with deep-link & validity metadata."""
    citation_index: int
    clause_id: str
    anchor_uri: str
    doc_id: str
    doc_title: str
    norm_std_code: str = "UNKNOWN_STD"
    std_code_raw: str = ""
    clause_path: str = ""
    doc_role: DocRole = DocRole.EXTERNAL_NORM
    genre_adapter: GenreAdapterId = GenreAdapterId.GENERIC_FALLBACK
    language: str = "zh"
    validity_status: ValidityStatus = ValidityStatus.ACTIVE
    effective_from: int = 0
    effective_to: int = 9999999999
    replaced_by_anchor_uri: str | None = None
    status_note: str = ""
    deontic_level: int = 0
    is_mandatory_bold: bool = False
    body_text: str
    explanation_text: str = ""
    cross_ref_uris: list[str] = Field(default_factory=list)
    figure_assets: list[dict[str, Any]] = Field(default_factory=list)
    attached_notes: list[dict[str, Any]] = Field(default_factory=list)
    locator_type: str = "pdf_bbox"
    locator: dict[str, Any] = Field(default_factory=dict)
    normative_digest: str = ""
    verification_state: str = "AUTO_PARSED"
    final_score: float = 0.0
    reader_deeplink_url: str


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
    allowed_anchor_uris: list[str]
    allowed_clause_ids: list[str] = Field(default_factory=list)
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

---

## 5. `contracts/py/protocols.py`（跨轨依赖反转 Protocol 接口）

```python
# SPDX-License-Identifier: MIT
"""Cross-track protocols directly bridging omega-ir IngestHandoffEnvelope & RAG-Retrieval."""

from __future__ import annotations

from typing import Any, Protocol

from .enums import BackupExportScope, GenreAdapterId
from .models import (
    BatchIngestRequest,
    CanonicalClauseCard,
    CitationVerifyRequest,
    CitationVerifyResult,
    EphemeralStageRequest,
    IngestJobStatus,
    OcrAnomalyItem,
    SearchKbRequest,
    SearchKbResponse,
    SearchProbeChunk,
)


class MechanicalGenreAdapterProtocol(Protocol):
    """
    Pluggable zero-LLM mechanical adapter operating directly on an omega-ir
    `IngestHandoffEnvelope` / `CanonicalIRBatch` (produced by RAG-OCR or RAG-Office).
    Phase 1 locked implementations: NAT_STANDARD, STATUTE_LAW, SDS_16SEC + GENERIC_FALLBACK.
    """

    adapter_id: GenreAdapterId

    def sniff(self, handoff_or_batch: Any) -> float: ...

    def extract_doc_subject(self, handoff_or_batch: Any) -> dict[str, Any]: ...

    def compile_cards_and_probes(
        self,
        handoff_or_batch: Any,
        doc_subject: dict[str, Any],
    ) -> tuple[list[CanonicalClauseCard], list[SearchProbeChunk]]: ...


class CoreKbProtocol(Protocol):
    """Track A contract: batch silent ingest, quality_alerts queue, unified search, override_ops hotfix, backup."""

    async def start_batch_ingest(self, req: BatchIngestRequest) -> IngestJobStatus: ...
    async def get_ingest_job(self, job_id: str) -> IngestJobStatus: ...
    async def list_ocr_anomalies(self, only_pending: bool = True) -> list[OcrAnomalyItem]: ...
    async def search_kb(self, req: SearchKbRequest) -> SearchKbResponse: ...
    async def apply_hotfix(
        self,
        clause_id_or_anchor_uri: str,
        op_type: str,
        patched_text: str,
        crop_bbox: list[float] | None = None,
    ) -> dict[str, Any]: ...
    async def export_backup(self, scope: BackupExportScope, enterprise_id: str | None) -> tuple[str, bytes]: ...


class EphemeralAuditProtocol(Protocol):
    """Track B contract: TTL-isolated ephemeral draft sandbox, audit handoff ledger, citation post-check."""

    async def stage_ephemeral_doc(self, req: EphemeralStageRequest) -> dict[str, Any]: ...
    async def get_audit_slices(self, ledger_id: str, offset: int, limit: int) -> dict[str, Any]: ...
    async def update_audit_ledger(self, ledger_id: str, patch: dict[str, Any]) -> dict[str, Any]: ...
    async def verify_citations(self, req: CitationVerifyRequest) -> CitationVerifyResult: ...
    async def purge_expired_or_all(self, force_all: bool = False) -> int: ...
```
