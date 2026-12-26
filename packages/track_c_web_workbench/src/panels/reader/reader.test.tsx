import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { createFakeServer, SAMPLE_CLAUSE_ID, SAMPLE_URI } from "../../test/fakeServer";
import { renderWithServer } from "../../test/render";
import { clampZoomPercent, computeFitZoomPercent, zoomPercentToPdfScale } from "./PdfBottomBar";
import { ReaderPanel } from "./ReaderPanel";

vi.mock("../../components/PdfPageView", () => import("../../test/pdfStub"));

const byClause = `/workbench/reader?clause_id=${encodeURIComponent(SAMPLE_CLAUSE_ID)}`;

describe("ReaderPanel deep link, figures, non-PDF preview & mute (panel 2)", () => {
  it("resolves clause_id deep links to page + bbox from the clause locator", async () => {
    const { server } = renderWithServer(<ReaderPanel />, { url: byClause });
    const body = await screen.findByTestId("clause-body");
    expect(body).toHaveTextContent("防火间距不应小于 50m");
    expect(body).toHaveClass("font-bold");
    const pdf = screen.getByTestId("pdf-page-view");
    await waitFor(() => expect(pdf).toHaveAttribute("data-loaded", "yes"));
    expect(pdf).toHaveAttribute("data-page", "41");
    expect(JSON.parse(pdf.getAttribute("data-highlights") ?? "[]")).toEqual([[0.1, 0.2, 0.88, 0.35]]);
    expect(server.calls.some((c) => c.path === "/api/v1/reader/raw-pdf/doc_gb50016_2014")).toBe(true);
    expect(screen.getByText("【条文说明】本条规定了甲类厂房的防火间距强制性底线。")).toBeInTheDocument();
  });

  it("resolves anchor_uri deep links and lets explicit page/bbox params override", async () => {
    const url = `/workbench/reader?anchor_uri=${encodeURIComponent(SAMPLE_URI)}&page=42&bbox=0.2,0.3,0.4,0.5&highlight=${encodeURIComponent("50m")}`;
    const { server } = renderWithServer(<ReaderPanel />, { url });
    await screen.findByTestId("clause-detail");
    const lookup = server.calls.find((c) => c.path === "/api/v1/reader/clause");
    expect(lookup?.query.get("anchor_uri")).toBe(SAMPLE_URI);
    const pdf = screen.getByTestId("pdf-page-view");
    expect(pdf).toHaveAttribute("data-page", "42");
    expect(JSON.parse(pdf.getAttribute("data-highlights") ?? "[]")).toEqual([[0.2, 0.3, 0.4, 0.5]]);
    expect(within(screen.getByTestId("clause-body")).getByText("50m")).toBeInTheDocument();
  });

  it("opens raw PDF by doc_id/page/bbox without a clause", async () => {
    renderWithServer(<ReaderPanel />, { url: "/workbench/reader?doc_id=doc_corp_hotwork&page=3&bbox=[0,0,0.5,0.5]" });
    const pdf = await screen.findByTestId("pdf-page-view");
    await waitFor(() => expect(pdf).toHaveAttribute("data-loaded", "yes"));
    expect(pdf).toHaveAttribute("data-page", "3");
    expect(screen.getByText(/按 doc_id 直接打开原件/)).toBeInTheDocument();
  });

  it("renders visual figure cards, opens fullscreen zoom lightbox, and jumps PDF for bbox-only figures", async () => {
    const server = createFakeServer();
    const clause = server.state.clauses[SAMPLE_CLAUSE_ID]!;
    clause.figure_assets = [
      {
        figure_id: "doc_gb50016_2014::cl_3_4_1::fig_0",
        artifact_url: "/api/v1/reader/artifacts/doc_gb50016_2014::cl_3_4_1::fig_0",
        caption: "图 3.4.1 甲类厂房防火间距示意图",
        page_no: 41,
        bbox: [0.15, 0.4, 0.85, 0.8],
      },
      {
        caption: "图 3.4.2 原件无独立切图",
        page_no: 43,
        bbox: [0.2, 0.25, 0.75, 0.65],
      },
    ];

    const user = userEvent.setup();
    renderWithServer(<ReaderPanel />, { url: byClause, server });
    const gallery = await screen.findByTestId("figure-gallery");

    // Thumbnail loads via /api/v1/reader/artifacts/{id} and opens zoom lightbox
    const thumbBtn = await within(gallery).findByRole("button", { name: /查看大图 图 3\.4\.1/ });
    await user.click(thumbBtn);
    const lightbox = await screen.findByTestId("figure-lightbox");
    expect(within(lightbox).getByTestId("lightbox-zoom")).toHaveTextContent("100%");
    await user.click(within(lightbox).getByRole("button", { name: "放大附图" }));
    expect(within(lightbox).getByTestId("lightbox-zoom")).toHaveTextContent("125%");
    await user.click(within(lightbox).getByRole("button", { name: "缩小附图" }));
    expect(within(lightbox).getByTestId("lightbox-zoom")).toHaveTextContent("100%");
    await user.click(within(lightbox).getByRole("button", { name: "关闭灯箱" }));
    expect(screen.queryByTestId("figure-lightbox")).not.toBeInTheDocument();

    // Figure without artifact_id jumps PDF to page 43 and highlights its bbox
    await user.click(within(gallery).getByRole("button", { name: "跳至第 43 页高亮" }));
    const pdf = screen.getByTestId("pdf-page-view");
    expect(pdf).toHaveAttribute("data-page", "43");
    expect(JSON.parse(pdf.getAttribute("data-highlights") ?? "[]")).toEqual([[0.2, 0.25, 0.75, 0.65]]);
  });

  it("renders sandboxed HTML and PNG previews for non-PDF (Word/Excel) documents", async () => {
    const server = createFakeServer();
    server.state.rawPdfMissing.add("doc_office_word");
    server.state.clauses["doc_office_word::cl_1"] = {
      citation_index: 1,
      clause_id: "doc_office_word::cl_1",
      anchor_uri: "omega://L4/OFFICE@v1#1",
      doc_id: "doc_office_word",
      doc_title: "动火作业审批制度.docx",
      clause_path: "1.1",
      body_text: "所有一级动火必须提前 24 小时审批。",
      locator_type: "docx_paragraph",
      locator: { preview_artifact_id: "art_office_preview_demo" },
      reader_deeplink_url: "/workbench/reader?clause_id=doc_office_word%3A%3Acl_1",
    };

    const { unmount } = renderWithServer(<ReaderPanel />, {
      url: "/workbench/reader?clause_id=doc_office_word%3A%3Acl_1",
      server,
    });
    const iframe = await screen.findByTestId("office-html-preview");
    expect(iframe).toHaveAttribute("sandbox", "");
    expect(iframe.getAttribute("srcdoc")).toContain("Word 制度预览");
    expect(server.calls.some((c) => c.path === "/api/v1/reader/artifacts/art_office_preview_demo")).toBe(true);
    unmount();

    // PNG preview fallback when PDF stream fails (404)
    server.state.rawPdfMissing.add("doc_office_excel");
    server.state.clauses["doc_office_excel::cl_1"] = {
      citation_index: 1,
      clause_id: "doc_office_excel::cl_1",
      anchor_uri: "omega://L4/EXCEL@v1#1",
      doc_id: "doc_office_excel",
      doc_title: "隐患排查清单.xlsx",
      clause_path: "Sheet1!A1",
      body_text: "动火作业前确认可燃气体检测合格。",
      locator_type: "xlsx_cell",
      locator: { preview_artifact_id: "doc_gb50016_2014::cl_3_4_1::fig_0" },
      reader_deeplink_url: "/workbench/reader?clause_id=doc_office_excel%3A%3Acl_1",
    };
    renderWithServer(<ReaderPanel />, { url: "/workbench/reader?clause_id=doc_office_excel%3A%3Acl_1", server });
    expect(await screen.findByTestId("office-image-preview")).toBeInTheDocument();
  });

  it("toggles single-clause noise mute via PATCH /api/v1/clauses/{clause_id}/mute", async () => {
    const user = userEvent.setup();
    const { server } = renderWithServer(<ReaderPanel />, { url: byClause });
    await screen.findByTestId("clause-detail");

    await user.click(screen.getByRole("button", { name: "屏蔽此噪音条款" }));
    expect(await screen.findByText("已屏蔽检索")).toBeInTheDocument();
    expect(
      server.calls.find(
        (c) => c.method === "PATCH" && c.path === `/api/v1/clauses/${encodeURIComponent(SAMPLE_CLAUSE_ID)}/mute`,
      )?.body,
    ).toEqual({ is_muted: true });

    await user.click(screen.getByRole("button", { name: "恢复检索" }));
    await waitFor(() => expect(screen.queryByText("已屏蔽检索")).not.toBeInTheDocument());
    expect(server.state.clauses[SAMPLE_CLAUSE_ID]?.is_muted).toBe(false);
  });

  it("degrades gracefully to SOURCE_REMOVED_BY_USER after the source doc is deleted", async () => {
    const server = createFakeServer();
    await server.fetch("/api/v1/docs/doc_gb50016_2014", { method: "DELETE" });
    renderWithServer(<ReaderPanel />, { url: byClause, server });
    const removed = await screen.findByTestId("source-removed");
    expect(removed).toHaveTextContent("该源文档已由用户移除。");
    expect(removed).toHaveTextContent("SOURCE_REMOVED_BY_USER");
    expect(screen.queryByTestId("pdf-page-view")).not.toBeInTheDocument();
    expect(server.calls.some((c) => c.path.startsWith("/api/v1/reader/raw-pdf"))).toBe(false);
  });

  it("shows a not-found state for unknown clauses (404)", async () => {
    renderWithServer(<ReaderPanel />, { url: "/workbench/reader?clause_id=nope" });
    expect(await screen.findByText(/知识库中不存在该锚点或条款/)).toBeInTheDocument();
  });

  it("navigates from the deep-link input box", async () => {
    const user = userEvent.setup();
    renderWithServer(<ReaderPanel />, { url: "/workbench/reader" });
    await user.type(screen.getByRole("textbox", { name: "深链或锚点" }), SAMPLE_CLAUSE_ID);
    await user.click(screen.getByRole("button", { name: "打开" }));
    expect(await screen.findByTestId("clause-detail")).toBeInTheDocument();
    expect(window.location.search).toBe(`?clause_id=${encodeURIComponent(SAMPLE_CLAUSE_ID)}`);
  });
});

