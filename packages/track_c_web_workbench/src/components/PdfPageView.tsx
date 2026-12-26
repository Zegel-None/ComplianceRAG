import { useEffect, useRef, useState } from "react";
import { bboxToOverlay, normalizeDragRect } from "../lib/bbox";
import type { Bbox, CoordOrigin } from "../lib/deeplink";
import { RedLocatingArrow } from "./icons";
import { PdfExtraPageCanvas } from "./PdfExtraPageCanvas";

export interface PdfPageViewProps {
  /** Raw PDF bytes (from GET /api/v1/reader/raw-pdf/{doc_id}); null = not loaded yet. */
  data: ArrayBuffer | null;
  pageNumber: number;
  highlights?: Bbox[];
  siblingHighlights?: Bbox[];
  showRedArrow?: boolean;
  scrollMode?: "single" | "continuous";
  origin?: CoordOrigin;
  scale?: number;
  label?: string;
  /** Enable mouse drag-to-select a TOPLEFT normalized [x0, y0, x1, y1] region. */
  selectable?: boolean;
  /** Currently selected normalized TOPLEFT region shown as a dashed overlay. */
  selectedBbox?: Bbox | null;
  /** Fired when user finishes dragging a valid region on the PDF canvas. */
  onSelectBbox?: (bbox: Bbox) => void;
  onNumPages?: (numPages: number) => void;
  onPageSelect?: (page: number) => void;
}

type ViewState =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "ready"; numPages: number; width: number; height: number; baseW: number; baseH: number }
  | { kind: "out_of_range"; numPages: number }
  | { kind: "error"; message: string };

interface DragState {
  startX: number;
  startY: number;
  currentX: number;
  currentY: number;
  stageWidth: number;
  stageHeight: number;
}

