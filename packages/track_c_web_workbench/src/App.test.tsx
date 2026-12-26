import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { routeFromPathname } from "./app/router";
import { HOST_BRIDGE_CHANNEL, normalizeWorkbenchTarget } from "./lib/hostBridge";
import { createFakeServer, SAMPLE_CLAUSE_ID, SAMPLE_URI } from "./test/fakeServer";
import { renderWithServer } from "./test/render";

vi.mock("./components/PdfPageView", () => import("./test/pdfStub"));

describe("App shell & routing (Google Workspace Right-Sidebar Companion)", () => {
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
    expect(screen.getByRole("button", { name: "预览器" })).toHaveAttribute("aria-current", "page");
  });

  it("shows active enterprise context pill, change-alert tab badge, and navigates all 4 folder tabs", async () => {
    const server = createFakeServer();
    server.state.notes["note-flagged"] = {
      note_id: "note-flagged",
      scope_type: "ENTERPRISE_PRIVATE",
      enterprise_id: "ent-a",
      note_content: "待复核笔记",
      todo_status: "OPEN_TODO",
      bookmarked_uris: [SAMPLE_URI],
      has_doc_change_alert: true,
      change_alert_hint: "关联文档换版",
    };
    const user = userEvent.setup();
    renderWithServer(<App />, { server });

    await waitFor(() =>
      expect(screen.getByTestId("active-enterprise")).toHaveTextContent("某半导体制造（苏州）有限公司"),
    );
    expect(await screen.findByTestId("tab-notes-alert-badge")).toHaveTextContent("1");
    expect(screen.getByRole("heading", { name: "文件夹 / 多文件批量入库" })).toBeInTheDocument();

    // Clicking top-left active enterprise pill jumps to enterprise tab
    await user.click(screen.getByTestId("active-enterprise"));
    expect(window.location.pathname).toBe("/workbench/enterprise");
    expect(screen.getByRole("heading", { name: "企业背景档案" })).toBeInTheDocument();

    // Clicking backup tab jumps to backup panel
    await user.click(screen.getByRole("button", { name: "备份" }));
    expect(window.location.pathname).toBe("/workbench/backup");
    expect(screen.getByRole("heading", { name: "分包脱敏备份导出" })).toBeInTheDocument();

    // Folder tab strip navigation
    await user.click(screen.getByRole("button", { name: "预览器" }));
    expect(screen.getByRole("textbox", { name: "深链或锚点" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "知识库" }));
    expect(screen.getByRole("heading", { name: "文件夹 / 多文件批量入库" })).toBeInTheDocument();
  });

  it("navigates in-place via hostBridge postMessage from loopback hosts and blocks untrusted origins", async () => {
    expect(normalizeWorkbenchTarget("http://127.0.0.1:18765/workbench/reader?clause_id=c1")).toEqual({
      route: "reader",
      search: "?clause_id=c1",
    });
    expect(normalizeWorkbenchTarget("http://127.0.0.1:18765/reader?uri=omega%3A%2F%2FL2%2FGB1%40v1%233.1")).toEqual({
      route: "reader",
      search: "?anchor_uri=omega%3A%2F%2FL2%2FGB1%40v1%233.1",
    });
    expect(normalizeWorkbenchTarget("https://example.com/outside")).toBeNull();

    renderWithServer(<App />);
    await screen.findByRole("heading", { name: "文件夹 / 多文件批量入库" });

    // Untrusted external origin must be ignored
    window.dispatchEvent(
      new MessageEvent("message", {
        origin: "https://evil.example",
        data: {
          channel: HOST_BRIDGE_CHANNEL,
          v: 1,
          type: "NAVIGATE",
          url: `http://127.0.0.1:18765/workbench/reader?clause_id=${encodeURIComponent(SAMPLE_CLAUSE_ID)}`,
        },
      }),
    );
    expect(window.location.pathname).toBe("/workbench/");

    // Trusted loopback host (e.g. DSH on :3080) updates host context and navigates in-place without reload
    window.dispatchEvent(
      new MessageEvent("message", {
        origin: "http://127.0.0.1:3080",
        data: {
          channel: HOST_BRIDGE_CHANNEL,
          v: 1,
          type: "HOST_CONTEXT",
          hostId: "dsh",
          theme: "light",
        },
      }),
    );
    expect(document.documentElement.dataset.hostId).toBe("dsh");
    expect(document.documentElement.dataset.hostTheme).toBe("light");

    window.dispatchEvent(
      new MessageEvent("message", {
        origin: "http://127.0.0.1:3080",
        data: {
          channel: HOST_BRIDGE_CHANNEL,
          v: 1,
          type: "NAVIGATE",
          url: `http://127.0.0.1:18765/workbench/reader?clause_id=${encodeURIComponent(SAMPLE_CLAUSE_ID)}`,
        },
      }),
    );

    expect(await screen.findByTestId("clause-detail")).toBeInTheDocument();
    expect(window.location.pathname).toBe("/workbench/reader");
  });
});
