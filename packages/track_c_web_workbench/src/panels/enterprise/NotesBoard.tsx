import { type FormEvent, useCallback, useEffect, useState } from "react";
import { errorMessage } from "../../api/client";
import type { BookmarkNoteUpsertRequest, NoteRecord } from "../../api/types";
import { useApi, useEnterprises } from "../../app/providers";
import { useRouter } from "../../app/router";
import { Badge, Button, Card, inputCls, Notice } from "../../components/ui";
import { buildReaderSearch } from "../../lib/deeplink";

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

function linkFor(uri: string) {
  return buildReaderSearch(uri.startsWith("omega://") ? { anchorUri: uri } : { clauseId: uri });
}

/** 书签式双层笔记（企业私有 / 个人通用）+ 服务端直出零 N+1 变动小黄灯与一键消灯。 */
export function NotesBoard() {
  const api = useApi();
  const { navigate } = useRouter();
  const { active } = useEnterprises();
  const [notes, setNotes] = useState<NoteRecord[]>([]);
  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [ackingId, setAckingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const activeId = active?.enterprise_id ?? null;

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

  return (
    <Card
      title={`书签笔记与待办${active ? ` · ${active.enterprise_name}` : ""}`}
      actions={<Button onClick={() => void load()}>刷新</Button>}
    >
      {flagged.length > 0 ? (
        <Notice tone="warn">
          <span data-testid="change-alert-summary">💡 {flagged.length} 条笔记的关联条款发生换版或删除，请复核。</span>
        </Notice>
      ) : null}
      <ul className="my-3 space-y-2" aria-label="笔记列表">
        {notes.map((n) => {
          const lamp = Boolean(n.has_doc_change_alert);
          const hint = n.change_alert_hint?.trim() || "关联文档发生换版或删除，请复核笔记内容。";
          return (
            <li
              key={n.note_id}
              className={`rounded border p-3 text-sm ${lamp ? "border-amber-300 bg-amber-50" : "border-slate-200"}`}
            >
              <div className="mb-1 flex flex-wrap items-center gap-2">
                {lamp ? (
                  <span role="img" aria-label="变动提醒" title={hint} data-testid={`lamp-${n.note_id}`}>
                    🟡
                  </span>
                ) : null}
                <Badge tone={n.scope_type === "ENTERPRISE_PRIVATE" ? "info" : "neutral"}>
                  {n.scope_type === "ENTERPRISE_PRIVATE" ? "企业私有" : "个人通用"}
                </Badge>
                {n.todo_status && n.todo_status !== "NONE" ? (
                  <Badge tone={n.todo_status === "DONE" ? "success" : "warn"}>{n.todo_status}</Badge>
                ) : null}
                <div className="ml-auto flex items-center gap-1">
                  {lamp ? (
                    <Button
                      variant="secondary"
                      className="px-2 py-1 text-xs"
                      disabled={ackingId === n.note_id}
                      onClick={() => void acknowledgeAlert(n)}
                      aria-label={`已复核·消除黄灯 ${n.note_id}`}
                    >
                      {ackingId === n.note_id ? "消灯中…" : "已复核·消除黄灯"}
                    </Button>
                  ) : null}
                  <Button variant="ghost" onClick={() => edit(n)}>
                    编辑
                  </Button>
                </div>
              </div>
              {lamp ? (
                <div className="mb-2" data-testid={`alert-hint-${n.note_id}`}>
                  <Badge tone="warn">{hint}</Badge>
                </div>
              ) : null}
              <p className="whitespace-pre-wrap">{n.note_content}</p>
              {(n.bookmarked_uris ?? []).length > 0 ? (
                <ul className="mt-2 space-y-1">
                  {(n.bookmarked_uris ?? []).map((u) => (
                    <li key={u} className="flex flex-wrap items-center gap-2 text-xs">
                      <Button variant="ghost" onClick={() => navigate("reader", linkFor(u))}>
                        🔖 <span className="break-all font-mono">{u}</span>
                      </Button>
                    </li>
                  ))}
                </ul>
              ) : null}
            </li>
          );
        })}
        {notes.length === 0 ? <li className="text-sm text-slate-500">暂无笔记。</li> : null}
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
