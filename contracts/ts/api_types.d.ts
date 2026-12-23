// Auto-generated from contracts/ts/openapi.json (ComplianceRAG Workbench API v0.1.1)
// Do NOT hand-edit; keep synchronized with `python -m contracts.api.routes_stub --export-openapi contracts/ts/openapi.json`

export type AuthorityTier = "STATUTE_MANDATORY" | "CORP_BINDING" | "TECH_RECOMMENDED" | "PRACTICE_REFERENCE";

export type BackupExportScope = "PERSONAL_GENERAL_ONLY" | "WITH_ENTERPRISE_PRIVATE";

export interface BackupRestoreResponse {
  restored?: boolean;
  enterprises?: number;
  notes?: number;
  override_ops?: number;
  replayed_clauses?: number;
}

export interface BatchIngestRequest {
  folder_or_file_paths: Array<string>;
  doc_role?: DocRole;
  adapter_hint?: GenreAdapterId;
  authority_tier?: AuthorityTier;
  enterprise_id?: string | null;
  region_code?: string;
  language_hint?: "auto" | "zh" | "en";
  replace_doc_id?: string | null;
}

export interface BookmarkNoteUpsertRequest {
  note_id?: string | null;
  scope_type?: "ENTERPRISE_PRIVATE" | "PERSONAL_GENERAL";
  enterprise_id?: string | null;
  note_content: string;
  todo_status?: "NONE" | "OPEN_TODO" | "DONE";
  bookmarked_uris?: Array<string>;
  ack_change_alert?: boolean;
}

export interface ClauseMuteRequest {
  is_muted: boolean;
}

export interface ClauseMuteResponse {
  clause_id: string;
  doc_id: string;
  is_muted: boolean;
}

export interface DeleteDocResponse {
  deleted?: boolean;
  deleted_doc_id: string;
  tombstone_recorded?: boolean;
}

export interface DocPatchRequest {
  is_enabled: boolean;
}

export type DocRole = "EXTERNAL_NORM" | "CORP_ACTIVE_RULE" | "HISTORICAL_ARCHIVE";

export interface DocumentListItem {
  doc_id: string;
  title: string;
  norm_std_code?: string;
  std_code_raw?: string;
  version_tag?: string;
  corpus_layer?: string;
  status?: string;
  doc_role?: DocRole;
  genre_adapter?: GenreAdapterId;
  authority_tier?: AuthorityTier;
  enterprise_id?: string | null;
  language?: "zh" | "en" | "mixed";
  region_code?: string;
  ocr_quality_score?: number;
  ingest_quality_flag?: OcrQualityFlag;
  is_enabled?: boolean;
  updated_at?: number;
}

export interface EnterpriseRecord {
  enterprise_id: string;
  enterprise_name: string;
  region_code: string;
  industry_tag?: string;
  background_note?: string;
  is_active?: boolean;
  updated_at?: number;
}

export interface EnterpriseUpsertRequest {
  enterprise_id?: string | null;
  enterprise_name: string;
  region_code: string;
  industry_tag?: string;
  background_note?: string;
}

export interface EvidenceClauseHit {
  extensions?: Record<string, unknown>;
  citation_index: number;
  clause_id: string;
  anchor_uri: string;
  doc_id: string;
  doc_title: string;
  norm_std_code?: string;
  std_code_raw?: string;
  clause_path?: string;
  doc_role?: DocRole;
  genre_adapter?: GenreAdapterId;
  language?: string;
  validity_status?: ValidityStatus;
  effective_from?: number;
  effective_to?: number;
  replaced_by_anchor_uri?: string | null;
  status_note?: string;
  deontic_level?: number;
  is_mandatory_bold?: boolean;
  body_text: string;
  explanation_text?: string;
  cross_ref_uris?: Array<string>;
  figure_assets?: Array<Record<string, unknown>>;
  attached_notes?: Array<Record<string, unknown>>;
  locator_type?: string;
  locator?: Record<string, unknown>;
  normative_digest?: string;
  verification_state?: string;
  is_muted?: boolean;
  final_score?: number;
  reader_deeplink_url: string;
  [key: string]: unknown;
}

export type GenreAdapterId = "AUTO" | "NAT_STANDARD" | "STATUTE_LAW" | "SDS_16SEC" | "GENERIC_FALLBACK";

export interface HTTPValidationError {
  detail?: Array<ValidationError>;
}

export interface HostPickPathsRequest {
  mode?: "files" | "folder";
}

export interface HostPickPathsResponse {
  supported: boolean;
  paths?: Array<string>;
  reason?: string;
}

export interface HotfixRequest {
  clause_id?: string | null;
  anchor_uri: string;
  op_type?: "TEXT_FIX" | "IMAGE_TO_TEXT";
  patched_text: string;
  crop_bbox?: Array<number>;
  operator_note?: string;
}

export interface HotfixResponse {
  status?: "SYNCED";
  op_id?: string;
  op_type?: "TEXT_FIX" | "IMAGE_TO_TEXT";
  clause_id: string;
  anchor_uri: string;
  normative_digest?: string;
  meta_hash?: string;
}

export interface IngestJobStatus {
  job_id: string;
  total_files: number;
  auto_passed_files: number;
  low_conf_warn_files: number;
  failed_files: number;
  peak_gpu_memory_mb?: number;
  total_elapsed_ms?: number;
  job_status: "RUNNING" | "COMPLETED" | "FAILED";
}

