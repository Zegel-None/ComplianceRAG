import { useEffect, useRef, useState } from "react";

export function PdfExtraPageCanvas({
  data,
  pageNumber,
  scale,
  onActivatePage,
}: {
  data: ArrayBuffer | null;
  pageNumber: number;
  scale: number;
  onActivatePage?: (page: number) => void;
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [dims, setDims] = useState<{ w: number; h: number } | null>(null);

  useEffect(() => {
    if (!data) return;
    let cancelled = false;
    let destroy: (() => void) | undefined;
    (async () => {
      try {
        const { openPdf } = await import("../lib/pdfjs");
        const task = openPdf(data);
        destroy = () => void task.destroy();
        const doc = await task.promise;
        if (cancelled || pageNumber < 1 || pageNumber > doc.numPages) return;
        const page = await doc.getPage(pageNumber);
        const viewport = page.getViewport({ scale });
        const canvas = canvasRef.current;
        if (cancelled || !canvas) return;
        const ctx = canvas.getContext("2d");
        if (!ctx) return;
        canvas.width = Math.floor(viewport.width);
        canvas.height = Math.floor(viewport.height);
        await page.render({ canvas, canvasContext: ctx, viewport }).promise;
        page.cleanup();
        if (!cancelled) setDims({ w: viewport.width, h: viewport.height });
      } catch {
        // Ignore secondary continuous page render errors
      }
    })();
    return () => {
      cancelled = true;
      destroy?.();
    };
  }, [data, pageNumber, scale]);

  return (
    <div
      data-testid={`pdf-continuous-page-${pageNumber}`}
      className="mx-auto flex flex-col gap-1"
      style={dims ? { maxWidth: dims.w } : undefined}
    >
      <div className="flex items-center justify-between text-[11px] text-[#747775]">
        <span className="font-mono tabular-nums">第 {pageNumber} 页</span>
        {onActivatePage ? (
          <button
            type="button"
            onClick={() => onActivatePage(pageNumber)}
            className="text-[#0B57D0] hover:underline"
          >
            设为当前定位页
          </button>
        ) : null}
      </div>
      <div
        className="relative w-full overflow-hidden rounded-xs border border-[#C4C7C5] bg-white opacity-95 shadow-xs"
        style={dims ? { maxWidth: dims.w, aspectRatio: `${dims.w} / ${dims.h}` } : { display: "none" }}
      >
        <canvas ref={canvasRef} className="block h-full w-full" />
      </div>
    </div>
  );
}
