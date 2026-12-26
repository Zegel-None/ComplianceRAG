import { useCallback, useEffect, useMemo, useState } from "react";
import { errorMessage } from "../../api/client";
import type { OcrAnomalyItem, OverlayBox, ReconstructPreview } from "../../api/types";
import { useApi } from "../../app/providers";
import { useRouter } from "../../app/router";
import { PdfPageView } from "../../components/PdfPageView";
import { Badge, Button, Card, inputCls, Notice } from "../../components/ui";
import { bboxToOverlay } from "../../lib/bbox";
import { blobToManagedUrl, extractArtifactIdFromUrl } from "../../lib/blobUrl";
import { buildReaderSearch, parseBbox } from "../../lib/deeplink";
import { OCR_REASON_LABEL, OcrDiagnosticBar, ocrStatusTone } from "./OcrDiagnosticBar";

export function sortBySeverity(items: OcrAnomalyItem[]): OcrAnomalyItem[] {
  return [...items].sort((a, b) => (b.severity_score ?? 0) - (a.severity_score ?? 0));
}

interface RenderOverlayBox {
  key: string;
  rect: NonNullable<ReturnType<typeof bboxToOverlay>>;
  text: string;
  confidence: number | null;
  isAlert: boolean;
  clausePath?: string;
}

function confidenceStyle(confidence: number | null, isAlert: boolean): string {
  if (isAlert || (confidence !== null && confidence < 0.6)) {
    return "border-[#B3261E] bg-[#FCE8E6]/90 text-[#B3261E]";
  }
  if (confidence !== null && confidence < 0.85) {
    return "border-[#F9AB00] bg-[#FEF7E0]/90 text-[#B06000]";
  }
  if (confidence !== null) {
    return "border-[#137333] bg-[#E6F4EA]/90 text-[#137333]";
  }
  return "border-[#C4C7C5] bg-white/90 text-[#1F1F1F]";
}

function toOverlayBoxes(preview: ReconstructPreview): RenderOverlayBox[] {
  const boxes: RenderOverlayBox[] = [];
  const item = preview.item;
  const main = parseBbox(item.bbox);
  if (main) {
    const rect = bboxToOverlay(main, "TOPLEFT");
    if (rect) {
      boxes.push({
        key: "alert",
        rect,
        text: item.suspect_text || "（OCR 未识别出文字 / 误切为图片框）",
        confidence: typeof item.confidence_score === "number" ? item.confidence_score : null,
        isAlert: true,
      });
    }
  }
  (preview.overlays ?? []).forEach((ov: OverlayBox, i: number) => {
    const b = parseBbox(ov.bbox);
    const rect = b ? bboxToOverlay(b, "TOPLEFT") : null;
    if (rect) {
      boxes.push({
        key: `ov-${i}`,
        rect,
        text: typeof ov.text === "string" ? ov.text : "",
        confidence: typeof ov.confidence === "number" ? ov.confidence : null,
        isAlert: false,
        clausePath: ov.clause_path || undefined,
      });
    }
  });
  return boxes;
}

