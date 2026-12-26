import type { OverlayBox } from "../../api/types";

export type SemanticKind =
  | "H1_CHAPTER"
  | "H2_SECTION"
  | "BODY_CLAUSE"
  | "PROVISO_NOTE"
  | "TABLE_GRID"
  | "FORMULA_EXPR"
  | "FIGURE_ASSET"
  | "HEADER_NOISE";

type QaState = "CLEAN" | "AUTO_FIXED" | "DOUBT_PENDING" | "HUMAN_VERIFIED";
export type TwinLayerMode = "all" | "skeleton" | "clean";

export interface TwinOverlayBox extends OverlayBox {
  semantic_kind?: SemanticKind;
  is_mandatory_bold?: boolean;
  qa_state?: QaState;
  qa_reasons?: string[];
  alert_id?: string | null;
  owner_clause_id?: string | null;
  owner_table_id?: string | null;
  alt_candidates?: Record<string, string>;
  latex_source?: string;
}

export interface TwinManifestPage {
  page_no: number;
  parse_mode?: string;
  doubt_count?: number;
  auto_fixed_count?: number;
  has_doubt?: boolean;
  boxes: TwinOverlayBox[];
}

export interface DocTwinManifest {
  schema_version: string;
  doc_id: string;
  doc_title?: string;
  total_pages: number;
  has_reconstructed_pdf?: boolean;
  reconstructed_pdf_artifact_id?: string | null;
  summary?: {
    total_boxes: number;
    doubt_pending_count: number;
    auto_fixed_count: number;
    human_verified_count: number;
    doubt_pages: number[];
  };
  pages: TwinManifestPage[];
}

export interface SemanticStyleSpec {
  label: string;
  baseCls: string;
  badgeCls: string;
  isSkeleton: boolean;
}

export const SEMANTIC_PALETTE: Record<SemanticKind, SemanticStyleSpec> = {
  H1_CHAPTER: {
    label: "章/篇",
    baseCls: "bg-[#4F46E5]/[0.11] border-[#4338CA]/55 text-[#312E81]",
    badgeCls: "bg-[#4338CA] text-white",
    isSkeleton: true,
  },
  H2_SECTION: {
    label: "节/目",
    baseCls: "bg-[#0284C7]/[0.10] border-[#0369A1]/50 text-[#0C4A6E]",
    badgeCls: "bg-[#0369A1] text-white",
    isSkeleton: true,
  },
  BODY_CLAUSE: {
    label: "正文条款",
    baseCls: "bg-[#059669]/[0.07] border-[#047857]/40 text-[#064E3B]",
    badgeCls: "bg-[#047857] text-white",
    isSkeleton: false,
  },
  PROVISO_NOTE: {
    label: "注/但书",
    baseCls: "bg-[#D97706]/[0.11] border-[#B45309]/50 text-[#78350F]",
    badgeCls: "bg-[#B45309] text-white",
    isSkeleton: false,
  },
  TABLE_GRID: {
    label: "表格",
    baseCls: "bg-[#0D9488]/[0.09] border-[#0F766E]/45 text-[#134E4A]",
    badgeCls: "bg-[#0F766E] text-white",
    isSkeleton: true,
  },
  FORMULA_EXPR: {
    label: "公式",
    baseCls: "bg-[#7C3AED]/[0.11] border-[#6D28D9]/50 text-[#4C1D95]",
    badgeCls: "bg-[#6D28D9] text-white",
    isSkeleton: true,
  },
  FIGURE_ASSET: {
    label: "插图",
    baseCls: "bg-[#E11D48]/[0.08] border-[#BE123C]/45 text-[#881337]",
    badgeCls: "bg-[#BE123C] text-white",
    isSkeleton: true,
  },
  HEADER_NOISE: {
    label: "噪声剔除",
    baseCls: "bg-[#64748B]/[0.08] border-dashed border-[#64748B]/40 text-[#475569]",
    badgeCls: "bg-[#64748B] text-white",
    isSkeleton: false,
  },
};

export function normalizeSemanticKind(raw: unknown): SemanticKind {
  return typeof raw === "string" && raw in SEMANTIC_PALETTE ? (raw as SemanticKind) : "BODY_CLAUSE";
}

export function isTwinBoxVisible(
  box: TwinOverlayBox,
  layerMode: TwinLayerMode,
  showAutoFixed: boolean,
  isSelected: boolean,
): boolean {
  if (isSelected || box.qa_state === "DOUBT_PENDING") return true;
  if (box.qa_state === "AUTO_FIXED" && showAutoFixed) return true;
  if (layerMode === "all") return true;
  if (layerMode === "clean") return false;
  const kind = normalizeSemanticKind(box.semantic_kind);
  return SEMANTIC_PALETTE[kind].isSkeleton || Boolean(box.is_mandatory_bold);
}

export function resolveTwinBoxClasses(
  box: TwinOverlayBox,
  showAutoFixed: boolean,
  isHoveredOrSelected: boolean,
): string {
  const kind = normalizeSemanticKind(box.semantic_kind);
  const spec = SEMANTIC_PALETTE[kind];
  const boldBar = box.is_mandatory_bold ? "border-l-[3px] border-l-[#B3261E]" : "";
  const activeRing = isHoveredOrSelected ? "ring-2 ring-[#0B57D0] z-30" : "";

  if (box.qa_state === "DOUBT_PENDING") {
    return `border-2 border-solid border-[#D93025] bg-[#FCE8E6]/45 text-[#8C1D18] ring-2 ring-[#D93025]/25 z-20 ${boldBar} ${activeRing}`.trim();
  }
  if (box.qa_state === "AUTO_FIXED" && showAutoFixed) {
    return `${spec.baseCls} border-[1.5px] border-dashed border-[#0284C7] ring-1 ring-[#0284C7]/25 z-10 ${boldBar} ${activeRing}`.trim();
  }
  if (box.qa_state === "HUMAN_VERIFIED") {
    return `${spec.baseCls} border border-[#137333]/75 z-10 ${boldBar} ${activeRing}`.trim();
  }
  return `border ${spec.baseCls} ${boldBar} ${activeRing}`.trim();
}
