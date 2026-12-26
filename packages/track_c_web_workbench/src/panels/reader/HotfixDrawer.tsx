import { type FormEvent, useEffect, useState } from "react";
import { errorMessage } from "../../api/client";
import type { EvidenceClauseHit, HotfixRequest, HotfixResult } from "../../api/types";
import { useApi } from "../../app/providers";
import { Button, inputCls, Notice } from "../../components/ui";
import type { Bbox } from "../../lib/deeplink";

type OpType = NonNullable<HotfixRequest["op_type"]>;
type BboxTupleStrings = [string, string, string, string];

export interface HotfixDrawerProps {
  clause: EvidenceClauseHit;
  defaultBbox?: Bbox;
  pickedBbox?: Bbox | null;
  canvasSelectActive: boolean;
  onCanvasSelectActiveChange: (active: boolean) => void;
  onCropBboxChange?: (bbox: Bbox | null) => void;
  onClose: () => void;
  onApplied: (result: HotfixResult) => void | Promise<void>;
}

function bboxToStrings(bbox?: Bbox | null): BboxTupleStrings {
  if (!bbox) return ["", "", "", ""];
  return [String(bbox[0]), String(bbox[1]), String(bbox[2]), String(bbox[3])];
}

function parseCoords(coords: BboxTupleStrings): Bbox | null {
  if (coords.some((s) => s.trim() === "")) return null;
  const nums = coords.map(Number);
  if (!nums.every((n) => Number.isFinite(n))) return null;
  const [x0, y0, x1, y1] = nums as Bbox;
  if (x0 < 0 || y0 < 0 || x1 > 1 || y1 > 1 || x1 <= x0 || y1 <= y0) return null;
  return [x0, y0, x1, y1];
}

