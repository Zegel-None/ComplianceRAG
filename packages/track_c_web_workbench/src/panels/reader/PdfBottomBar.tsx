import { useState } from "react";
import { ChevronIcon } from "../../components/icons";

export type PdfScrollMode = "single" | "continuous";

const ZOOM_PRESETS = [25, 50, 75, 100, 125, 150] as const;

export function clampZoomPercent(pct: number): number {
  if (!Number.isFinite(pct)) return 100;
  return Math.min(500, Math.max(10, Math.round(pct)));
}

export function computeFitZoomPercent(stageWidthPx: number, basePageWidthPx = 595): number {
  if (!Number.isFinite(stageWidthPx) || stageWidthPx <= 80) return 100;
  const usable = Math.max(120, stageWidthPx - 56);
  return clampZoomPercent((usable / basePageWidthPx) * 100);
}

export function zoomPercentToPdfScale(zoomPct: number): number {
  return Number(((clampZoomPercent(zoomPct) / 100) * 1.35).toFixed(3));
}

export function PdfBottomBar({
  scrollMode,
  zoomPct,
  fitWindow,
  onScrollModeChange,
  onZoomChange,
  onFitWindowSelect,
}: {
  scrollMode: PdfScrollMode;
  zoomPct: number;
  fitWindow: boolean;
  onScrollModeChange: (mode: PdfScrollMode) => void;
  onZoomChange: (pct: number) => void;
  onFitWindowSelect: () => void;
}) {
  const [menuOpen, setMenuOpen] = useState(false);
  const clamped = clampZoomPercent(zoomPct);

  return (
    <div
      data-testid="pdf-bottom-bar"
      className="relative z-20 flex h-8 shrink-0 items-center justify-between gap-2 border-t border-[#E1E3E1] bg-white px-2.5 text-[11.5px] text-[#444746]"
    >
      {/* Single vs Continuous Mode Toggle */}
      <div className="inline-flex items-center rounded bg-[#F0F4F9] p-0.5" role="radiogroup" aria-label="阅读滚动模式">
        <button
          type="button"
          data-testid="pdf-mode-single"
          aria-pressed={scrollMode === "single"}
          onClick={() => onScrollModeChange("single")}
          className={`rounded px-2 py-0.5 font-medium transition-colors ${
            scrollMode === "single" ? "bg-[#D3E3FD] font-semibold text-[#041E49]" : "text-[#444746] hover:text-[#1F1F1F]"
          }`}
        >
          单页
        </button>
        <button
          type="button"
          data-testid="pdf-mode-continuous"
          aria-pressed={scrollMode === "continuous"}
          onClick={() => onScrollModeChange("continuous")}
          className={`rounded px-2 py-0.5 font-medium transition-colors ${
            scrollMode === "continuous" ? "bg-[#D3E3FD] font-semibold text-[#041E49]" : "text-[#444746] hover:text-[#1F1F1F]"
          }`}
        >
          连续
        </button>
      </div>

      {/* 10%-500% Continuous Zoom Slider */}
      <div className="flex min-w-0 flex-1 items-center justify-center gap-1.5 max-w-xs">
        <button
          type="button"
          aria-label="缩小页面"
          onClick={() => onZoomChange(clampZoomPercent(clamped - 15))}
          className="rounded px-1.5 py-0.5 font-mono font-semibold text-[#444746] hover:bg-[#F0F4F9]"
        >
          −
        </button>
        <input
          type="range"
          min={10}
          max={500}
          step={5}
          value={clamped}
          aria-label="PDF 缩放滑块"
          data-testid="pdf-zoom-slider"
          onChange={(e) => onZoomChange(clampZoomPercent(Number(e.target.value)))}
          className="h-1.5 w-full cursor-pointer accent-[#0B57D0]"
        />
        <button
          type="button"
          aria-label="放大页面"
          onClick={() => onZoomChange(clampZoomPercent(clamped + 15))}
          className="rounded px-1.5 py-0.5 font-mono font-semibold text-[#444746] hover:bg-[#F0F4F9]"
        >
          +
        </button>
      </div>

      {/* Upward-Popping Zoom Preset & Fit-Window Menu */}
      <div className="relative">
        <button
          type="button"
          data-testid="pdf-zoom-menu-trigger"
          aria-expanded={menuOpen}
          onClick={() => setMenuOpen((o) => !o)}
          className="inline-flex items-center gap-1 rounded border border-[#E1E3E1] bg-[#F8FAFD] px-2 py-0.5 font-mono text-[11px] font-medium text-[#1F1F1F] tabular-nums hover:border-[#0B57D0] hover:bg-[#F0F4F9]"
        >
          <span>{fitWindow ? `自适应 (${clamped}%)` : `${clamped}%`}</span>
          <ChevronIcon direction="up" className="h-3 w-3 text-[#444746]" />
        </button>

        {menuOpen ? (
          <div
            role="menu"
            aria-label="缩放预设菜单"
            data-testid="pdf-zoom-menu"
            className="absolute right-0 bottom-7 z-30 w-32 rounded-md border border-[#E1E3E1] bg-white py-1 shadow-lg"
          >
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                onFitWindowSelect();
                setMenuOpen(false);
              }}
              className={`flex w-full items-center justify-between px-2.5 py-1 text-left text-[12px] hover:bg-[#F0F4F9] ${
                fitWindow ? "bg-[#D3E3FD]/50 font-semibold text-[#0B57D0]" : "text-[#1F1F1F]"
              }`}
            >
              <span>自适应窗口</span>
              {fitWindow ? <span>✓</span> : null}
            </button>
            <div className="my-1 border-t border-[#E1E3E1]" />
            {ZOOM_PRESETS.map((preset) => (
              <button
                key={preset}
                type="button"
                role="menuitem"
                onClick={() => {
                  onZoomChange(preset);
                  setMenuOpen(false);
                }}
                className={`flex w-full items-center justify-between px-2.5 py-1 text-left font-mono text-[11.5px] tabular-nums hover:bg-[#F0F4F9] ${
                  !fitWindow && clamped === preset ? "bg-[#D3E3FD]/50 font-semibold text-[#0B57D0]" : "text-[#1F1F1F]"
                }`}
              >
                <span>{preset}%</span>
                {!fitWindow && clamped === preset ? <span>✓</span> : null}
              </button>
            ))}
          </div>
        ) : null}
      </div>
    </div>
  );
}