export interface NoteRecord {
  note_id: string;
  scope_type: "ENTERPRISE_PRIVATE" | "PERSONAL_GENERAL";
  enterprise_id?: string | null;
  note_content: string;
  todo_status?: "NONE" | "OPEN_TODO" | "DONE";
  bookmarked_uris?: Array<string>;
  has_doc_change_alert?: boolean;
  change_alert_hint?: string;
  updated_at?: number;
}

export interface OcrAnomalyItem {
  extensions?: Record<string, unknown>;
  alert_id: string;
  doc_id: string;
  doc_title?: string;
  owner_clause_id?: string | null;
  owner_table_id?: string | null;
  page_no?: number;
  reason: string;
  suspect_text?: string;
  confidence_score?: number;
  severity_score?: number;
  diagnostic_detail?: string;
  bbox?: Array<number>;
  raw_crop_image_rel_path?: string;
  review_status?: "PENDING" | "FIXED" | "IGNORED";
  [key: string]: unknown;
}

export type OcrQualityFlag = "AUTO_PASSED" | "LOW_CONFIDENCE_WARN";

export interface OverlayBox {
  bbox?: Array<number>;
  text?: string;
  confidence?: number | null;
  clause_id?: string | null;
  clause_path?: string;
  [key: string]: unknown;
}

export interface PurgeSandboxResponse {
  purged?: boolean;
  purged_docs?: number;
}

export interface ReaderLookupResponse {
  status: "OK" | "SOURCE_REMOVED_BY_USER";
  friendly_message?: string;
  clause?: EvidenceClauseHit | null;
  raw_pdf_url?: string | null;
}

export interface ReconstructPreviewResponse {
  item: OcrAnomalyItem;
  raw_pdf_url?: string | null;
  crop_image_url?: string | null;
  reconstructed_image_url?: string | null;
  overlays?: Array<OverlayBox>;
}

export interface ResolveAlertResponse {
  alert_id: string;
  review_status: "FIXED" | "IGNORED";
}

export interface SandboxStatusResponse {
  session_count: number;
  doc_count: number;
  slice_count: number;
  nearest_expire_ts?: number | null;
  ttl_seconds: number;
}

export interface ValidationError {
  loc: Array<string | number>;
  msg: string;
  type: string;
  input?: unknown;
  ctx?: Record<string, unknown>;
}

export type ValidityStatus = "ACTIVE" | "SUPERSEDED";

export interface ComplianceRagApiEndpoints {
  "POST /api/v1/backup/export": {
    query?: { scope?: BackupExportScope; enterprise_id?: string | null };
    response: Blob;
  };
  "POST /api/v1/backup/restore": {
    body: Blob | ArrayBuffer | Uint8Array | FormData;
    response: BackupRestoreResponse;
  };
  "PATCH /api/v1/clauses/{clause_id}/mute": {
    pathParams: { clause_id: string };
    body: ClauseMuteRequest;
    response: ClauseMuteResponse;
  };
  "GET /api/v1/docs": {
    query?: { enterprise_id?: string | null };
    response: Array<DocumentListItem>;
  };
  "PATCH /api/v1/docs/{doc_id}": {
    pathParams: { doc_id: string };
    body: DocPatchRequest;
    response: DocumentListItem;
  };
  "DELETE /api/v1/docs/{doc_id}": {
    pathParams: { doc_id: string };
    response: DeleteDocResponse;
  };
  "GET /api/v1/enterprises": {
    response: Array<EnterpriseRecord>;
  };
  "PUT /api/v1/enterprises": {
    body: EnterpriseUpsertRequest;
    response: EnterpriseRecord;
  };
  "POST /api/v1/enterprises/{enterprise_id}/activate": {
    pathParams: { enterprise_id: string };
    response: EnterpriseRecord;
  };
  "POST /api/v1/host/pick-paths": {
    body: HostPickPathsRequest;
    response: HostPickPathsResponse;
  };
  "POST /api/v1/ingest/batch": {
    body: BatchIngestRequest;
    response: IngestJobStatus;
  };
  "GET /api/v1/ingest/jobs/{job_id}": {
    pathParams: { job_id: string };
    response: IngestJobStatus;
  };
  "GET /api/v1/notes": {
    query?: { enterprise_id?: string | null };
    response: Array<NoteRecord>;
  };
  "PUT /api/v1/notes": {
    body: BookmarkNoteUpsertRequest;
    response: NoteRecord;
  };
  "GET /api/v1/ocr-review/queue": {
    query?: { only_pending?: boolean };
    response: Array<OcrAnomalyItem>;
  };
  "GET /api/v1/ocr-review/{alert_id}/crop.png": {
    pathParams: { alert_id: string };
    response: Blob;
  };
  "GET /api/v1/ocr-review/{alert_id}/reconstruct": {
    pathParams: { alert_id: string };
    response: ReconstructPreviewResponse;
  };
  "POST /api/v1/ocr-review/{alert_id}/resolve": {
    pathParams: { alert_id: string };
    query: { action: "FIXED" | "IGNORED" };
    response: ResolveAlertResponse;
  };
  "GET /api/v1/reader/artifacts/{artifact_id}": {
    pathParams: { artifact_id: string };
    response: Blob;
  };
  "GET /api/v1/reader/clause": {
    query: { anchor_uri?: string | null; clause_id?: string | null };
    response: ReaderLookupResponse;
  };
  "POST /api/v1/reader/hotfix": {
    body: HotfixRequest;
    response: HotfixResponse;
  };
  "GET /api/v1/reader/raw-pdf/{doc_id}": {
    pathParams: { doc_id: string };
    response: ArrayBuffer;
  };
  "POST /api/v1/sandbox/purge": {
    response: PurgeSandboxResponse;
  };
  "GET /api/v1/sandbox/status": {
    response: SandboxStatusResponse;
  };
}
