import { type FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import { errorMessage } from "../../api/client";
import type { BookmarkNoteUpsertRequest, NoteRecord } from "../../api/types";
import { useApi, useEnterprises } from "../../app/providers";
import { useRouter } from "../../app/router";
import { Button, Card, inputCls, Notice } from "../../components/ui";
import { notifyShellSync } from "../../lib/shellSync";
import { NoteCard } from "./NoteCard";

type Scope = NonNullable<BookmarkNoteUpsertRequest["scope_type"]>;
type Todo = NonNullable<BookmarkNoteUpsertRequest["todo_status"]>;

interface Draft {
  note_id: string | null;
  scope_type: Scope;
  note_content: string;
  todo_status: Todo;
  urisText: string;
}

const EMPTY: Draft = { note_id: null, scope_type: "ENTERPRISE_PRIVATE", note_content: "", todo_status: "NONE", urisText: "" };

export function NotesBoard() {
  const api = useApi();
  const { navigate, search } = useRouter();
  const { active } = useEnterprises();
  const [notes, setNotes] = useState<NoteRecord[]>([]);
  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [scopeFilter, setScopeFilter] = useState<"ALL" | Scope>("ALL");
  const [todoFilter, setTodoFilter] = useState<"ALL" | "OPEN_TODO" | "DONE">("ALL");
  const [ackingId, setAckingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const activeId = active?.enterprise_id ?? null;

  useEffect(() => {
    const params = new URLSearchParams(search.startsWith("?") ? search.slice(1) : search);
    const bookmarkUri = params.get("bookmark_uri")?.trim();
    if (!bookmarkUri) return;
    setDraft((prev) => {
      const lines = prev.urisText.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
      if (lines.includes(bookmarkUri)) return prev;
      return { ...prev, urisText: [...lines, bookmarkUri].join("\n") };
    });
  }, [search]);

  const load = useCallback(async () => {
    try {
      const list = await api.listNotes(activeId);
      setNotes(list);
      setError(null);
    } catch (e) {
      setError(errorMessage(e));
    }
  }, [api, activeId]);

  useEffect(() => {
    void load();
  }, [load]);

  const submit = async (ev: FormEvent) => {
    ev.preventDefault();
    setError(null);
    if (!draft.note_content.trim()) {
      setError("笔记内容不能为空。");
      return;
    }
    if (draft.scope_type === "ENTERPRISE_PRIVATE" && !activeId) {
      setError("企业私有笔记必须绑定 enterprise_id：请先在上方激活一家企业，或改选「个人跨企业通用经验」。");
      return;
    }
    const req: BookmarkNoteUpsertRequest = {
      note_id: draft.note_id,
      scope_type: draft.scope_type,
      enterprise_id: draft.scope_type === "ENTERPRISE_PRIVATE" ? activeId : null,
      note_content: draft.note_content,
      todo_status: draft.todo_status,
      bookmarked_uris: [
        ...new Set(
          draft.urisText
            .split(/\r?\n/)
            .map((s) => s.trim())
            .filter(Boolean),
        ),
      ],
    };
    try {
      const r = await api.upsertNote(req);
      setInfo(`笔记已保存（${r.note_id}）`);
      setDraft(EMPTY);
      await load();
      notifyShellSync();
    } catch (e) {
      setError(errorMessage(e));
    }
  };

  const acknowledgeAlert = async (n: NoteRecord) => {
    setAckingId(n.note_id);
    setError(null);
    try {
      await api.upsertNote({
        note_id: n.note_id,
        scope_type: n.scope_type,
        enterprise_id: n.scope_type === "ENTERPRISE_PRIVATE" ? (n.enterprise_id ?? activeId) : null,
        note_content: n.note_content,
        todo_status: n.todo_status ?? "NONE",
        bookmarked_uris: n.bookmarked_uris ?? [],
        ack_change_alert: true,
      });
      setInfo(`已复核并消除笔记 ${n.note_id} 的变动黄灯提醒。`);
      await load();
      notifyShellSync();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setAckingId(null);
    }
  };

  const edit = (n: NoteRecord) =>
    setDraft({
      note_id: n.note_id,
      scope_type: n.scope_type,
      note_content: n.note_content,
      todo_status: n.todo_status ?? "NONE",
      urisText: (n.bookmarked_uris ?? []).join("\n"),
    });

  const flagged = notes.filter((n) => Boolean(n.has_doc_change_alert));

  const visibleNotes = useMemo(() => {
    return [...notes]
      .filter((n) => (scopeFilter === "ALL" ? true : n.scope_type === scopeFilter))
      .filter((n) => (todoFilter === "ALL" ? true : (n.todo_status ?? "NONE") === todoFilter))
      .sort((a, b) => Number(Boolean(b.has_doc_change_alert)) - Number(Boolean(a.has_doc_change_alert)));
  }, [notes, scopeFilter, todoFilter]);

  return (
    <Card
      title={`书签笔记与待办${active ? ` · ${active.enterprise_name}` : ""}`}
      actions={<Button onClick={() => void load()}>刷新</Button>}
    >
      {flagged.length > 0 ? (
        <div className="mb-2.5">
          <Notice tone="warn">
            <span data-testid="change-alert-summary">
              {flagged.length} 条笔记的关联条款发生换版或删除，已置顶黄灯提醒，请复核。
            </span>
          </Notice>
        </div>
      ) : null}

      <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2 rounded-md border border-[#E1E3E1] bg-[#F8FAFD] px-2.5 py-1.5 text-[11.5px]">
        <fieldset className="inline-flex items-center gap-1" aria-label="笔记归属筛选" data-testid="notes-scope-filter">
          {([
            ["ALL", "全部归属"],
            ["ENTERPRISE_PRIVATE", "企业私有"],
            ["PERSONAL_GENERAL", "个人通用"],
          ] as const).map(([val, lbl]) => (
            <button
              key={val}
              type="button"
              onClick={() => setScopeFilter(val)}
              className={`rounded px-2 py-0.5 font-medium transition-colors ${
                scopeFilter === val ? "bg-[#D3E3FD] text-[#041E49]" : "text-[#444746] hover:bg-[#E4ECF7]"
              }`}
            >
              {lbl}
            </button>
          ))}
        </fieldset>
        <fieldset className="inline-flex items-center gap-1" aria-label="待办状态筛选" data-testid="notes-todo-filter">
          {([
            ["ALL", "全部状态"],
            ["OPEN_TODO", "待办 OPEN_TODO"],
            ["DONE", "已办 DONE"],
          ] as const).map(([val, lbl]) => (
            <button
              key={val}
              type="button"
              onClick={() => setTodoFilter(val)}
              className={`rounded px-2 py-0.5 font-medium transition-colors ${
                todoFilter === val ? "bg-[#D3E3FD] text-[#041E49]" : "text-[#444746] hover:bg-[#E4ECF7]"
              }`}
            >
              {lbl}
            </button>
          ))}
        </fieldset>
      </div>

      <ul className="my-2.5 space-y-2" aria-label="笔记列表">
        {visibleNotes.map((n) => (
          <NoteCard
            key={n.note_id}
            note={n}
            acking={ackingId === n.note_id}
            onAcknowledge={(item) => void acknowledgeAlert(item)}
            onEdit={edit}
            onOpenBookmark={(targetSearch) => navigate("reader", targetSearch)}
          />
        ))}
        {visibleNotes.length === 0 ? (
          <li className="rounded-md border border-dashed border-[#C4C7C5] bg-[#F8FAFD] py-3 text-center text-[12.5px] text-[#747775]">
            暂无匹配笔记。
          </li>
        ) : null}
      </ul>
      <form className="space-y-2 border-t border-slate-100 pt-3" onSubmit={submit} aria-label="笔记表单">
        <fieldset className="flex flex-wrap gap-4 text-sm">
          <legend className="mb-1 text-xs text-slate-500">归属层</legend>
          <label className="flex items-center gap-1">
            <input
              type="radio"
              name="scope_type"
              checked={draft.scope_type === "ENTERPRISE_PRIVATE"}
              onChange={() => setDraft((d) => ({ ...d, scope_type: "ENTERPRISE_PRIVATE" }))}
            />
            当前企业私有笔记 / 整改待办
          </label>
          <label className="flex items-center gap-1">
            <input
              type="radio"
              name="scope_type"
              checked={draft.scope_type === "PERSONAL_GENERAL"}
              onChange={() => setDraft((d) => ({ ...d, scope_type: "PERSONAL_GENERAL" }))}
            />
            个人跨企业通用经验
          </label>
        </fieldset>
        <label className="flex flex-col gap-1 text-sm">
          笔记内容
          <textarea
            className={`${inputCls} h-20`}
            value={draft.note_content}
            onChange={(e) => setDraft((d) => ({ ...d, note_content: e.target.value }))}
          />
        </label>
        <div className="grid gap-2 md:grid-cols-3">
          <label className="flex flex-col gap-1 text-sm">
            待办状态
            <select
              className={inputCls}
              value={draft.todo_status}
              onChange={(e) => setDraft((d) => ({ ...d, todo_status: e.target.value as Todo }))}
            >
              <option value="NONE">NONE</option>
              <option value="OPEN_TODO">OPEN_TODO</option>
              <option value="DONE">DONE</option>
            </select>
          </label>
          <label className="flex flex-col gap-1 text-sm md:col-span-2">
            夹入条款书签（omega:// 锚点或 clause_id，每行一个）
            <textarea
              className={`${inputCls} h-16 font-mono`}
              value={draft.urisText}
              onChange={(e) => setDraft((d) => ({ ...d, urisText: e.target.value }))}
            />
          </label>
        </div>
        <div className="flex gap-2">
          <Button type="submit" variant="primary">
            {draft.note_id ? "保存笔记" : "新建笔记"}
          </Button>
          {draft.note_id ? <Button onClick={() => setDraft(EMPTY)}>取消编辑</Button> : null}
        </div>
        {error ? <Notice tone="error">{error}</Notice> : null}
        {info ? <Notice tone="success">{info}</Notice> : null}
      </form>
    </Card>
  );
}
