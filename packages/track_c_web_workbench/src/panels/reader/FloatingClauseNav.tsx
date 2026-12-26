import type { ReactNode } from "react";
import type { EvidenceClauseHit } from "../../api/types";
import { RedLocatingArrow } from "../../components/icons";
import { Badge, Notice } from "../../components/ui";
import { type Bbox, buildReaderSearch } from "../../lib/deeplink";
import { FigureGallery } from "./FigureGallery";

function highlightText(body: string, needle?: string): ReactNode {
  if (!needle) return body;
  const idx = body.indexOf(needle);
  if (idx < 0) return body;
  return (
    <>
      {body.slice(0, idx)}
      <mark className="rounded-xs bg-[#FEF7E0] px-0.5 text-[#1F1F1F] ring-1 ring-[#F9AB00]">
        {body.slice(idx, idx + needle.length)}
      </mark>
      {body.slice(idx + needle.length)}
    </>
  );
}

export function FloatingClauseNav({
  clause,
  figureAssets,
  highlight,
  enterpriseBookmarks,
  onNavigateSearch,
  onLocateFigure,
}: {
  clause: EvidenceClauseHit | null;
  figureAssets: Array<Record<string, unknown>>;
  highlight?: string;
  enterpriseBookmarks: string[];
  onNavigateSearch: (search: string) => void;
  onLocateFigure: (pageNo: number, bbox?: Bbox) => void;
}) {
  if (!clause) {
    return (
      <aside
        aria-label="浮动条款导览"
        data-testid="floating-clause-nav"
        className="z-10 flex w-full shrink-0 flex-col gap-2.5 border-b border-[#E1E3E1] bg-white/95 p-3 backdrop-blur-xs md:w-[236px] md:border-r md:border-b-0"
      >
        <p className="text-[12px] text-[#444746]">
          按 doc_id 直接打开原件（无条款上下文，热修需通过条款深链进入）。
        </p>
        {enterpriseBookmarks.length > 0 ? (
          <div className="space-y-1 border-t border-[#E1E3E1] pt-2">
            <div className="text-[11px] font-semibold text-[#444746]">当前企业书签锚点</div>
            {enterpriseBookmarks.map((u) => (
              <button
                key={u}
                type="button"
                onClick={() =>
                  onNavigateSearch(buildReaderSearch(u.startsWith("omega://") ? { anchorUri: u } : { clauseId: u }))
                }
                className="block w-full truncate rounded bg-[#F0F4F9] px-2 py-1 text-left font-mono text-[11px] text-[#0B57D0] hover:bg-[#D3E3FD]"
              >
                {u}
              </button>
            ))}
          </div>
        ) : null}
      </aside>
    );
  }

  const superseded = clause.validity_status === "SUPERSEDED";
  const muted = Boolean(clause.is_muted);

  return (
    <aside
      aria-label="浮动条款导览"
      data-testid="floating-clause-nav"
      className="z-10 flex max-h-[45vh] w-full shrink-0 flex-col gap-2.5 overflow-y-auto border-b border-[#E1E3E1] bg-white/95 p-3 backdrop-blur-xs md:max-h-none md:w-[248px] md:border-r md:border-b-0"
    >
      <div className="space-y-2.5" data-testid="clause-detail">
        {/* Standard Code & Status Header */}
        <div className="space-y-1 border-b border-[#E1E3E1] pb-2">
          <div className="text-[12.5px] font-semibold text-[#1F1F1F]">{clause.doc_title ?? clause.doc_id}</div>
          <div className="flex flex-wrap items-center gap-1">
            {typeof clause.norm_std_code === "string" && clause.norm_std_code ? (
              <span className="font-mono text-[11px] text-[#444746]">{clause.norm_std_code}</span>
            ) : null}
            {typeof clause.authority_tier === "string" && clause.authority_tier ? (
              <Badge tone="info">{clause.authority_tier}</Badge>
            ) : null}
            <Badge tone={superseded ? "superseded" : "success"}>{clause.validity_status ?? "ACTIVE"}</Badge>
            {clause.is_mandatory_bold ? <Badge tone="error">强制性条文</Badge> : null}
            <Badge tone={clause.verification_state === "HUMAN_VERIFIED" ? "success" : "neutral"}>
              {clause.verification_state ?? "AUTO_PARSED"}
            </Badge>
            {muted ? <Badge tone="neutral">已屏蔽检索</Badge> : null}
          </div>
        </div>

        {/* Active Clause Tree Entry with Mini #D93025 Red Arrow */}
        <div className="flex items-center gap-1.5 rounded-md bg-[#FCE8E6]/55 px-2 py-1 text-[12px] font-semibold text-[#1F1F1F]">
          <RedLocatingArrow width={16} height={8} />
          <span className="font-mono">{clause.clause_path || clause.clause_id}</span>
        </div>

        {superseded ? (
          <Notice tone="warn">
            <span>该条款属于已废止旧版（SUPERSEDED）。</span>
            {clause.replaced_by_anchor_uri ? (
              <button
                type="button"
                onClick={() => onNavigateSearch(buildReaderSearch({ anchorUri: clause.replaced_by_anchor_uri ?? undefined }))}
                className="ml-1 font-medium text-[#0B57D0] underline"
              >
                跳转新版条款
              </button>
            ) : null}
          </Notice>
        ) : null}

        {/* Clause Body & Mandatory Bold Preservation */}
        <p
          data-testid="clause-body"
          className={`whitespace-pre-wrap rounded-md border border-[#E1E3E1] bg-[#F8FAFD] p-2.5 text-[12.5px] leading-relaxed text-[#1F1F1F] ${
            clause.is_mandatory_bold ? "font-bold" : ""
          } ${muted ? "opacity-60" : ""}`}
        >
          {highlightText(clause.body_text, highlight)}
        </p>

        {clause.explanation_text ? (
          <p className="whitespace-pre-wrap rounded-md bg-[#F0F4F9] p-2 text-[11.5px] text-[#444746]">
            {clause.explanation_text}
          </p>
        ) : null}

        <FigureGallery assets={figureAssets} onLocateFigure={onLocateFigure} />

        {clause.cross_ref_uris && clause.cross_ref_uris.length > 0 ? (
          <div className="space-y-1 border-t border-[#E1E3E1] pt-2">
            <div className="text-[11px] font-semibold text-[#444746]">交叉引用</div>
            {clause.cross_ref_uris.map((u) => (
              <button
                key={u}
                type="button"
                onClick={() => onNavigateSearch(buildReaderSearch({ anchorUri: u }))}
                className="flex w-full items-center gap-1.5 rounded px-1.5 py-1 text-left font-mono text-[11px] text-[#0B57D0] hover:bg-[#F0F4F9]"
              >
                <RedLocatingArrow width={12} height={6} muted />
                <span className="truncate">{u}</span>
              </button>
            ))}
          </div>
        ) : null}

        {enterpriseBookmarks.length > 0 ? (
          <div className="space-y-1 border-t border-[#E1E3E1] pt-2">
            <div className="text-[11px] font-semibold text-[#444746]">企业书签锚点</div>
            {enterpriseBookmarks.map((u) => (
              <button
                key={u}
                type="button"
                onClick={() =>
                  onNavigateSearch(buildReaderSearch(u.startsWith("omega://") ? { anchorUri: u } : { clauseId: u }))
                }
                className="block w-full truncate rounded bg-[#F0F4F9] px-2 py-1 text-left font-mono text-[11px] text-[#0B57D0] hover:bg-[#D3E3FD]"
              >
                {u}
              </button>
            ))}
          </div>
        ) : null}

        <div className="break-all border-t border-[#E1E3E1] pt-1.5 font-mono text-[10.5px] text-[#747775]">
          {clause.anchor_uri}
        </div>
      </div>
    </aside>
  );
}
