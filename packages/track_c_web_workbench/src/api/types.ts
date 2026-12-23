// Contract types are imported read-only from contracts/ts/api_types.d.ts (single source of truth, v2.2.0).
import type {
  DeleteDocResponse,
  DocumentListItem,
  HotfixResponse,
  PurgeSandboxResponse,
  ReconstructPreviewResponse,
  ResolveAlertResponse,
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
  OcrQualityFlag,
  OverlayBox,
  PurgeSandboxResponse,
  Rag8ApiEndpoints,
  ReaderLookupResponse,
  ReconstructPreviewResponse,
  ResolveAlertResponse,
  SandboxStatusResponse,
  ValidityStatus,
} from "@contracts/api_types";

/** Backwards-compatible aliases used by existing Track C panel components */
export type KbDocRecord = DocumentListItem;
export type ReconstructPreview = ReconstructPreviewResponse;
export type ResolveResult = ResolveAlertResponse;
export type DeleteDocResult = DeleteDocResponse;
export type HotfixResult = HotfixResponse;
export type PurgeResult = PurgeSandboxResponse;

export interface BackupFile {
  filename: string;
  blob: Blob;
}
