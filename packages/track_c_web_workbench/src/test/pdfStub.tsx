// pdf.js cannot run in jsdom; panel tests replace PdfPageView with this probe exposing its props.
// Real drag-to-select pixel coordinate conversion is tested separately in PdfPageView.test.tsx.
import type { PdfPageViewProps } from "../components/PdfPageView";

export function PdfPageView(props: PdfPageViewProps) {
  return (
    <div
      data-testid="pdf-page-view"
      data-loaded={props.data ? "yes" : "no"}
      data-page={props.pageNumber}
      data-highlights={JSON.stringify(props.highlights ?? [])}
      data-origin={props.origin ?? "TOPLEFT"}
      data-selectable={props.selectable ? "yes" : "no"}
      data-selected-bbox={JSON.stringify(props.selectedBbox ?? null)}
    >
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
