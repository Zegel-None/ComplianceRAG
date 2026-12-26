import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, errorMessage } from "../../api/client";
import type { EvidenceClauseHit, HotfixResult } from "../../api/types";
import { useApi, useEnterprises } from "../../app/providers";
import { useRouter } from "../../app/router";
import { RedLocatingArrow } from "../../components/icons";
import { PdfPageView } from "../../components/PdfPageView";
import { Button, Card, Notice } from "../../components/ui";
import { blobToManagedUrl, extractArtifactIdFromUrl } from "../../lib/blobUrl";
import {
  type Bbox,
  hasReaderTarget,
  parseReaderDeepLink,
  type ReaderDeepLink,
  resolveReaderTarget,
} from "../../lib/deeplink";
import { FloatingClauseNav } from "./FloatingClauseNav";
import { HotfixDrawer } from "./HotfixDrawer";
import {
  computeFitZoomPercent,
  PdfBottomBar,
  type PdfScrollMode,
  zoomPercentToPdfScale,
} from "./PdfBottomBar";
import { ReaderToolbar } from "./ReaderToolbar";

type LoadState =
  | { kind: "loading" }
  | { kind: "ok"; clause: EvidenceClauseHit | null; hasPdf: boolean }
  | { kind: "removed"; message: string }
  | { kind: "not_found" }
  | { kind: "error"; message: string };

type NonPdfPreviewState =
  | { kind: "none" }
  | { kind: "loading" }
  | { kind: "html"; html: string }
  | { kind: "image"; url: string }
  | { kind: "text"; text: string }
  | { kind: "error"; message: string };

const NON_PDF_LOCATOR_RE = /(office|docx|doc|xlsx|xls|word|excel|html|image|preview)/i;

function isPreviewAssetEntry(entry: Record<string, unknown>): boolean {
  const kind = String(entry.artifact_kind ?? entry.kind ?? "").toLowerCase();
  const media = String(entry.media_type ?? "").toLowerCase();
  return (
    kind === "preview" ||
    kind === "office_preview" ||
    kind === "html_preview" ||
    kind === "page_preview" ||
    media.startsWith("text/html")
  );
}

function findPreviewArtifactId(clause: EvidenceClauseHit | null): string | null {
  if (!clause) return null;
  const loc = clause.locator ?? {};
  const ext = clause.extensions ?? {};
  const directCandidates = [
    loc.preview_artifact_id,
    loc.html_artifact_id,
    ext.preview_artifact_id,
    ext.office_preview_artifact_id,
  ];
  for (const cand of directCandidates) {
    if (typeof cand === "string" && cand.trim()) return cand.trim();
  }
  const urlCandidates = [loc.preview_url, ext.preview_url];
  for (const u of urlCandidates) {
    if (typeof u === "string") {
      const id = extractArtifactIdFromUrl(u);
      if (id) return id;
    }
  }
  if (NON_PDF_LOCATOR_RE.test(clause.locator_type ?? "") && typeof loc.artifact_id === "string" && loc.artifact_id.trim()) {
    return loc.artifact_id.trim();
  }
  for (const fig of clause.figure_assets ?? []) {
    if (!isPreviewAssetEntry(fig)) continue;
    if (typeof fig.artifact_id === "string" && fig.artifact_id.trim()) return fig.artifact_id.trim();
    if (typeof fig.artifact_url === "string") {
      const id = extractArtifactIdFromUrl(fig.artifact_url);
      if (id) return id;
    }
    if (typeof fig.figure_id === "string" && fig.figure_id.trim()) return fig.figure_id.trim();
  }
  return null;
}

