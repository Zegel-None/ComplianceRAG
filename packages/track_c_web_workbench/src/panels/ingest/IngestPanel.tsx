import { useCallback, useEffect, useState } from "react";
import { useApi } from "../../app/providers";
import { AlertTriangleIcon } from "../../components/icons";
import { notifyShellSync } from "../../lib/shellSync";
import { DocsManager } from "./DocsManager";
import { IngestConsole } from "./IngestConsole";
import { OcrReviewBoard } from "./OcrReviewBoard";
import { OcrTwinPageCompare } from "./OcrTwinPageCompare";

interface TwinTarget {
  docId: string;
  pageNo: number;
  alertId?: string | null;
}

export function IngestPanel() {
  const api = useApi();
  const [refreshToken, setRefreshToken] = useState(0);
  const [subView, setSubView] = useState<"docs" | "ocr" | "twin">("docs");
  const [twinTarget, setTwinTarget] = useState<TwinTarget | null>(null);
  const [pendingOcrCount, setPendingOcrCount] = useState(0);

  const openTwinCompare = useCallback((target: TwinTarget) => {
    setTwinTarget(target);
    setSubView("twin");
  }, []);

  const triggerRefresh = useCallback(() => {
    setRefreshToken((n) => n + 1);
    notifyShellSync();
  }, []);

  useEffect(() => {
    void refreshToken;
    let cancelled = false;
    api
      .listOcrQueue(true)
      .then((list) => {
        if (!cancelled) setPendingOcrCount(list.length);
      })
      .catch(() => {
        if (!cancelled) setPendingOcrCount(0);
      });
    return () => {
      cancelled = true;
    };
  }, [api, refreshToken]);

  return (
    <div className="space-y-3">
      <IngestConsole onJobFinished={triggerRefresh} />

      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[#E1E3E1] bg-white px-3 py-2">
        <div className="inline-flex items-center gap-1 rounded-md bg-[#F0F4F9] p-0.5" data-testid="kb-subview-switch">
          <button
            type="button"
            onClick={() => setSubView("docs")}
            aria-pressed={subView === "docs"}
            className={`rounded px-3 py-1 text-[12.5px] font-medium transition-colors ${
              subView === "docs" ? "bg-white font-semibold text-[#0B57D0] shadow-xs" : "text-[#444746] hover:text-[#1F1F1F]"
            }`}
          >
            知识库文档列表
          </button>
          <button
            type="button"
            onClick={() => setSubView("ocr")}
            aria-pressed={subView === "ocr"}
            data-testid="toggle-ocr-subview"
            className={`inline-flex items-center gap-1.5 rounded px-3 py-1 text-[12.5px] font-medium transition-colors ${
              subView === "ocr"
                ? "bg-[#FEF7E0] font-semibold text-[#B06000] ring-1 ring-[#F9AB00]"
                : "text-[#444746] hover:text-[#1F1F1F]"
            }`}
          >
            <AlertTriangleIcon className="h-3.5 w-3.5 text-[#B06000]" />
            <span>OCR 抽检队列</span>
            <span
              data-testid="ocr-pending-badge"
              className={`rounded-full px-1.5 py-0.2 font-mono text-[11px] tabular-nums ${
                pendingOcrCount > 0 ? "bg-[#F9AB00] font-bold text-[#1F1F1F]" : "bg-[#E1E3E1] text-[#444746]"
              }`}
            >
              {pendingOcrCount}
            </span>
          </button>
          {twinTarget ? (
            <button
              type="button"
              onClick={() => setSubView("twin")}
              aria-pressed={subView === "twin"}
              data-testid="toggle-twin-subview"
              className={`rounded px-3 py-1 text-[12.5px] font-medium transition-colors ${
                subView === "twin"
                  ? "bg-white font-semibold text-[#0B57D0] shadow-xs"
                  : "text-[#444746] hover:text-[#1F1F1F]"
              }`}
            >
              1:1 双栏核对
            </button>
          ) : null}
        </div>
        <span className="text-[11.5px] text-[#747775]">
          {subView === "docs"
            ? "双列筛选 · 52px 双行资产清单"
            : subView === "twin"
              ? "1:1 矢量重建 · 8 类语义底色 · 存疑拍板工作台"
              : "1:1 原件与 OCR 回拼双栏核验"}
        </span>
      </div>

      {subView === "docs" ? (
        <DocsManager
          refreshToken={refreshToken}
          onDocsChanged={triggerRefresh}
          onOpenTwinCompare={(docId) => openTwinCompare({ docId, pageNo: 1 })}
        />
      ) : subView === "twin" && twinTarget ? (
        <OcrTwinPageCompare
          initialDocId={twinTarget.docId}
          initialPageNo={twinTarget.pageNo}
          initialAlertId={twinTarget.alertId}
          refreshToken={refreshToken}
          onBackToDocs={() => setSubView("docs")}
          onChanged={triggerRefresh}
        />
      ) : (
        <OcrReviewBoard
          refreshToken={refreshToken}
          onBackToDocs={() => setSubView("docs")}
          onQueueChanged={triggerRefresh}
          onOpenTwinCompare={openTwinCompare}
        />
      )}
    </div>
  );
}
