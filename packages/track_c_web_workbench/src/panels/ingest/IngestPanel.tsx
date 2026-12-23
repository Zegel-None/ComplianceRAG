import { DocsManager } from "./DocsManager";
import { IngestConsole } from "./IngestConsole";
import { OcrReviewBoard } from "./OcrReviewBoard";

export function IngestPanel() {
  return (
    <div className="space-y-4">
      <IngestConsole />
      <OcrReviewBoard />
      <DocsManager />
    </div>
  );
}