function EmptyReaderStage() {
  const { navigate } = useRouter();
  const noop = () => undefined;
  return (
    <div className="flex min-h-[calc(100vh-70px)] flex-col bg-[#EDF2FA]">
      <ReaderToolbar
        initialQuery=""
        navOpen={false}
        page={1}
        numPages={null}
        showingPreview={true}
        canTogglePreview={false}
        clause={null}
        muting={false}
        onToggleNav={noop}
        onNavigateSearch={(s) => navigate("reader", s)}
        onPrevPage={noop}
        onNextPage={noop}
        onTogglePreview={noop}
        onBookmarkClause={noop}
        onToggleMute={noop}
        onOpenHotfix={noop}
      />
      <div className="flex flex-1 items-center justify-center p-4">
        <div className="max-w-md rounded-lg border border-[#E1E3E1] bg-white p-5 text-center shadow-xs">
          <div className="mx-auto mb-2.5 inline-flex items-center gap-2 rounded-full bg-[#FCE8E6] px-3 py-1 text-[11.5px] font-semibold text-[#D93025]">
            <RedLocatingArrow width={18} height={9} />
            <span>联动深链原件阅读台</span>
          </div>
          <h2 className="text-[14px] font-semibold text-[#1F1F1F]">等待打开条款锚点或本地原件</h2>
          <p className="mt-1.5 text-[12px] text-[#444746]">
            在上方深链栏粘贴 Agent 输出的 <code className="rounded bg-[#F0F4F9] px-1">omega://</code> 锚点、
            <code className="rounded bg-[#F0F4F9] px-1">clause_id</code> 或从知识库/笔记书签一键跳入，离线直达页码并以红色定位箭头标定条款位置。
          </p>
        </div>
      </div>
    </div>
  );
}

