import type { NoteRecord } from "../../api/types";
import { AlertTriangleIcon } from "../../components/icons";
import { Badge, Button } from "../../components/ui";
import { buildReaderSearch } from "../../lib/deeplink";

function linkFor(uri: string): string {
  return buildReaderSearch(uri.startsWith("omega://") ? { anchorUri: uri } : { clauseId: uri });
}

export function NoteCard({
  note,
  acking,
  onAcknowledge,
  onEdit,
  onOpenBookmark,
}: {
  note: NoteRecord;
  acking: boolean;
  onAcknowledge: (n: NoteRecord) => void;
  onEdit: (n: NoteRecord) => void;
  onOpenBookmark: (search: string) => void;
}) {
  const lamp = Boolean(note.has_doc_change_alert);
  const hint = note.change_alert_hint?.trim() || "关联文档发生换版或删除，请复核笔记内容。";

  return (
    <li
      data-testid={`note-card-${note.note_id}`}
      className={`rounded-md border p-3 text-[12.5px] transition-colors ${
        lamp ? "border-[#F9AB00] bg-[#FEF7E0]" : "border-[#E1E3E1] bg-white hover:bg-[#F8FAFD]"
      }`}
    >
      <div className="mb-1.5 flex flex-wrap items-center gap-1.5">
        {lamp ? (
          <span
            role="img"
            aria-label="变动提醒"
            title={hint}
            data-testid={`lamp-${note.note_id}`}
            className="inline-flex items-center gap-1 rounded bg-[#F9AB00]/25 px-1.5 py-0.5 text-[11px] font-semibold text-[#B06000]"
          >
            <AlertTriangleIcon className="h-3.5 w-3.5 text-[#B06000]" />
            <span>变动黄灯</span>
          </span>
        ) : null}
        <Badge tone={note.scope_type === "ENTERPRISE_PRIVATE" ? "info" : "neutral"}>
          {note.scope_type === "ENTERPRISE_PRIVATE" ? "企业私有" : "个人通用"}
        </Badge>
        {note.todo_status && note.todo_status !== "NONE" ? (
          <Badge tone={note.todo_status === "DONE" ? "success" : "warn"}>{note.todo_status}</Badge>
        ) : null}
        <span className="font-mono text-[11px] text-[#747775]">{note.note_id}</span>
        <div className="ml-auto flex items-center gap-1">
          {lamp ? (
            <Button
              variant="secondary"
              className="border-[#F9AB00] bg-white px-2 py-0.5 text-[11.5px] text-[#B06000] hover:bg-[#FDEFC3]"
              disabled={acking}
              onClick={() => onAcknowledge(note)}
              aria-label={`已复核·消除黄灯 ${note.note_id}`}
            >
              {acking ? "消灯中…" : "✓ 已复核·消除黄灯"}
            </Button>
          ) : null}
          <Button variant="ghost" className="px-2 py-0.5 text-[11.5px]" onClick={() => onEdit(note)}>
            编辑
          </Button>
        </div>
      </div>

      {lamp ? (
        <div
          className="mb-2 rounded border border-[#F9AB00]/60 bg-white/80 px-2.5 py-1.5 text-[12px] text-[#B06000]"
          data-testid={`alert-hint-${note.note_id}`}
        >
          {hint}
        </div>
      ) : null}

      <p className="whitespace-pre-wrap leading-relaxed text-[#1F1F1F]">{note.note_content}</p>

      {(note.bookmarked_uris ?? []).length > 0 ? (
        <ul className="mt-2 flex flex-wrap gap-1.5">
          {(note.bookmarked_uris ?? []).map((u) => (
            <li key={u}>
              <button
                type="button"
                onClick={() => onOpenBookmark(linkFor(u))}
                className="inline-flex max-w-full items-center gap-1 rounded border border-[#D3E3FD] bg-[#F0F4F9] px-2 py-0.5 text-left font-mono text-[11.5px] text-[#0B57D0] transition-colors hover:bg-[#D3E3FD] hover:text-[#041E49]"
              >
                <span className="break-all">{u}</span>
              </button>
            </li>
          ))}
        </ul>
      ) : null}
    </li>
  );
}
