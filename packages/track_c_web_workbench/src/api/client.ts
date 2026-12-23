import type {
  BackupExportScope,
  BackupFile,
  BackupRestoreResponse,
  BatchIngestRequest,
  BookmarkNoteUpsertRequest,
  ClauseMuteRequest,
  ClauseMuteResponse,
  DeleteDocResponse,
  DocPatchRequest,
  DocumentListItem,
  EnterpriseRecord,
  EnterpriseUpsertRequest,
  HostPickPathsRequest,
  HostPickPathsResponse,
  HotfixRequest,
  HotfixResponse,
  IngestJobStatus,
  NoteRecord,
  OcrAnomalyItem,
  PurgeSandboxResponse,
  ComplianceRagApiEndpoints,
  ReaderLookupResponse,
  ReconstructPreviewResponse,
  ResolveAlertResponse,
  SandboxStatusResponse,
} from "./types";

/**
 * Every client method is bound to exactly one `ComplianceRagApiEndpoints` key from the v2.2 contract (24 routes).
 * `satisfies` makes the compiler reject any path/method not present in contracts/ts/api_types.d.ts.
 */
export const ENDPOINTS = {
  startBatchIngest: "POST /api/v1/ingest/batch",
  getIngestJob: "GET /api/v1/ingest/jobs/{job_id}",
  pickHostPaths: "POST /api/v1/host/pick-paths",
  listOcrQueue: "GET /api/v1/ocr-review/queue",
  getReconstructPreview: "GET /api/v1/ocr-review/{alert_id}/reconstruct",
  fetchOcrCropPng: "GET /api/v1/ocr-review/{alert_id}/crop.png",
  resolveOcrAnomaly: "POST /api/v1/ocr-review/{alert_id}/resolve",
  listDocs: "GET /api/v1/docs",
  patchDoc: "PATCH /api/v1/docs/{doc_id}",
  deleteDoc: "DELETE /api/v1/docs/{doc_id}",
  muteClause: "PATCH /api/v1/clauses/{clause_id}/mute",
  lookupClause: "GET /api/v1/reader/clause",
  fetchRawPdf: "GET /api/v1/reader/raw-pdf/{doc_id}",
  fetchReaderArtifact: "GET /api/v1/reader/artifacts/{artifact_id}",
  applyHotfix: "POST /api/v1/reader/hotfix",
  listEnterprises: "GET /api/v1/enterprises",
  upsertEnterprise: "PUT /api/v1/enterprises",
  activateEnterprise: "POST /api/v1/enterprises/{enterprise_id}/activate",
  listNotes: "GET /api/v1/notes",
  upsertNote: "PUT /api/v1/notes",
  exportBackup: "POST /api/v1/backup/export",
  restoreBackup: "POST /api/v1/backup/restore",
  getSandboxStatus: "GET /api/v1/sandbox/status",
  purgeSandbox: "POST /api/v1/sandbox/purge",
} as const satisfies Record<string, keyof ComplianceRagApiEndpoints>;

export type EndpointKey = (typeof ENDPOINTS)[keyof typeof ENDPOINTS];

type QueryValue = string | number | boolean | null | undefined;

interface RequestOptions {
  pathParams?: Record<string, string>;
  query?: Record<string, QueryValue>;
  body?: unknown;
  rawBody?: BodyInit;
  contentType?: string;
  accept?: string;
  responseType?: "json" | "blob" | "arraybuffer";
}

/** Normalized HTTP/network error. `detail` keeps FastAPI's raw `detail` payload. */
export class ApiError extends Error {
  readonly status: number;
  readonly detail: unknown;

  constructor(status: number, message: string, detail?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

function describeDetail(detail: unknown): string | null {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const parts = detail.map((d) => {
      if (d && typeof d === "object" && "msg" in d) {
        const loc = Array.isArray((d as { loc?: unknown }).loc) ? (d as { loc: unknown[] }).loc.join(".") : "";
        return loc ? `${loc}: ${String((d as { msg: unknown }).msg)}` : String((d as { msg: unknown }).msg);
      }
      return JSON.stringify(d);
    });
    return parts.join("; ");
  }
  return null;
}

export function errorMessage(err: unknown): string {
  if (err instanceof ApiError) return err.message;
  if (err instanceof Error) return err.message;
  return String(err);
}

export function parseContentDispositionFilename(header: string | null): string | null {
  if (!header) return null;
  const star = /filename\*\s*=\s*(?:UTF-8|utf-8)''([^;]+)/.exec(header);
  if (star?.[1]) {
    try {
      return decodeURIComponent(star[1].trim().replace(/^"|"$/g, ""));
    } catch {
      return star[1].trim();
    }
  }
  const plain = /filename\s*=\s*"?([^";]+)"?/.exec(header);
  return plain?.[1]?.trim() ?? null;
}

