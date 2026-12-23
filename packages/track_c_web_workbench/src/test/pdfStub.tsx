// pdf.js cannot run in jsdom; tests replace PdfPageView with this probe exposing its props.
// Usage: vi.mock("<rel>/components/PdfPageView", () => import("<rel>/test/pdfStub"));
import type { PdfPageViewProps } from "../components/PdfPageView";

export function PdfPageView(props: PdfPageViewProps) {
  return (
    <div
      data-testid="pdf-page-view"
      data-loaded={props.data ? "yes" : "no"}
      data-page={props.pageNumber}
      data-highlights={JSON.stringify(props.highlights ?? [])}
      data-origin={props.origin ?? "TOPLEFT"}
    />
  );
}
