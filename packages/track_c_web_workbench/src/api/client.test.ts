import spec from "@contracts/openapi.json";
import { describe, expect, expectTypeOf, it } from "vitest";
import { ApiError, createApiClient, ENDPOINTS, type EndpointKey, parseContentDispositionFilename } from "./client";
import type { ComplianceRagApiEndpoints } from "./types";

interface Call {
  url: string;
  method: string;
  body: unknown;
  headers: Record<string, string>;
}

function recorder(response: () => Response = () => new Response("{}", { status: 200 })) {
  const calls: Call[] = [];
  const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit) => {
    let parsedBody: unknown;
    if (typeof init?.body === "string") {
      parsedBody = JSON.parse(init.body);
    } else if (init?.body !== undefined) {
      parsedBody = init.body;
    }
    calls.push({
      url: String(input),
      method: init?.method ?? "GET",
      body: parsedBody,
      headers: (init?.headers ?? {}) as Record<string, string>,
    });
    return response();
  }) as typeof fetch;
  return { calls, fetchImpl };
}

describe("contract binding", () => {
  it("covers every ComplianceRagApiEndpoints key at the type level", () => {
    expectTypeOf<Exclude<keyof ComplianceRagApiEndpoints, EndpointKey>>().toEqualTypeOf<never>();
    expectTypeOf<Exclude<EndpointKey, keyof ComplianceRagApiEndpoints>>().toEqualTypeOf<never>();
  });

  it("matches every operation in contracts/ts/openapi.json exactly", () => {
    const ops = Object.entries((spec as { paths: Record<string, Record<string, unknown>> }).paths).flatMap(([p, methods]) => Object.keys(methods).map((m) => `${m.toUpperCase()} ${p}`));
    expect(new Set(Object.values(ENDPOINTS))).toEqual(new Set(ops));
    expect(ops).toHaveLength(24);
  });
});

