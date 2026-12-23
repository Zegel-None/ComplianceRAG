import { type FormEvent, type ReactNode, useCallback, useEffect, useMemo, useState } from "react";
import { ApiError, errorMessage } from "../../api/client";
import type { EvidenceClauseHit, HotfixResult } from "../../api/types";
import { useApi } from "../../app/providers";
import { useRouter } from "../../app/router";
import { PdfPageView } from "../../components/PdfPageView";
import { Badge, Button, Card, inputCls, Notice } from "../../components/ui";
import { blobToManagedUrl, extractArtifactIdFromUrl } from "../../lib/blobUrl";
import {
  type Bbox,
  buildReaderSearch,
  deepLinkFromInput,
  hasReaderTarget,
  parseReaderDeepLink,
  type ReaderDeepLink,
  resolveReaderTarget,
} from "../../lib/deeplink";
import { FigureGallery } from "./FigureGallery";
import { HotfixDrawer } from "./HotfixDrawer";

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

function highlightText(body: string, needle?: string): ReactNode {
  if (!needle) return body;
  const i = body.indexOf(needle);
  if (i < 0) return body;
  return (
    <>
      {body.slice(0, i)}
      <mark className="bg-amber-200">{needle}</mark>
      {body.slice(i + needle.length)}
    </>
  );
}

function DeepLinkInput() {
  const { navigate } = useRouter();
  const [value, setValue] = useState("");
  const submit = (ev: FormEvent) => {
    ev.preventDefault();
    const link = deepLinkFromInput(value);
    if (hasReaderTarget(link)) navigate("reader", buildReaderSearch(link));
  };
  return (
    <Card title="离线原件阅读器">
      <form className="flex gap-2" onSubmit={submit}>
        <input
          className={`${inputCls} font-mono`}
          aria-label="深链或锚点"
          placeholder="粘贴 Agent 回答中的深链 / omega:// 锚点 / clause_id"
          value={value}
          onChange={(e) => setValue(e.target.value)}
        />
        <Button type="submit" variant="primary">
          打开
        </Button>
      </form>
      <p className="mt-2 text-xs text-slate-500">
        支持 <code>?clause_id=</code> / <code>?anchor_uri=</code> / <code>?doc_id=&amp;page=&amp;bbox=</code> 参数，纯本地离线渲染。
      </p>
    </Card>
  );
}

function ClauseDetail({
  clause,
  highlight,
  muting,
  onToggleMute,
  onHotfix,
  onLocateFigure,
}: {
  clause: EvidenceClauseHit;
  highlight?: string;
  muting: boolean;
  onToggleMute: () => void;
  onHotfix: () => void;
  onLocateFigure: (pageNo: number, bbox?: Bbox) => void;
}) {
  const { navigate } = useRouter();
  const superseded = clause.validity_status === "SUPERSEDED";
  const muted = Boolean(clause.is_muted);
  const figureAssets = (clause.figure_assets ?? []).filter((f) => !isPreviewAssetEntry(f));

  return (
    <div className="space-y-3" data-testid="clause-detail">
      <div>
        <div className="text-sm text-slate-500">{clause.doc_title}</div>
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-lg font-semibold">{clause.clause_path || clause.clause_id}</h2>
          <Badge tone={superseded ? "warn" : "success"}>{clause.validity_status ?? "ACTIVE"}</Badge>
          {clause.is_mandatory_bold ? <Badge tone="error">强制性条文</Badge> : null}
          <Badge>{clause.verification_state ?? "AUTO_PARSED"}</Badge>
          {clause.doc_role ? <Badge tone="info">{clause.doc_role}</Badge> : null}
          {muted ? <Badge tone="warn">已屏蔽检索</Badge> : null}
          <Button
            variant={muted ? "secondary" : "ghost"}
            className="ml-auto px-2 py-1 text-xs"
            disabled={muting}
            onClick={onToggleMute}
          >
            {muting ? "更新中…" : muted ? "恢复检索" : "屏蔽此噪音条款"}
          </Button>
        </div>
      </div>
      {muted ? (
        <Notice tone="warn">该条款已标记为噪音屏蔽，后续合规检索将自动跳过；点击「恢复检索」可重新纳入检索。</Notice>
      ) : null}
      {superseded ? (
        <Notice tone="warn">
          该条款已被替代{clause.status_note ? `：${clause.status_note}` : ""}
          {clause.replaced_by_anchor_uri ? (
            <Button
              variant="ghost"
              onClick={() => navigate("reader", buildReaderSearch({ anchorUri: clause.replaced_by_anchor_uri ?? undefined }))}
            >
              查看替代条款
            </Button>
          ) : null}
        </Notice>
      ) : null}
      <p
        className={`whitespace-pre-wrap rounded border border-amber-300 bg-amber-50 p-3 leading-relaxed ${
          clause.is_mandatory_bold ? "font-bold" : ""
        } ${muted ? "opacity-60" : ""}`}
        data-testid="clause-body"
      >
        {highlightText(clause.body_text, highlight)}
      </p>
      {clause.explanation_text ? (
        <p className="whitespace-pre-wrap rounded bg-slate-50 p-3 text-sm text-slate-700">{clause.explanation_text}</p>
      ) : null}
      <FigureGallery assets={figureAssets} onLocateFigure={onLocateFigure} />
      {clause.cross_ref_uris && clause.cross_ref_uris.length > 0 ? (
        <div className="text-sm">
          <div className="font-medium">交叉引用</div>
          {clause.cross_ref_uris.map((u) => (
            <Button key={u} variant="ghost" onClick={() => navigate("reader", buildReaderSearch({ anchorUri: u }))}>
              {u}
            </Button>
          ))}
        </div>
      ) : null}
      <div className="break-all font-mono text-xs text-slate-400">{clause.anchor_uri}</div>
      <Button variant="primary" onClick={onHotfix}>
        原地热修
      </Button>
    </div>
  );
}

