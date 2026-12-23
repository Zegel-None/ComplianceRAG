// @vitest-environment node
// Live contract smoke against the real Python mock (contracts/api/mock_server.py).
// Skipped unless COMPLIANCE_RAG_LIVE_BASE is set, e.g.:
//   (repo root) python -m uvicorn contracts.api.mock_server:app --host 127.0.0.1 --port 18799
//   (package)   $env:COMPLIANCE_RAG_LIVE_BASE="http://127.0.0.1:18799"; npx vitest run src/api/live.contract.test.ts
import { describe, expect, it } from "vitest";
import { ApiError, createApiClient } from "./client";

const base = process.env.COMPLIANCE_RAG_LIVE_BASE;

describe.skipIf(!base)("live mock_server contract smoke (all 24 routes)", () => {
  const api = createApiClient({ baseUrl: base ?? "" });
  const clauseId = "doc_gb50016_2014::cl_3_4_1";

  it("ingest: CORP_ACTIVE_RULE guard, job creation and lookup", async () => {
    const guard = await api.startBatchIngest({ folder_or_file_paths: ["D:\\x"], doc_role: "CORP_ACTIVE_RULE" }).catch((e) => e);
    expect(guard).toBeInstanceOf(ApiError);
    expect(guard.status).toBe(400);
    const job = await api.startBatchIngest({ folder_or_file_paths: ["D:\\a", "D:\\b"], doc_role: "CORP_ACTIVE_RULE", enterprise_id: "ent-a" });
    expect(job).toMatchObject({ total_files: 2, job_status: "COMPLETED" });
    expect((await api.getIngestJob(job.job_id)).job_id).toBe(job.job_id);
    expect((await api.getIngestJob("job-demo-10k")).total_files).toBe(12500);
  });

  it("ocr review: queue, reconstruct, resolve", async () => {
    const queue = await api.listOcrQueue(true);
    expect(queue.map((q) => q.alert_id)).toContain("alert-01");
    const preview = await api.getReconstructPreview("alert-01");
    expect(preview.item.alert_id).toBe("alert-01");
    expect(preview.raw_pdf_url).toBe("/api/v1/reader/raw-pdf/doc_gb50016_2014");
    expect(await api.resolveOcrAnomaly("alert-01", "IGNORED")).toEqual({ alert_id: "alert-01", review_status: "IGNORED" });
    expect((await api.listOcrQueue(true)).some((q) => q.alert_id === "alert-01")).toBe(false);
    expect((await api.listOcrQueue(false)).some((q) => q.alert_id === "alert-01")).toBe(true);
  });

  it("reader: lookup, raw pdf, hotfix", async () => {
    const r = await api.lookupClause({ clause_id: clauseId });
    expect(r.status).toBe("OK");
    expect(r.clause?.locator).toMatchObject({ page: 41 });
    const pdf = await api.fetchRawPdf("doc_gb50016_2014");
    expect(new TextDecoder().decode(pdf.slice(0, 5))).toBe("%PDF-");
    const anchor = r.clause?.anchor_uri ?? "";
    expect((await api.lookupClause({ anchor_uri: anchor })).clause?.clause_id).toBe(clauseId);
    const fix = await api.applyHotfix({ clause_id: clauseId, anchor_uri: anchor, op_type: "TEXT_FIX", patched_text: "热修后正文" });
    expect(fix.status).toBe("SYNCED");
    const after = await api.lookupClause({ clause_id: clauseId });
    expect(after.clause?.body_text).toBe("热修后正文");
    expect(after.clause?.verification_state).toBe("HUMAN_VERIFIED");
  });

  it("enterprises + notes", async () => {
    expect((await api.listEnterprises()).find((e) => e.is_active)?.enterprise_id).toBe("ent-a");
    const b = await api.upsertEnterprise({ enterprise_name: "B 化工", region_code: "320500", industry_tag: "化工" });
    expect(b.is_active).toBe(false);
    expect((await api.activateEnterprise(b.enterprise_id)).is_active).toBe(true);
    await api.activateEnterprise("ent-a");
    const bad = await api.upsertNote({ note_content: "x", scope_type: "ENTERPRISE_PRIVATE" }).catch((e) => e);
    expect(bad.status).toBe(400);
    const n = await api.upsertNote({ note_content: "私有", scope_type: "ENTERPRISE_PRIVATE", enterprise_id: "ent-a", bookmarked_uris: [clauseId] });
    await api.upsertNote({ note_content: "通用", scope_type: "PERSONAL_GENERAL" });
    const listA = await api.listNotes("ent-a");
    expect(listA.map((x) => x.note_content).sort()).toEqual(["私有", "通用"]);
    expect((await api.listNotes(b.enterprise_id)).map((x) => x.note_content)).toEqual(["通用"]);
    expect(n.note_id).toMatch(/^note-/);
  });

  it("backup export/restore distinguishes scopes; sandbox status & purge; host picker", async () => {
    const personal = await api.exportBackup("PERSONAL_GENERAL_ONLY", "ent-a");
    expect(personal.filename).toBe("compliancerag_personal_general.zip");
    const restored = await api.restoreBackup(personal.blob);
    expect(restored.restored).toBe(true);
    const full = await api.exportBackup("WITH_ENTERPRISE_PRIVATE", "ent-a");
    expect(full.filename).toBe("compliancerag_full_ent-a.zip");
    expect(full.blob.size).toBeGreaterThan(0);
    const st = await api.getSandboxStatus();
    expect(st.ttl_seconds).toBeGreaterThan(0);
    expect(await api.purgeSandbox()).toMatchObject({ purged: true });
    const pick = await api.pickHostPaths({ mode: "folder" });
    expect(pick.supported).toBe(false);
  });

  it("docs: filter, patch enable, mute clause, crop/artifact, delete -> SOURCE_REMOVED_BY_USER", async () => {
    expect((await api.listDocs(null)).length).toBe(2);
    expect((await api.listDocs("ent-x")).map((d) => d.doc_id)).toEqual(["doc_gb50016_2014"]);
    const patched = await api.patchDoc("doc_gb50016_2014", { is_enabled: false });
    expect(patched.is_enabled).toBe(false);
    expect((await api.muteClause(clauseId, { is_muted: true })).is_muted).toBe(true);
    expect((await api.fetchOcrCropPng("alert-01")).size).toBeGreaterThan(0);
    expect((await api.fetchReaderArtifact("doc_gb50016_2014::cl_3_4_1::fig_0")).size).toBeGreaterThan(0);
    expect(await api.deleteDoc("doc_gb50016_2014")).toMatchObject({ deleted_doc_id: "doc_gb50016_2014", deleted: true });
    const removed = await api.lookupClause({ clause_id: clauseId });
    expect(removed.status).toBe("SOURCE_REMOVED_BY_USER");
    expect(removed.friendly_message).toBe("该源文档已由用户移除。");
    const missing = await api.deleteDoc("doc_gb50016_2014").catch((e) => e);
    expect(missing.status).toBe(404);
  });
});
