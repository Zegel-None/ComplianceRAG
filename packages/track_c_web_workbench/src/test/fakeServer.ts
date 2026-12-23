// In-memory replica of contracts/api/mock_server.py semantics, exposed as a `fetch` implementation.
// Used by component tests so UI flows run against the same state machine as the Python mock.
import type { EvidenceClauseHit, IngestJobStatus, OcrAnomalyItem } from "../api/types";

export const SAMPLE_URI =
  'omega://L2/GB500162014@2018#3.4.1?loc=pdf_bbox:{"bbox":[0.1,0.2,0.88,0.35],"page":41,"rot":0}';
export const SAMPLE_CLAUSE_ID = "doc_gb50016_2014::cl_3_4_1";

interface RecordedCall {
  method: string;
  path: string;
  query: URLSearchParams;
  body: unknown;
}

export function createFakeServer() {
  const jobs: Record<string, IngestJobStatus> = {
    "job-demo-10k": {
      job_id: "job-demo-10k",
      total_files: 12500,
      auto_passed_files: 12482,
      low_conf_warn_files: 16,
      failed_files: 2,
      peak_gpu_memory_mb: 4210.5,
      total_elapsed_ms: 184000,
      job_status: "COMPLETED",
    },
  };
  const anomalies: Record<string, OcrAnomalyItem> = {
    "alert-01": {
      alert_id: "alert-01",
      doc_id: "doc_gb50016_2014",
      doc_title: "建筑设计防火规范 GB 50016-2014(2018年版)",
      owner_clause_id: SAMPLE_CLAUSE_ID,
      page_no: 41,
      reason: "SUSPECTED_TEXT_MISCUT_AS_IMAGE",
      confidence_score: 0.34,
      severity_score: 0.88,
      diagnostic_detail: "第 41 页下部高密度墨迹连通域被误切为图片框，疑似漏识条文文字",
      bbox: [0.1, 0.55, 0.88, 0.72],
      raw_crop_image_rel_path: "alerts/alert-01_raw.png",
      review_status: "PENDING",
    },
  };
  const docs: Record<string, Record<string, unknown>> = {
    doc_gb50016_2014: {
      doc_id: "doc_gb50016_2014",
      norm_std_code: "GB500162014",
      std_code_raw: "GB 50016-2014",
      title: "建筑设计防火规范 GB 50016-2014(2018年版)",
      corpus_layer: "L2",
      doc_role: "EXTERNAL_NORM",
      genre_adapter: "NAT_STANDARD",
      enterprise_id: null,
      is_enabled: true,
    },
    doc_corp_hotwork: {
      doc_id: "doc_corp_hotwork",
      norm_std_code: "CORP_HOTWORK_2026",
      std_code_raw: "Q/ENT-A-EHS-01",
      title: "《A公司动火安全管理规定》",
      corpus_layer: "L4",
      doc_role: "CORP_ACTIVE_RULE",
      genre_adapter: "GENERIC_FALLBACK",
      enterprise_id: "ent-a",
      is_enabled: true,
    },
  };
  const removedDocs = new Set<string>();
  const hit: EvidenceClauseHit = {
    citation_index: 1,
    clause_id: SAMPLE_CLAUSE_ID,
    anchor_uri: SAMPLE_URI,
    doc_id: "doc_gb50016_2014",
    doc_title: "建筑设计防火规范 GB 50016-2014(2018年版)",
    norm_std_code: "GB500162014",
    std_code_raw: "GB 50016-2014",
    clause_path: "3.4.1",
    doc_role: "EXTERNAL_NORM",
    genre_adapter: "NAT_STANDARD",
    validity_status: "ACTIVE",
    deontic_level: 4,
    is_mandatory_bold: true,
    body_text: "3.4.1 甲类厂房与重要公共建筑的防火间距不应小于 50m，与明火或散发火花地点的防火间距不应小于 30m。",
    explanation_text: "【条文说明】本条规定了甲类厂房的防火间距强制性底线。",
    locator_type: "pdf_bbox",
    locator: { page: 41, bbox: [0.1, 0.2, 0.88, 0.35], rot: 0, coord_origin: "TOPLEFT" },
    normative_digest: "4f8c9b2e1a7d3056c2b1e9087a654321",
    verification_state: "AUTO_PARSED",
    reader_deeplink_url: "http://127.0.0.1:18765/workbench/reader?clause_id=doc_gb50016_2014%3A%3Acl_3_4_1",
  };
  const clauses: Record<string, EvidenceClauseHit> = { [hit.anchor_uri]: hit, [hit.clause_id]: hit };
  const enterprises: Record<string, Record<string, unknown>> = {
    "ent-a": {
      enterprise_id: "ent-a",
      enterprise_name: "某半导体制造（苏州）有限公司",
      region_code: "320571",
      industry_tag: "半导体制造",
      background_note: "",
      is_active: true,
    },
  };
  const notes: Record<string, Record<string, unknown>> = {};
  const calls: RecordedCall[] = [];
  let seq = 0;
  const nextId = (p: string) => `${p}-${(++seq).toString(16).padStart(6, "0")}`;

  const json = (data: unknown, status = 200) =>
    new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } });
  const err = (status: number, detail: unknown) => json({ detail }, status);

  async function handle(method: string, path: string, q: URLSearchParams, body: unknown): Promise<Response> {
    const seg = (re: RegExp): string | null => {
      const r = re.exec(path);
      return r ? decodeURIComponent(r[1] ?? "") : null;
    };
    const jobId = seg(/^\/api\/v1\/ingest\/jobs\/([^/]+)$/);
    const reconstructId = seg(/^\/api\/v1\/ocr-review\/([^/]+)\/reconstruct$/);
    const cropId = seg(/^\/api\/v1\/ocr-review\/([^/]+)\/crop\.png$/);
    const resolveId = seg(/^\/api\/v1\/ocr-review\/([^/]+)\/resolve$/);
    const docId = seg(/^\/api\/v1\/docs\/([^/]+)$/);
    const muteClauseId = seg(/^\/api\/v1\/clauses\/([^/]+)\/mute$/);
    const artifactId = seg(/^\/api\/v1\/reader\/artifacts\/([^/]+)$/);
    const activateId = seg(/^\/api\/v1\/enterprises\/([^/]+)\/activate$/);
    if (method === "POST" && path === "/api/v1/host/pick-paths") {
      return json({ supported: false, paths: [], reason: "FakeServer headless environment" });
    }
    if (method === "POST" && path === "/api/v1/ingest/batch") {
      const b = body as { folder_or_file_paths: string[]; doc_role?: string; enterprise_id?: string | null; replace_doc_id?: string | null };
      if (b.doc_role === "CORP_ACTIVE_RULE" && !b.enterprise_id) return err(400, "CORP_ACTIVE_RULE 必须指定归属 enterprise_id");
      if (b.replace_doc_id && b.folder_or_file_paths.length !== 1) return err(400, "replace_doc_id 非空时仅允许单文件入库");
      const job_id = nextId("job");
      const n = b.folder_or_file_paths.length;
      jobs[job_id] = { job_id, total_files: n, auto_passed_files: n, low_conf_warn_files: 0, failed_files: 0, job_status: "COMPLETED" };
      return json(jobs[job_id]);
    }
    if (method === "GET" && jobId !== null) {
      const j = jobs[jobId];
      return j ? json(j) : err(404, "job not found");
    }
    if (method === "GET" && path === "/api/v1/ocr-review/queue") {
      const only = q.get("only_pending") !== "false";
      return json(Object.values(anomalies).filter((a) => !only || a.review_status === "PENDING"));
    }
    if (method === "GET" && reconstructId !== null) {
      const a = anomalies[reconstructId];
      if (!a) return err(404, "alert_id not found");
      return json({
        item: a,
        raw_pdf_url: `/api/v1/reader/raw-pdf/${a.doc_id}`,
        crop_image_url: `/api/v1/ocr-review/${reconstructId}/crop.png`,
        reconstructed_image_url: null,
        overlays: [],
      });
    }
    if (method === "GET" && cropId !== null) {
      if (!anomalies[cropId]) return err(404, "alert_id not found");
      return new Response(new Uint8Array([0x89, 0x50, 0x4e, 0x47]), { status: 200, headers: { "Content-Type": "image/png" } });
    }
    if (method === "POST" && resolveId !== null) {
      const id = resolveId;
      const action = q.get("action");
      if (action !== "FIXED" && action !== "IGNORED") return err(422, [{ loc: ["query", "action"], msg: "Field required", type: "missing" }]);
      const a = anomalies[id];
      if (!a) return err(404, "alert_id not found");
      a.review_status = action;
      return json({ alert_id: id, review_status: action });
    }
    if (method === "GET" && path === "/api/v1/docs") {
      const ent = q.get("enterprise_id");
      return json(Object.values(docs).filter((d) => !ent || d.enterprise_id === null || d.enterprise_id === ent));
    }
    if (method === "PATCH" && docId !== null) {
      const d = docs[docId];
      if (!d) return err(404, "doc_id not found");
      const b = body as { is_enabled: boolean };
      d.is_enabled = b.is_enabled;
      return json(d);
    }
    if (method === "DELETE" && docId !== null) {
      const id = docId;
      if (!docs[id]) return err(404, "doc_id not found");
      delete docs[id];
      removedDocs.add(id);
      return json({ deleted: true, deleted_doc_id: id, tombstone_recorded: true });
    }
    if (method === "PATCH" && muteClauseId !== null) {
      const c = clauses[muteClauseId];
      if (!c) return err(404, "clause_id not found");
      const b = body as { is_muted: boolean };
      c.is_muted = b.is_muted;
      return json({ clause_id: c.clause_id, doc_id: c.doc_id, is_muted: b.is_muted });
    }
    if (method === "GET" && artifactId !== null) {
      return new Response(new Uint8Array([0x89, 0x50, 0x4e, 0x47]), { status: 200, headers: { "Content-Type": "image/png" } });
    }
    if (method === "GET" && path === "/api/v1/reader/clause") {
      const key = q.get("anchor_uri") || q.get("clause_id");
      if (!key) return err(400, "Either anchor_uri or clause_id is required");
      const c = clauses[key];
      if (!c) return err(404, "clause not found");
      if (removedDocs.has(c.doc_id)) return json({ status: "SOURCE_REMOVED_BY_USER", friendly_message: "该源文档已由用户移除。", clause: null, raw_pdf_url: null });
      return json({ status: "OK", friendly_message: "", clause: c, raw_pdf_url: `/api/v1/reader/raw-pdf/${c.doc_id}` });
    }
    if (method === "GET" && path.startsWith("/api/v1/reader/raw-pdf/")) {
      return new Response(new Uint8Array([0x25, 0x50, 0x44, 0x46]), { status: 200, headers: { "Content-Type": "application/pdf" } });
    }
    if (method === "POST" && path === "/api/v1/reader/hotfix") {
      const b = body as { anchor_uri: string; clause_id?: string | null; patched_text: string };
      const key = clauses[b.anchor_uri] ? b.anchor_uri : (b.clause_id ?? "");
      const c = clauses[key];
      if (!c) return err(404, "clause not found");
      c.body_text = b.patched_text;
      c.verification_state = "HUMAN_VERIFIED";
      return json({ status: "SYNCED", clause_id: c.clause_id, anchor_uri: c.anchor_uri });
    }
    if (method === "GET" && path === "/api/v1/enterprises") return json(Object.values(enterprises));
    if (method === "PUT" && path === "/api/v1/enterprises") {
      const b = body as Record<string, unknown>;
      const eid = (b.enterprise_id as string | null) || nextId("ent");
      const { enterprise_id: _drop, ...rest } = b;
      enterprises[eid] = { enterprise_id: eid, is_active: false, industry_tag: "", background_note: "", ...rest };
      return json(enterprises[eid]);
    }
    if (method === "POST" && activateId !== null) {
      const id = activateId;
      if (!enterprises[id]) return err(404, "enterprise not found");
      for (const [k, v] of Object.entries(enterprises)) v.is_active = k === id;
      return json(enterprises[id]);
    }
    if (method === "GET" && path === "/api/v1/notes") {
      const ent = q.get("enterprise_id");
      return json(Object.values(notes).filter((n) => n.scope_type === "PERSONAL_GENERAL" || n.enterprise_id === ent));
    }
    if (method === "PUT" && path === "/api/v1/notes") {
      const b = body as Record<string, unknown>;
      const scope = (b.scope_type as string) ?? "ENTERPRISE_PRIVATE";
      if (scope === "ENTERPRISE_PRIVATE" && !b.enterprise_id) return err(400, "企业私有笔记必须绑定 enterprise_id");
      const nid = (b.note_id as string | null) || nextId("note");
      const { note_id: _drop, ...rest } = b;
      notes[nid] = { note_id: nid, scope_type: scope, enterprise_id: null, todo_status: "NONE", bookmarked_uris: [], ...rest };
      return json(notes[nid]);
    }
    if (method === "POST" && path === "/api/v1/backup/export") {
      const scope = q.get("scope") ?? "PERSONAL_GENERAL_ONLY";
      const name = scope === "PERSONAL_GENERAL_ONLY" ? "rag8_personal_general.zip" : `rag8_full_${q.get("enterprise_id") || "all"}.zip`;
      return new Response(new Uint8Array([0x50, 0x4b, 0x03, 0x04]), {
        status: 200,
        headers: { "Content-Type": "application/zip", "Content-Disposition": `attachment; filename="${name}"` },
      });
    }
    if (method === "POST" && path === "/api/v1/backup/restore") {
      return json({ restored: true, enterprises: 0, notes: 1, override_ops: 0, replayed_clauses: 0 });
    }
    if (method === "GET" && path === "/api/v1/sandbox/status") {
      return json({ session_count: 0, doc_count: 0, slice_count: 0, nearest_expire_ts: null, ttl_seconds: 86400 });
    }
    if (method === "POST" && path === "/api/v1/sandbox/purge") return json({ purged: true, purged_docs: 0 });
    return err(404, "Not Found");
  }

  const fetchImpl = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const url = new URL(typeof input === "string" ? input : input instanceof URL ? input.href : input.url, "http://local.test");
    const method = (init?.method ?? "GET").toUpperCase();
    const body = typeof init?.body === "string" ? JSON.parse(init.body) : undefined;
    calls.push({ method, path: url.pathname, query: url.searchParams, body });
    return handle(method, url.pathname, url.searchParams, body);
  };

  return {
    fetch: fetchImpl as typeof fetch,
    calls,
    state: { jobs, anomalies, docs, removedDocs, clauses, enterprises, notes },
  };
}

export type FakeServer = ReturnType<typeof createFakeServer>;