function ReaderView({ link }: { link: ReaderDeepLink }) {
  const api = useApi();
  const { navigate } = useRouter();
  const [state, setState] = useState<LoadState>({ kind: "loading" });
  const [pdf, setPdf] = useState<ArrayBuffer | null>(null);
  const [pdfError, setPdfError] = useState<string | null>(null);
  const [nonPdfPreview, setNonPdfPreview] = useState<NonPdfPreviewState>({ kind: "none" });
  const [viewMode, setViewMode] = useState<"pdf" | "preview">("pdf");
  const [pageOverride, setPageOverride] = useState<number | null>(null);
  const [figureHighlight, setFigureHighlight] = useState<{ page: number; bbox?: Bbox } | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [canvasSelectActive, setCanvasSelectActive] = useState(false);
  const [pickedCropBbox, setPickedCropBbox] = useState<Bbox | null>(null);
  const [muting, setMuting] = useState(false);
  const [info, setInfo] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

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

  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
      <Card
        title={showingPreview ? "非 PDF 文档预览" : "原件定位"}
        actions={
          <>
            {previewArtifactId && state.hasPdf && !pdfError ? (
              <Button variant="ghost" onClick={() => setViewMode((m) => (m === "pdf" ? "preview" : "pdf"))}>
                {showingPreview ? "切换为 PDF 视图" : "切换为文档预览"}
              </Button>
            ) : null}
            {!showingPreview ? (
              <>
                <Button onClick={() => setPageOverride(Math.max(1, page - 1))} disabled={page <= 1}>
                  上一页
                </Button>
                <Button onClick={() => setPageOverride(page + 1)}>下一页</Button>
              </>
            ) : null}
            {back}
          </>
        }
      >
        {showingPreview ? (
          <div className="space-y-2" data-testid="non-pdf-preview">
            {nonPdfPreview.kind === "loading" ? <p className="text-sm text-slate-500">正在加载文档预览…</p> : null}
            {nonPdfPreview.kind === "error" ? <Notice tone="error">预览加载失败：{nonPdfPreview.message}</Notice> : null}
            {nonPdfPreview.kind === "html" ? (
              <iframe
                title="非 PDF 文档预览"
                sandbox=""
                srcDoc={nonPdfPreview.html}
                data-testid="office-html-preview"
                className="h-[520px] w-full rounded border border-slate-200 bg-white"
              />
            ) : null}
            {nonPdfPreview.kind === "image" ? (
              <img
                src={nonPdfPreview.url}
                alt="非 PDF 文档预览"
                data-testid="office-image-preview"
                className="max-w-full rounded border border-slate-200 bg-white"
              />
            ) : null}
            {nonPdfPreview.kind === "text" ? (
              <pre
                data-testid="office-text-preview"
                className="max-h-[520px] overflow-auto whitespace-pre-wrap rounded border border-slate-200 bg-slate-50 p-3 text-xs"
              >
                {nonPdfPreview.text}
              </pre>
            ) : null}
          </div>
        ) : (
          <>
            {!target.docId ? <Notice tone="warn">缺少 doc_id，无法加载原件。</Notice> : null}
            {state.hasPdf === false && clause ? <Notice tone="warn">服务未提供原件地址（raw_pdf_url 为空）。</Notice> : null}
            {pdfError ? <Notice tone="error">原件加载失败：{pdfError}</Notice> : null}
            <PdfPageView
              data={pdf}
              pageNumber={page}
              highlights={highlights}
              origin={target.origin}
              label={target.docId}
              selectable={drawerOpen && canvasSelectActive}
              selectedBbox={drawerOpen && canvasSelectActive ? (pickedCropBbox ?? target.bbox ?? null) : null}
              onSelectBbox={(bbox) => setPickedCropBbox(bbox)}
            />
            {target.bbox ? (
              <p className="mt-2 font-mono text-xs text-slate-500" data-testid="target-locator">
                page={target.page} bbox=[{target.bbox.join(", ")}] origin={target.origin}
              </p>
            ) : null}
          </>
        )}
      </Card>
      <Card title="条款正文">
        {actionError ? <Notice tone="error">{actionError}</Notice> : null}
        {info ? <Notice tone="success">{info}</Notice> : null}
        {clause ? (
          <ClauseDetail
            clause={clause}
            highlight={link.highlight}
            muting={muting}
            onToggleMute={() => void handleToggleMute()}
            onHotfix={() => {
              setDrawerOpen(true);
              setPickedCropBbox(target.bbox ?? null);
            }}
            onLocateFigure={handleLocateFigure}
          />
        ) : (
          <p className="text-sm text-slate-500">按 doc_id 直接打开原件（无条款上下文，热修需通过条款深链进入）。</p>
        )}
      </Card>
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
    </div>
  );
}

export function ReaderPanel() {
  const { search } = useRouter();
  const link = useMemo(() => parseReaderDeepLink(search), [search]);
  if (!hasReaderTarget(link)) return <DeepLinkInput />;
  return <ReaderView key={search} link={link} />;
}
