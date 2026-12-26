import { useRef } from "react";
import { PdfPageView } from "../../components/PdfPageView";
import { bboxToOverlay } from "../../lib/bbox";
import { type Bbox, parseBbox } from "../../lib/deeplink";
import { OCR_REASON_LABEL } from "./OcrDiagnosticBar";
import {
  isTwinBoxVisible,
  normalizeSemanticKind,
  resolveTwinBoxClasses,
  SEMANTIC_PALETTE,
  type TwinLayerMode,
  type TwinManifestPage,
  type TwinOverlayBox,
} from "./OcrSemanticPalette";

export function makeTwinBoxId(pageNo: number, box: TwinOverlayBox): string {
  const coords = (box.bbox ?? []).map((n) => Number(n).toFixed(4)).join("_");
  const tag = box.alert_id || box.clause_id || (box.text ?? "").slice(0, 12);
  return `p${pageNo}_${coords}_${tag}`;
}

export interface OcrTwinSemanticCanvasProps {
  currentPage: TwinManifestPage;
  rawPdf: ArrayBuffer | null;
  reconPdf: ArrayBuffer | null;
  zoom: number;
  layerMode: TwinLayerMode;
  showAutoFixed: boolean;
  rescueMode: boolean;
  selectedBoxId: string | null;
  hoveredBoxId: string | null;
  rescuedBbox: Bbox | null;
  linkedLeftHighlights: Bbox[];
  onSelectBox: (boxId: string | null) => void;
  onHoverBox: (boxId: string | null) => void;
  onSelectRescueBbox: (bbox: Bbox) => void;
}