describe("api client requests", () => {
  const cases: Array<{ name: string; run: (c: ReturnType<typeof createApiClient>) => Promise<unknown>; expect: Partial<Call> }> = [
    {
      name: "startBatchIngest",
      run: (c) => c.startBatchIngest({ folder_or_file_paths: ["D:\\a"], doc_role: "CORP_ACTIVE_RULE", enterprise_id: "ent-a" }),
      expect: {
        method: "POST",
        url: "http://h:1/api/v1/ingest/batch",
        body: { folder_or_file_paths: ["D:\\a"], doc_role: "CORP_ACTIVE_RULE", enterprise_id: "ent-a" },
      },
    },
    { name: "getIngestJob", run: (c) => c.getIngestJob("job 1"), expect: { method: "GET", url: "http://h:1/api/v1/ingest/jobs/job%201" } },
    { name: "listOcrQueue", run: (c) => c.listOcrQueue(false), expect: { method: "GET", url: "http://h:1/api/v1/ocr-review/queue?only_pending=false" } },
    {
      name: "getReconstructPreview",
      run: (c) => c.getReconstructPreview("alert-01"),
      expect: { method: "GET", url: "http://h:1/api/v1/ocr-review/alert-01/reconstruct" },
    },
    {
      name: "resolveOcrAnomaly",
      run: (c) => c.resolveOcrAnomaly("alert-01", "IGNORED"),
      expect: { method: "POST", url: "http://h:1/api/v1/ocr-review/alert-01/resolve?action=IGNORED", body: undefined },
    },
    { name: "listDocs (all)", run: (c) => c.listDocs(null), expect: { method: "GET", url: "http://h:1/api/v1/docs" } },
    { name: "listDocs (ent)", run: (c) => c.listDocs("ent-a"), expect: { method: "GET", url: "http://h:1/api/v1/docs?enterprise_id=ent-a" } },
    { name: "deleteDoc", run: (c) => c.deleteDoc("doc_x"), expect: { method: "DELETE", url: "http://h:1/api/v1/docs/doc_x" } },
    {
      name: "lookupClause by clause_id",
      run: (c) => c.lookupClause({ clause_id: "doc::cl_1" }),
      expect: { method: "GET", url: "http://h:1/api/v1/reader/clause?clause_id=doc%3A%3Acl_1" },
    },
    {
      name: "lookupClause by anchor_uri",
      run: (c) => c.lookupClause({ anchor_uri: "omega://L2/X#1" }),
      expect: { method: "GET", url: "http://h:1/api/v1/reader/clause?anchor_uri=omega%3A%2F%2FL2%2FX%231" },
    },
    { name: "fetchRawPdf", run: (c) => c.fetchRawPdf("doc_x"), expect: { method: "GET", url: "http://h:1/api/v1/reader/raw-pdf/doc_x" } },
    {
      name: "applyHotfix",
      run: (c) => c.applyHotfix({ anchor_uri: "omega://a", patched_text: "t", op_type: "IMAGE_TO_TEXT", crop_bbox: [0, 0, 1, 1] }),
      expect: {
        method: "POST",
        url: "http://h:1/api/v1/reader/hotfix",
        body: { anchor_uri: "omega://a", patched_text: "t", op_type: "IMAGE_TO_TEXT", crop_bbox: [0, 0, 1, 1] },
      },
    },
    { name: "listEnterprises", run: (c) => c.listEnterprises(), expect: { method: "GET", url: "http://h:1/api/v1/enterprises" } },
    {
      name: "upsertEnterprise",
      run: (c) => c.upsertEnterprise({ enterprise_name: "B", region_code: "320500" }),
      expect: { method: "PUT", url: "http://h:1/api/v1/enterprises", body: { enterprise_name: "B", region_code: "320500" } },
    },
    {
      name: "activateEnterprise",
      run: (c) => c.activateEnterprise("ent-b"),
      expect: { method: "POST", url: "http://h:1/api/v1/enterprises/ent-b/activate" },
    },
    { name: "listNotes", run: (c) => c.listNotes("ent-a"), expect: { method: "GET", url: "http://h:1/api/v1/notes?enterprise_id=ent-a" } },
    {
      name: "upsertNote",
      run: (c) => c.upsertNote({ note_content: "n", scope_type: "PERSONAL_GENERAL" }),
      expect: { method: "PUT", url: "http://h:1/api/v1/notes", body: { note_content: "n", scope_type: "PERSONAL_GENERAL" } },
    },
    {
      name: "exportBackup personal strips enterprise_id",
      run: (c) => c.exportBackup("PERSONAL_GENERAL_ONLY", "ent-a"),
      expect: { method: "POST", url: "http://h:1/api/v1/backup/export?scope=PERSONAL_GENERAL_ONLY" },
    },
    {
      name: "exportBackup full with enterprise",
      run: (c) => c.exportBackup("WITH_ENTERPRISE_PRIVATE", "ent-a"),
      expect: { method: "POST", url: "http://h:1/api/v1/backup/export?scope=WITH_ENTERPRISE_PRIVATE&enterprise_id=ent-a" },
    },
    {
      name: "pickHostPaths",
      run: (c) => c.pickHostPaths({ mode: "folder" }),
      expect: { method: "POST", url: "http://h:1/api/v1/host/pick-paths", body: { mode: "folder" } },
    },
    {
      name: "fetchOcrCropPng",
      run: (c) => c.fetchOcrCropPng("alert-01"),
      expect: { method: "GET", url: "http://h:1/api/v1/ocr-review/alert-01/crop.png" },
    },
    {
      name: "patchDoc",
      run: (c) => c.patchDoc("doc_x", { is_enabled: false }),
      expect: { method: "PATCH", url: "http://h:1/api/v1/docs/doc_x", body: { is_enabled: false } },
    },
    {
      name: "muteClause",
      run: (c) => c.muteClause("doc_x::cl_1", { is_muted: true }),
      expect: { method: "PATCH", url: "http://h:1/api/v1/clauses/doc_x%3A%3Acl_1/mute", body: { is_muted: true } },
    },
    {
      name: "fetchReaderArtifact",
      run: (c) => c.fetchReaderArtifact("doc_x::fig_0"),
      expect: { method: "GET", url: "http://h:1/api/v1/reader/artifacts/doc_x%3A%3Afig_0" },
    },
    {
      name: "getSandboxStatus",
      run: (c) => c.getSandboxStatus(),
      expect: { method: "GET", url: "http://h:1/api/v1/sandbox/status" },
    },
    { name: "purgeSandbox", run: (c) => c.purgeSandbox(), expect: { method: "POST", url: "http://h:1/api/v1/sandbox/purge" } },
  ];

  for (const tc of cases) {
    it(tc.name, async () => {
      const r = recorder();
      await tc.run(createApiClient({ baseUrl: "http://h:1/", fetchImpl: r.fetchImpl }));
      expect(r.calls).toHaveLength(1);
      expect(r.calls[0]).toMatchObject(tc.expect);
      if (tc.expect.body !== undefined) expect(r.calls[0]?.headers["Content-Type"]).toBe("application/json");
    });
  }

  it("uses same-origin relative URLs when baseUrl is empty", async () => {
    const r = recorder(() => new Response("[]"));
    await createApiClient({ fetchImpl: r.fetchImpl }).listEnterprises();
    expect(r.calls[0]?.url).toBe("/api/v1/enterprises");
  });

  it("posts binary application/zip and FormData to /api/v1/backup/restore", async () => {
    const r = recorder(() => new Response(JSON.stringify({ restored: true, enterprises: 0, notes: 1, override_ops: 1, replayed_clauses: 1 })));
    const client = createApiClient({ baseUrl: "http://h:1", fetchImpl: r.fetchImpl });
    const res1 = await client.restoreBackup(new Uint8Array([0x50, 0x4b, 0x03, 0x04]));
    expect(res1.restored).toBe(true);
    expect(r.calls[0]?.url).toBe("http://h:1/api/v1/backup/restore");
    expect(r.calls[0]?.headers["Content-Type"]).toBe("application/zip");

    const fd = new FormData();
    fd.append("file", new Blob([new Uint8Array([0x50, 0x4b])], { type: "application/zip" }), "backup.zip");
    await client.restoreBackup(fd);
    expect(r.calls[1]?.url).toBe("http://h:1/api/v1/backup/restore");
    expect(r.calls[1]?.headers["Content-Type"]).toBeUndefined();
  });
});

