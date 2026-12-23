import { type FormEvent, useState } from "react";
import { errorMessage } from "../../api/client";
import type { EvidenceClauseHit, HotfixRequest, HotfixResult } from "../../api/types";
import { useApi } from "../../app/providers";
import { Button, inputCls, Notice } from "../../components/ui";
import { type Bbox, parseBbox } from "../../lib/deeplink";

type OpType = NonNullable<HotfixRequest["op_type"]>;

export interface HotfixDrawerProps {
  clause: EvidenceClauseHit;
  defaultBbox?: Bbox;
  onClose: () => void;
  onApplied: (result: HotfixResult) => void | Promise<void>;
}

/** Side drawer for in-place dual-mode hotfix (TEXT_FIX / IMAGE_TO_TEXT) via POST /api/v1/reader/hotfix. */
export function HotfixDrawer({ clause, defaultBbox, onClose, onApplied }: HotfixDrawerProps) {
  const api = useApi();
  const [mode, setMode] = useState<OpType>("TEXT_FIX");
  const [text, setText] = useState(clause.body_text);
  const [bboxText, setBboxText] = useState(defaultBbox ? defaultBbox.join(", ") : "");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (ev: FormEvent) => {
    ev.preventDefault();
    setError(null);
    if (!text.trim()) {
      setError("修正后的正文不能为空。");
      return;
    }
    let crop: number[] = [];
    if (mode === "IMAGE_TO_TEXT") {
      const b = parseBbox(bboxText);
      if (!b) {
        setError("IMAGE_TO_TEXT 需要有效的框选区域 crop_bbox（4 个数：x0, y0, x1, y1）。");
        return;
      }
      crop = b;
    }
    const req: HotfixRequest = {
      clause_id: clause.clause_id,
      anchor_uri: clause.anchor_uri,
      op_type: mode,
      patched_text: text,
      crop_bbox: crop,
      operator_note: note,
    };
    setBusy(true);
    try {
      const res = await api.applyHotfix(req);
      await onApplied(res);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <aside
      aria-label="原地热修抽屉"
      className="fixed inset-y-0 right-0 z-20 flex w-full max-w-md flex-col gap-3 overflow-y-auto border-l border-slate-200 bg-white p-4 shadow-xl"
    >
      <div className="flex items-center justify-between">
        <h2 className="text-base font-semibold">原地热修 · {clause.clause_path || clause.clause_id}</h2>
        <Button variant="ghost" onClick={onClose}>
          关闭
        </Button>
      </div>
      <form className="flex flex-col gap-3" onSubmit={submit}>
        <fieldset className="flex gap-4 text-sm">
          <legend className="mb-1 text-xs text-slate-500">热修模式 op_type</legend>
          <label className="flex items-center gap-1">
            <input type="radio" name="op_type" checked={mode === "TEXT_FIX"} onChange={() => setMode("TEXT_FIX")} />
            TEXT_FIX 改错字
          </label>
          <label className="flex items-center gap-1">
            <input type="radio" name="op_type" checked={mode === "IMAGE_TO_TEXT"} onChange={() => setMode("IMAGE_TO_TEXT")} />
            IMAGE_TO_TEXT 误切图补录
          </label>
        </fieldset>
        {mode === "IMAGE_TO_TEXT" ? (
          <label className="flex flex-col gap-1 text-sm">
            框选区域 crop_bbox（归一化 x0, y0, x1, y1）
            <input className={`${inputCls} font-mono`} value={bboxText} onChange={(e) => setBboxText(e.target.value)} />
          </label>
        ) : null}
        <label className="flex flex-col gap-1 text-sm">
          修正后的条款正文 patched_text
          <textarea className={`${inputCls} h-48`} value={text} onChange={(e) => setText(e.target.value)} />
        </label>
        <label className="flex flex-col gap-1 text-sm">
          操作备注 operator_note
          <input className={inputCls} value={note} onChange={(e) => setNote(e.target.value)} />
        </label>
        {error ? <Notice tone="error">{error}</Notice> : null}
        <Button type="submit" variant="primary" disabled={busy}>
          {busy ? "同步中…" : "提交热修并同步"}
        </Button>
      </form>
    </aside>
  );
}
