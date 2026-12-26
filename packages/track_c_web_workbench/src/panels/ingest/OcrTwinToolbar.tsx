import type { DocumentListItem } from "../../api/types";
import { Button } from "../../components/ui";
import {
  SEMANTIC_PALETTE,
  type SemanticKind,
  type TwinLayerMode,
  type TwinManifestPage,
} from "./OcrSemanticPalette";

const LEGEND_KINDS: SemanticKind[] = [
  "H1_CHAPTER",
  "H2_SECTION",
  "BODY_CLAUSE",
  "PROVISO_NOTE",
  "TABLE_GRID",
  "FORMULA_EXPR",
  "FIGURE_ASSET",
  "HEADER_NOISE",
];

const ZOOM_LEVELS = [0.75, 1.0, 1.25, 1.5, 2.0, 2.5];

export interface OcrTwinToolbarProps {
  docs: DocumentListItem[];
  docId: string;
  pageNo: number;
  pages: TwinManifestPage[];
  doubtPendingCount: number;
  autoFixedCount: number;
  humanVerifiedCount: number;
  onlyDoubtPages: boolean;
  showAutoFixed: boolean;
  layerMode: TwinLayerMode;
  rescueMode: boolean;
  zoom: number;
  onSelectDoc: (docId: string) => void;
  onSelectPage: (page: number) => void;
  onToggleOnlyDoubtPages: () => void;
  onToggleShowAutoFixed: () => void;
  onChangeLayerMode: (mode: TwinLayerMode) => void;
  onToggleRescueMode: () => void;
  onChangeZoom: (zoom: number) => void;
  onJumpDoubt: (delta: -1 | 1) => void;
  onBackToDocs?: () => void;
}

export function OcrTwinToolbar(p: OcrTwinToolbarProps) {
  const visiblePages = p.onlyDoubtPages ? p.pages.filter((pg) => pg.has_doubt) : p.pages;
  const pageOptions = visiblePages.length > 0 ? visiblePages : p.pages;

  return (
    <div className="space-y-1.5 rounded-lg border border-[#E1E3E1] bg-[#F8FAFD] px-3 py-2 text-[11.5px]">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          {p.onBackToDocs ? (
            <button
              type="button"
              onClick={p.onBackToDocs}
              className="rounded px-1.5 py-0.5 font-medium text-[#0B57D0] hover:bg-[#E8EEF7]"
            >
              ← 文档列表
            </button>
          ) : null}
          <select
            aria-label="切换核对文档"
            value={p.docId}
            onChange={(e) => p.onSelectDoc(e.target.value)}
            className="max-w-[240px] truncate rounded border border-[#C4C7C5] bg-white px-2 py-1 text-[12px] font-medium text-[#1F1F1F]"
          >
            {p.docs.map((d) => (
              <option key={d.doc_id} value={d.doc_id}>
                {d.title || d.doc_id}
              </option>
            ))}
          </select>
          <select
            aria-label="跳转页码"
            value={p.pageNo}
            onChange={(e) => p.onSelectPage(Number(e.target.value))}
            className="rounded border border-[#C4C7C5] bg-white px-2 py-1 font-mono text-[12px] text-[#1F1F1F]"
          >
            {pageOptions.map((pg) => (
              <option key={pg.page_no} value={pg.page_no}>
                {pg.has_doubt ? `● P${pg.page_no} (${pg.doubt_count}存疑)` : `P${pg.page_no}`}
              </option>
            ))}
          </select>
          <span data-testid="twin-qa-stats" className="rounded bg-white px-2 py-0.5 font-mono text-[11px] text-[#444746]">
            待拍板存疑 <strong className="text-[#D93025]">{p.doubtPendingCount}</strong> · 机器已修{" "}
            <strong className="text-[#0284C7]">{p.autoFixedCount}</strong> · 已核{" "}
            <strong className="text-[#137333]">{p.humanVerifiedCount}</strong>
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-1">
          <Button variant="ghost" className="px-2 py-0.5 text-[11px]" onClick={() => p.onJumpDoubt(-1)}>
            上一处存疑 (K)
          </Button>
          <Button variant="tonal" className="px-2 py-0.5 text-[11px]" onClick={() => p.onJumpDoubt(1)}>
            下一处存疑 (J)
          </Button>
          <button
            type="button"
            aria-pressed={p.onlyDoubtPages}
            onClick={p.onToggleOnlyDoubtPages}
            className={`rounded border px-2 py-0.5 ${p.onlyDoubtPages ? "border-[#D93025] bg-[#FCE8E6] font-semibold text-[#8C1D18]" : "border-[#C4C7C5] bg-white text-[#444746]"}`}
          >
            仅看存疑页
          </button>
          <button
            type="button"
            aria-pressed={p.showAutoFixed}
            onClick={p.onToggleShowAutoFixed}
            className={`rounded border px-2 py-0.5 ${p.showAutoFixed ? "border-[#0284C7] bg-[#E0F2FE] font-semibold text-[#0C4A6E]" : "border-[#C4C7C5] bg-white text-[#444746]"}`}
          >
            机器已修高亮
          </button>
          <div className="inline-flex rounded border border-[#C4C7C5] bg-white p-0.5" data-testid="twin-layer-mode">
            {([
              ["all", "全部色块"],
              ["skeleton", "仅结构骨架"],
              ["clean", "纯排版"],
            ] as const).map(([mode, label]) => (
              <button
                key={mode}
                type="button"
                aria-pressed={p.layerMode === mode}
                onClick={() => p.onChangeLayerMode(mode)}
                className={`rounded px-1.5 py-0.5 ${p.layerMode === mode ? "bg-[#D3E3FD] font-semibold text-[#041E49]" : "text-[#444746]"}`}
              >
                {label}
              </button>
            ))}
          </div>
          <button
            type="button"
            aria-pressed={p.rescueMode}
            onClick={p.onToggleRescueMode}
            className={`rounded border px-2 py-0.5 ${p.rescueMode ? "border-[#0B57D0] bg-[#D3E3FD] font-semibold text-[#041E49]" : "border-[#C4C7C5] bg-white text-[#444746]"}`}
          >
            框选补录漏墨
          </button>
          <select
            aria-label="同步缩放比例"
            value={p.zoom}
            onChange={(e) => p.onChangeZoom(Number(e.target.value))}
            className="rounded border border-[#C4C7C5] bg-white px-1.5 py-0.5 font-mono text-[11px]"
          >
            {ZOOM_LEVELS.map((z) => (
              <option key={z} value={z}>
                {Math.round(z * 100)}%
              </option>
            ))}
          </select>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-1.5 text-[10.5px] text-[#444746]">
        <span className="font-medium">底色图例：</span>
        {LEGEND_KINDS.map((k) => (
          <span key={k} className={`rounded border px-1.5 py-0.2 ${SEMANTIC_PALETTE[k].baseCls}`}>
            {SEMANTIC_PALETTE[k].label}
          </span>
        ))}
        <span className="rounded border border-[#C4C7C5] border-l-[3px] border-l-[#B3261E] bg-white px-1.5 py-0.2 font-semibold text-[#B3261E]">
          强条黑体
        </span>
        <span className="rounded border-2 border-[#D93025] bg-[#FCE8E6] px-1.5 py-0.2 font-semibold text-[#8C1D18]">
          存疑待拍板
        </span>
      </div>
    </div>
  );
}
