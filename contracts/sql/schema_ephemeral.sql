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