function ReaderView({ link }: { link: ReaderDeepLink }) {
  const api = useApi();
  const { active } = useEnterprises();
  const { navigate } = useRouter();
  const [state, setState] = useState<LoadState>({ kind: "loading" });
  const [pdf, setPdf] = useState<ArrayBuffer | null>(null);
  const [pdfError, setPdfError] = useState<string | null>(null);
  const [numPages, setNumPages] = useState<number | null>(null);
  const [nonPdfPreview, setNonPdfPreview] = useState<NonPdfPreviewState>({ kind: "none" });
  const [viewMode, setViewMode] = useState<"pdf" | "preview">("pdf");
  const [pageOverride, setPageOverride] = useState<number | null>(null);
  const [figureHighlight, setFigureHighlight] = useState<{ page: number; bbox?: Bbox } | null>(null);
  const [navOpen, setNavOpen] = useState(true);
  const [scrollMode, setScrollMode] = useState<PdfScrollMode>("single");
  const [zoomPct, setZoomPct] = useState(100);
  const [fitWindow, setFitWindow] = useState(false);
  const [enterpriseBookmarks, setEnterpriseBookmarks] = useState<string[]>([]);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [canvasSelectActive, setCanvasSelectActive] = useState(false);
  const [pickedCropBbox, setPickedCropBbox] = useState<Bbox | null>(null);
  const [muting, setMuting] = useState(false);
  const [info, setInfo] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const stageContainerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .listNotes(active?.enterprise_id ?? null)
      .then((notes) => {
        if (cancelled) return;
        const uris = [...new Set(notes.flatMap((n) => n.bookmarked_uris ?? []))];
        setEnterpriseBookmarks(uris);
      })
      .catch(() => {
        if (!cancelled) setEnterpriseBookmarks([]);
      });
    return () => {
      cancelled = true;
    };
  }, [api, active?.enterprise_id]);

  useEffect(() => {
    if (!fitWindow) return;
    const el = stageContainerRef.current;
    if (!el) return;
    const applyFit = () => {
      const rect = el.getBoundingClientRect();
      if (rect.width > 0) setZoomPct(computeFitZoomPercent(rect.width));
    };
    applyFit();
    if (typeof ResizeObserver === "undefined") return;
    const obs = new ResizeObserver(() => applyFit());
    obs.observe(el);
    return () => obs.disconnect();
  }, [fitWindow]);

  const lookupKey = useMemo(
    () => (link.anchorUri || link.clauseId ? { anchor_uri: link.anchorUri, clause_id: link.clauseId } : null),
    [link.anchorUri, link.clauseId],
  );

  const loadClause = useCallback(async (): Promise<{ clause: EvidenceClauseHit | null; hasPdf: boolean } | undefined> => {
    if (!lookupKey) {
      const hasPdf = Boolean(link.docId);
      setState({ kind: "ok", clause: null, hasPdf });
      return { clause: null, hasPdf };
    }
    try {
      const res = await api.lookupClause(lookupKey);
      if (res.status === "SOURCE_REMOVED_BY_USER") {
        setState({ kind: "removed", message: res.friendly_message || "该源文档已由用户移除。" });
        return undefined;
      }
      const next = { clause: res.clause ?? null, hasPdf: Boolean(res.raw_pdf_url) };
      setState({ kind: "ok", ...next });
      return next;
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) setState({ kind: "not_found" });
      else setState({ kind: "error", message: errorMessage(e) });
      return undefined;
    }
  }, [api, lookupKey, link.docId]);

  useEffect(() => {
    let cancelled = false;
    setState({ kind: "loading" });
    setPdf(null);
    setPdfError(null);
    setNonPdfPreview({ kind: "none" });
    setViewMode("pdf");
    setPageOverride(null);
    setFigureHighlight(null);
    setDrawerOpen(false);
    setCanvasSelectActive(false);
    setPickedCropBbox(null);
    setActionError(null);
    (async () => {
      const loaded = await loadClause();
      if (cancelled || !loaded) return;
      const docId = loaded.clause?.doc_id ?? link.docId;
      if (!docId || !loaded.hasPdf) return;
      try {
        const bytes = await api.fetchRawPdf(docId);
        if (!cancelled) setPdf(bytes);
      } catch (e) {
        if (!cancelled) setPdfError(errorMessage(e));
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [api, loadClause, link.docId]);

  const currentClause = state.kind === "ok" ? state.clause : null;
  const previewArtifactId = useMemo(() => findPreviewArtifactId(currentClause), [currentClause]);
  const preferNonPdfPreview = useMemo(() => {
    if (!previewArtifactId || state.kind !== "ok") return false;
    return !state.hasPdf || Boolean(pdfError) || NON_PDF_LOCATOR_RE.test(currentClause?.locator_type ?? "");
  }, [previewArtifactId, state, pdfError, currentClause?.locator_type]);

  useEffect(() => {
    if (preferNonPdfPreview) setViewMode("preview");
  }, [preferNonPdfPreview]);

  useEffect(() => {
    if (!previewArtifactId || (viewMode !== "preview" && !preferNonPdfPreview)) return;
    let cancelled = false;
    let revoke: (() => void) | undefined;
    setNonPdfPreview({ kind: "loading" });
    (async () => {
      try {
        const blob = await api.fetchReaderArtifact(previewArtifactId);
        if (cancelled) return;
        const mime = (blob.type || "").toLowerCase();
        if (mime.startsWith("image/")) {
          const managed = await blobToManagedUrl(blob);
          if (!managed) {
            setNonPdfPreview({ kind: "error", message: "预览图片为空" });
            return;
          }
          if (cancelled) {
            managed.revoke();
            return;
          }
          revoke = managed.revoke;
          setNonPdfPreview({ kind: "image", url: managed.url });
          return;
        }
        const text = await blob.text();
        if (cancelled) return;
        if (mime.includes("html") || /^\s*<(!doctype|html)/i.test(text)) {
          setNonPdfPreview({ kind: "html", html: text });
        } else {
          setNonPdfPreview({ kind: "text", text });
        }
      } catch (e) {
        if (!cancelled) setNonPdfPreview({ kind: "error", message: errorMessage(e) });
      }
    })();
    return () => {
      cancelled = true;
      revoke?.();
    };
  }, [api, previewArtifactId, viewMode, preferNonPdfPreview]);

  const onApplied = async (res: HotfixResult) => {
    setDrawerOpen(false);
    setCanvasSelectActive(false);
    setPickedCropBbox(null);
    await loadClause();
    setInfo(`热修已同步（${res.status ?? "OK"}），条款正文与状态已刷新。`);
  };

  const handleToggleMute = async () => {
    if (state.kind !== "ok" || !state.clause) return;
    const nextMuted = !Boolean(state.clause.is_muted);
    setMuting(true);
    setActionError(null);
    try {
      const res = await api.muteClause(state.clause.clause_id, { is_muted: nextMuted });
      setState((prev) =>
        prev.kind === "ok" && prev.clause
          ? { ...prev, clause: { ...prev.clause, is_muted: res.is_muted } }
          : prev,
      );
      setInfo(res.is_muted ? "已屏蔽此噪音条款，后续检索将默认跳过。" : "已恢复该条款参与检索。");
    } catch (e) {
      setActionError(errorMessage(e));
    } finally {
      setMuting(false);
    }
  };

  const handleLocateFigure = (pageNo: number, bbox?: Bbox) => {
    setViewMode("pdf");
    setPageOverride(pageNo);
    setFigureHighlight({ page: pageNo, bbox });
  };

  const back = (
    <Button variant="ghost" onClick={() => navigate("reader")}>
      ← 打开其他深链
    </Button>
  );

  if (state.kind === "loading") return <p className="text-sm text-slate-500">正在定位条款…</p>;
  if (state.kind === "removed") {
    return (
      <Card title="原件已移除" actions={back}>
        <div data-testid="source-removed" className="space-y-2">
          <Notice tone="warn">{state.message}</Notice>
          <p className="text-sm text-slate-600">
            状态码 <code>SOURCE_REMOVED_BY_USER</code>：该深链指向的源文档已被物理删除（已写入墓碑）。关联笔记正文不受影响，可在「企业档案与笔记」面板复核。
          </p>
          <p className="break-all font-mono text-xs text-slate-400">{link.anchorUri ?? link.clauseId}</p>
        </div>
      </Card>
    );
  }
  if (state.kind === "not_found") {
    return (
      <Card title="未找到条款" actions={back}>
        <Notice tone="error">知识库中不存在该锚点或条款：{link.anchorUri ?? link.clauseId}</Notice>
      </Card>
    );
  }
  if (state.kind === "error") {
    return (
      <Card title="加载失败" actions={back}>
        <Notice tone="error">{state.message}</Notice>
      </Card>
    );
  }

  const clause = state.clause;
  const target = resolveReaderTarget(link, clause);
  const page = pageOverride ?? target.page;
  const highlights: Bbox[] = [];
  if (target.bbox && page === target.page) highlights.push(target.bbox);
  if (figureHighlight?.bbox && figureHighlight.page === page) highlights.push(figureHighlight.bbox);

  const showingPreview = Boolean(previewArtifactId) && (viewMode === "preview" || !state.hasPdf || Boolean(pdfError));
  const canTogglePreview = Boolean(previewArtifactId && state.hasPdf && !pdfError);
  const filteredFigureAssets = (clause?.figure_assets ?? []).filter((f) => !isPreviewAssetEntry(f));
  const initialQuery = link.anchorUri ?? link.clauseId ?? link.docId ?? "";

  return (
    <div className="flex min-h-[calc(100vh-70px)] flex-col bg-[#EDF2FA]">
      <ReaderToolbar
        initialQuery={initialQuery}
        navOpen={navOpen}
        page={page}
        numPages={numPages}
        showingPreview={showingPreview}
        canTogglePreview={canTogglePreview}
        clause={clause}
        muting={muting}
        onToggleNav={() => setNavOpen((v) => !v)}
        onNavigateSearch={(s) => navigate("reader", s)}
        onPrevPage={() => setPageOverride(Math.max(1, page - 1))}
        onNextPage={() => setPageOverride(page + 1)}
        onTogglePreview={() => setViewMode((m) => (m === "pdf" ? "preview" : "pdf"))}
        onBookmarkClause={() => {
          if (!clause) return;
          const uri = clause.anchor_uri || clause.clause_id;
          navigate("enterprise", `?bookmark_uri=${encodeURIComponent(uri)}`);
        }}
        onToggleMute={() => void handleToggleMute()}
        onOpenHotfix={() => {
          setDrawerOpen((open) => !open);
          setPickedCropBbox(target.bbox ?? null);
        }}
      />

      {actionError || info ? (
        <div className="space-y-1.5 border-b border-[#E1E3E1] bg-white px-3 py-1.5">
          {actionError ? <Notice tone="error">{actionError}</Notice> : null}
          {info ? <Notice tone="success">{info}</Notice> : null}
        </div>
      ) : null}

      <div className="flex min-h-0 flex-1 flex-col md:flex-row">
        {navOpen ? (
          <FloatingClauseNav
            clause={clause}
            figureAssets={filteredFigureAssets}
            highlight={link.highlight}
            enterpriseBookmarks={enterpriseBookmarks}
            onNavigateSearch={(s) => navigate("reader", s)}
            onLocateFigure={handleLocateFigure}
          />
        ) : null}

        <div ref={stageContainerRef} className="min-w-0 flex-1 overflow-auto bg-[#EDF2FA] p-3">
          {showingPreview ? (
            <div className="mx-auto max-w-4xl space-y-2 rounded-lg border border-[#E1E3E1] bg-white p-3" data-testid="non-pdf-preview">
              {nonPdfPreview.kind === "loading" ? <p className="text-[12.5px] text-[#747775]">正在加载文档预览…</p> : null}
              {nonPdfPreview.kind === "error" ? <Notice tone="error">预览加载失败：{nonPdfPreview.message}</Notice> : null}
              {nonPdfPreview.kind === "html" ? (
                <iframe
                  title="非 PDF 文档预览"
                  sandbox=""
                  srcDoc={nonPdfPreview.html}
                  data-testid="office-html-preview"
                  className="h-[540px] w-full rounded border border-[#E1E3E1] bg-white"
                />
              ) : null}
              {nonPdfPreview.kind === "image" ? (
                <img
                  src={nonPdfPreview.url}
                  alt="非 PDF 文档预览"
                  data-testid="office-image-preview"
                  className="max-w-full rounded border border-[#E1E3E1] bg-white"
                />
              ) : null}
              {nonPdfPreview.kind === "text" ? (
                <pre
                  data-testid="office-text-preview"
                  className="max-h-[540px] overflow-auto whitespace-pre-wrap rounded border border-[#E1E3E1] bg-[#F8FAFD] p-3 font-mono text-[12px]"
                >
                  {nonPdfPreview.text}
                </pre>
              ) : null}
            </div>
          ) : (
            <div className="space-y-2">
              {!target.docId ? <Notice tone="warn">缺少 doc_id，无法加载原件。</Notice> : null}
              {state.hasPdf === false && clause ? <Notice tone="warn">服务未提供原件地址（raw_pdf_url 为空）。</Notice> : null}
              {pdfError ? <Notice tone="error">原件加载失败：{pdfError}</Notice> : null}
              <PdfPageView
                data={pdf}
                pageNumber={page}
                highlights={highlights}
                scrollMode={scrollMode}
                showRedArrow
                origin={target.origin}
                scale={zoomPercentToPdfScale(zoomPct)}
                label={target.docId}
                selectable={drawerOpen && canvasSelectActive}
                selectedBbox={drawerOpen && canvasSelectActive ? (pickedCropBbox ?? target.bbox ?? null) : null}
                onSelectBbox={(bbox) => setPickedCropBbox(bbox)}
                onNumPages={setNumPages}
                onPageSelect={(p) => setPageOverride(p)}
              />
              {target.bbox ? (
                <p className="text-center font-mono text-[11px] text-[#444746] tabular-nums" data-testid="target-locator">
                  page={target.page} · bbox=[{target.bbox.join(", ")}] · origin={target.origin}
                </p>
              ) : null}
            </div>
          )}
        </div>
      </div>

      {drawerOpen && clause ? (
        <HotfixDrawer
          clause={clause}
          defaultBbox={target.bbox}
          pickedBbox={pickedCropBbox}
          canvasSelectActive={canvasSelectActive}
          onCanvasSelectActiveChange={setCanvasSelectActive}
          onCropBboxChange={(b) => setPickedCropBbox(b)}
          onClose={() => {
            setDrawerOpen(false);
            setCanvasSelectActive(false);
          }}
          onApplied={onApplied}
        />
      ) : null}

      {!showingPreview ? (
        <PdfBottomBar
          scrollMode={scrollMode}
          zoomPct={zoomPct}
          fitWindow={fitWindow}
          onScrollModeChange={setScrollMode}
          onZoomChange={(nextPct) => {
            setFitWindow(false);
            setZoomPct(nextPct);
          }}
          onFitWindowSelect={() => {
            setFitWindow(true);
            const width = stageContainerRef.current?.getBoundingClientRect().width ?? 0;
            setZoomPct(computeFitZoomPercent(width));
          }}
        />
      ) : null}
    </div>
  );
}

export function ReaderPanel() {
  const { search } = useRouter();
  const link = useMemo(() => parseReaderDeepLink(search), [search]);
  if (!hasReaderTarget(link)) return <EmptyReaderStage />;
  return <ReaderView key={search} link={link} />;
}
