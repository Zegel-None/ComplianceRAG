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
    is_enabled INTEGER NOT NULL DEFAULT 1 CHECK (is_enabled IN (0, 1)),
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
    meta_hash TEXT NOT NULL DEFAULT '',
    is_muted INTEGER NOT NULL DEFAULT 0 CHECK (is_muted IN (0, 1))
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
    dst_clause_path TEXT NOT NULL DEFAULT '',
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
