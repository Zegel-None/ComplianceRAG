import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createFakeServer } from "../../test/fakeServer";
import { renderWithServer } from "../../test/render";
import { BackupPanel } from "./BackupPanel";
import { formatCountdown } from "./SandboxCleaner";

function spyDownloads() {
  const created = vi.fn(() => "blob:mock");
  const revoked = vi.fn();
  Object.assign(URL, { createObjectURL: created, revokeObjectURL: revoked });
  const clicks: string[] = [];
  const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
    clicks.push(this.download);
  });
  return { created, clicks, restore: () => click.mockRestore() };
}

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("BackupWizard (panel 4 export)", () => {
  it("exports PERSONAL_GENERAL_ONLY without any enterprise_id", async () => {
    const dl = spyDownloads();
    const user = userEvent.setup();
    const { server } = renderWithServer(<BackupPanel />);
    await user.click(screen.getByRole("radio", { name: /模式 A/ }));
    await user.click(screen.getByRole("button", { name: "下一步" }));
    const confirm = screen.getByTestId("backup-confirm");
    expect(confirm).toHaveTextContent("PERSONAL_GENERAL_ONLY");
    expect(confirm).toHaveTextContent("零企业机密");
    await user.click(within(confirm).getByRole("button", { name: "下载 .zip" }));
    expect(await screen.findByText("已生成并下载：compliancerag_personal_general.zip")).toBeInTheDocument();
    const call = server.calls.find((c) => c.path === "/api/v1/backup/export");
    expect(call?.method).toBe("POST");
    expect(call?.query.get("scope")).toBe("PERSONAL_GENERAL_ONLY");
    expect(call?.query.has("enterprise_id")).toBe(false);
    expect(dl.clicks).toEqual(["compliancerag_personal_general.zip"]);
    dl.restore();
  });

  it("exports WITH_ENTERPRISE_PRIVATE for a chosen enterprise via the extra step", async () => {
    const dl = spyDownloads();
    const user = userEvent.setup();
    const { server } = renderWithServer(<BackupPanel />);
    await user.click(screen.getByRole("radio", { name: /模式 B/ }));
    await user.click(screen.getByRole("button", { name: "下一步" }));
    await waitFor(() => expect(screen.getByRole("option", { name: /某半导体/ })).toBeInTheDocument());
    await user.selectOptions(screen.getByRole("combobox", { name: /企业私有资产/ }), "ent-a");
    await user.click(screen.getByRole("button", { name: "下一步" }));
    const confirm = screen.getByTestId("backup-confirm");
    expect(confirm).toHaveTextContent("WITH_ENTERPRISE_PRIVATE");
    expect(confirm).toHaveTextContent("请勿外发");
    await user.click(within(confirm).getByRole("button", { name: "下载 .zip" }));
    expect(await screen.findByText("已生成并下载：compliancerag_full_ent-a.zip")).toBeInTheDocument();
    const call = server.calls.find((c) => c.path === "/api/v1/backup/export");
    expect(call?.query.get("scope")).toBe("WITH_ENTERPRISE_PRIVATE");
    expect(call?.query.get("enterprise_id")).toBe("ent-a");
    expect(dl.clicks).toEqual(["compliancerag_full_ent-a.zip"]);
    dl.restore();
  });
});

describe("BackupRestore (one-click ZIP mount & restore)", () => {
  it("uploads a .zip archive to POST /api/v1/backup/restore and displays restored counts", async () => {
    const server = createFakeServer();
    server.setRestoreResult({ restored: true, enterprises: 3, notes: 12, override_ops: 4, replayed_clauses: 4 });
    const user = userEvent.setup();
    renderWithServer(<BackupPanel />, { server });

    const restoreBtn = screen.getByRole("button", { name: "一键挂载还原" });
    expect(restoreBtn).toBeDisabled();

    const zipFile = new File([new Uint8Array([0x50, 0x4b, 0x03, 0x04])], "compliancerag_full_backup.zip", {
      type: "application/zip",
    });
    const fileInput = screen.getByLabelText("选择备份 .zip 文件");
    await user.upload(fileInput, zipFile);
    expect(restoreBtn).toBeEnabled();

    await user.click(restoreBtn);
    const result = await screen.findByTestId("restore-result");
    expect(within(result).getByTestId("restore-enterprises")).toHaveTextContent("3");
    expect(within(result).getByTestId("restore-notes")).toHaveTextContent("12");
    expect(within(result).getByTestId("restore-override-ops")).toHaveTextContent("4");
    expect(within(result).getByTestId("restore-replayed")).toHaveTextContent("4");
    expect(server.calls.filter((c) => c.path === "/api/v1/backup/restore")).toHaveLength(1);
  });
});

describe("SandboxCleaner (live status + TTL countdown + purge)", () => {
  it("formats HH:MM:SS countdown cleanly", () => {
    expect(formatCountdown(3661)).toBe("01:01:01");
    expect(formatCountdown(0)).toBe("00:00:00");
  });

  it("displays live sandbox stats, ticks TTL countdown down, and resets to zero after purge", async () => {
    const nowMs = 1_750_000_000_000;
    vi.spyOn(Date, "now").mockReturnValue(nowMs);
    const server = createFakeServer();
    server.state.sandbox.session_count = 2;
    server.state.sandbox.doc_count = 3;
    server.state.sandbox.slice_count = 48;
    server.state.sandbox.nearest_expire_ts = Math.floor(nowMs / 1000) + 125; // 00:02:05
    server.state.sandbox.ttl_seconds = 3600;

    renderWithServer(<BackupPanel />, { server });
    await waitFor(() => expect(screen.getByTestId("sandbox-sessions")).toHaveTextContent("2"));
    expect(screen.getByTestId("sandbox-docs")).toHaveTextContent("3");
    expect(screen.getByTestId("sandbox-slices")).toHaveTextContent("48");
    expect(screen.getByTestId("sandbox-countdown")).toHaveTextContent("00:02:05");

    // Advance clock by 2 seconds to verify live countdown ticks
    vi.spyOn(Date, "now").mockReturnValue(nowMs + 2000);
    await act(async () => {
      await new Promise((r) => setTimeout(r, 1100));
    });
    expect(screen.getByTestId("sandbox-countdown")).toHaveTextContent("00:02:03");

    // Purge requires ack and resets counters + countdown to 0
    const user = userEvent.setup();
    const btn = screen.getByRole("button", { name: "立即物理清空全部临时审稿痕迹" });
    expect(btn).toBeDisabled();
    await user.click(screen.getByRole("checkbox", { name: /我确认要立即删除/ }));
    await user.click(btn);
    expect(await screen.findByText("临时审稿沙盒已清空")).toBeInTheDocument();
    expect(server.calls.filter((c) => c.path === "/api/v1/sandbox/purge")).toHaveLength(1);
    await waitFor(() => expect(screen.getByTestId("sandbox-sessions")).toHaveTextContent("0"));
    expect(screen.getByTestId("sandbox-docs")).toHaveTextContent("0");
    expect(screen.getByTestId("sandbox-slices")).toHaveTextContent("0");
    expect(screen.getByTestId("sandbox-countdown")).toHaveTextContent("无待销毁");
    expect(screen.getByRole("checkbox", { name: /我确认要立即删除/ })).not.toBeChecked();
  });
});
