import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { routeFromPathname } from "./app/router";
import { SAMPLE_CLAUSE_ID } from "./test/fakeServer";
import { renderWithServer } from "./test/render";

vi.mock("./components/PdfPageView", () => import("./test/pdfStub"));

describe("App shell & routing", () => {
  it("maps /workbench paths to panels", () => {
    expect(routeFromPathname("/workbench/")).toBe("ingest");
    expect(routeFromPathname("/workbench")).toBe("ingest");
    expect(routeFromPathname("/workbench/reader")).toBe("reader");
    expect(routeFromPathname("/workbench/enterprise/")).toBe("enterprise");
    expect(routeFromPathname("/workbench/backup")).toBe("backup");
    expect(routeFromPathname("/workbench/unknown")).toBe("ingest");
  });

  it("opens the reader directly from a cross-host deep link URL", async () => {
    renderWithServer(<App />, { url: `/workbench/reader?clause_id=${encodeURIComponent(SAMPLE_CLAUSE_ID)}` });
    expect(await screen.findByTestId("clause-detail")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "② 原件阅读与热修" })).toHaveAttribute("aria-current", "page");
  });

  it("shows the active enterprise and navigates between the 4 panels", async () => {
    const user = userEvent.setup();
    renderWithServer(<App />);
    await waitFor(() => expect(screen.getByTestId("active-enterprise")).toHaveTextContent("某半导体制造（苏州）有限公司"));
    expect(screen.getByRole("heading", { name: "文件夹 / 多文件批量入库" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "③ 企业档案与笔记" }));
    expect(window.location.pathname).toBe("/workbench/enterprise");
    expect(screen.getByRole("heading", { name: "企业背景档案" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "④ 备份与沙盒" }));
    expect(screen.getByRole("heading", { name: "分包脱敏备份导出" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "② 原件阅读与热修" }));
    expect(screen.getByRole("textbox", { name: "深链或锚点" })).toBeInTheDocument();
  });
});