export interface ApiClientOptions {
  /** Origin (or path prefix) of the ComplianceRAG service. "" = same origin. */
  baseUrl?: string;
  fetchImpl?: typeof fetch;
}

export function createApiClient(options: ApiClientOptions = {}) {
  const baseUrl = (options.baseUrl ?? "").replace(/\/+$/, "");
  const doFetch: typeof fetch = options.fetchImpl ?? ((...args) => globalThis.fetch(...args));

  function buildUrl(key: EndpointKey, opts: RequestOptions): { method: string; url: string } {
    const space = key.indexOf(" ");
    const method = key.slice(0, space);
    let path = key.slice(space + 1);
    path = path.replace(/\{(\w+)\}/g, (_m, name: string) => {
      const v = opts.pathParams?.[name];
      if (v === undefined || v === "") throw new ApiError(0, `缺少路径参数 ${name}`);
      return encodeURIComponent(v);
    });
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(opts.query ?? {})) {
      if (v !== undefined && v !== null && v !== "") qs.append(k, String(v));
    }
    const q = qs.toString();
    return { method, url: `${baseUrl}${path}${q ? `?${q}` : ""}` };
  }

  async function request<T>(key: EndpointKey, opts: RequestOptions = {}): Promise<T> {
    const { method, url } = buildUrl(key, opts);
    const headers: Record<string, string> = { Accept: opts.accept ?? "application/json" };
    const init: RequestInit = { method, headers };
    if (opts.rawBody !== undefined) {
      init.body = opts.rawBody;
      if (opts.contentType) {
        headers["Content-Type"] = opts.contentType;
      }
    } else if (opts.body !== undefined) {
      init.body = JSON.stringify(opts.body);
      headers["Content-Type"] = "application/json";
    }
    let res: Response;
    try {
      res = await doFetch(url, init);
    } catch (e) {
      throw new ApiError(0, `无法连接本地服务：${e instanceof Error ? e.message : String(e)}`);
    }
    if (!res.ok) {
      let detail: unknown;
      try {
        const data = (await res.json()) as { detail?: unknown };
        detail = data?.detail;
      } catch {
        detail = undefined;
      }
      const msg = describeDetail(detail) ?? `HTTP ${res.status}`;
      throw new ApiError(res.status, msg, detail);
    }
    if (opts.responseType === "blob") return (await res.blob()) as T;
    if (opts.responseType === "arraybuffer") return (await res.arrayBuffer()) as T;
    return (await res.json()) as T;
  }

  return {
    /** Resolve a server-relative URL (e.g. `raw_pdf_url` or `crop_image_url`) against the configured base. */
    resolveUrl(path: string): string {
      return /^https?:\/\//.test(path) ? path : `${baseUrl}${path}`;
    },

    startBatchIngest(req: BatchIngestRequest): Promise<IngestJobStatus> {
      return request(ENDPOINTS.startBatchIngest, { body: req });
    },
    getIngestJob(jobId: string): Promise<IngestJobStatus> {
      return request(ENDPOINTS.getIngestJob, { pathParams: { job_id: jobId } });
    },
    pickHostPaths(req: HostPickPathsRequest = {}): Promise<HostPickPathsResponse> {
      return request(ENDPOINTS.pickHostPaths, { body: req });
    },
    listOcrQueue(onlyPending = true): Promise<OcrAnomalyItem[]> {
      return request(ENDPOINTS.listOcrQueue, { query: { only_pending: onlyPending } });
    },
    getReconstructPreview(alertId: string): Promise<ReconstructPreviewResponse> {
      return request(ENDPOINTS.getReconstructPreview, { pathParams: { alert_id: alertId } });
    },
    fetchOcrCropPng(alertId: string): Promise<Blob> {
      return request(ENDPOINTS.fetchOcrCropPng, {
        pathParams: { alert_id: alertId },
        accept: "image/png",
        responseType: "blob",
      });
    },
    resolveOcrAnomaly(alertId: string, action: "FIXED" | "IGNORED"): Promise<ResolveAlertResponse> {
      return request(ENDPOINTS.resolveOcrAnomaly, { pathParams: { alert_id: alertId }, query: { action } });
    },
    listDocs(enterpriseId?: string | null): Promise<DocumentListItem[]> {
      return request(ENDPOINTS.listDocs, { query: { enterprise_id: enterpriseId } });
    },
    patchDoc(docId: string, req: DocPatchRequest): Promise<DocumentListItem> {
      return request(ENDPOINTS.patchDoc, { pathParams: { doc_id: docId }, body: req });
    },
    deleteDoc(docId: string): Promise<DeleteDocResponse> {
      return request(ENDPOINTS.deleteDoc, { pathParams: { doc_id: docId } });
    },
    muteClause(clauseId: string, req: ClauseMuteRequest): Promise<ClauseMuteResponse> {
      return request(ENDPOINTS.muteClause, { pathParams: { clause_id: clauseId }, body: req });
    },
    lookupClause(key: { anchor_uri?: string | null; clause_id?: string | null }): Promise<ReaderLookupResponse> {
      if (!key.anchor_uri && !key.clause_id) {
        return Promise.reject(new ApiError(400, "anchor_uri 与 clause_id 至少提供一个"));
      }
      return request(ENDPOINTS.lookupClause, { query: { anchor_uri: key.anchor_uri, clause_id: key.clause_id } });
    },
    fetchRawPdf(docId: string): Promise<ArrayBuffer> {
      return request(ENDPOINTS.fetchRawPdf, {
        pathParams: { doc_id: docId },
        accept: "application/pdf",
        responseType: "arraybuffer",
      });
    },
    fetchReaderArtifact(artifactId: string): Promise<Blob> {
      return request(ENDPOINTS.fetchReaderArtifact, {
        pathParams: { artifact_id: artifactId },
        accept: "*/*",
        responseType: "blob",
      });
    },
    applyHotfix(req: HotfixRequest): Promise<HotfixResponse> {
      return request(ENDPOINTS.applyHotfix, { body: req });
    },
    listEnterprises(): Promise<EnterpriseRecord[]> {
      return request(ENDPOINTS.listEnterprises);
    },
    upsertEnterprise(req: EnterpriseUpsertRequest): Promise<EnterpriseRecord> {
      return request(ENDPOINTS.upsertEnterprise, { body: req });
    },
    activateEnterprise(enterpriseId: string): Promise<EnterpriseRecord> {
      return request(ENDPOINTS.activateEnterprise, { pathParams: { enterprise_id: enterpriseId } });
    },
    listNotes(enterpriseId?: string | null): Promise<NoteRecord[]> {
      return request(ENDPOINTS.listNotes, { query: { enterprise_id: enterpriseId } });
    },
    upsertNote(req: BookmarkNoteUpsertRequest): Promise<NoteRecord> {
      return request(ENDPOINTS.upsertNote, { body: req });
    },
    async exportBackup(scope: BackupExportScope, enterpriseId?: string | null): Promise<BackupFile> {
      const { method, url } = buildUrl(ENDPOINTS.exportBackup, {
        query: {
          scope,
          // PERSONAL_GENERAL_ONLY must never carry an enterprise id (no private data in the package).
          enterprise_id: scope === "WITH_ENTERPRISE_PRIVATE" ? enterpriseId : undefined,
        },
      });
      let res: Response;
      try {
        res = await doFetch(url, { method, headers: { Accept: "application/zip" } });
      } catch (e) {
        throw new ApiError(0, `无法连接本地服务：${e instanceof Error ? e.message : String(e)}`);
      }
      if (!res.ok) {
        let detail: unknown;
        try {
          detail = ((await res.json()) as { detail?: unknown }).detail;
        } catch {
          detail = undefined;
        }
        throw new ApiError(res.status, describeDetail(detail) ?? `HTTP ${res.status}`, detail);
      }
      const fallback =
        scope === "PERSONAL_GENERAL_ONLY" ? "compliancerag_personal_general.zip" : `compliancerag_full_${enterpriseId || "all"}.zip`;
      const filename = parseContentDispositionFilename(res.headers.get("Content-Disposition")) ?? fallback;
      return { filename, blob: await res.blob() };
    },
    restoreBackup(archive: Blob | ArrayBuffer | Uint8Array | FormData): Promise<BackupRestoreResponse> {
      if (archive instanceof FormData) {
        return request(ENDPOINTS.restoreBackup, { rawBody: archive });
      }
      const bodyBytes: BodyInit =
        archive instanceof Uint8Array
          ? new Blob([new Uint8Array(archive)], { type: "application/zip" })
          : (archive as BodyInit);
      return request(ENDPOINTS.restoreBackup, {
        rawBody: bodyBytes,
        contentType: "application/zip",
      });
    },
    getSandboxStatus(): Promise<SandboxStatusResponse> {
      return request(ENDPOINTS.getSandboxStatus);
    },
    purgeSandbox(): Promise<PurgeSandboxResponse> {
      return request(ENDPOINTS.purgeSandbox);
    },
  };
}

export type ApiClient = ReturnType<typeof createApiClient>;