export function OcrTwinSemanticCanvas(p: OcrTwinSemanticCanvasProps) {
  const leftScrollRef = useRef<HTMLDivElement>(null);
  const rightScrollRef = useRef<HTMLDivElement>(null);
  const syncLockRef = useRef<"left" | "right" | null>(null);

  const syncScroll = (source: "left" | "right") => {
    if (syncLockRef.current && syncLockRef.current !== source) return;
    const srcEl = source === "left" ? leftScrollRef.current : rightScrollRef.current;
    const dstEl = source === "left" ? rightScrollRef.current : leftScrollRef.current;
    if (!srcEl || !dstEl) return;
    syncLockRef.current = source;
    dstEl.scrollTop = srcEl.scrollTop;
    dstEl.scrollLeft = srcEl.scrollLeft;
    window.requestAnimationFrame(() => {
      if (syncLockRef.current === source) syncLockRef.current = null;
    });
  };

  return (
    <div className="grid gap-3 lg:grid-cols-2">
      <div className="rounded-lg border border-[#E1E3E1] bg-white p-2">
        <div className="mb-1.5 flex items-center justify-between text-[11.5px] font-medium text-[#444746]">
          <span>左栏：原件 PDF 真实渲染（P{p.currentPage.page_no}）</span>
          {p.rescueMode ? <span className="text-[#0B57D0]">拖拽画布框选漏墨文字区域</span> : null}
        </div>
        <div
          ref={leftScrollRef}
          onScroll={() => syncScroll("left")}
          data-testid="twin-left-viewport"
          className="max-h-[540px] overflow-auto rounded border border-[#E1E3E1] bg-[#F1F3F4] p-2"
        >
          {p.rawPdf ? (
            <PdfPageView
              data={p.rawPdf}
              pageNumber={p.currentPage.page_no}
              scale={p.zoom}
              showRedArrow={false}
              highlights={p.linkedLeftHighlights}
              selectable={p.rescueMode}
              selectedBbox={p.rescuedBbox}
              onSelectBbox={p.onSelectRescueBbox}
            />
          ) : (
            <div className="flex min-h-[360px] items-center justify-center text-[12px] text-[#747775]">
              当前文档为非 PDF 结构化源（无原始扫描页），请参考右栏 1:1 语义版面。
            </div>
          )}
        </div>
      </div>

      <div className="rounded-lg border border-[#E1E3E1] bg-white p-2">
        <div className="mb-1.5 flex items-center justify-between text-[11.5px] font-medium text-[#444746]">
          <span>右栏：OCR 1:1 矢量重建 + 语义底色与存疑质检层</span>
          <span className="font-mono text-[10.5px] text-[#747775]">{p.currentPage.parse_mode ?? "NATIVE_TEXT"}</span>
        </div>
        <div
          ref={rightScrollRef}
          onScroll={() => syncScroll("right")}
          data-testid="twin-right-viewport"
          className="max-h-[540px] overflow-auto rounded border border-[#E1E3E1] bg-[#F1F3F4] p-2"
        >
          <div className="relative mx-auto inline-block min-w-full" data-testid="twin-semantic-stage">
            {p.reconPdf ? (
              <PdfPageView data={p.reconPdf} pageNumber={p.currentPage.page_no} scale={p.zoom} showRedArrow={false} />
            ) : (
              <div
                data-testid="twin-a4-fallback"
                style={{ minHeight: `${Math.round(520 * p.zoom)}px` }}
                className="w-full rounded bg-white shadow-xs"
              />
            )}
            <div className="pointer-events-none absolute inset-0">
              {[...(p.currentPage.boxes ?? [])]
                .sort((a, b) => {
                  const areaA = Math.max(0, ((a.bbox?.[2] ?? 0) - (a.bbox?.[0] ?? 0)) * ((a.bbox?.[3] ?? 0) - (a.bbox?.[1] ?? 0)));
                  const areaB = Math.max(0, ((b.bbox?.[2] ?? 0) - (b.bbox?.[0] ?? 0)) * ((b.bbox?.[3] ?? 0) - (b.bbox?.[1] ?? 0)));
                  const tierA = a.qa_state === "DOUBT_PENDING" ? 2 : a.qa_state === "AUTO_FIXED" ? 1 : 0;
                  const tierB = b.qa_state === "DOUBT_PENDING" ? 2 : b.qa_state === "AUTO_FIXED" ? 1 : 0;
                  return tierA !== tierB ? tierA - tierB : areaB - areaA;
                })
                .map((bx) => {
                  const bid = makeTwinBoxId(p.currentPage.page_no, bx);
                  const isSel = bid === p.selectedBoxId;
                  const isHov = bid === p.hoveredBoxId;
                  if (!isTwinBoxVisible(bx, p.layerMode, p.showAutoFixed, isSel)) return null;
                  const parsed = parseBbox(bx.bbox);
                  const rect = parsed ? bboxToOverlay(parsed, "TOPLEFT") : null;
                  if (!rect) return null;
                  const semKind = normalizeSemanticKind(bx.semantic_kind);
                  const semSpec = SEMANTIC_PALETTE[semKind];
                  const cls = resolveTwinBoxClasses(bx, p.showAutoFixed, isSel || isHov);
                  const topReason = bx.qa_reasons?.[0];
                  const areaFrac = (rect.width * rect.height) / 10000;
                  const zIdx =
                    isSel || isHov
                      ? 45
                      : bx.qa_state === "DOUBT_PENDING"
                        ? 32
                        : bx.qa_state === "AUTO_FIXED"
                          ? 24
                          : 10 + Math.min(10, Math.round((1 - areaFrac) * 10));
                  const badgeTopCls = rect.top < 3.8 ? "top-0.5" : "-top-4";
                  return (
                    <button
                      key={bid}
                      type="button"
                      data-testid={`twin-box-${semKind}`}
                      data-qa-state={bx.qa_state ?? "CLEAN"}
                      style={{
                        left: `${rect.left}%`,
                        top: `${rect.top}%`,
                        width: `${rect.width}%`,
                        height: `${rect.height}%`,
                        zIndex: zIdx,
                      }}
                      onMouseEnter={() => p.onHoverBox(bid)}
                      onMouseLeave={() => p.onHoverBox(null)}
                      onClick={() => p.onSelectBox(bid)}
                      title={`${semSpec.label}${bx.clause_path ? ` · ${bx.clause_path}` : ""}`}
                      className={`pointer-events-auto absolute overflow-visible rounded-[2px] text-left transition-shadow ${cls}`}
                    >
                      {bx.qa_state === "DOUBT_PENDING" ? (
                        <span className={`absolute ${badgeTopCls} right-0 whitespace-nowrap rounded bg-[#D93025] px-1 py-0.2 text-[9.5px] font-semibold text-white shadow-xs`}>
                          {topReason ? (OCR_REASON_LABEL[topReason] ?? topReason) : "存疑待核"}
                        </span>
                      ) : bx.qa_state === "AUTO_FIXED" && p.showAutoFixed ? (
                        <span className={`absolute ${badgeTopCls} right-0 whitespace-nowrap rounded bg-[#0284C7] px-1 py-0.2 text-[9.5px] font-semibold text-white`}>
                          机器已修
                        </span>
                      ) : bx.qa_state === "HUMAN_VERIFIED" ? (
                        <span className={`absolute ${badgeTopCls} right-0 whitespace-nowrap rounded bg-[#137333] px-1 py-0.2 text-[9.5px] font-semibold text-white`}>
                          ✓
                        </span>
                      ) : null}
                      {bx.is_mandatory_bold ? (
                        <span className={`absolute ${badgeTopCls} left-0 whitespace-nowrap rounded bg-[#B3261E] px-1 py-0.2 text-[9px] font-bold text-white`}>
                          强条
                        </span>
                      ) : null}
                    {!p.reconPdf ? (
                      <span className="block h-full w-full overflow-hidden px-1 py-0.5 text-[10.5px] leading-tight">
                        {String(bx.text ?? bx.body_text ?? "")}
                      </span>
                    ) : null}
                  </button>
                );
              })}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
