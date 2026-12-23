import { useEffect, useRef, useState } from "react";
import { bboxToOverlay } from "../lib/bbox";
import type { Bbox, CoordOrigin } from "../lib/deeplink";

export interface PdfPageViewProps {
  /** Raw PDF bytes (from GET /api/v1/reader/raw-pdf/{doc_id}); null = not loaded yet. */
  data: ArrayBuffer | null;
  pageNumber: number;
  highlights?: Bbox[];
  origin?: CoordOrigin;
  scale?: number;
  label?: string;
}

type ViewState =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "ready"; numPages: number; width: number; height: number; baseW: number; baseH: number }
  | { kind: "out_of_range"; numPages: number }
  | { kind: "error"; message: string };

/** Single-page pdf.js renderer with BBox highlight overlay (TOPLEFT normalized by default). */
export function PdfPageView({ data, pageNumber, highlights = [], origin = "TOPLEFT", scale = 1.4, label }: PdfPageViewProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [state, setState] = useState<ViewState>({ kind: "idle" });

  useEffect(() => {
    if (!data) {
      setState({ kind: "idle" });
      return;
    }
    let cancelled = false;
    let destroy: (() => void) | undefined;
    setState({ kind: "loading" });
    (async () => {
      try {
        const { openPdf } = await import("../lib/pdfjs");
        const task = openPdf(data);
        destroy = () => void task.destroy();
        if (cancelled) return;
        const doc = await task.promise;
        if (cancelled) return;
        if (pageNumber < 1 || pageNumber > doc.numPages) {
          setState({ kind: "out_of_range", numPages: doc.numPages });
          return;
        }
        const page = await doc.getPage(pageNumber);
        const base = page.getViewport({ scale: 1 });
        const viewport = page.getViewport({ scale });
        const canvas = canvasRef.current;
        if (cancelled || !canvas) return;
        const ctx = canvas.getContext("2d");
        if (!ctx) throw new Error("Canvas 2D 不可用");
        canvas.width = Math.floor(viewport.width);
        canvas.height = Math.floor(viewport.height);
        await page.render({ canvas, canvasContext: ctx, viewport }).promise;
        page.cleanup();
        if (!cancelled) {
          setState({
            kind: "ready",
            numPages: doc.numPages,
            width: viewport.width,
            height: viewport.height,
            baseW: base.width,
            baseH: base.height,
          });
        }
      } catch (e) {
        if (!cancelled) setState({ kind: "error", message: e instanceof Error ? e.message : String(e) });
      }
    })();
    return () => {
      cancelled = true;
      destroy?.();
    };
  }, [data, pageNumber, scale]);

  const overlays =
    state.kind === "ready"
      ? highlights
          .map((b) => bboxToOverlay(b, origin, { width: state.baseW, height: state.baseH }))
          .filter((r) => r !== null)
      : [];

  return (
    <div className="flex flex-col gap-2" data-testid="pdf-page-view">
      <div className="text-xs text-slate-500">
        {label ? `${label} · ` : ""}第 {pageNumber} 页
        {state.kind === "ready" ? ` / 共 ${state.numPages} 页` : ""}
      </div>
      {state.kind === "loading" ? <div className="text-sm text-slate-500">正在离线渲染 PDF…</div> : null}
      {state.kind === "out_of_range" ? (
        <div role="alert" className="rounded border border-amber-200 bg-amber-50 p-2 text-sm text-amber-900">
          目标页码 {pageNumber} 超出原件范围（共 {state.numPages} 页），已保留条款正文与高亮坐标供核对。
        </div>
      ) : null}
      {state.kind === "error" ? (
        <div role="alert" className="rounded border border-rose-200 bg-rose-50 p-2 text-sm text-rose-800">
          PDF 渲染失败：{state.message}
        </div>
      ) : null}
      <div
        className="relative w-full overflow-hidden border border-slate-300 bg-white shadow"
        style={
          state.kind === "ready"
            ? { maxWidth: state.width, aspectRatio: `${state.width} / ${state.height}` }
            : { display: "none" }
        }
      >
        <canvas ref={canvasRef} className="block h-full w-full" />
        {overlays.map((r) => (
          <div
            key={`${r.left}-${r.top}-${r.width}-${r.height}`}
            data-testid="bbox-highlight"
            className="pointer-events-none absolute border-2 border-amber-500 bg-amber-300/30"
            style={{ left: `${r.left}%`, top: `${r.top}%`, width: `${r.width}%`, height: `${r.height}%` }}
          />
        ))}
      </div>
    </div>
  );
}
