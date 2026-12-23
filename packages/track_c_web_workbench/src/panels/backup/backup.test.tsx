import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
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

afterEach(() => vi.restoreAllMocks());

describe("BackupWizard (panel 4)", () => {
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
    expect(await screen.findByText("已生成并下载：rag8_personal_general.zip")).toBeInTheDocument();
    const call = server.calls.find((c) => c.path === "/api/v1/backup/export");
    expect(call?.method).toBe("POST");
    expect(call?.query.get("scope")).toBe("PERSONAL_GENERAL_ONLY");
    expect(call?.query.has("enterprise_id")).toBe(false);
    expect(dl.clicks).toEqual(["rag8_personal_general.zip"]);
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
    expect(await screen.findByText("已生成并下载：rag8_full_ent-a.zip")).toBeInTheDocument();
    const call = server.calls.find((c) => c.path === "/api/v1/backup/export");
    expect(call?.query.get("scope")).toBe("WITH_ENTERPRISE_PRIVATE");
    expect(call?.query.get("enterprise_id")).toBe("ent-a");
    expect(dl.clicks).toEqual(["rag8_full_ent-a.zip"]);
    dl.restore();
  });
});

describe("SandboxCleaner", () => {
  it("requires explicit acknowledgement then purges the ephemeral sandbox", async () => {
    const user = userEvent.setup();
    const { server } = renderWithServer(<BackupPanel />);
    const btn = screen.getByRole("button", { name: "立即物理清空全部临时审稿痕迹" });
    expect(btn).toBeDisabled();
    await user.click(screen.getByRole("checkbox", { name: /我确认要立即删除/ }));
    await user.click(btn);
    expect(await screen.findByText("临时审稿沙盒已清空")).toBeInTheDocument();
    expect(server.calls.filter((c) => c.path === "/api/v1/sandbox/purge")).toHaveLength(1);
    expect(screen.getByRole("checkbox", { name: /我确认要立即删除/ })).not.toBeChecked();
  });
});