describe("HotfixDrawer dual-mode in-place hotfix + PDF canvas box selection", () => {
  it("TEXT_FIX posts the patch and refreshes clause text + verification state", async () => {
    const user = userEvent.setup();
    const { server } = renderWithServer(<ReaderPanel />, { url: byClause });
    await screen.findByTestId("clause-body");
    await user.click(screen.getByRole("button", { name: "原地热修" }));
    const drawer = screen.getByRole("complementary", { name: "原地热修抽屉" });
    const text = within(drawer).getByRole("textbox", { name: /patched_text/ });
    await user.clear(text);
    await user.type(text, "3.4.1 修正后的条文");
    await user.type(within(drawer).getByRole("textbox", { name: /operator_note/ }), "错字");
    await user.click(within(drawer).getByRole("button", { name: "提交热修并同步" }));
    await waitFor(() => expect(screen.getByTestId("clause-body")).toHaveTextContent("3.4.1 修正后的条文"));
    expect(screen.getByText("HUMAN_VERIFIED")).toBeInTheDocument();
    expect(screen.getByText(/热修已同步（SYNCED）/)).toBeInTheDocument();
    expect(screen.queryByRole("complementary", { name: "原地热修抽屉" })).not.toBeInTheDocument();
    const call = server.calls.find((c) => c.path === "/api/v1/reader/hotfix");
    expect(call?.body).toEqual({
      clause_id: SAMPLE_CLAUSE_ID,
      anchor_uri: SAMPLE_URI,
      op_type: "TEXT_FIX",
      patched_text: "3.4.1 修正后的条文",
      crop_bbox: [],
      operator_note: "错字",
    });
  });

  it("activates PDF canvas drag selection for IMAGE_TO_TEXT, fills 4 numeric boxes, allows manual tweak and submits", async () => {
    const user = userEvent.setup();
    const { server } = renderWithServer(<ReaderPanel />, { url: byClause });
    await screen.findByTestId("clause-body");
    await user.click(screen.getByRole("button", { name: "原地热修" }));
    const drawer = screen.getByRole("complementary", { name: "原地热修抽屉" });

    // Clicking "在 PDF 画布框选区域" switches to IMAGE_TO_TEXT and enables canvas drag selection
    await user.click(within(drawer).getByRole("button", { name: "在 PDF 画布框选区域" }));
    const pdf = screen.getByTestId("pdf-page-view");
    expect(pdf).toHaveAttribute("data-selectable", "yes");
    expect(within(drawer).getByRole("radio", { name: /IMAGE_TO_TEXT/ })).toBeChecked();

    // Simulate canvas drag selection filling the 4 numeric inputs
    await user.click(within(pdf).getByTestId("stub-drag-select"));
    const x0 = within(drawer).getByRole("spinbutton", { name: "crop_bbox x0" });
    const y0 = within(drawer).getByRole("spinbutton", { name: "crop_bbox y0" });
    const x1 = within(drawer).getByRole("spinbutton", { name: "crop_bbox x1" });
    const y1 = within(drawer).getByRole("spinbutton", { name: "crop_bbox y1" });
    expect(x0).toHaveValue(0.1234);
    expect(y0).toHaveValue(0.2345);
    expect(x1).toHaveValue(0.6789);
    expect(y1).toHaveValue(0.7891);

    // Invalid manual edit (x1 < x0) is rejected before API call
    await user.clear(x1);
    await user.type(x1, "0.05");
    await user.click(within(drawer).getByRole("button", { name: "提交热修并同步" }));
    expect(within(drawer).getByRole("alert")).toHaveTextContent("crop_bbox");
    expect(server.calls.some((c) => c.path === "/api/v1/reader/hotfix")).toBe(false);

    // Manual fine-tuning of x1 succeeds and submits
    await user.clear(x1);
    await user.type(x1, "0.75");
    await user.click(within(drawer).getByRole("button", { name: "提交热修并同步" }));
    await waitFor(() => expect(server.calls.some((c) => c.path === "/api/v1/reader/hotfix")).toBe(true));
    expect(server.calls.find((c) => c.path === "/api/v1/reader/hotfix")?.body).toMatchObject({
      op_type: "IMAGE_TO_TEXT",
      crop_bbox: [0.1234, 0.2345, 0.75, 0.7891],
    });
  });

  it("drives floating clause nav, single/continuous scroll toggle, 10%-500% zoom slider, upward preset menu, and bookmark jump", async () => {
    expect(clampZoomPercent(5)).toBe(10);
    expect(clampZoomPercent(999)).toBe(500);
    expect(computeFitZoomPercent(651)).toBe(100);
    expect(zoomPercentToPdfScale(100)).toBe(1.35);

    const user = userEvent.setup();
    renderWithServer(<ReaderPanel />, { url: byClause });
    await screen.findByTestId("clause-body");
    expect(screen.getByTestId("pdf-red-arrow")).toBeInTheDocument();

    // Toggle floating left-edge nav overlay
    expect(screen.getByTestId("floating-clause-nav")).toBeInTheDocument();
    await user.click(screen.getByTestId("toggle-floating-nav"));
    expect(screen.queryByTestId("floating-clause-nav")).not.toBeInTheDocument();
    await user.click(screen.getByTestId("toggle-floating-nav"));
    expect(screen.getByTestId("floating-clause-nav")).toBeInTheDocument();

    // Switch single -> continuous mode
    await user.click(screen.getByTestId("pdf-mode-continuous"));
    expect(screen.getByTestId("pdf-page-view")).toHaveAttribute("data-scroll-mode", "continuous");

    // Drag zoom slider and pick upward zoom preset & fit-window
    fireEvent.change(screen.getByTestId("pdf-zoom-slider"), { target: { value: "150" } });
    expect(screen.getByTestId("pdf-zoom-menu-trigger")).toHaveTextContent("150%");
    await user.click(screen.getByTestId("pdf-zoom-menu-trigger"));
    const menu = screen.getByTestId("pdf-zoom-menu");
    await user.click(within(menu).getByRole("menuitem", { name: "125%" }));
    expect(screen.getByTestId("pdf-zoom-menu-trigger")).toHaveTextContent("125%");
    await user.click(screen.getByTestId("pdf-zoom-menu-trigger"));
    await user.click(within(screen.getByTestId("pdf-zoom-menu")).getByRole("menuitem", { name: "自适应窗口" }));
    expect(screen.getByTestId("pdf-zoom-menu-trigger")).toHaveTextContent(/自适应/);

    // Bookmark quick action jumps to enterprise notes with ?bookmark_uri=
    await user.click(screen.getByTestId("reader-bookmark-btn"));
    expect(window.location.pathname).toBe("/workbench/enterprise");
    expect(window.location.search).toContain("bookmark_uri=");
  });
});