function AnomalyCompare({ alertId, onResolved }: { alertId: string; onResolved: () => void }) {
  const api = useApi();
  const { navigate } = useRouter();
  const [preview, setPreview] = useState<ReconstructPreview | null>(null);
  const [pdf, setPdf] = useState<ArrayBuffer | null>(null);
  const [pdfError, setPdfError] = useState<string | null>(null);
  const [cropSrc, setCropSrc] = useState<string | null>(null);
  const [reconstructedSrc, setReconstructedSrc] = useState<string | null>(null);
  const [rightMode, setRightMode] = useState<"overlays" | "image">("overlays");
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [fixMode, setFixMode] = useState<"TEXT_FIX" | "IMAGE_TO_TEXT">("IMAGE_TO_TEXT");
  const [fixText, setFixText] = useState("");

  useEffect(() => {
    let cancelled = false;
    const revokers: Array<() => void> = [];
    setPreview(null);
    setPdf(null);
    setPdfError(null);
    setCropSrc(null);
    setReconstructedSrc(null);
    setRightMode("overlays");
    setError(null);
    setInfo(null);
    (async () => {
      try {
        const p = await api.getReconstructPreview(alertId);
        if (cancelled) return;
        setPreview(p);
        setFixText(p.item.suspect_text ?? "");

        const tasks: Array<Promise<void>> = [];

        if (p.raw_pdf_url) {
          tasks.push(
            api
              .fetchRawPdf(p.item.doc_id)
              .then((bytes) => {
                if (!cancelled) setPdf(bytes);
              })
              .catch((e) => {
                if (!cancelled) setPdfError(errorMessage(e));
              }),
          );
        }

        if (p.crop_image_url !== "") {
          tasks.push(
            api
              .fetchOcrCropPng(alertId)
              .then((blob) => blobToManagedUrl(blob))
              .then((managed) => {
                if (!managed) return;
                if (cancelled) {
                  managed.revoke();
                  return;
                }
                revokers.push(managed.revoke);
                setCropSrc(managed.url);
              })
              .catch(() => {
                // Gracefully hide missing/404 crop image without surfacing an error alert.
                if (!cancelled) setCropSrc(null);
              }),
          );
        }

        if (p.reconstructed_image_url) {
          const reconArtId = extractArtifactIdFromUrl(p.reconstructed_image_url);
          if (reconArtId) {
            tasks.push(
              api
                .fetchReaderArtifact(reconArtId)
                .then((blob) => blobToManagedUrl(blob))
                .then((managed) => {
                  if (!managed) return;
                  if (cancelled) {
                    managed.revoke();
                    return;
                  }
                  revokers.push(managed.revoke);
                  setReconstructedSrc(managed.url);
                })
                .catch(() => {
                  if (!cancelled) setReconstructedSrc(null);
                }),
            );
          } else {
            setReconstructedSrc(api.resolveUrl(p.reconstructed_image_url));
          }
        }

        await Promise.all(tasks);
      } catch (e) {
        if (!cancelled) setError(errorMessage(e));
      }
    })();
    return () => {
      cancelled = true;
      for (const fn of revokers) fn();
    };
  }, [api, alertId]);

  const resolve = async (action: "FIXED" | "IGNORED") => {
    setBusy(true);
    setError(null);
    try {
      const r = await api.resolveOcrAnomaly(alertId, action);
      setInfo(`告警 ${r.alert_id} 已处置为 ${r.review_status}`);
      onResolved();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  /** 改字/误切图补录：POST /api/v1/reader/hotfix 会自动将关联告警置为 FIXED，提交后直接刷新队列。 */
  const submitHotfix = async () => {
    const item = preview?.item;
    if (!item?.owner_clause_id) return;
    if (!fixText.trim()) {
      setError("请填写修正后的正文。");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const lookup = await api.lookupClause({ clause_id: item.owner_clause_id });
      if (lookup.status !== "OK" || !lookup.clause) {
        throw new Error(lookup.friendly_message || "源文档已移除，无法热修");
      }
      const res = await api.applyHotfix({
        clause_id: lookup.clause.clause_id,
        anchor_uri: lookup.clause.anchor_uri,
        op_type: fixMode,
        patched_text: fixText,
        crop_bbox: fixMode === "IMAGE_TO_TEXT" ? (parseBbox(item.bbox) ?? []) : [],
        operator_note: `OCR 抽检 ${item.alert_id} 处置`,
      });
      setInfo(`已热修条款（${res.status ?? "SYNCED"}），关联告警 ${item.alert_id} 已自动标记为 FIXED`);
      onResolved();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  if (error && !preview) return <Notice tone="error">{error}</Notice>;
  if (!preview) return <p className="text-sm text-slate-500">正在加载回拼预览…</p>;
  const item = preview.item;
  const bbox = parseBbox(item.bbox);
  const boxes = toOverlayBoxes(preview);

  return (
    <div className="space-y-3" data-testid="anomaly-compare">
      <OcrDiagnosticBar item={item} />
      {cropSrc ? (
        <figure className="rounded-md border border-[#F9AB00] bg-[#FEF7E0]/50 p-2.5" data-testid="ocr-crop-preview">
          <figcaption className="mb-1 text-[11.5px] font-semibold text-[#B06000]">
            未去章原图高清切片（crop.png）
          </figcaption>
          <img
            src={cropSrc}
            alt="未去章原图高清切片"
            className="max-h-52 max-w-full rounded border border-[#E1E3E1] bg-white object-contain"
            onError={() => setCropSrc(null)}
          />
        </figure>
      ) : null}
      <div className="grid gap-3 md:grid-cols-2">
        <div className="min-w-0 overflow-auto rounded-md border border-[#E1E3E1] bg-[#EDF2FA] p-2.5">
          <h3 className="mb-1.5 text-[12px] font-semibold text-[#1F1F1F]">左：原始 PDF 页</h3>
          {pdfError ? <Notice tone="error">原件加载失败：{pdfError}</Notice> : null}
          <PdfPageView data={pdf} pageNumber={item.page_no ?? 1} highlights={bbox ? [bbox] : []} scale={1} label="原件" />
        </div>
        <div className="min-w-0 rounded-md border border-[#E1E3E1] bg-[#EDF2FA] p-2.5">
          <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-[12px] font-semibold text-[#1F1F1F]">右：OCR 回拼框体（1:1 版式）</h3>
            {reconstructedSrc ? (
              <div className="flex items-center gap-1 text-xs">
                <Button
                  variant={rightMode === "overlays" ? "primary" : "ghost"}
                  className="px-2 py-0.5 text-xs"
                  onClick={() => setRightMode("overlays")}
                >
                  识别框 overlays
                </Button>
                <Button
                  variant={rightMode === "image" ? "primary" : "ghost"}
                  className="px-2 py-0.5 text-xs"
                  onClick={() => setRightMode("image")}
                >
                  回拼整页图
                </Button>
              </div>
            ) : null}
          </div>
          {rightMode === "image" && reconstructedSrc ? (
            <div className="overflow-auto rounded border border-slate-200 bg-slate-50 p-1">
              <img
                src={reconstructedSrc}
                alt="OCR 回拼整页图"
                data-testid="ocr-reconstructed-image"
                className="w-full object-contain"
                onError={() => setRightMode("overlays")}
              />
            </div>
          ) : (
            <>
              <div className="mb-1 flex flex-wrap gap-2 text-[11px] text-slate-500">
                <span className="inline-flex items-center gap-1">
                  <span className="inline-block h-2 w-2 rounded-full bg-rose-500" />
                  低置信度 &lt;0.60
                </span>
                <span className="inline-flex items-center gap-1">
                  <span className="inline-block h-2 w-2 rounded-full bg-amber-500" />
                  中 0.60–0.84
                </span>
                <span className="inline-flex items-center gap-1">
                  <span className="inline-block h-2 w-2 rounded-full bg-emerald-500" />
                  高 ≥0.85
                </span>
              </div>
              <div
                className="relative w-full border border-dashed border-slate-300 bg-slate-50"
                style={{ aspectRatio: "210 / 297" }}
                data-testid="ocr-reconstruct"
              >
                {boxes.map((b) => (
                  <div
                    key={b.key}
                    data-confidence={b.confidence === null ? "" : b.confidence.toFixed(2)}
                    data-kind={b.isAlert ? "alert" : "overlay"}
                    title={b.confidence !== null ? `置信度 ${b.confidence.toFixed(2)}` : undefined}
                    className={`absolute overflow-hidden border p-0.5 text-[10px] leading-tight ${confidenceStyle(
                      b.confidence,
                      b.isAlert,
                    )}`}
                    style={{
                      left: `${b.rect.left}%`,
                      top: `${b.rect.top}%`,
                      width: `${b.rect.width}%`,
                      height: `${b.rect.height}%`,
                    }}
                  >
                    {b.confidence !== null || b.clausePath ? (
                      <div className="mb-0.5 flex items-center gap-1 font-mono text-[9px] opacity-80">
                        {b.clausePath ? <span>{b.clausePath}</span> : null}
                        {b.confidence !== null ? <span>{Math.round(b.confidence * 100)}%</span> : null}
                      </div>
                    ) : null}
                    <div>{b.text}</div>
                  </div>
                ))}
              </div>
            </>
          )}
        </div>
      </div>
      {item.owner_clause_id ? (
        <div className="space-y-2 rounded border border-slate-200 p-3">
          <div className="flex items-center gap-3 text-sm">
            <span className="font-medium">原地改字 / 误切图补录为正文</span>
            <label className="flex items-center gap-1">
              <input
                type="radio"
                name={`fix-${alertId}`}
                checked={fixMode === "IMAGE_TO_TEXT"}
                onChange={() => setFixMode("IMAGE_TO_TEXT")}
              />
              IMAGE_TO_TEXT
            </label>
            <label className="flex items-center gap-1">
              <input
                type="radio"
                name={`fix-${alertId}`}
                checked={fixMode === "TEXT_FIX"}
                onChange={() => setFixMode("TEXT_FIX")}
              />
              TEXT_FIX
            </label>
          </div>
          <textarea
            className={`${inputCls} h-20`}
            aria-label="修正后的正文"
            value={fixText}
            onChange={(e) => setFixText(e.target.value)}
          />
          <div className="flex gap-2">
            <Button variant="primary" disabled={busy} onClick={() => void submitHotfix()}>
              热修并标记 FIXED
            </Button>
            <Button
              variant="ghost"
              onClick={() =>
                navigate("reader", buildReaderSearch({ clauseId: item.owner_clause_id ?? undefined, page: item.page_no, bbox }))
              }
            >
              在阅读器中打开
            </Button>
          </div>
        </div>
      ) : null}
      <div className="flex gap-2">
        <Button disabled={busy} onClick={() => void resolve("FIXED")}>
          标记已修复 FIXED
        </Button>
        <Button disabled={busy} onClick={() => void resolve("IGNORED")}>
          版面正常，忽略告警 IGNORED
        </Button>
      </div>
      {error ? <Notice tone="error">{error}</Notice> : null}
      {info ? <Notice tone="success">{info}</Notice> : null}
    </div>
  );
}

export function OcrReviewBoard({
  refreshToken = 0,
  onBackToDocs,
  onQueueChanged,
  onOpenTwinCompare,
}: {
  refreshToken?: number;
  onBackToDocs?: () => void;
  onQueueChanged?: () => void;
  onOpenTwinCompare?: (target: { docId: string; pageNo: number; alertId?: string | null }) => void;
}) {
  const api = useApi();
  const [onlyPending, setOnlyPending] = useState(true);
  const [items, setItems] = useState<OcrAnomalyItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setItems(await api.listOcrQueue(onlyPending));
      setError(null);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setLoading(false);
    }
  }, [api, onlyPending]);

  useEffect(() => {
    void refreshToken;
    void load();
  }, [load, refreshToken]);

  const sorted = useMemo(() => sortBySeverity(items), [items]);

  const handleResolved = () => {
    void load();
    onQueueChanged?.();
  };

  return (
    <Card
      title={
        <span className="inline-flex flex-wrap items-center gap-2">
          {onBackToDocs ? (
            <button
              type="button"
              onClick={onBackToDocs}
              data-testid="ocr-back-to-docs"
              className="rounded px-1.5 py-0.5 text-[12px] font-medium text-[#0B57D0] hover:bg-[#F0F4F9]"
            >
              ← 返回文档列表
            </button>
          ) : null}
          <span>OCR 质检异常抽检（{sorted.length}）</span>
        </span>
      }
      actions={
        <>
          <div className="inline-flex items-center rounded-md bg-[#F0F4F9] p-0.5 text-[11.5px]">
            <button
              type="button"
              onClick={() => setOnlyPending(true)}
              aria-pressed={onlyPending}
              className={`rounded px-2 py-0.5 font-medium ${
                onlyPending ? "bg-[#D3E3FD] font-semibold text-[#041E49]" : "text-[#444746]"
              }`}
            >
              仅待处置
            </button>
            <button
              type="button"
              onClick={() => setOnlyPending(false)}
              aria-pressed={!onlyPending}
              className={`rounded px-2 py-0.5 font-medium ${
                !onlyPending ? "bg-[#D3E3FD] font-semibold text-[#041E49]" : "text-[#444746]"
              }`}
            >
              全部记录
            </button>
          </div>
          <Button onClick={() => void load()}>刷新</Button>
        </>
      }
    >
      {error ? <Notice tone="error">{error}</Notice> : null}
      {loading && items.length === 0 ? <p className="text-[12.5px] text-[#747775]">加载中…</p> : null}
      {!loading && sorted.length === 0 && !error ? <Notice tone="success">暂无待抽检异常页。</Notice> : null}
      {sorted.length > 0 ? (
        <div className="overflow-x-auto rounded-md border border-[#E1E3E1]">
          <table className="w-full text-left text-[12.5px]">
            <thead className="bg-[#F8FAFD] text-[11px] font-medium text-[#444746]">
              <tr>
                <th className="px-2.5 py-1.5">风险分</th>
                <th className="px-2.5 py-1.5">文档</th>
                <th className="px-2.5 py-1.5">页</th>
                <th className="px-2.5 py-1.5">原因</th>
                <th className="px-2.5 py-1.5">状态</th>
                <th className="px-2.5 py-1.5 text-right">操作</th>
              </tr>
            </thead>
            <tbody>
              {sorted.map((it) => (
                <tr
                  key={it.alert_id}
                  className={`border-t border-[#E1E3E1] transition-colors ${
                    selected === it.alert_id ? "bg-[#D3E3FD]/45" : "hover:bg-[#F8FAFD]"
                  }`}
                >
                  <td className="px-2.5 py-1.5 font-mono font-semibold text-[#B06000] tabular-nums">
                    {(it.severity_score ?? 0).toFixed(2)}
                  </td>
                  <td className="max-w-xs truncate px-2.5 py-1.5 font-medium text-[#1F1F1F]">
                    {it.doc_title || it.doc_id}
                  </td>
                  <td className="px-2.5 py-1.5 font-mono tabular-nums">P{it.page_no ?? 1}</td>
                  <td className="px-2.5 py-1.5 text-[#444746]">{OCR_REASON_LABEL[it.reason] ?? it.reason}</td>
                  <td className="px-2.5 py-1.5">
                    <Badge tone={ocrStatusTone(it.review_status)}>{it.review_status ?? "PENDING"}</Badge>
                  </td>
                  <td className="space-x-1 px-2.5 py-1.5 text-right">
                    {onOpenTwinCompare ? (
                      <Button
                        variant="tonal"
                        className="px-2 py-0.5 text-[11.5px]"
                        onClick={() =>
                          onOpenTwinCompare({ docId: it.doc_id, pageNo: it.page_no ?? 1, alertId: it.alert_id })
                        }
                        aria-label={`双栏核对 ${it.alert_id}`}
                      >
                        双栏核对
                      </Button>
                    ) : null}
                    <Button
                      variant={selected === it.alert_id ? "tonal" : "ghost"}
                      className="px-2 py-0.5 text-[11.5px]"
                      onClick={() => setSelected(it.alert_id)}
                      aria-label={`抽检 ${it.alert_id}`}
                    >
                      抽检
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {selected ? (
        <div className="mt-3.5 border-t border-[#E1E3E1] pt-3.5">
          <AnomalyCompare key={selected} alertId={selected} onResolved={handleResolved} />
        </div>
      ) : null}
    </Card>
  );
}
