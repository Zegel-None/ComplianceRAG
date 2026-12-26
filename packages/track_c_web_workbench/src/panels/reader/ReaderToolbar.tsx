import { type FormEvent, useEffect, useState } from "react";
import type { EvidenceClauseHit } from "../../api/types";
import { SearchIcon, SidebarIcon } from "../../components/icons";
import { Button } from "../../components/ui";
import { buildReaderSearch, deepLinkFromInput, hasReaderTarget } from "../../lib/deeplink";

export function ReaderToolbar({
  initialQuery,
  navOpen,
  page,
  numPages,
  showingPreview,
  canTogglePreview,
  clause,
  muting,
  onToggleNav,
  onNavigateSearch,
  onPrevPage,
  onNextPage,
  onTogglePreview,
  onBookmarkClause,
  onToggleMute,
  onOpenHotfix,
}: {
  initialQuery: string;
  navOpen: boolean;
  page: number;
  numPages: number | null;
  showingPreview: boolean;
  canTogglePreview: boolean;
  clause: EvidenceClauseHit | null;
  muting: boolean;
  onToggleNav: () => void;
  onNavigateSearch: (search: string) => void;
  onPrevPage: () => void;
  onNextPage: () => void;
  onTogglePreview: () => void;
  onBookmarkClause: () => void;
  onToggleMute: () => void;
  onOpenHotfix: () => void;
}) {
  const [raw, setRaw] = useState(initialQuery);

  useEffect(() => {
    setRaw(initialQuery);
  }, [initialQuery]);

  const submit = (ev: FormEvent) => {
    ev.preventDefault();
    const link = deepLinkFromInput(raw);
    if (hasReaderTarget(link)) onNavigateSearch(buildReaderSearch(link));
  };

  const muted = Boolean(clause?.is_muted);

  return (
    <div
      data-testid="reader-top-toolbar"
      className="flex min-h-10 flex-wrap items-center gap-1.5 border-b border-[#E1E3E1] bg-white px-2.5 py-1"
    >
      <button
        type="button"
        onClick={onToggleNav}
        aria-expanded={navOpen}
        data-testid="toggle-floating-nav"
        className={`inline-flex h-7 items-center gap-1 rounded-md border px-2 text-[12px] font-medium transition-colors ${
          navOpen
            ? "border-[#D3E3FD] bg-[#D3E3FD] text-[#041E49]"
            : "border-[#E1E3E1] bg-white text-[#444746] hover:bg-[#F0F4F9]"
        }`}
      >
        <SidebarIcon className="h-3.5 w-3.5" />
        <span>导览侧列</span>
      </button>

      <form
        onSubmit={submit}
        className="flex min-w-[180px] flex-1 items-center gap-1.5 rounded-full border border-[#E1E3E1] bg-[#F0F4F9] px-2.5 py-0.5 focus-within:border-[#0B57D0] focus-within:bg-white"
      >
        <SearchIcon className="h-3.5 w-3.5 text-[#444746]" />
        <input
          aria-label="深链或锚点"
          className="w-full bg-transparent font-mono text-[12px] text-[#1F1F1F] placeholder:text-[#747775] focus:outline-none"
          placeholder="omega:// 锚点 / clause_id / reader_deeplink_url"
          value={raw}
          onChange={(e) => setRaw(e.target.value)}
        />
        <button
          type="submit"
          className="shrink-0 rounded-full bg-[#0B57D0] px-2.5 py-0.5 text-[11.5px] font-medium text-white hover:bg-[#0842A0]"
        >
          打开
        </button>
      </form>

      {!showingPreview ? (
        <div className="inline-flex items-center gap-1 rounded-md border border-[#E1E3E1] bg-[#F8FAFD] px-1.5 py-0.5 text-[11.5px]">
          <button
            type="button"
            onClick={onPrevPage}
            disabled={page <= 1}
            aria-label="上一页"
            className="rounded px-1 font-semibold text-[#444746] hover:bg-[#E4ECF7] disabled:opacity-40"
          >
            ◀
          </button>
          <span className="font-mono text-[#1F1F1F] tabular-nums" data-testid="reader-page-indicator">
            P{page}
            {numPages ? ` / ${numPages}` : ""}
          </span>
          <button
            type="button"
            onClick={onNextPage}
            disabled={numPages !== null && page >= numPages}
            aria-label="下一页"
            className="rounded px-1 font-semibold text-[#444746] hover:bg-[#E4ECF7] disabled:opacity-40"
          >
            ▶
          </button>
        </div>
      ) : null}

      {canTogglePreview ? (
        <Button variant="ghost" className="px-2 py-0.5 text-[11.5px]" onClick={onTogglePreview}>
          {showingPreview ? "切换为 PDF 视图" : "切换为文档预览"}
        </Button>
      ) : null}

      {clause ? (
        <div className="flex items-center gap-1">
          <Button
            variant="secondary"
            className="px-2 py-0.5 text-[11.5px]"
            data-testid="reader-bookmark-btn"
            onClick={onBookmarkClause}
          >
            记入书签笔记
          </Button>
          <Button
            variant="secondary"
            className="px-2 py-0.5 text-[11.5px]"
            disabled={muting}
            onClick={onToggleMute}
          >
            {muting ? "处理中…" : muted ? "恢复检索" : "屏蔽此噪音条款"}
          </Button>
          <Button variant="primary" className="px-2.5 py-0.5 text-[11.5px]" onClick={onOpenHotfix}>
            原地热修
          </Button>
        </div>
      ) : null}
    </div>
  );
}
