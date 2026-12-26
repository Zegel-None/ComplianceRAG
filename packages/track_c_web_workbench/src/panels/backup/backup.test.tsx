import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createFakeServer } from "../../test/fakeServer";
import { renderWithServer } from "../../test/render";
import { BackupPanel } from "./BackupPanel";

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