describe("api client error handling", () => {
  it("surfaces FastAPI string detail with status", async () => {
    const r = recorder(() => new Response(JSON.stringify({ detail: "CORP_ACTIVE_RULE 必须指定归属 enterprise_id" }), { status: 400 }));
    const c = createApiClient({ fetchImpl: r.fetchImpl });
    const e = await c.startBatchIngest({ folder_or_file_paths: ["x"], doc_role: "CORP_ACTIVE_RULE" }).catch((x) => x);
    expect(e).toBeInstanceOf(ApiError);
    expect(e.status).toBe(400);
    expect(e.message).toContain("enterprise_id");
  });

  it("flattens HTTPValidationError detail arrays", async () => {
    const detail = [{ loc: ["query", "action"], msg: "Field required", type: "missing" }];
    const r = recorder(() => new Response(JSON.stringify({ detail }), { status: 422 }));
    const e = await createApiClient({ fetchImpl: r.fetchImpl })
      .resolveOcrAnomaly("a", "FIXED")
      .catch((x) => x);
    expect(e.status).toBe(422);
    expect(e.message).toBe("query.action: Field required");
    expect(e.detail).toEqual(detail);
  });

  it("falls back to HTTP status for non-JSON errors", async () => {
    const r = recorder(() => new Response("boom", { status: 500 }));
    const e = await createApiClient({ fetchImpl: r.fetchImpl })
      .purgeSandbox()
      .catch((x) => x);
    expect(e.message).toBe("HTTP 500");
  });

  it("wraps network failures as status 0", async () => {
    const c = createApiClient({
      fetchImpl: (async () => {
        throw new TypeError("Failed to fetch");
      }) as typeof fetch,
    });
    const e = await c.listDocs().catch((x) => x);
    expect(e).toBeInstanceOf(ApiError);
    expect(e.status).toBe(0);
  });

  it("rejects reader lookup without anchor_uri/clause_id before any request", async () => {
    const r = recorder();
    const e = await createApiClient({ fetchImpl: r.fetchImpl })
      .lookupClause({})
      .catch((x) => x);
    expect(e.status).toBe(400);
    expect(r.calls).toHaveLength(0);
  });

  it("returns backup filename from Content-Disposition", async () => {
    const r = recorder(
      () =>
        new Response(new Uint8Array([0x50, 0x4b]), {
          headers: { "Content-Disposition": 'attachment; filename="compliancerag_full_ent-a.zip"' },
        }),
    );
    const f = await createApiClient({ fetchImpl: r.fetchImpl }).exportBackup("WITH_ENTERPRISE_PRIVATE", "ent-a");
    expect(f.filename).toBe("compliancerag_full_ent-a.zip");
    expect(f.blob.size).toBe(2);
  });

  it("parses RFC 5987 filenames", () => {
    expect(parseContentDispositionFilename("attachment; filename*=UTF-8''%E5%A4%87%E4%BB%BD.zip")).toBe("备份.zip");
    expect(parseContentDispositionFilename(null)).toBeNull();
  });
});
