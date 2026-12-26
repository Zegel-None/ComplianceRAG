import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { createFakeServer } from "../../test/fakeServer";
import { renderWithServer } from "../../test/render";
import { DocsManager } from "./DocsManager";
import { IngestConsole, parsePathList } from "./IngestConsole";
import { IngestPanel } from "./IngestPanel";
import { OcrReviewBoard, sortBySeverity } from "./OcrReviewBoard";

vi.mock("../../components/PdfPageView", () => import("../../test/pdfStub"));

describe("IngestConsole (panel 1 batch ingest)", () => {
  it("dedupes and trims path lists", () => {
    expect(parsePathList(' "D:\\a" \nD:\\a\n\nD:\\b.pdf ')).toEqual(["D:\\a", "D:\\b.pdf"]);
  });

  it("blocks CORP_ACTIVE_RULE without enterprise_id before calling the API", async () => {
    const user = userEvent.setup();
    const { server } = renderWithServer(<IngestConsole />);
    await waitFor(() => expect(screen.getByRole("option", { name: /某半导体/ })).toBeInTheDocument());
    await user.type(screen.getByRole("textbox", { name: /绝对路径/ }), "D:\\corp\\rules");
    await user.selectOptions(screen.getByRole("combobox", { name: /文档角色/ }), "CORP_ACTIVE_RULE");
    await user.selectOptions(screen.getByRole("combobox", { name: /归属企业/ }), "");
    await user.click(screen.getByRole("button", { name: "开始批量入库" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("CORP_ACTIVE_RULE 必须指定归属 enterprise_id");
    expect(server.calls.some((c) => c.path === "/api/v1/ingest/batch")).toBe(false);
  });

  it("submits a contract-shaped BatchIngestRequest and shows the job counters", async () => {
    const user = userEvent.setup();
    const { server } = renderWithServer(<IngestConsole />);
    await waitFor(() => expect(screen.getByRole("option", { name: /某半导体/ })).toBeInTheDocument());
    await user.type(screen.getByRole("textbox", { name: /绝对路径/ }), "D:\\corp\\a.pdf{enter}D:\\corp\\b.docx");
    await user.selectOptions(screen.getByRole("combobox", { name: /文档角色/ }), "CORP_ACTIVE_RULE");
    await user.click(screen.getByRole("button", { name: "开始批量入库" }));
    const progress = await screen.findByTestId("job-progress");
    const call = server.calls.find((c) => c.path === "/api/v1/ingest/batch");
    expect(call?.body).toEqual({
      folder_or_file_paths: ["D:\\corp\\a.pdf", "D:\\corp\\b.docx"],
      doc_role: "CORP_ACTIVE_RULE",
      adapter_hint: "AUTO",
      authority_tier: "CORP_BINDING",
      enterprise_id: "ent-a",
      region_code: "CN",
      language_hint: "auto",
    });
    expect(within(progress).getByText("COMPLETED")).toBeInTheDocument();
    expect(within(progress).getByRole("progressbar")).toHaveAttribute("aria-valuenow", "100");
  });

  it("polls RUNNING jobs dynamically, updates telemetry, and triggers onJobFinished + auto-refreshes panel", async () => {
    const server = createFakeServer();
    let polls = 0;
    const base = server.fetch;
    server.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/ingest/batch")) {
        return new Response(
          JSON.stringify({
            job_id: "job-run",
            total_files: 4,
            auto_passed_files: 1,
            low_conf_warn_files: 0,
            failed_files: 0,
            peak_gpu_memory_mb: 1500,
            total_elapsed_ms: 400,
            job_status: "RUNNING",
          }),
          { headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/api/v1/ingest/jobs/job-run")) {
        polls += 1;
        const done = polls >= 2;
        if (done) {
          server.state.docs.doc_new_async = {
            doc_id: "doc_new_async",
            title: "异步新增合规标准",
            doc_role: "EXTERNAL_NORM",
            enterprise_id: null,
            is_enabled: true,
          };
        }
        return new Response(
          JSON.stringify({
            job_id: "job-run",
            total_files: 4,
            auto_passed_files: done ? 3 : 2,
            low_conf_warn_files: done ? 1 : 0,
            failed_files: 0,
            peak_gpu_memory_mb: done ? 3210.5 : 2200,
            total_elapsed_ms: done ? 2500 : 1200,
            job_status: done ? "COMPLETED" : "RUNNING",
          }),
          { headers: { "Content-Type": "application/json" } },
        );
      }
      return base(input, init);
    }) as typeof fetch;

    const user = userEvent.setup();
    renderWithServer(<IngestPanel />, { server });
    await screen.findByTestId("doc-row-doc_gb50016_2014");
    const docsCallsBefore = server.calls.filter((c) => c.path === "/api/v1/docs").length;
    const ocrCallsBefore = server.calls.filter((c) => c.path === "/api/v1/ocr-review/queue").length;

    await user.type(screen.getByRole("textbox", { name: /绝对路径/ }), "D:\\std");
    await user.click(screen.getByRole("button", { name: "开始批量入库" }));

    await waitFor(() => expect(screen.getByText("COMPLETED")).toBeInTheDocument(), { timeout: 5000 });
    expect(polls).toBe(2);
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "100");
    expect(screen.getByTestId("job-telemetry")).toHaveTextContent("3210.5 MB");
    expect(screen.getByTestId("job-telemetry")).toHaveTextContent("2.5 s");
    // DocsManager & OcrReviewBoard automatically refreshed when job finished
    expect(await screen.findByTestId("doc-row-doc_new_async")).toBeInTheDocument();
    expect(server.calls.filter((c) => c.path === "/api/v1/docs").length).toBeGreaterThan(docsCallsBefore);
    expect(server.calls.filter((c) => c.path === "/api/v1/ocr-review/queue").length).toBeGreaterThan(ocrCallsBefore);
  });

  it("clears polling timers cleanly on unmount", async () => {
    const server = createFakeServer();
    let polls = 0;
    const base = server.fetch;
    server.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/ingest/batch")) {
        return new Response(
          JSON.stringify({
            job_id: "job-unmount",
            total_files: 10,
            auto_passed_files: 1,
            low_conf_warn_files: 0,
            failed_files: 0,
            job_status: "RUNNING",
          }),
          { headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/api/v1/ingest/jobs/job-unmount")) {
        polls += 1;
        return new Response(
          JSON.stringify({
            job_id: "job-unmount",
            total_files: 10,
            auto_passed_files: 2,
            low_conf_warn_files: 0,
            failed_files: 0,
            job_status: "RUNNING",
          }),
          { headers: { "Content-Type": "application/json" } },
        );
      }
      return base(input, init);
    }) as typeof fetch;

    const user = userEvent.setup();
    const { unmount } = renderWithServer(<IngestConsole pollMs={30} />, { server });
    await user.type(screen.getByRole("textbox", { name: /绝对路径/ }), "D:\\std");
    await user.click(screen.getByRole("button", { name: "开始批量入库" }));
    await screen.findByText("RUNNING");
    unmount();
    await new Promise((r) => setTimeout(r, 90));
    expect(polls).toBe(0);
  });

  it("supports host pick-paths (supported=true appends paths, supported=false shows friendly hint)", async () => {
    const server = createFakeServer();
    const user = userEvent.setup();
    renderWithServer(<IngestConsole />, { server });

    // First: headless supported=false
    await user.click(screen.getByRole("button", { name: "浏览文件夹" }));
    expect(await screen.findByTestId("picker-unsupported")).toHaveTextContent("暂不支持本机弹窗选择路径");
    expect(server.calls.find((c) => c.path === "/api/v1/host/pick-paths")?.body).toEqual({ mode: "folder" });

    // Next: desktop supported=true appends deduped paths
    server.setHostPicker({ supported: true, paths: ["D:\\标准库\\GB50016.pdf", "D:\\标准库\\GBZ2.pdf"], reason: "" });
    await user.click(screen.getByRole("button", { name: "选择文件" }));
    await waitFor(() =>
      expect(screen.getByRole("textbox", { name: /绝对路径/ })).toHaveValue("D:\\标准库\\GB50016.pdf\nD:\\标准库\\GBZ2.pdf"),
    );
    expect(screen.queryByTestId("picker-unsupported")).not.toBeInTheDocument();
  });

  it("looks up an existing job and reports 404", async () => {
    const user = userEvent.setup();
    renderWithServer(<IngestConsole />);
    await user.type(screen.getByRole("textbox", { name: "任务 job_id" }), "job-demo-10k");
    await user.click(screen.getByRole("button", { name: "查询任务进度" }));
    expect(await screen.findByText("12,500")).toBeInTheDocument();
    await user.clear(screen.getByRole("textbox", { name: "任务 job_id" }));
    await user.type(screen.getByRole("textbox", { name: "任务 job_id" }), "nope");
    await user.click(screen.getByRole("button", { name: "查询任务进度" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("job not found");
  });
});

describe("OcrReviewBoard (quality_alerts 1:1 compare + crop.png + overlays)", () => {
  it("sorts by severity", () => {
    const mk = (id: string, s: number) => ({ alert_id: id, doc_id: "d", reason: "r", severity_score: s });
    expect(sortBySeverity([mk("a", 0.1), mk("b", 0.9), mk("c", 0.5)]).map((x) => x.alert_id)).toEqual(["b", "c", "a"]);
  });

  it("shows crop.png, overlays with confidence color scale, reconstructed image toggle, and resolves IGNORED", async () => {
    const server = createFakeServer();
    server.state.reconstructExtras["alert-01"] = {
      reconstructed_image_url: "/api/v1/reader/artifacts/art_reconstructed_p41",
      overlays: [
        { bbox: [0.1, 0.1, 0.8, 0.25], text: "高置信条文", confidence: 0.95, clause_path: "3.4.1" },
        { bbox: [0.1, 0.3, 0.8, 0.45], text: "中置信条文", confidence: 0.72, clause_path: "3.4.2" },
      ],
    };
    const user = userEvent.setup();
    renderWithServer(<OcrReviewBoard />, { server });
    await user.click(await screen.findByRole("button", { name: "抽检 alert-01" }));
    const compare = await screen.findByTestId("anomaly-compare");

    // Raw un-destamped crop.png loaded
    const cropPreview = await within(compare).findByTestId("ocr-crop-preview");
    expect(within(cropPreview).getByRole("img", { name: "未去章原图高清切片" })).toBeInTheDocument();

    const pdf = within(compare).getByTestId("pdf-page-view");
    await waitFor(() => expect(pdf).toHaveAttribute("data-loaded", "yes"));
    expect(pdf).toHaveAttribute("data-page", "41");
    expect(JSON.parse(pdf.getAttribute("data-highlights") ?? "[]")).toEqual([[0.1, 0.55, 0.88, 0.72]]);

    // Alert box + 2 overlay boxes with confidence color coding
    const recon = within(compare).getByTestId("ocr-reconstruct");
    expect(recon.children).toHaveLength(3);
    expect(within(recon).getByText("高置信条文")).toBeInTheDocument();
    expect(within(recon).getByText("95%")).toBeInTheDocument();
    expect(within(recon).getByText("72%")).toBeInTheDocument();

    // Toggle reconstructed full-page image
    await user.click(await within(compare).findByRole("button", { name: "回拼整页图" }));
    expect(await within(compare).findByTestId("ocr-reconstructed-image")).toBeInTheDocument();

    // Standalone IGNORED calls resolveOcrAnomaly
    await user.click(within(compare).getByRole("button", { name: /IGNORED/ }));
    expect(await within(compare).findByText(/已处置为 IGNORED/)).toBeInTheDocument();
    expect(server.state.anomalies["alert-01"]?.review_status).toBe("IGNORED");
    await waitFor(() => expect(screen.getByText("暂无待抽检异常页。")).toBeInTheDocument());
  });

  it("gracefully hides crop.png without error when backend returns 404", async () => {
    const server = createFakeServer();
    server.state.cropAvailable["alert-01"] = false;
    const user = userEvent.setup();
    renderWithServer(<OcrReviewBoard />, { server });
    await user.click(await screen.findByRole("button", { name: "抽检 alert-01" }));
    const compare = await screen.findByTestId("anomaly-compare");
    await waitFor(() => expect(server.calls.some((c) => c.path === "/api/v1/ocr-review/alert-01/crop.png")).toBe(true));
    expect(within(compare).queryByTestId("ocr-crop-preview")).not.toBeInTheDocument();
    expect(within(compare).queryByRole("alert")).not.toBeInTheDocument();
  });

  it("submits hotfix WITHOUT redundant resolveOcrAnomaly call and refreshes queue", async () => {
    const user = userEvent.setup();
    const { server } = renderWithServer(<OcrReviewBoard />);
    await user.click(await screen.findByRole("button", { name: "抽检 alert-01" }));
    const compare = await screen.findByTestId("anomaly-compare");
    const box = within(compare).getByRole("textbox", { name: "修正后的正文" });
    await user.clear(box);
    await user.type(box, "补录的条文文字");
    await user.click(within(compare).getByRole("button", { name: "热修并标记 FIXED" }));
    expect(await within(compare).findByText(/已自动标记为 FIXED/)).toBeInTheDocument();

    const hotfix = server.calls.find((c) => c.path === "/api/v1/reader/hotfix");
    expect(hotfix?.body).toMatchObject({
      clause_id: "doc_gb50016_2014::cl_3_4_1",
      op_type: "IMAGE_TO_TEXT",
      patched_text: "补录的条文文字",
      crop_bbox: [0.1, 0.55, 0.88, 0.72],
    });
    // Must NOT redundantly call /ocr-review/{id}/resolve after /reader/hotfix
    expect(server.calls.some((c) => c.path.endsWith("/resolve"))).toBe(false);
    expect(server.state.anomalies["alert-01"]?.review_status).toBe("FIXED");
    await waitFor(() => expect(screen.getByText("暂无待抽检异常页。")).toBeInTheDocument());
  });
});

describe("DocsManager (enable/disable, replace_doc_id, delete)", () => {
  it("filters by role/keyword and soft-deletes with confirmation (tombstone)", async () => {
    const user = userEvent.setup();
    const { server } = renderWithServer(<DocsManager />);
    expect(await screen.findByTestId("doc-row-doc_corp_hotwork")).toBeInTheDocument();
    await user.selectOptions(screen.getByRole("combobox", { name: "按文档角色筛选" }), "EXTERNAL_NORM");
    expect(screen.queryByTestId("doc-row-doc_corp_hotwork")).not.toBeInTheDocument();
    await user.selectOptions(screen.getByRole("combobox", { name: "按文档角色筛选" }), "");
    await user.type(screen.getByRole("textbox", { name: "关键词" }), "Q/ENT");
    expect(screen.queryByTestId("doc-row-doc_gb50016_2014")).not.toBeInTheDocument();
    await user.clear(screen.getByRole("textbox", { name: "关键词" }));

    await user.click(screen.getByRole("button", { name: "删除 doc_gb50016_2014" }));
    expect(server.calls.some((c) => c.method === "DELETE")).toBe(false);
    await user.click(screen.getByRole("button", { name: "确认删除" }));
    expect(await screen.findByText(/写入墓碑记录/)).toBeInTheDocument();
    expect(server.state.removedDocs.has("doc_gb50016_2014")).toBe(true);
    await waitFor(() => expect(screen.queryByTestId("doc-row-doc_gb50016_2014")).not.toBeInTheDocument());
  });

  it("toggles document is_enabled via PATCH /api/v1/docs/{doc_id} and filters by enterprise", async () => {
    const user = userEvent.setup();
    const { server } = renderWithServer(<DocsManager />);
    const row = await screen.findByTestId("doc-row-doc_corp_hotwork");
    expect(within(row).getByText("启用中")).toBeInTheDocument();

    await user.click(within(row).getByRole("button", { name: "停用 doc_corp_hotwork" }));
    await waitFor(() => expect(within(row).getByText("已停用")).toBeInTheDocument());
    expect(server.calls.find((c) => c.method === "PATCH" && c.path === "/api/v1/docs/doc_corp_hotwork")?.body).toEqual({
      is_enabled: false,
    });

    await user.click(within(row).getByRole("button", { name: "启用 doc_corp_hotwork" }));
    await waitFor(() => expect(within(row).getByText("启用中")).toBeInTheDocument());

    await waitFor(() => expect(screen.getByRole("option", { name: /通用 \+ 某半导体/ })).toBeInTheDocument());
    await user.selectOptions(screen.getByRole("combobox", { name: "按企业筛选" }), "ent-a");
    await waitFor(() =>
      expect(server.calls.some((c) => c.path === "/api/v1/docs" && c.query.get("enterprise_id") === "ent-a")).toBe(true),
    );
  });

  it("replaces an existing document with a new version inheriting role/enterprise and notifies SUPERSEDED", async () => {
    const user = userEvent.setup();
    const { server } = renderWithServer(<DocsManager />);
    await screen.findByTestId("doc-row-doc_corp_hotwork");

    await user.click(screen.getByRole("button", { name: "上传新版替换 doc_corp_hotwork" }));
    const replaceForm = screen.getByTestId("replace-doc-form");
    await user.type(within(replaceForm).getByRole("textbox", { name: "新版文件路径" }), "D:\\企业制度\\动火管理规定_2027版.pdf");
    await user.click(within(replaceForm).getByRole("button", { name: "确认替换入库" }));

    expect(await screen.findByText(/旧版条款已转为 SUPERSEDED/)).toBeInTheDocument();
    const call = server.calls.find((c) => c.path === "/api/v1/ingest/batch");
    expect(call?.body).toMatchObject({
      folder_or_file_paths: ["D:\\企业制度\\动火管理规定_2027版.pdf"],
      doc_role: "CORP_ACTIVE_RULE",
      enterprise_id: "ent-a",
      replace_doc_id: "doc_corp_hotwork",
    });
  });

  it("switches IngestPanel between 2-column DocsManager and inline OCR Review sub-view, and collapses IngestConsole", async () => {
    const user = userEvent.setup();
    renderWithServer(<IngestPanel />);
    expect(await screen.findByTestId("docs-filter-rail")).toBeInTheDocument();
    expect(await screen.findByTestId("doc-row-doc_gb50016_2014")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByTestId("ocr-pending-badge")).toHaveTextContent("1"));

    // Collapse & re-expand batch ingest card
    await user.click(screen.getByTestId("toggle-ingest-collapse"));
    expect(screen.queryByRole("form", { name: "批量入库表单" })).not.toBeInTheDocument();
    await user.click(screen.getByTestId("toggle-ingest-collapse"));
    expect(screen.getByRole("form", { name: "批量入库表单" })).toBeInTheDocument();

    // Switch to OCR Review sub-view and return via breadcrumb
    await user.click(screen.getByTestId("toggle-ocr-subview"));
    expect(await screen.findByRole("button", { name: "抽检 alert-01" })).toBeInTheDocument();
    await user.click(screen.getByTestId("ocr-back-to-docs"));
    expect(await screen.findByTestId("docs-filter-rail")).toBeInTheDocument();
  });

  it("opens 1:1 OcrTwinPageCompare from DocsManager (including 0-alert docs), toggles semantic layers, renders diff-match-patch & KaTeX, and jumps doubts with J/K", async () => {
    const user = userEvent.setup();
    const { server } = renderWithServer(<IngestPanel />);
    expect(await screen.findByTestId("doc-row-doc_corp_hotwork")).toBeInTheDocument();

    // 1) Open Twin Compare on 0-alert clean document directly from DocsManager
    await user.click(screen.getByRole("button", { name: "双栏核对 doc_corp_hotwork" }));
    const twin = await screen.findByTestId("ocr-twin-compare");
    await waitFor(() => expect(within(twin).getByTestId("twin-qa-stats")).toHaveTextContent("待拍板存疑 0"));
    expect(within(twin).getByTestId("twin-a4-fallback")).toBeInTheDocument();

    // 2) Switch document in toolbar to GB 50016-2014 (which has vector reconstructed_pdf + semantic palette + doubts)
    await user.selectOptions(within(twin).getByRole("combobox", { name: "切换核对文档" }), "doc_gb50016_2014");
    await waitFor(() => expect(within(twin).getByTestId("twin-qa-stats")).toHaveTextContent("待拍板存疑 2"));
    expect(within(twin).getByTestId("twin-box-H1_CHAPTER")).toBeInTheDocument();
    expect(within(twin).getByTestId("twin-box-PROVISO_NOTE")).toBeInTheDocument();
    expect(within(twin).getByTestId("twin-box-BODY_CLAUSE")).toHaveAttribute("data-qa-state", "DOUBT_PENDING");

    // 3) Layer mode switcher: '仅结构骨架' hides clean PROVISO_NOTE; '纯排版' hides clean H1_CHAPTER while keeping DOUBT_PENDING
    const layerBar = within(twin).getByTestId("twin-layer-mode");
    await user.click(within(layerBar).getByRole("button", { name: "仅结构骨架" }));
    expect(within(twin).queryByTestId("twin-box-PROVISO_NOTE")).not.toBeInTheDocument();
    expect(within(twin).getByTestId("twin-box-H1_CHAPTER")).toBeInTheDocument();

    await user.click(within(layerBar).getByRole("button", { name: "纯排版" }));
    expect(within(twin).queryByTestId("twin-box-H1_CHAPTER")).not.toBeInTheDocument();
    expect(within(twin).getByTestId("twin-box-BODY_CLAUSE")).toBeInTheDocument();
    await user.click(within(layerBar).getByRole("button", { name: "全部色块" }));

    // 4) Candidate diff-match-patch 1-click fill on auto-selected DOUBT_PENDING box
    const inspector = within(twin).getByTestId("ocr-hotfix-inspector");
    expect(within(inspector).getByTestId("ocr-candidate-diff")).toBeInTheDocument();
    await user.click(within(inspector).getByTestId("apply-candidate-rapid_ocr"));
    expect(within(inspector).getByRole("textbox", { name: "双栏热修正文" })).toHaveValue("最高容许浓度 ≤ 1.5 mg/m³");

    // 5) Click FORMULA_EXPR box -> renders offline KaTeX live preview
    await user.click(within(twin).getByTestId("twin-box-FORMULA_EXPR"));
    expect(await within(twin).findByTestId("katex-formula-preview")).toBeInTheDocument();

    // 6) Keyboard 'j' jumps across pages to the next DOUBT_PENDING box (P1 -> P41 -> P1)
    await user.keyboard("j");
    await user.keyboard("j");
    await waitFor(() => expect(within(twin).getByRole("combobox", { name: "跳转页码" })).toHaveValue("41"));
    await user.keyboard("k");
    await waitFor(() => expect(within(twin).getByRole("combobox", { name: "跳转页码" })).toHaveValue("1"));

    // 7) Commit hotfix updates manifest state to HUMAN_VERIFIED
    await user.click(within(twin).getByTestId("apply-candidate-rapid_ocr"));
    await user.click(within(twin).getByRole("button", { name: "热修入库" }));
    await waitFor(() =>
      expect(server.calls.some((c) => c.path === "/api/v1/reader/hotfix")).toBe(true),
    );
  });
});
