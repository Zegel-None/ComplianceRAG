import "katex/dist/katex.min.css";
import DiffMatchPatch from "diff-match-patch";
import katex from "katex";
import { useEffect, useMemo, useRef } from "react";
import { Button } from "../../components/ui";
import type { TwinOverlayBox } from "./OcrSemanticPalette";

const CANDIDATE_LABELS: Record<string, string> = {
  primary_ocr: "主 OCR",
  rapid_ocr: "RapidOCR 副引擎",
  ftfy_repaired: "ftfy 编码修复",
  pint_suggested: "Pint 量纲建议",
  vlm_arbiter: "本地 VLM 建议",
};

const LATEX_DETECT_RE = /\$\$([\s\S]+?)\$\$|\\(?:frac|sum|sqrt|int|alpha|beta|gamma|Delta|times|leq|geq|pm)\b/;

function extractLatexSource(text: string, fallback?: string): string {
  const m = /\$\$([\s\S]+?)\$\$/.exec(text);
  if (m?.[1]) return m[1].trim();
  if (LATEX_DETECT_RE.test(text)) return text.trim();
  return (fallback ?? "").trim();
}

export function OcrCandidateDiffList({
  box,
  fixText,
  onApplyCandidate,
}: {
  box: TwinOverlayBox | null;
  fixText: string;
  onApplyCandidate: (value: string) => void;
}) {
  const katexRef = useRef<HTMLDivElement>(null);

  const candidates = useMemo(() => {
    const raw = box?.alt_candidates ?? {};
    const baseText = String(raw.primary_ocr ?? box?.text ?? "");
    const dmp = new DiffMatchPatch();
    return Object.entries(raw)
      .filter(([k, v]) => k !== "primary_ocr" && typeof v === "string" && v.trim().length > 0)
      .map(([key, val]) => {
        const rawDiffs = dmp.diff_main(baseText, val);
        dmp.diff_cleanupSemantic(rawDiffs);
        let pos = 0;
        const diffs = rawDiffs.map(([op, seg]) => {
          const id = `${key}-${pos}-${op}`;
          pos += seg.length + 1;
          return { id, op, seg };
        });
        return { key, label: CANDIDATE_LABELS[key] ?? key, value: val, diffs };
      });
  }, [box]);

  const latexSrc = useMemo(() => {
    const isFormula = box?.semantic_kind === "FORMULA_EXPR" || LATEX_DETECT_RE.test(fixText);
    return isFormula ? extractLatexSource(fixText, box?.latex_source) : "";
  }, [box, fixText]);

  useEffect(() => {
    const el = katexRef.current;
    if (!el) return;
    if (!latexSrc) {
      el.textContent = "";
      return;
    }
    katex.render(latexSrc, el, { throwOnError: false, displayMode: false });
  }, [latexSrc]);

  return (
    <>
      {candidates.length > 0 ? (
        <div data-testid="ocr-candidate-diff" className="space-y-1.5 rounded border border-[#E1E3E1] bg-white p-2">
          <div className="text-[11px] font-semibold text-[#444746]">多引擎交叉核对候选（字符级差异高亮）</div>
          {candidates.map((cand) => (
            <div key={cand.key} className="flex flex-wrap items-center justify-between gap-2 rounded bg-[#F8FAFD] px-2 py-1">
              <div className="min-w-0 flex-1 font-mono text-[11.5px]">
                <span className="mr-1.5 font-sans font-semibold text-[#0B57D0]">{cand.label}：</span>
                {cand.diffs.map((part) => (
                  <span
                    key={part.id}
                    className={
                      part.op === -1
                        ? "bg-[#FCE8E6] text-[#B3261E] line-through"
                        : part.op === 1
                          ? "bg-[#E6F4EA] font-semibold text-[#137333]"
                          : "text-[#1F1F1F]"
                    }
                  >
                    {part.seg}
                  </span>
                ))}
              </div>
              <Button
                variant="tonal"
                className="px-2 py-0.5 text-[11px]"
                data-testid={`apply-candidate-${cand.key}`}
                onClick={() => onApplyCandidate(cand.value)}
              >
                采用此候选
              </Button>
            </div>
          ))}
        </div>
      ) : null}

      {latexSrc ? (
        <div data-testid="katex-formula-preview" className="rounded border border-[#D3E3FD] bg-white px-2.5 py-1.5">
          <div className="mb-1 text-[10.5px] font-medium text-[#4C1D95]">离线 KaTeX 数学公式实时排版预览</div>
          <div ref={katexRef} className="overflow-x-auto text-[13px] text-[#1F1F1F]" />
        </div>
      ) : null}
    </>
  );
}
