import { useEffect, useState } from "react";
import { errorMessage } from "../../api/client";
import { useApi } from "../../app/providers";
import { useRouter } from "../../app/router";
import { Badge, Button, inputCls, Notice } from "../../components/ui";
import { blobToManagedUrl } from "../../lib/blobUrl";
import { type Bbox, buildReaderSearch } from "../../lib/deeplink";
import { OcrCandidateDiffList } from "./OcrCandidateDiffList";
import { OCR_REASON_LABEL } from "./OcrDiagnosticBar";
import { normalizeSemanticKind, SEMANTIC_PALETTE, type TwinOverlayBox } from "./OcrSemanticPalette";

export interface OcrHotfixInspectorProps {
  docId: string;
  pageNo: number;
  box: TwinOverlayBox | null;
  rescuedBbox: Bbox | null;
  fallbackClauseId: string | null;
  onCommitted: () => void;
}

export function OcrHotfixInspector({
  docId,
  pageNo,
  box,
  rescuedBbox,
  fallbackClauseId,
  onCommitted,
}: OcrHotfixInspectorProps) {
  const api = useApi();
  const { navigate } = useRouter();
  const [fixMode, setFixMode] = useState<"TEXT_FIX" | "IMAGE_TO_TEXT">("TEXT_FIX");
  const [fixText, setFixText] = useState("");
  const [cropSrc, setCropSrc] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);

  const alertId = box?.alert_id ?? null;
  const isMissedInk = Boolean(rescuedBbox) || (box?.qa_reasons ?? []).includes("MISSED_INK");

  useEffect(() => {
    setError(null);
    setInfo(null);
    setFixMode(isMissedInk ? "IMAGE_TO_TEXT" : "TEXT_FIX");
    setFixText(rescuedBbox ? "" : String(box?.text ?? box?.body_text ?? ""));
  }, [box, rescuedBbox, isMissedInk]);

  useEffect(() => {
    if (!alertId) {
      setCropSrc(null);
      return;
    }
    let cancelled = false;
    let revokeFn: (() => void) | null = null;
    api
      .fetchOcrCropPng(alertId)
      .then((blob) => blobToManagedUrl(blob))
      .then((managed) => {
        if (!managed) return;
        if (cancelled) {
          managed.revoke();
          return;
        }
        revokeFn = managed.revoke;
        setCropSrc(managed.url);
      })
      .catch(() => {
        if (!cancelled) setCropSrc(null);
      });
    return () => {
      cancelled = true;
      revokeFn?.();
    };
  }, [api, alertId]);



  const targetClauseId = box?.clause_id || box?.owner_clause_id || fallbackClauseId || `${docId}::p${pageNo}`;
  const activeBbox: number[] | null = rescuedBbox
    ? [...rescuedBbox]
    : Array.isArray(box?.bbox) && box.bbox.length >= 4
      ? box.bbox.slice(0, 4)
      : null;

  const submitHotfix = async () => {
    if (!fixText.trim()) {
      setError("请填写修正或补录后的正文内容。");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await api.applyHotfix({
        anchor_uri: targetClauseId,
        clause_id: targetClauseId,
        op_type: fixMode,
        patched_text: fixText.trim(),
        crop_bbox: activeBbox ?? undefined,
      });
      setInfo("已写入热修补丁并同步向量库，区块状态已转为 HUMAN_VERIFIED。");
      onCommitted();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  const resolveAlert = async (action: "FIXED" | "IGNORED") => {
    if (!alertId) return;
    setBusy(true);
    setError(null);
    try {
      await api.resolveOcrAnomaly(alertId, action);
      setInfo(`存疑告警已标记为 ${action}。`);
      onCommitted();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  if (!box && !rescuedBbox) {
    return (
      <div className="rounded-md border border-[#E1E3E1] bg-[#F8FAFD] px-3 py-2 text-[12px] text-[#444746]">
        点击右侧任一语义/存疑色块，或开启「框选补录漏墨」在左侧原图拖拽区域，即可在此查看多引擎候选差异并执行热修。
      </div>
    );
  }

  const semKind = normalizeSemanticKind(box?.semantic_kind);
  const semSpec = SEMANTIC_PALETTE[semKind];
  const reasons = box?.qa_reasons ?? [];

  return (
    <div
      data-testid="ocr-hotfix-inspector"
      className="space-y-2.5 rounded-lg border border-[#D3E3FD] bg-[#F8FAFD] p-3 text-[12px]"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className={`rounded px-1.5 py-0.5 text-[11px] font-semibold ${semSpec.badgeCls}`}>
            {rescuedBbox ? "漏墨补录选区" : semSpec.label}
          </span>
          {box?.is_mandatory_bold ? (
            <span className="rounded bg-[#FCE8E6] px-1.5 py-0.5 text-[11px] font-semibold text-[#B3261E]">
              强条黑体
            </span>
          ) : null}
          {box?.clause_path ? <span className="font-mono text-[11.5px] text-[#1F1F1F]">{box.clause_path}</span> : null}
          {reasons.map((r) => (
            <Badge key={r} tone="warn">
              {OCR_REASON_LABEL[r] ?? r}
            </Badge>
          ))}
          {box?.qa_state === "AUTO_FIXED" ? <Badge tone="info">机器已修</Badge> : null}
          {box?.qa_state === "HUMAN_VERIFIED" ? <Badge tone="success">✓ 人工已核</Badge> : null}
        </div>
        <Button
          variant="ghost"
          className="px-2 py-0.5 text-[11.5px]"
          onClick={() =>
            navigate(
              "reader",
              buildReaderSearch({
                clauseId: targetClauseId,
                docId,
                page: pageNo,
                bbox: activeBbox && activeBbox.length === 4 ? (activeBbox as Bbox) : undefined,
              }),
            )
          }
        >
          在阅读器中打开
        </Button>
      </div>

      {error ? <Notice tone="error">{error}</Notice> : null}
      {info ? <Notice tone="success">{info}</Notice> : null}

      <div className="grid gap-3 lg:grid-cols-[minmax(0,260px)_1fr]">
        {cropSrc ? (
          <div
            data-testid="twin-crop-preview"
            className="flex flex-col justify-between rounded border border-[#E1E3E1] bg-white p-2"
          >
            <span className="mb-1 text-[11px] font-medium text-[#444746]">原图 2.5x 高清证据切片</span>
            <img
              src={cropSrc}
              alt="原图 2.5x 局部证据切片"
              className="max-h-32 w-auto rounded border border-[#E1E3E1] object-contain"
            />
          </div>
        ) : null}

        <div className={`space-y-2 ${cropSrc ? "" : "lg:col-span-2"}`}>
          <OcrCandidateDiffList box={box} fixText={fixText} onApplyCandidate={setFixText} />

          <div className="flex flex-wrap items-center gap-2">
            <div className="inline-flex rounded bg-[#E8EEF7] p-0.5 text-[11px]">
              <button
                type="button"
                onClick={() => setFixMode("TEXT_FIX")}
                aria-pressed={fixMode === "TEXT_FIX"}
                className={`rounded px-2 py-0.5 ${fixMode === "TEXT_FIX" ? "bg-white font-semibold text-[#0B57D0]" : "text-[#444746]"}`}
              >
                TEXT_FIX 改字
              </button>
              <button
                type="button"
                onClick={() => setFixMode("IMAGE_TO_TEXT")}
                aria-pressed={fixMode === "IMAGE_TO_TEXT"}
                className={`rounded px-2 py-0.5 ${fixMode === "IMAGE_TO_TEXT" ? "bg-white font-semibold text-[#0B57D0]" : "text-[#444746]"}`}
              >
                IMAGE_TO_TEXT 补录漏墨
              </button>
            </div>
            {activeBbox ? (
              <span className="font-mono text-[10.5px] text-[#747775]">
                BBox [{activeBbox.map((n) => Number(n).toFixed(3)).join(", ")}]
              </span>
            ) : null}
          </div>

          <textarea
            rows={2}
            aria-label="双栏热修正文"
            className={`${inputCls} font-mono text-[12px]`}
            value={fixText}
            onChange={(e) => setFixText(e.target.value)}
            placeholder="输入修正后的条文/公式/表格文本…"
          />

          <div className="flex flex-wrap items-center gap-1.5">
            <Button variant="primary" disabled={busy} onClick={() => void submitHotfix()}>
              热修入库
            </Button>
            {alertId ? (
              <>
                <Button variant="secondary" disabled={busy} onClick={() => void resolveAlert("FIXED")}>
                  确认无误
                </Button>
                <Button variant="ghost" disabled={busy} onClick={() => void resolveAlert("IGNORED")}>
                  忽略噪声
                </Button>
              </>
            ) : null}
          </div>
        </div>
      </div>
    </div>
  );
}
