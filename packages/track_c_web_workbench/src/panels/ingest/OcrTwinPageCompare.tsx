import { useCallback, useEffect, useMemo, useState } from "react";
import { errorMessage } from "../../api/client";
import type { DocumentListItem } from "../../api/types";
import { useApi } from "../../app/providers";
import { Notice } from "../../components/ui";
import { type Bbox, parseBbox } from "../../lib/deeplink";
import { OcrHotfixInspector } from "./OcrHotfixInspector";
import type { DocTwinManifest, TwinLayerMode, TwinOverlayBox } from "./OcrSemanticPalette";
import { makeTwinBoxId, OcrTwinSemanticCanvas } from "./OcrTwinSemanticCanvas";
import { OcrTwinToolbar } from "./OcrTwinToolbar";

function hasPdfMagic(buf: ArrayBuffer): boolean {
  if (buf.byteLength < 5) return false;
  const u8 = new Uint8Array(buf, 0, 5);
  return u8[0] === 0x25 && u8[1] === 0x50 && u8[2] === 0x44 && u8[3] === 0x46;
}

export interface OcrTwinPageCompareProps {
  initialDocId: string;
  initialPageNo?: number;
  initialAlertId?: string | null;
  refreshToken?: number;
  onBackToDocs?: () => void;
  onChanged?: () => void;
}

