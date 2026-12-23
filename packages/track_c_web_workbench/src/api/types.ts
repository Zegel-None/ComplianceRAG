// Contract types are imported read-only from contracts/ts/api_types.d.ts (single source of truth).
// Shapes below marked "mock-observed" correspond to routes whose contract response is `dict[str, Any]`;
// they only name fields observed in contracts/api/mock_server.py and keep an index signature so that
// unknown fields pass through untouched. See CONTRACT_RFC.md for the proposed typed schemas.
import type {
  DocRole,
  GenreAdapterId,
  OcrAnomalyItem,
} from "@contracts/api_types";

export type {
  BackupExportScope,
  BatchIngestRequest,
  BookmarkNoteUpsertRequest,
  DocRole,
  EnterpriseUpsertRequest,
  EvidenceClauseHit,
  HotfixRequest,
  IngestJobStatus,
  OcrAnomalyItem,
  Rag8ApiEndpoints,
  ReaderLookupResponse,
} from "@contracts/api_types";

/** mock-observed: GET /api/v1/docs item */
export interface KbDocRecord {
  doc_id: string;
  title?: string;
  norm_std_code?: string;
  std_code_raw?: string;
  corpus_layer?: string;
  doc_role?: DocRole;
  genre_adapter?: GenreAdapterId;
  enterprise_id?: string | null;
  [key: string]: unknown;
}

/** mock-observed: GET /api/v1/ocr-review/{alert_id}/reconstruct */
export interface ReconstructPreview {
  item: OcrAnomalyItem;
  raw_pdf_url?: string | null;
  overlays?: Array<Record<string, unknown>>;
  [key: string]: unknown;
}

/** mock-observed: POST /api/v1/ocr-review/{alert_id}/resolve */
export interface ResolveResult {
  alert_id: string;
  review_status: "FIXED" | "IGNORED";
  [key: string]: unknown;
}

/** mock-observed: DELETE /api/v1/docs/{doc_id} */
export interface DeleteDocResult {
  deleted_doc_id?: string;
  [key: string]: unknown;
}

/** mock-observed: POST /api/v1/reader/hotfix */
export interface HotfixResult {
  status?: string;
  clause_id?: string;
  anchor_uri?: string;
  [key: string]: unknown;
}

/** mock-observed: GET/PUT /api/v1/enterprises item */
export interface EnterpriseRecord {
  enterprise_id: string;
  enterprise_name: string;
  region_code: string;
  industry_tag?: string;
  background_note?: string;
  is_active?: boolean;
  [key: string]: unknown;
}

/** mock-observed: GET/PUT /api/v1/notes item */
export interface NoteRecord {
  note_id: string;
  scope_type: "ENTERPRISE_PRIVATE" | "PERSONAL_GENERAL";
  enterprise_id?: string | null;
  note_content: string;
  todo_status?: "NONE" | "OPEN_TODO" | "DONE";
  bookmarked_uris?: string[];
  [key: string]: unknown;
}

/** mock-observed: POST /api/v1/sandbox/purge */
export interface PurgeResult {
  purged?: boolean;
  [key: string]: unknown;
}

export interface BackupFile {
  filename: string;
  blob: Blob;
}
