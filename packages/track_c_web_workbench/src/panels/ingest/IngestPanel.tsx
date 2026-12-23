import { useCallback, useState } from "react";
import { DocsManager } from "./DocsManager";
import { IngestConsole } from "./IngestConsole";
import { OcrReviewBoard } from "./OcrReviewBoard";

export function IngestPanel() {
  const [refreshToken, setRefreshToken] = useState(0);
  const triggerRefresh = useCallback(() => setRefreshToken((n) => n + 1), []);

  return (
    <div className="space-y-4">
      <IngestConsole onJobFinished={triggerRefresh} />
      <OcrReviewBoard refreshToken={refreshToken} />
      <DocsManager refreshToken={refreshToken} onDocsChanged={triggerRefresh} />
    </div>
  );
}
