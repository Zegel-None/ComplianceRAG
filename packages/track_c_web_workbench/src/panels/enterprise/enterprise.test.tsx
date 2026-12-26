import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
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

describe("NotesBoard dual-layer bookmark notes (zero N+1 change alert)", () => {
  it("saves enterprise-private notes bound to the active enterprise and personal notes unbound", async () => {
    const user = userEvent.setup();
    const { server } = renderWithServer(<EnterprisePanel />);
    const form = await screen.findByRole("form", { name: "笔记表单" });
    await waitFor(() => expect(screen.getByText(/书签笔记与待办 · 某半导体/)).toBeInTheDocument());
    await user.type(within(form).getByRole("textbox", { name: "笔记内容" }), "动火前必须连续气体检测");
    await user.selectOptions(within(form).getByRole("combobox", { name: "待办状态" }), "OPEN_TODO");
    await user.type(
      within(form).getByRole("textbox", { name: /夹入条款书签/ }),
      SAMPLE_URI.replace(/[{[]/g, (m) => `${m}${m}`),
    );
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

  it("renders server-side change alert lamp with ZERO /reader/clause N+1 requests and acknowledges via ack_change_alert", async () => {
    const server = createFakeServer();
    server.state.notes["note-1"] = {
      note_id: "note-1",
      scope_type: "ENTERPRISE_PRIVATE",
      enterprise_id: "ent-a",
      note_content: "笔记正文必须完好保留",
      todo_status: "NONE",
      bookmarked_uris: [SAMPLE_URI],
      has_doc_change_alert: false,
      change_alert_hint: "",
    };
    await server.fetch("/api/v1/docs/doc_gb50016_2014", { method: "DELETE" });

    const user = userEvent.setup();
    renderWithServer(<EnterprisePanel />, { server });
    expect(await screen.findByTestId("lamp-note-1")).toBeInTheDocument();
    expect(screen.getByText("笔记正文必须完好保留")).toBeInTheDocument();
    expect(screen.getByTestId("change-alert-summary")).toHaveTextContent("1 条笔记");
    expect(screen.getByTestId("alert-hint-note-1")).toHaveTextContent("已由用户移除");

    // Zero N+1 calls to /api/v1/reader/clause!
    expect(server.calls.some((c) => c.path === "/api/v1/reader/clause")).toBe(false);

    // Acknowledge and clear the yellow lamp
    await user.click(screen.getByRole("button", { name: "已复核·消除黄灯 note-1" }));
    await waitFor(() => expect(screen.queryByTestId("lamp-note-1")).not.toBeInTheDocument());
    expect(screen.queryByTestId("change-alert-summary")).not.toBeInTheDocument();
    const ackCall = server.calls.find((c) => c.method === "PUT" && c.path === "/api/v1/notes");
    expect(ackCall?.body).toMatchObject({
      note_id: "note-1",
      ack_change_alert: true,
    });
  });

  it("sorts yellow-lamp notes to top, filters by scope/todo, and prefills ?bookmark_uri from Reader", async () => {
    const server = createFakeServer();
    server.state.notes["note-normal"] = {
      note_id: "note-normal",
      scope_type: "PERSONAL_GENERAL",
      enterprise_id: null,
      note_content: "普通通用经验",
      todo_status: "DONE",
      bookmarked_uris: [],
      has_doc_change_alert: false,
      change_alert_hint: "",
    };
    server.state.notes["note-alert"] = {
      note_id: "note-alert",
      scope_type: "ENTERPRISE_PRIVATE",
      enterprise_id: "ent-a",
      note_content: "置顶黄灯待办",
      todo_status: "OPEN_TODO",
      bookmarked_uris: [SAMPLE_URI],
      has_doc_change_alert: true,
      change_alert_hint: "标准已换版",
    };
    const user = userEvent.setup();
    renderWithServer(<EnterprisePanel />, {
      server,
      url: `/workbench/enterprise?bookmark_uri=${encodeURIComponent(SAMPLE_URI)}`,
    });

    const list = await screen.findByRole("list", { name: "笔记列表" });
    await waitFor(() => expect(within(list).getAllByTestId(/^note-card-/)).toHaveLength(2));
    const cards = within(list).getAllByTestId(/^note-card-/);
    expect(cards[0]).toHaveAttribute("data-testid", "note-card-note-alert");
    expect(cards[1]).toHaveAttribute("data-testid", "note-card-note-normal");

    // Bookmark URI prefilled into form textarea
    const form = screen.getByRole("form", { name: "笔记表单" });
    expect(within(form).getByRole("textbox", { name: /夹入条款书签/ })).toHaveValue(SAMPLE_URI);

    // Filter by PERSONAL_GENERAL
    await user.click(within(screen.getByTestId("notes-scope-filter")).getByRole("button", { name: "个人通用" }));
    expect(screen.queryByTestId("note-card-note-alert")).not.toBeInTheDocument();
    expect(screen.getByTestId("note-card-note-normal")).toBeInTheDocument();
  });
});