/** Single-page pdf.js renderer with BBox highlight overlay and optional drag-to-select crop box. */
export function PdfPageView({
  data,
  pageNumber,
  highlights = [],
  siblingHighlights = [],
  showRedArrow = true,
  scrollMode = "single",
  origin = "TOPLEFT",
  scale = 1.4,
  label,
  selectable = false,
  selectedBbox = null,
  onSelectBbox,
  onNumPages,
  onPageSelect,
}: PdfPageViewProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const stageRef = useRef<HTMLDivElement>(null);
  const [state, setState] = useState<ViewState>({ kind: "idle" });
  const [drag, setDrag] = useState<DragState | null>(null);
  const dragRef = useRef<DragState | null>(null);
  const onSelectRef = useRef(onSelectBbox);
  onSelectRef.current = onSelectBbox;
  const onNumPagesRef = useRef(onNumPages);
  onNumPagesRef.current = onNumPages;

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
          onNumPagesRef.current?.(doc.numPages);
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

  useEffect(() => {
    if (!selectable) {
      dragRef.current = null;
      setDrag(null);
    }
  }, [selectable]);

  const isDragging = drag !== null;

  useEffect(() => {
    if (!isDragging) return;
    const onWindowMove = (ev: MouseEvent) => {
      const active = dragRef.current;
      const stage = stageRef.current;
      if (!active || !stage) return;
      const rect = stage.getBoundingClientRect();
      const stageWidth = rect.width > 0 ? rect.width : active.stageWidth;
      const stageHeight = rect.height > 0 ? rect.height : active.stageHeight;
      const next: DragState = {
        ...active,
        currentX: ev.clientX - rect.left,
        currentY: ev.clientY - rect.top,
        stageWidth,
        stageHeight,
      };
      dragRef.current = next;
      setDrag(next);
    };
    const onWindowUp = (ev: MouseEvent) => {
      const active = dragRef.current;
      const stage = stageRef.current;
      dragRef.current = null;
      setDrag(null);
      if (!active || !stage) return;
      const rect = stage.getBoundingClientRect();
      const stageWidth = rect.width > 0 ? rect.width : active.stageWidth;
      const stageHeight = rect.height > 0 ? rect.height : active.stageHeight;
      const endX = ev.clientX - rect.left;
      const endY = ev.clientY - rect.top;
      const bbox = normalizeDragRect(active.startX, active.startY, endX, endY, stageWidth, stageHeight);
      if (bbox) onSelectRef.current?.(bbox);
    };
    window.addEventListener("mousemove", onWindowMove);
    window.addEventListener("mouseup", onWindowUp);
    return () => {
      window.removeEventListener("mousemove", onWindowMove);
      window.removeEventListener("mouseup", onWindowUp);
    };
  }, [isDragging]);

  const readyWidth = state.kind === "ready" ? state.width : 0;
  const readyHeight = state.kind === "ready" ? state.height : 0;
  const stageReady = state.kind === "ready";

  useEffect(() => {
    if (!selectable || !stageReady) return;
    const stage = stageRef.current;
    if (!stage) return;
    const onMouseDown = (ev: MouseEvent) => {
      if (ev.button !== 0) return;
      ev.preventDefault();
      const rect = stage.getBoundingClientRect();
      const stageWidth = rect.width > 0 ? rect.width : readyWidth;
      const stageHeight = rect.height > 0 ? rect.height : readyHeight;
      const startX = ev.clientX - rect.left;
      const startY = ev.clientY - rect.top;
      const next: DragState = {
        startX,
        startY,
        currentX: startX,
        currentY: startY,
        stageWidth,
        stageHeight,
      };
      dragRef.current = next;
      setDrag(next);
    };
    stage.addEventListener("mousedown", onMouseDown);
    return () => stage.removeEventListener("mousedown", onMouseDown);
  }, [selectable, stageReady, readyWidth, readyHeight]);

  const overlays =
    state.kind === "ready"
      ? highlights
          .map((b) => bboxToOverlay(b, origin, { width: state.baseW, height: state.baseH }))
          .filter((r) => r !== null)
      : [];
  const siblingOverlays =
    state.kind === "ready"
      ? siblingHighlights
          .map((b) => bboxToOverlay(b, origin, { width: state.baseW, height: state.baseH }))
          .filter((r) => r !== null)
      : [];

  const beforePages: number[] = [];
  const afterPages: number[] = [];
  if (scrollMode === "continuous" && state.kind === "ready" && state.numPages > 1) {
    for (let p = Math.max(1, pageNumber - 2); p < pageNumber; p += 1) beforePages.push(p);
    for (let p = pageNumber + 1; p <= Math.min(state.numPages, pageNumber + 2); p += 1) afterPages.push(p);
  }

  const liveDragBbox = drag
    ? normalizeDragRect(drag.startX, drag.startY, drag.currentX, drag.currentY, drag.stageWidth, drag.stageHeight)
    : null;
  const liveDragOverlay = liveDragBbox ? bboxToOverlay(liveDragBbox, "TOPLEFT") : null;
  const committedOverlay =
    !liveDragOverlay && selectedBbox ? bboxToOverlay(selectedBbox, "TOPLEFT") : null;

  return (
    <div className="mx-auto flex w-full flex-col gap-2.5" data-testid="pdf-page-view" data-scroll-mode={scrollMode}>
      {beforePages.map((p) => (
        <PdfExtraPageCanvas key={p} data={data} pageNumber={p} scale={scale} onActivatePage={onPageSelect} />
      ))}
      <div className="mx-auto flex w-full flex-wrap items-center justify-between gap-2 text-[11.5px] text-[#444746]" style={state.kind === "ready" ? { maxWidth: state.width } : undefined}>
        <span className="font-mono tabular-nums">
          {label ? `${label} · ` : ""}第 {pageNumber} 页
          {state.kind === "ready" ? ` / 共 ${state.numPages} 页` : ""}
        </span>
        {selectable ? (
          <span className="rounded bg-[#D3E3FD] px-2 py-0.5 font-medium text-[#041E49]" data-testid="pdf-select-hint">
            拖拽框选模式已开启：按住左键在页面上划定补录区域
          </span>
        ) : null}
      </div>
      {state.kind === "loading" ? <div className="text-[12.5px] text-[#747775]">正在离线渲染 PDF…</div> : null}
      {state.kind === "out_of_range" ? (
        <div role="alert" className="rounded border border-[#F9AB00] bg-[#FEF7E0] p-2 text-[12.5px] text-[#B06000]">
          目标页码 {pageNumber} 超出原件范围（共 {state.numPages} 页），已保留条款正文与高亮坐标供核对。
        </div>
      ) : null}
      {state.kind === "error" ? (
        <div role="alert" className="rounded border border-[#F2B8B5] bg-[#FCE8E6] p-2 text-[12.5px] text-[#B3261E]">
          PDF 渲染失败：{state.message}
        </div>
      ) : null}
      <div
        ref={stageRef}
        data-testid="pdf-canvas-stage"
        className={`relative mx-auto w-full overflow-hidden rounded-xs border border-[#C4C7C5] bg-white shadow-sm ${
          selectable ? "cursor-crosshair select-none ring-2 ring-[#0B57D0]" : ""
        }`}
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
            className="pointer-events-none absolute border border-[#D93025]/75 bg-[#D93025]/10"
            style={{ left: `${r.left}%`, top: `${r.top}%`, width: `${r.width}%`, height: `${r.height}%` }}
          />
        ))}
        {showRedArrow && overlays[0] ? (
          <div
            data-testid="pdf-red-arrow"
            className="pointer-events-none absolute left-1 z-10 -translate-y-1/2 drop-shadow-xs"
            style={{ top: `${overlays[0].top + overlays[0].height / 2}%` }}
          >
            <RedLocatingArrow />
          </div>
        ) : null}
        {showRedArrow
          ? [...overlays.slice(1), ...siblingOverlays].map((r) => (
              <div
                key={`sib-${r.left}-${r.top}`}
                data-testid="pdf-sibling-red-arrow"
                className="pointer-events-none absolute left-1 z-10 -translate-y-1/2"
                style={{ top: `${r.top + r.height / 2}%` }}
              >
                <RedLocatingArrow muted />
              </div>
            ))
          : null}
        {committedOverlay ? (
          <div
            data-testid="selected-crop-box"
            className="pointer-events-none absolute border-2 border-dashed border-[#0B57D0] bg-[#0B57D0]/12"
            style={{
              left: `${committedOverlay.left}%`,
              top: `${committedOverlay.top}%`,
              width: `${committedOverlay.width}%`,
              height: `${committedOverlay.height}%`,
            }}
          />
        ) : null}
        {liveDragOverlay ? (
          <div
            data-testid="drag-selection-box"
            className="pointer-events-none absolute border-2 border-dashed border-[#0B57D0] bg-[#0B57D0]/15"
            style={{
              left: `${liveDragOverlay.left}%`,
              top: `${liveDragOverlay.top}%`,
              width: `${liveDragOverlay.width}%`,
              height: `${liveDragOverlay.height}%`,
            }}
          />
        ) : null}
      </div>
      {afterPages.map((p) => (
        <PdfExtraPageCanvas key={p} data={data} pageNumber={p} scale={scale} onActivatePage={onPageSelect} />
      ))}
    </div>
  );
}
