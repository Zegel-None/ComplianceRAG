import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { createFakeServer, SAMPLE_CLAUSE_ID, SAMPLE_URI } from "../../test/fakeServer";
import { renderWithServer } from "../../test/render";
import { ReaderPanel } from "./ReaderPanel";

vi.mock("../../components/PdfPageView", () => import("../../test/pdfStub"));

const byClause = `/workbench/reader?clause_id=${encodeURIComponent(SAMPLE_CLAUSE_ID)}`;

describe("ReaderPanel deep link (panel 2)", () => {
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

describe("HotfixDrawer dual-mode in-place hotfix", () => {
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

  it("IMAGE_TO_TEXT requires a valid crop_bbox and sends it", async () => {
    const user = userEvent.setup();
    const { server } = renderWithServer(<ReaderPanel />, { url: byClause });
    await screen.findByTestId("clause-body");
    await user.click(screen.getByRole("button", { name: "原地热修" }));
    const drawer = screen.getByRole("complementary", { name: "原地热修抽屉" });
    await user.click(within(drawer).getByRole("radio", { name: /IMAGE_TO_TEXT/ }));
    const bbox = within(drawer).getByRole("textbox", { name: /crop_bbox/ });
    expect(bbox).toHaveValue("0.1, 0.2, 0.88, 0.35");
    await user.clear(bbox);
    await user.type(bbox, "1,2");
    await user.click(within(drawer).getByRole("button", { name: "提交热修并同步" }));
    expect(within(drawer).getByRole("alert")).toHaveTextContent("crop_bbox");
    expect(server.calls.some((c) => c.path === "/api/v1/reader/hotfix")).toBe(false);
    await user.clear(bbox);
    await user.type(bbox, "0.1,0.5,0.9,0.7");
    await user.click(within(drawer).getByRole("button", { name: "提交热修并同步" }));
    await waitFor(() => expect(server.calls.some((c) => c.path === "/api/v1/reader/hotfix")).toBe(true));
    expect(server.calls.find((c) => c.path === "/api/v1/reader/hotfix")?.body).toMatchObject({
      op_type: "IMAGE_TO_TEXT",
      crop_bbox: [0.1, 0.5, 0.9, 0.7],
    });
  });
});
