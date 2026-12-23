import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ApiError } from "../../api/client";
import { computeBookmarkAlerts } from "../../lib/noteAlerts";
import { createFakeServer, SAMPLE_URI } from "../../test/fakeServer";
import { renderWithServer } from "../../test/render";
import { EnterprisePanel } from "./EnterprisePanel";

describe("EnterpriseSwitcher (panel 3)", () => {
  it("creates a minimal enterprise profile and switches the active one", async () => {
    const user = userEvent.setup();
    const { server } = renderWithServer(<EnterprisePanel />);
    const form = await screen.findByRole("form", { name: "企业档案表单" });
    await user.click(within(form).getByRole("button", { name: "新建企业" }));
    expect(screen.getByRole("alert")).toHaveTextContent("必填");
    await user.type(within(form).getByRole("textbox", { name: /企业名称/ }), "B 化工");
    await user.type(within(form).getByRole("textbox", { name: /region_code/ }), "320500");
    await user.type(within(form).getByRole("textbox", { name: "行业" }), "化工");
    await user.click(within(form).getByRole("button", { name: "新建企业" }));
    await screen.findByRole("button", { name: "激活 B 化工" });
    expect(server.calls.find((c) => c.method === "PUT" && c.path === "/api/v1/enterprises")?.body).toEqual({
      enterprise_id: null,
      enterprise_name: "B 化工",
      region_code: "320500",
      industry_tag: "化工",
      background_note: "",
    });
    await user.click(screen.getByRole("button", { name: "激活 B 化工" }));
    expect(await screen.findByText(/已切换当前激活企业：B 化工/)).toBeInTheDocument();
    const activeId = Object.values(server.state.enterprises).find((e) => e.is_active)?.enterprise_id;
    expect(server.state.enterprises[activeId as string]?.enterprise_name).toBe("B 化工");
    await waitFor(() => expect(screen.getByRole("button", { name: "激活 某半导体制造（苏州）有限公司" })).toBeEnabled());
  });
});

describe("NotesBoard dual-layer bookmark notes", () => {
  it("saves enterprise-private notes bound to the active enterprise and personal notes unbound", async () => {
    const user = userEvent.setup();
    const { server } = renderWithServer(<EnterprisePanel />);
    const form = await screen.findByRole("form", { name: "笔记表单" });
    await waitFor(() => expect(screen.getByText(/书签笔记与待办 · 某半导体/)).toBeInTheDocument());
    await user.type(within(form).getByRole("textbox", { name: "笔记内容" }), "动火前必须连续气体检测");
    await user.selectOptions(within(form).getByRole("combobox", { name: "待办状态" }), "OPEN_TODO");
    await user.type(within(form).getByRole("textbox", { name: /夹入条款书签/ }), SAMPLE_URI.replace(/[{[]/g, (m) => `${m}${m}`));
    await user.click(within(form).getByRole("button", { name: "新建笔记" }));
    await screen.findByText("动火前必须连续气体检测");
    const put1 = server.calls.filter((c) => c.method === "PUT" && c.path === "/api/v1/notes")[0];
    expect(put1?.body).toEqual({
      note_id: null,
      scope_type: "ENTERPRISE_PRIVATE",
      enterprise_id: "ent-a",
      note_content: "动火前必须连续气体检测",
      todo_status: "OPEN_TODO",
      bookmarked_uris: [SAMPLE_URI],
    });

    await user.click(within(form).getByRole("radio", { name: "个人跨企业通用经验" }));
    await user.type(within(form).getByRole("textbox", { name: "笔记内容" }), "通用经验");
    await user.click(within(form).getByRole("button", { name: "新建笔记" }));
    await screen.findByText("通用经验");
    const put2 = server.calls.filter((c) => c.method === "PUT" && c.path === "/api/v1/notes")[1];
    expect(put2?.body).toMatchObject({ scope_type: "PERSONAL_GENERAL", enterprise_id: null });
  });

  it("blocks enterprise-private notes when no enterprise is active", async () => {
    const server = createFakeServer();
    for (const e of Object.values(server.state.enterprises)) e.is_active = false;
    const user = userEvent.setup();
    renderWithServer(<EnterprisePanel />, { server });
    const form = await screen.findByRole("form", { name: "笔记表单" });
    await user.type(within(form).getByRole("textbox", { name: "笔记内容" }), "x");
    await user.click(within(form).getByRole("button", { name: "新建笔记" }));
    expect(within(form).getByRole("alert")).toHaveTextContent("企业私有笔记必须绑定 enterprise_id");
    expect(server.calls.some((c) => c.method === "PUT" && c.path === "/api/v1/notes")).toBe(false);
  });

  it("lights the change lamp when a bookmarked source doc is removed (BM-07)", async () => {
    const server = createFakeServer();
    server.state.notes["note-1"] = {
      note_id: "note-1",
      scope_type: "ENTERPRISE_PRIVATE",
      enterprise_id: "ent-a",
      note_content: "笔记正文必须完好保留",
      todo_status: "NONE",
      bookmarked_uris: [SAMPLE_URI],
    };
    await server.fetch("/api/v1/docs/doc_gb50016_2014", { method: "DELETE" });
    renderWithServer(<EnterprisePanel />, { server });
    expect(await screen.findByTestId("lamp-note-1")).toBeInTheDocument();
    expect(screen.getByText("笔记正文必须完好保留")).toBeInTheDocument();
    expect(screen.getByTestId("change-alert-summary")).toHaveTextContent("1 条笔记");
    expect(screen.getByText("该源文档已由用户移除。")).toBeInTheDocument();
  });
});

describe("computeBookmarkAlerts", () => {
  it("classifies removed / superseded / missing / ok bookmarks", async () => {
    const res = await computeBookmarkAlerts(["omega://a", "omega://b", "cl-c", "cl-d", "cl-d", " "], async (k) => {
      if (k.anchor_uri === "omega://a") return { status: "SOURCE_REMOVED_BY_USER", friendly_message: "gone" };
      if (k.anchor_uri === "omega://b") {
        return {
          status: "OK",
          clause: {
            citation_index: 1,
            clause_id: "b",
            anchor_uri: "omega://b",
            doc_id: "d",
            doc_title: "t",
            body_text: "x",
            reader_deeplink_url: "u",
            validity_status: "SUPERSEDED",
          },
        };
      }
      if (k.clause_id === "cl-c") throw new ApiError(404, "clause not found");
      return { status: "OK", clause: null };
    });
    expect(res.map((r) => [r.uri, r.kind])).toEqual([
      ["omega://a", "SOURCE_REMOVED"],
      ["omega://b", "SUPERSEDED"],
      ["cl-c", "NOT_FOUND"],
      ["cl-d", "OK"],
    ]);
  });
});