/** Side drawer for in-place dual-mode hotfix (TEXT_FIX / IMAGE_TO_TEXT) via POST /api/v1/reader/hotfix. */
export function HotfixDrawer({
  clause,
  defaultBbox,
  pickedBbox,
  canvasSelectActive,
  onCanvasSelectActiveChange,
  onCropBboxChange,
  onClose,
  onApplied,
}: HotfixDrawerProps) {
  const api = useApi();
  const [mode, setMode] = useState<OpType>("TEXT_FIX");
  const [text, setText] = useState(clause.body_text);
  const [coords, setCoords] = useState<BboxTupleStrings>(() => bboxToStrings(defaultBbox));
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!pickedBbox) return;
    setCoords(bboxToStrings(pickedBbox));
  }, [pickedBbox]);

  const switchMode = (next: OpType) => {
    setMode(next);
    if (next === "IMAGE_TO_TEXT") {
      onCanvasSelectActiveChange(true);
      const parsed = parseCoords(coords);
      if (parsed) onCropBboxChange?.(parsed);
    } else {
      onCanvasSelectActiveChange(false);
    }
  };

  const toggleCanvasPicker = () => {
    if (mode !== "IMAGE_TO_TEXT") {
      setMode("IMAGE_TO_TEXT");
      onCanvasSelectActiveChange(true);
      const parsed = parseCoords(coords);
      if (parsed) onCropBboxChange?.(parsed);
      return;
    }
    onCanvasSelectActiveChange(!canvasSelectActive);
  };

  const updateCoord = (idx: 0 | 1 | 2 | 3, value: string) => {
    const next: BboxTupleStrings = [...coords];
    next[idx] = value;
    setCoords(next);
    const parsed = parseCoords(next);
    onCropBboxChange?.(parsed);
  };

  const submit = async (ev: FormEvent) => {
    ev.preventDefault();
    setError(null);
    if (!text.trim()) {
      setError("修正后的正文不能为空。");
      return;
    }
    let crop: number[] = [];
    if (mode === "IMAGE_TO_TEXT") {
      const b = parseCoords(coords);
      if (!b) {
        setError("IMAGE_TO_TEXT 需要有效的框选区域 crop_bbox（4 个归一化数 0~1，满足 x0 < x1 且 y0 < y1）。");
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
      className="z-20 flex max-h-[52vh] w-full shrink-0 flex-col gap-2.5 overflow-y-auto border-t border-[#E1E3E1] bg-white p-3.5 shadow-lg"
    >
      <div className="flex items-center justify-between border-b border-[#E1E3E1] pb-2">
        <h2 className="text-[13px] font-semibold text-[#1F1F1F]">
          原地热修 · <span className="font-mono text-[#0B57D0]">{clause.clause_path || clause.clause_id}</span>
        </h2>
        <Button variant="ghost" className="px-2 py-0.5 text-[11.5px]" onClick={onClose}>
          关闭
        </Button>
      </div>
      <form className="flex flex-col gap-2.5" onSubmit={submit}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <fieldset className="flex flex-wrap gap-3 text-[12px] text-[#1F1F1F]">
            <legend className="sr-only">热修模式 op_type</legend>
            <label className="flex cursor-pointer items-center gap-1">
              <input
                type="radio"
                name="op_type"
                className="accent-[#0B57D0]"
                checked={mode === "TEXT_FIX"}
                onChange={() => switchMode("TEXT_FIX")}
              />
              <span>TEXT_FIX 改错字</span>
            </label>
            <label className="flex cursor-pointer items-center gap-1">
              <input
                type="radio"
                name="op_type"
                className="accent-[#0B57D0]"
                checked={mode === "IMAGE_TO_TEXT"}
                onChange={() => switchMode("IMAGE_TO_TEXT")}
              />
              <span>IMAGE_TO_TEXT 误切图补录</span>
            </label>
          </fieldset>
          <Button
            variant={canvasSelectActive ? "tonal" : "secondary"}
            aria-pressed={canvasSelectActive}
            onClick={toggleCanvasPicker}
          >
            {canvasSelectActive ? "退出画布框选（拖拽中）" : "在 PDF 画布框选区域"}
          </Button>
        </div>
        {mode === "IMAGE_TO_TEXT" ? (
          <fieldset className="space-y-1 rounded-md border border-[#D3E3FD] bg-[#F0F4F9] p-2 text-[12px]">
            <legend className="px-1 text-[11px] font-medium text-[#041E49]">
              框选区域 crop_bbox（TOPLEFT 归一化 0~1，支持画布拖拽或微调）
            </legend>
            <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-4">
              {(["x0", "y0", "x1", "y1"] as const).map((axis, idx) => (
                <label key={axis} className="flex flex-col gap-0.5 font-mono text-[11px] text-[#444746]">
                  {axis}
                  <input
                    type="number"
                    step="0.0001"
                    min={0}
                    max={1}
                    aria-label={`crop_bbox ${axis}`}
                    className={`${inputCls} font-mono tabular-nums`}
                    value={coords[idx as 0 | 1 | 2 | 3]}
                    onChange={(e) => updateCoord(idx as 0 | 1 | 2 | 3, e.target.value)}
                  />
                </label>
              ))}
            </div>
          </fieldset>
        ) : null}
        <div className="grid gap-2 md:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
          <label className="flex flex-col gap-1 text-[12px] font-medium text-[#444746]">
            修正后的条款正文 patched_text
            <textarea className={`${inputCls} h-24`} value={text} onChange={(e) => setText(e.target.value)} />
          </label>
          <label className="flex flex-col gap-1 text-[12px] font-medium text-[#444746]">
            操作备注 operator_note
            <input className={inputCls} value={note} onChange={(e) => setNote(e.target.value)} />
          </label>
        </div>
        {error ? <Notice tone="error">{error}</Notice> : null}
        <Button type="submit" variant="primary" disabled={busy}>
          {busy ? "同步中…" : "提交热修并同步"}
        </Button>
      </form>
    </aside>
  );
}
