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
    is_enabled: bool = True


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
    is_muted: bool = False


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
    replace_doc_id: str | None = None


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
    is_muted: bool = False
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


# --- v2.2 Strongly-Typed Workbench API Contract Models (RFC-C01 .. RFC-C07) ---


class DocumentListItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    doc_id: str
    title: str
    norm_std_code: str = "UNKNOWN_STD"
    std_code_raw: str = ""
    version_tag: str = "v1"
    corpus_layer: str = "L2"
    status: str = "ACTIVE"
    doc_role: DocRole = DocRole.EXTERNAL_NORM
    genre_adapter: GenreAdapterId = GenreAdapterId.GENERIC_FALLBACK
    authority_tier: AuthorityTier = AuthorityTier.TECH_RECOMMENDED
    enterprise_id: str | None = None
    language: Literal["zh", "en", "mixed"] = "zh"
    region_code: str = "CN"
    ocr_quality_score: float = 1.0
    ingest_quality_flag: OcrQualityFlag = OcrQualityFlag.AUTO_PASSED
    is_enabled: bool = True
    updated_at: int = 0


class DocPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_enabled: bool


class ClauseMuteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_muted: bool


class ClauseMuteResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    clause_id: str
    doc_id: str
    is_muted: bool


class OverlayBox(BaseModel):
    model_config = ConfigDict(extra="allow")
    bbox: list[float] = Field(default_factory=list)
    text: str = ""
    confidence: float | None = None
    clause_id: str | None = None
    clause_path: str = ""


class ReconstructPreviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item: OcrAnomalyItem
    raw_pdf_url: str | None = None
    crop_image_url: str | None = None
    reconstructed_image_url: str | None = None
    overlays: list[OverlayBox] = Field(default_factory=list)


class ResolveAlertResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    alert_id: str
    review_status: Literal["FIXED", "IGNORED"]


class DeleteDocResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    deleted: bool = True
    deleted_doc_id: str
    tombstone_recorded: bool = True


class HotfixResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["SYNCED"] = "SYNCED"
    op_id: str = ""
    op_type: Literal["TEXT_FIX", "IMAGE_TO_TEXT"] = "TEXT_FIX"
    clause_id: str
    anchor_uri: str
    normative_digest: str = ""
    meta_hash: str = ""


class EnterpriseRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enterprise_id: str
    enterprise_name: str
    region_code: str
    industry_tag: str = ""
    background_note: str = ""
    is_active: bool = False
    updated_at: int = 0


class NoteRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note_id: str
    scope_type: Literal["ENTERPRISE_PRIVATE", "PERSONAL_GENERAL"]
    enterprise_id: str | None = None
    note_content: str
    todo_status: Literal["NONE", "OPEN_TODO", "DONE"] = "NONE"
    bookmarked_uris: list[str] = Field(default_factory=list)
    has_doc_change_alert: bool = False
    change_alert_hint: str = ""
    updated_at: int = 0


class PurgeSandboxResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    purged: bool = True
    purged_docs: int = 0


class SandboxStatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_count: int
    doc_count: int
    slice_count: int
    nearest_expire_ts: int | None = None
    ttl_seconds: int


class BackupRestoreResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    restored: bool = True
    enterprises: int = 0
    notes: int = 0
    override_ops: int = 0
    replayed_clauses: int = 0


class HostPickPathsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["files", "folder"] = "folder"


class HostPickPathsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    supported: bool
    paths: list[str] = Field(default_factory=list)
    reason: str = ""
