import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { createFakeServer } from "../../test/fakeServer";
import { renderWithServer } from "../../test/render";
import { DocsManager } from "./DocsManager";
import { IngestConsole, parsePathList } from "./IngestConsole";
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
    // active enterprise is pre-selected; clear it to simulate a missing owner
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

  it("polls RUNNING jobs until they complete", async () => {
    const server = createFakeServer();
    let polls = 0;
    const base = server.fetch;
    server.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/ingest/batch")) {
        return new Response(
          JSON.stringify({ job_id: "job-run", total_files: 4, auto_passed_files: 1, low_conf_warn_files: 0, failed_files: 0, job_status: "RUNNING" }),
        );
      }
      if (url.endsWith("/api/v1/ingest/jobs/job-run")) {
        polls += 1;
        const done = polls >= 2;
        return new Response(
          JSON.stringify({
            job_id: "job-run",
            total_files: 4,
            auto_passed_files: done ? 3 : 2,
            low_conf_warn_files: done ? 1 : 0,
            failed_files: 0,
            job_status: done ? "COMPLETED" : "RUNNING",
          }),
        );
      }
      return base(input, init);
    }) as typeof fetch;
    const user = userEvent.setup();
    renderWithServer(<IngestConsole pollMs={5} />, { server });
    await user.type(screen.getByRole("textbox", { name: /绝对路径/ }), "D:\\std");
    await user.click(screen.getByRole("button", { name: "开始批量入库" }));
    await waitFor(() => expect(screen.getByText("COMPLETED")).toBeInTheDocument());
    expect(polls).toBe(2);
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "100");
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

describe("OcrReviewBoard (quality_alerts 1:1 compare)", () => {
  it("sorts by severity", () => {
    const mk = (id: string, s: number) => ({ alert_id: id, doc_id: "d", reason: "r", severity_score: s });
    expect(sortBySeverity([mk("a", 0.1), mk("b", 0.9), mk("c", 0.5)]).map((x) => x.alert_id)).toEqual(["b", "c", "a"]);
  });

  it("opens the side-by-side compare with page + bbox and resolves IGNORED", async () => {
    const user = userEvent.setup();
    const { server } = renderWithServer(<OcrReviewBoard />);
    await user.click(await screen.findByRole("button", { name: "抽检 alert-01" }));
    const compare = await screen.findByTestId("anomaly-compare");
    const pdf = within(compare).getByTestId("pdf-page-view");
    await waitFor(() => expect(pdf).toHaveAttribute("data-loaded", "yes"));
    expect(pdf).toHaveAttribute("data-page", "41");
    expect(JSON.parse(pdf.getAttribute("data-highlights") ?? "[]")).toEqual([[0.1, 0.55, 0.88, 0.72]]);
    expect(within(compare).getByTestId("ocr-reconstruct").children).toHaveLength(1);
    await user.click(within(compare).getByRole("button", { name: /IGNORED/ }));
    expect(await within(compare).findByText(/已处置为 IGNORED/)).toBeInTheDocument();
    expect(server.state.anomalies["alert-01"]?.review_status).toBe("IGNORED");
    await waitFor(() => expect(screen.getByText("暂无待抽检异常页。")).toBeInTheDocument());
  });

  it("hotfixes the owner clause (IMAGE_TO_TEXT + crop_bbox) then marks FIXED", async () => {
    const user = userEvent.setup();
    const { server } = renderWithServer(<OcrReviewBoard />);
    await user.click(await screen.findByRole("button", { name: "抽检 alert-01" }));
    const compare = await screen.findByTestId("anomaly-compare");
    const box = within(compare).getByRole("textbox", { name: "修正后的正文" });
    await user.clear(box);
    await user.type(box, "补录的条文文字");
    await user.click(within(compare).getByRole("button", { name: "热修并标记 FIXED" }));
    expect(await within(compare).findByText(/标记为 FIXED/)).toBeInTheDocument();
    const hotfix = server.calls.find((c) => c.path === "/api/v1/reader/hotfix");
    expect(hotfix?.body).toMatchObject({
      clause_id: "doc_gb50016_2014::cl_3_4_1",
      op_type: "IMAGE_TO_TEXT",
      patched_text: "补录的条文文字",
      crop_bbox: [0.1, 0.55, 0.88, 0.72],
    });
    expect(server.state.anomalies["alert-01"]?.review_status).toBe("FIXED");
  });
});

describe("DocsManager", () => {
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

  it("passes the enterprise filter to GET /docs and marks enable/disable as pending contract", async () => {
    const user = userEvent.setup();
    const { server } = renderWithServer(<DocsManager />);
    await screen.findByTestId("doc-row-doc_corp_hotwork");
    await waitFor(() => expect(screen.getByRole("option", { name: /通用 \+ 某半导体/ })).toBeInTheDocument());
    await user.selectOptions(screen.getByRole("combobox", { name: "按企业筛选" }), "ent-a");
    await waitFor(() => expect(server.calls.some((c) => c.path === "/api/v1/docs" && c.query.get("enterprise_id") === "ent-a")).toBe(true));
    for (const b of screen.getAllByRole("button", { name: "启停（待契约）" })) expect(b).toBeDisabled();
  });
});
