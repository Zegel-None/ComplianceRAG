// Contract types are imported read-only from contracts/ts/api_types.d.ts (single source of truth, v0.1.1).
import type {
  HotfixResponse,
  ReconstructPreviewResponse,
} from "@contracts/api_types";

export type {
  AuthorityTier,
  BackupExportScope,
  BackupRestoreResponse,
  BatchIngestRequest,
  BookmarkNoteUpsertRequest,
  ClauseMuteRequest,
  ClauseMuteResponse,
  DeleteDocResponse,
  DocPatchRequest,
  DocRole,
  DocumentListItem,
  EnterpriseRecord,
  EnterpriseUpsertRequest,
  EvidenceClauseHit,
  GenreAdapterId,
  HostPickPathsRequest,
  HostPickPathsResponse,
  HotfixRequest,
  HotfixResponse,
  IngestJobStatus,
  NoteRecord,
  OcrAnomalyItem,
  OverlayBox,
  ComplianceRagApiEndpoints,
  ReaderLookupResponse,
  ReconstructPreviewResponse,
  ResolveAlertResponse,
} from "@contracts/api_types";

/** Component-facing aliases for v2.2 contract responses */
export type ReconstructPreview = ReconstructPreviewResponse;
export type HotfixResult = HotfixResponse;

export interface BackupFile {
  filename: string;
  blob: Blob;
}