export function OcrTwinPageCompare({
  initialDocId,
  initialPageNo = 1,
  initialAlertId = null,
  refreshToken = 0,
  onBackToDocs,
  onChanged,
}: OcrTwinPageCompareProps) {
  const api = useApi();
  const [docs, setDocs] = useState<DocumentListItem[]>([]);
  const [docId, setDocId] = useState(initialDocId);
  const [pageNo, setPageNo] = useState(Math.max(1, initialPageNo));
  const [manifest, setManifest] = useState<DocTwinManifest | null>(null);
  const [rawPdf, setRawPdf] = useState<ArrayBuffer | null>(null);
  const [reconPdf, setReconPdf] = useState<ArrayBuffer | null>(null);
  const [reloadTick, setReloadTick] = useState(0);
  const [error, setError] = useState<string | null>(null);

  const [onlyDoubtPages, setOnlyDoubtPages] = useState(false);
  const [showAutoFixed, setShowAutoFixed] = useState(true);
  const [layerMode, setLayerMode] = useState<TwinLayerMode>("all");
  const [rescueMode, setRescueMode] = useState(false);
  const [zoom, setZoom] = useState(1.25);
  const [selectedBoxId, setSelectedBoxId] = useState<string | null>(null);
  const [hoveredBoxId, setHoveredBoxId] = useState<string | null>(null);
  const [rescuedBbox, setRescuedBbox] = useState<Bbox | null>(null);



  useEffect(() => {
    setDocId(initialDocId);
    setPageNo(Math.max(1, initialPageNo));
  }, [initialDocId, initialPageNo]);

  useEffect(() => {
    void refreshToken;
    let cancelled = false;
    api
      .listDocs(null)
      .then((list) => {
        if (!cancelled) setDocs(list);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [api, refreshToken]);

  useEffect(() => {
    void reloadTick;
    void refreshToken;
    if (!docId) return;
    let cancelled = false;
    setError(null);
    (async () => {
      try {
        const mBlob = await api.fetchReaderArtifact(`${docId}::ocr_twin_manifest`);
        const mText = new TextDecoder().decode(await mBlob.arrayBuffer());
        const parsed = JSON.parse(mText) as DocTwinManifest;
        if (cancelled) return;
        setManifest(parsed);

        let targetPage = pageNo;
        let targetBoxKey: string | null = null;
        if (initialAlertId) {
          for (const pg of parsed.pages ?? []) {
            const hit = (pg.boxes ?? []).find((b) => b.alert_id === initialAlertId);
            if (hit) {
              targetPage = pg.page_no;
              targetBoxKey = makeTwinBoxId(pg.page_no, hit);
              break;
            }
          }
        }
        const clamped = Math.min(Math.max(1, targetPage), Math.max(1, parsed.total_pages || 1));
        setPageNo(clamped);
        if (targetBoxKey) {
          setSelectedBoxId(targetBoxKey);
        } else {
          const pgObj = (parsed.pages ?? []).find((p) => p.page_no === clamped);
          const firstDoubt = (pgObj?.boxes ?? []).find((b) => b.qa_state === "DOUBT_PENDING");
          setSelectedBoxId(firstDoubt ? makeTwinBoxId(clamped, firstDoubt) : null);
        }
      } catch (e) {
        if (!cancelled) {
          setManifest({ schema_version: "1.0", doc_id: docId, total_pages: 1, pages: [{ page_no: 1, boxes: [] }] });
          setError(errorMessage(e));
        }
      }
    })();

    api
      .fetchRawPdf(docId)
      .then((buf) => {
        if (!cancelled) setRawPdf(hasPdfMagic(buf) ? buf : null);
      })
      .catch(() => {
        if (!cancelled) setRawPdf(null);
      });

    api
      .fetchReaderArtifact(`${docId}::reconstructed_pdf`)
      .then((blob) => blob.arrayBuffer())
      .then((buf) => {
        if (!cancelled) setReconPdf(hasPdfMagic(buf) ? buf : null);
      })
      .catch(() => {
        if (!cancelled) setReconPdf(null);
      });

    return () => {
      cancelled = true;
    };
  }, [api, docId, initialAlertId, pageNo, refreshToken, reloadTick]);

  const pages = manifest?.pages ?? [{ page_no: 1, boxes: [] }];
  const currentPage = useMemo(
    () => pages.find((p) => p.page_no === pageNo) ?? pages[0] ?? { page_no: 1, boxes: [] },
    [pages, pageNo],
  );

  const allDoubts = useMemo(() => {
    const list: Array<{ pageNo: number; boxId: string; box: TwinOverlayBox }> = [];
    for (const pg of pages) {
      for (const bx of pg.boxes ?? []) {
        if (bx.qa_state === "DOUBT_PENDING") {
          list.push({ pageNo: pg.page_no, boxId: makeTwinBoxId(pg.page_no, bx), box: bx });
        }
      }
    }
    return list;
  }, [pages]);

  const jumpDoubt = useCallback(
    (delta: -1 | 1) => {
      if (allDoubts.length === 0) return;
      const curIdx = allDoubts.findIndex((d) => d.boxId === selectedBoxId);
      const nextIdx =
        curIdx === -1 ? (delta === 1 ? 0 : allDoubts.length - 1) : (curIdx + delta + allDoubts.length) % allDoubts.length;
      const target = allDoubts[nextIdx];
      if (!target) return;
      setRescuedBbox(null);
      setPageNo(target.pageNo);
      setSelectedBoxId(target.boxId);
    },
    [allDoubts, selectedBoxId],
  );

  useEffect(() => {
    const onKeyDown = (ev: KeyboardEvent) => {
      const el = ev.target as HTMLElement | null;
      const tag = el?.tagName?.toLowerCase();
      if (tag === "input" || tag === "textarea" || tag === "select" || el?.isContentEditable) return;
      if (ev.key === "j" || ev.key === "J") {
        ev.preventDefault();
        jumpDoubt(1);
      } else if (ev.key === "k" || ev.key === "K") {
        ev.preventDefault();
        jumpDoubt(-1);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [jumpDoubt]);

  const selectedBox = useMemo(
    () => (currentPage.boxes ?? []).find((b) => makeTwinBoxId(currentPage.page_no, b) === selectedBoxId) ?? null,
    [currentPage, selectedBoxId],
  );
  const hoveredBox = useMemo(
    () => (currentPage.boxes ?? []).find((b) => makeTwinBoxId(currentPage.page_no, b) === hoveredBoxId) ?? null,
    [currentPage, hoveredBoxId],
  );

  const linkedLeftHighlights = useMemo<Bbox[]>(() => {
    const target = hoveredBox ?? selectedBox;
    const parsed = target ? parseBbox(target.bbox) : null;
    return parsed ? [parsed] : [];
  }, [hoveredBox, selectedBox]);

  const fallbackClauseId = useMemo(() => {
    const first = (currentPage.boxes ?? []).find((b) => b.clause_id || b.owner_clause_id);
    return first?.clause_id || first?.owner_clause_id || null;
  }, [currentPage]);

  const summary = manifest?.summary;
  const handleCommitted = () => {
    setRescuedBbox(null);
    setRescueMode(false);
    setReloadTick((n) => n + 1);
    onChanged?.();
  };

  return (
    <div data-testid="ocr-twin-compare" className="space-y-2.5">
      <OcrTwinToolbar
        docs={docs.length > 0 ? docs : [{ doc_id: docId, title: manifest?.doc_title || docId }]}
        docId={docId}
        pageNo={currentPage.page_no}
        pages={pages}
        doubtPendingCount={summary?.doubt_pending_count ?? allDoubts.length}
        autoFixedCount={summary?.auto_fixed_count ?? 0}
        humanVerifiedCount={summary?.human_verified_count ?? 0}
        onlyDoubtPages={onlyDoubtPages}
        showAutoFixed={showAutoFixed}
        layerMode={layerMode}
        rescueMode={rescueMode}
        zoom={zoom}
        onSelectDoc={(nextDoc) => {
          setDocId(nextDoc);
          setPageNo(1);
          setSelectedBoxId(null);
          setRescuedBbox(null);
        }}
        onSelectPage={(nextPage) => {
          setPageNo(nextPage);
          setRescuedBbox(null);
        }}
        onToggleOnlyDoubtPages={() => setOnlyDoubtPages((v) => !v)}
        onToggleShowAutoFixed={() => setShowAutoFixed((v) => !v)}
        onChangeLayerMode={setLayerMode}
        onToggleRescueMode={() => setRescueMode((v) => !v)}
        onChangeZoom={setZoom}
        onJumpDoubt={jumpDoubt}
        onBackToDocs={onBackToDocs}
      />

      {error ? <Notice tone="error">{error}</Notice> : null}

      <OcrTwinSemanticCanvas
        currentPage={currentPage}
        rawPdf={rawPdf}
        reconPdf={reconPdf}
        zoom={zoom}
        layerMode={layerMode}
        showAutoFixed={showAutoFixed}
        rescueMode={rescueMode}
        selectedBoxId={selectedBoxId}
        hoveredBoxId={hoveredBoxId}
        rescuedBbox={rescuedBbox}
        linkedLeftHighlights={linkedLeftHighlights}
        onSelectBox={(bid) => {
          setRescuedBbox(null);
          setSelectedBoxId(bid);
        }}
        onHoverBox={setHoveredBoxId}
        onSelectRescueBbox={(bb) => {
          setSelectedBoxId(null);
          setRescuedBbox(bb);
        }}
      />

      <OcrHotfixInspector
        docId={docId}
        pageNo={currentPage.page_no}
        box={selectedBox}
        rescuedBbox={rescuedBbox}
        fallbackClauseId={fallbackClauseId}
        onCommitted={handleCommitted}
      />
    </div>
  );
}
