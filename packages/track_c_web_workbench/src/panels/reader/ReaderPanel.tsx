import { type FormEvent, type ReactNode, useCallback, useEffect, useMemo, useState } from "react";
import { ApiError, errorMessage } from "../../api/client";
import type { EvidenceClauseHit, HotfixResult } from "../../api/types";
import { useApi } from "../../app/providers";
import { useRouter } from "../../app/router";
import { PdfPageView } from "../../components/PdfPageView";
import { Badge, Button, Card, inputCls, Notice } from "../../components/ui";
import {
  buildReaderSearch,
  deepLinkFromInput,
  hasReaderTarget,
  parseReaderDeepLink,
  type ReaderDeepLink,
  resolveReaderTarget,
} from "../../lib/deeplink";
import { HotfixDrawer } from "./HotfixDrawer";

type LoadState =
  | { kind: "loading" }
  | { kind: "ok"; clause: EvidenceClauseHit | null; hasPdf: boolean }
  | { kind: "removed"; message: string }
  | { kind: "not_found" }
  | { kind: "error"; message: string };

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

function ClauseDetail({ clause, highlight, onHotfix }: { clause: EvidenceClauseHit; highlight?: string; onHotfix: () => void }) {
  const { navigate } = useRouter();
  const superseded = clause.validity_status === "SUPERSEDED";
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
        </div>
      </div>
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
        className={`whitespace-pre-wrap rounded border border-amber-300 bg-amber-50 p-3 leading-relaxed ${clause.is_mandatory_bold ? "font-bold" : ""}`}
        data-testid="clause-body"
      >
        {highlightText(clause.body_text, highlight)}
      </p>
      {clause.explanation_text ? (
        <p className="whitespace-pre-wrap rounded bg-slate-50 p-3 text-sm text-slate-700">{clause.explanation_text}</p>
      ) : null}
      {clause.figure_assets && clause.figure_assets.length > 0 ? (
        <div className="text-sm">
          <div className="font-medium">关联附图（{clause.figure_assets.length}）</div>
          <ul className="list-disc pl-5 text-slate-600">
            {clause.figure_assets.map((f) => {
              const label = String(f.caption ?? f.figure_id ?? f.rel_path ?? JSON.stringify(f));
              return <li key={label}>{label}</li>;
            })}
          </ul>
        </div>
      ) : null}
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
  const [pageOverride, setPageOverride] = useState<number | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [info, setInfo] = useState<string | null>(null);

  const lookupKey = useMemo(
    () => (link.anchorUri || link.clauseId ? { anchor_uri: link.anchorUri, clause_id: link.clauseId } : null),
    [link.anchorUri, link.clauseId],
  );

  const loadClause = useCallback(async (): Promise<EvidenceClauseHit | null | undefined> => {
    if (!lookupKey) {
      setState({ kind: "ok", clause: null, hasPdf: Boolean(link.docId) });
      return null;
    }
    try {
      const res = await api.lookupClause(lookupKey);
      if (res.status === "SOURCE_REMOVED_BY_USER") {
        setState({ kind: "removed", message: res.friendly_message || "该源文档已由用户移除。" });
        return undefined;
      }
      setState({ kind: "ok", clause: res.clause ?? null, hasPdf: Boolean(res.raw_pdf_url) });
      return res.clause ?? null;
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
    setPageOverride(null);
    (async () => {
      const clause = await loadClause();
      if (cancelled || clause === undefined) return;
      const docId = clause?.doc_id ?? link.docId;
      if (!docId) return;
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

  const onApplied = async (res: HotfixResult) => {
    setDrawerOpen(false);
    await loadClause();
    setInfo(`热修已同步（${res.status ?? "OK"}），条款正文与状态已刷新。`);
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
  const highlights = target.bbox && page === target.page ? [target.bbox] : [];

  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
      <Card
        title="原件定位"
        actions={
          <>
            <Button onClick={() => setPageOverride(Math.max(1, page - 1))} disabled={page <= 1}>
              上一页
            </Button>
            <Button onClick={() => setPageOverride(page + 1)}>下一页</Button>
            {back}
          </>
        }
      >
        {!target.docId ? <Notice tone="warn">缺少 doc_id，无法加载原件。</Notice> : null}
        {state.hasPdf === false && clause ? <Notice tone="warn">服务未提供原件地址（raw_pdf_url 为空）。</Notice> : null}
        {pdfError ? <Notice tone="error">原件加载失败：{pdfError}</Notice> : null}
        <PdfPageView data={pdf} pageNumber={page} highlights={highlights} origin={target.origin} label={target.docId} />
        {target.bbox ? (
          <p className="mt-2 font-mono text-xs text-slate-500" data-testid="target-locator">
            page={target.page} bbox=[{target.bbox.join(", ")}] origin={target.origin}
          </p>
        ) : null}
      </Card>
      <Card title="条款正文">
        {info ? <Notice tone="success">{info}</Notice> : null}
        {clause ? (
          <ClauseDetail clause={clause} highlight={link.highlight} onHotfix={() => setDrawerOpen(true)} />
        ) : (
          <p className="text-sm text-slate-500">按 doc_id 直接打开原件（无条款上下文，热修需通过条款深链进入）。</p>
        )}
      </Card>
      {drawerOpen && clause ? (
        <HotfixDrawer clause={clause} defaultBbox={target.bbox} onClose={() => setDrawerOpen(false)} onApplied={onApplied} />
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
