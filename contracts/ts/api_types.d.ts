// Auto-generated from contracts/ts/openapi.json (RAG-8 Workbench API v2.1.0)
// Do NOT hand-edit; regenerate via `python -m contracts.api.routes_stub --export-openapi contracts/ts/openapi.json`

export type AuthorityTier = "STATUTE_MANDATORY" | "CORP_BINDING" | "TECH_RECOMMENDED" | "PRACTICE_REFERENCE";

export type BackupExportScope = "PERSONAL_GENERAL_ONLY" | "WITH_ENTERPRISE_PRIVATE";

export interface BatchIngestRequest {
  folder_or_file_paths: Array<string>;
  doc_role?: DocRole;
  adapter_hint?: GenreAdapterId;
  authority_tier?: AuthorityTier;
  enterprise_id?: string | null;
  region_code?: string;
  language_hint?: "auto" | "zh" | "en";
}

export interface BookmarkNoteUpsertRequest {
  note_id?: string | null;
  scope_type?: "ENTERPRISE_PRIVATE" | "PERSONAL_GENERAL";
  enterprise_id?: string | null;
  note_content: string;
  todo_status?: "NONE" | "OPEN_TODO" | "DONE";
  bookmarked_uris?: Array<string>;
}

export type DocRole = "EXTERNAL_NORM" | "CORP_ACTIVE_RULE" | "HISTORICAL_ARCHIVE";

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
  final_score?: number;
  reader_deeplink_url: string;
  [key: string]: unknown;
}

export type GenreAdapterId = "AUTO" | "NAT_STANDARD" | "STATUTE_LAW" | "SDS_16SEC" | "GENERIC_FALLBACK";

export interface HTTPValidationError {
  detail?: Array<ValidationError>;
}

export interface HotfixRequest {
  clause_id?: string | null;
  anchor_uri: string;
  op_type?: "TEXT_FIX" | "IMAGE_TO_TEXT";
  patched_text: string;
  crop_bbox?: Array<number>;
  operator_note?: string;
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

export interface ReaderLookupResponse {
  status: "OK" | "SOURCE_REMOVED_BY_USER";
  friendly_message?: string;
  clause?: EvidenceClauseHit | null;
  raw_pdf_url?: string | null;
}

export interface ValidationError {
  loc: Array<string | number>;
  msg: string;
  type: string;
  input?: unknown;
  ctx?: Record<string, unknown>;
}

export type ValidityStatus = "ACTIVE" | "SUPERSEDED";

export interface Rag8ApiEndpoints {
  "POST /api/v1/backup/export": unknown;
  "GET /api/v1/docs": unknown;
  "DELETE /api/v1/docs/{doc_id}": unknown;
  "GET /api/v1/enterprises": unknown;
  "PUT /api/v1/enterprises": unknown;
  "POST /api/v1/enterprises/{enterprise_id}/activate": unknown;
  "POST /api/v1/ingest/batch": unknown;
  "GET /api/v1/ingest/jobs/{job_id}": unknown;
  "GET /api/v1/notes": unknown;
  "PUT /api/v1/notes": unknown;
  "GET /api/v1/ocr-review/queue": unknown;
  "GET /api/v1/ocr-review/{alert_id}/reconstruct": unknown;
  "POST /api/v1/ocr-review/{alert_id}/resolve": unknown;
  "GET /api/v1/reader/clause": unknown;
  "POST /api/v1/reader/hotfix": unknown;
  "GET /api/v1/reader/raw-pdf/{doc_id}": unknown;
  "POST /api/v1/sandbox/purge": unknown;
}
