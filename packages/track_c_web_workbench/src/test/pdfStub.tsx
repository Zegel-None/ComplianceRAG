import { useEffect } from "react";
import type { PdfPageViewProps } from "../components/PdfPageView";

export function PdfPageView(props: PdfPageViewProps) {
  const { onNumPages, data } = props;
  useEffect(() => {
    if (data && onNumPages) onNumPages(60);
  }, [data, onNumPages]);

  const hasArrow = props.showRedArrow !== false && Boolean(props.highlights && props.highlights.length > 0);

  return (
    <div
      data-testid="pdf-page-view"
      data-loaded={props.data ? "yes" : "no"}
      data-page={props.pageNumber}
      data-highlights={JSON.stringify(props.highlights ?? [])}
      data-origin={props.origin ?? "TOPLEFT"}
      data-scale={String(props.scale ?? 1.4)}
      data-scroll-mode={props.scrollMode ?? "single"}
      data-red-arrow={hasArrow ? "yes" : "no"}
      data-selectable={props.selectable ? "yes" : "no"}
      data-selected-bbox={JSON.stringify(props.selectedBbox ?? null)}
    >
      {hasArrow ? <span data-testid="pdf-red-arrow" /> : null}
      {props.selectable && props.onSelectBbox ? (
        <button
          type="button"
          data-testid="stub-drag-select"
          onClick={() => props.onSelectBbox?.([0.1234, 0.2345, 0.6789, 0.7891])}
        >
          模拟画布框选
        </button>
      ) : null}
    </div>
  );
}
