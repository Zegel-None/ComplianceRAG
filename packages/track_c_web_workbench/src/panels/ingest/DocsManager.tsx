import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { errorMessage } from "../../api/client";
import type { BatchIngestRequest, DocRole, DocumentListItem, IngestJobStatus } from "../../api/types";
import { useApi, useEnterprises } from "../../app/providers";
import { useRouter } from "../../app/router";
import { Badge, Button, Card, inputCls, Notice } from "../../components/ui";
import { buildReaderSearch } from "../../lib/deeplink";

function filterDocs(docs: DocumentListItem[], role: DocRole | "", keyword: string): DocumentListItem[] {
  const kw = keyword.trim().toLowerCase();
  return docs.filter((d) => {
    if (role && d.doc_role !== role) return false;
    if (!kw) return true;
    return [d.title, d.std_code_raw, d.norm_std_code, d.doc_id].some(
      (v) => typeof v === "string" && v.toLowerCase().includes(kw),
    );
  });
}

function defaultTierForDoc(doc: DocumentListItem): NonNullable<BatchIngestRequest["authority_tier"]> {
  if (doc.authority_tier) return doc.authority_tier;
  return doc.doc_role === "CORP_ACTIVE_RULE" ? "CORP_BINDING" : "TECH_RECOMMENDED";
}

export function DocsManager({
  refreshToken = 0,
  onDocsChanged,
  pollMs = 1500,
}: {
  refreshToken?: number;
  onDocsChanged?: () => void;
  pollMs?: number;
}) {
  const api = useApi();
  const { navigate } = useRouter();
  const { enterprises } = useEnterprises();
  const [docs, setDocs] = useState<DocumentListItem[]>([]);
  const [entFilter, setEntFilter] = useState("");
  const [roleFilter, setRoleFilter] = useState<DocRole | "">("");
  const [keyword, setKeyword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<string | null>(null);
  const [togglingId, setTogglingId] = useState<string | null>(null);

  const [replacingId, setReplacingId] = useState<string | null>(null);
  const [replacePath, setReplacePath] = useState("");
  const [replaceHint, setReplaceHint] = useState<string | null>(null);
  const [replacingBusy, setReplacingBusy] = useState(false);

  const aliveRef = useRef(true);
  const pollTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const onDocsChangedRef = useRef(onDocsChanged);
  onDocsChangedRef.current = onDocsChanged;

  const stopReplacePoll = useCallback(() => {
    if (pollTimerRef.current) clearTimeout(pollTimerRef.current);
    pollTimerRef.current = null;
  }, []);

  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
      stopReplacePoll();
    };
  }, [stopReplacePoll]);

  const load = useCallback(async () => {
    try {
      const list = await api.listDocs(entFilter || null);
      if (!aliveRef.current) return;
      setDocs(list);
      setError(null);
    } catch (e) {
      if (aliveRef.current) setError(errorMessage(e));
    }
  }, [api, entFilter]);

  useEffect(() => {
    void refreshToken;
    void load();
  }, [load, refreshToken]);

  const visible = useMemo(() => filterDocs(docs, roleFilter, keyword), [docs, roleFilter, keyword]);
  const entName = (id: string | null | undefined) =>
    id ? (enterprises.find((e) => e.enterprise_id === id)?.enterprise_name ?? id) : "通用";

  const toggleEnabled = async (doc: DocumentListItem) => {
    const nextEnabled = !(doc.is_enabled ?? true);
    setTogglingId(doc.doc_id);
    setError(null);
    try {
      const updated = await api.patchDoc(doc.doc_id, { is_enabled: nextEnabled });
      if (!aliveRef.current) return;
      setDocs((prev) => prev.map((d) => (d.doc_id === doc.doc_id ? updated : d)));
      setInfo(`文档《${updated.title || doc.doc_id}》已${updated.is_enabled === false ? "停用" : "启用"}。`);
    } catch (e) {
      if (aliveRef.current) setError(errorMessage(e));
    } finally {
      if (aliveRef.current) setTogglingId(null);
    }
  };

  const openReplace = (docId: string) => {
    if (replacingId === docId) {
      setReplacingId(null);
      setReplacePath("");
      setReplaceHint(null);
      return;
    }
    setConfirming(null);
    setReplacingId(docId);
    setReplacePath("");
    setReplaceHint(null);
    setError(null);
  };

  const pickReplaceFile = async () => {
    setReplaceHint(null);
    setError(null);
    try {
      const res = await api.pickHostPaths({ mode: "files" });
      if (!aliveRef.current) return;
      if (res.supported) {
        const picked = res.paths?.[0];
        if (picked) setReplacePath(picked);
      } else {
        setReplaceHint(
          `当前环境不支持弹窗选文件${res.reason ? `（${res.reason}）` : ""}，请手动粘贴单个新版文件绝对路径。`,
        );
      }
    } catch (e) {
      if (aliveRef.current) setError(errorMessage(e));
    }
  };

  const finishReplaceJob = useCallback(
    async (target: DocumentListItem, status: IngestJobStatus) => {
      if (!aliveRef.current) return;
      setReplacingBusy(false);
      if (status.job_status === "FAILED") {
        setError(`新版替换任务 ${status.job_id} 执行失败（解析失败 ${status.failed_files} 份）。`);
        return;
      }
      setInfo(
        `已完成《${target.title || target.doc_id}》新版替换入库（任务 ${status.job_id}），旧版条款已转为 SUPERSEDED。`,
      );
      setReplacingId(null);
      setReplacePath("");
      setReplaceHint(null);
      await load();
      onDocsChangedRef.current?.();
    },
    [load],
  );

  const pollReplaceJob = useCallback(
    (target: DocumentListItem, status: IngestJobStatus) => {
      stopReplacePoll();
      if (status.job_status !== "RUNNING") {
        void finishReplaceJob(target, status);
        return;
      }
      pollTimerRef.current = setTimeout(async () => {
        try {
          const next = await api.getIngestJob(status.job_id);
          if (!aliveRef.current) return;
          pollReplaceJob(target, next);
        } catch (e) {
          if (aliveRef.current) {
            setReplacingBusy(false);
            setError(`换版进度轮询失败：${errorMessage(e)}`);
          }
        }
      }, pollMs);
    },
    [api, finishReplaceJob, pollMs, stopReplacePoll],
  );

  const submitReplace = async (target: DocumentListItem) => {
    const cleanPath = replacePath.trim().replace(/^"|"$/g, "");
    if (!cleanPath) {
      setError("请填写或选择单个新版文件的绝对路径。");
      return;
    }
    const req: BatchIngestRequest = {
      folder_or_file_paths: [cleanPath],
      doc_role: target.doc_role ?? "EXTERNAL_NORM",
      adapter_hint: target.genre_adapter ?? "AUTO",
      authority_tier: defaultTierForDoc(target),
      enterprise_id: target.enterprise_id ?? null,
      region_code: target.region_code || "CN",
      language_hint: target.language === "zh" || target.language === "en" ? target.language : "auto",
      replace_doc_id: target.doc_id,
    };
    setReplacingBusy(true);
    setError(null);
    try {
      const status = await api.startBatchIngest(req);
      if (!aliveRef.current) return;
      pollReplaceJob(target, status);
    } catch (e) {
      if (aliveRef.current) {
        setReplacingBusy(false);
        setError(errorMessage(e));
      }
    }
  };

  const doDelete = async (docId: string) => {
    setConfirming(null);
    try {
      const r = await api.deleteDoc(docId);
      setInfo(`已移除 ${r.deleted_doc_id ?? docId}：写入墓碑记录，历史深链将提示“该源文档已由用户移除”。`);
      await load();
      onDocsChangedRef.current?.();
    } catch (e) {
      setError(errorMessage(e));
    }
  };

  return (
    <Card title={`文档资产管理（${visible.length}/${docs.length}）`} actions={<Button onClick={() => void load()}>刷新</Button>}>
      <div className="mb-3 grid gap-2 md:grid-cols-3">
        <select className={inputCls} aria-label="按企业筛选" value={entFilter} onChange={(e) => setEntFilter(e.target.value)}>
          <option value="">全部（通用 + 各企业）</option>
          {enterprises.map((e) => (
            <option key={e.enterprise_id} value={e.enterprise_id}>
              通用 + {e.enterprise_name}
            </option>
          ))}
        </select>
        <select
          className={inputCls}
          aria-label="按文档角色筛选"
          value={roleFilter}
          onChange={(e) => setRoleFilter(e.target.value as DocRole | "")}
        >
          <option value="">全部角色</option>
          <option value="EXTERNAL_NORM">EXTERNAL_NORM</option>
          <option value="CORP_ACTIVE_RULE">CORP_ACTIVE_RULE</option>
          <option value="HISTORICAL_ARCHIVE">HISTORICAL_ARCHIVE</option>
        </select>
        <input
          className={inputCls}
          aria-label="关键词"
          placeholder="标题 / 标准号 / doc_id"
          value={keyword}
          onChange={(e) => setKeyword(e.target.value)}
        />
      </div>
      {error ? <Notice tone="error">{error}</Notice> : null}
      {info ? <Notice tone="success">{info}</Notice> : null}
      <table className="mt-2 w-full text-left text-sm">
        <thead className="text-xs text-slate-500">
          <tr>
            <th className="py-1">标题</th>
            <th>标准号</th>
            <th>角色</th>
            <th>归属</th>
            <th>状态与启停</th>
            <th className="text-right">操作</th>
          </tr>
        </thead>
        <tbody>
          {visible.map((d) => {
            const enabled = d.is_enabled ?? true;
            const busyToggle = togglingId === d.doc_id;
            return (
              <Fragment key={d.doc_id}>
                <tr className="border-t border-slate-100" data-testid={`doc-row-${d.doc_id}`}>
                  <td className="py-1.5">{d.title ?? d.doc_id}</td>
                  <td className="font-mono text-xs">{d.std_code_raw || d.norm_std_code || "—"}</td>
                  <td>
                    <Badge tone={d.doc_role === "CORP_ACTIVE_RULE" ? "info" : "neutral"}>{d.doc_role ?? "—"}</Badge>
                  </td>
                  <td>{entName(d.enterprise_id)}</td>
                  <td>
                    <div className="flex items-center gap-2">
                      <Badge tone={enabled ? "success" : "warn"}>{enabled ? "启用中" : "已停用"}</Badge>
                      <Button
                        variant="ghost"
                        disabled={busyToggle}
                        onClick={() => void toggleEnabled(d)}
                        aria-label={`${enabled ? "停用" : "启用"} ${d.doc_id}`}
                      >
                        {busyToggle ? "切换中…" : enabled ? "停用" : "启用"}
                      </Button>
                    </div>
                  </td>
                  <td className="space-x-1 text-right">
                    <Button variant="ghost" onClick={() => navigate("reader", buildReaderSearch({ docId: d.doc_id }))}>
                      阅读
                    </Button>
                    <Button
                      variant="ghost"
                      onClick={() => openReplace(d.doc_id)}
                      aria-label={`上传新版替换 ${d.doc_id}`}
                    >
                      上传新版替换
                    </Button>
                    {confirming === d.doc_id ? (
                      <>
                        <Button variant="danger" onClick={() => void doDelete(d.doc_id)}>
                          确认删除
                        </Button>
                        <Button onClick={() => setConfirming(null)}>取消</Button>
                      </>
                    ) : (
                      <Button variant="ghost" onClick={() => setConfirming(d.doc_id)} aria-label={`删除 ${d.doc_id}`}>
                        删除
                      </Button>
                    )}
                  </td>
                </tr>
                {replacingId === d.doc_id ? (
                  <tr className="border-t border-indigo-100 bg-indigo-50/50">
                    <td colSpan={6} className="p-3">
                      <div className="space-y-2" data-testid="replace-doc-form">
                        <div className="flex flex-wrap items-center gap-2 text-xs text-slate-600">
                          <span className="font-semibold text-slate-800">换版替旧：{d.title || d.doc_id}</span>
                          <span>继承角色：{d.doc_role ?? "EXTERNAL_NORM"}</span>
                          <span>归属：{entName(d.enterprise_id)}</span>
                          <span>替换完成后旧版条款自动转为 SUPERSEDED</span>
                        </div>
                        <div className="flex flex-wrap items-center gap-2">
                          <input
                            className={`${inputCls} min-w-[260px] flex-1 font-mono`}
                            aria-label="新版文件路径"
                            placeholder="输入单个新版文件绝对路径，例如 D:\标准库\GB50016-2026.pdf"
                            value={replacePath}
                            onChange={(e) => setReplacePath(e.target.value)}
                          />
                          <Button disabled={replacingBusy} onClick={() => void pickReplaceFile()}>
                            选择文件
                          </Button>
                          <Button
                            variant="primary"
                            disabled={replacingBusy}
                            onClick={() => void submitReplace(d)}
                          >
                            {replacingBusy ? "换版入库中…" : "确认替换入库"}
                          </Button>
                          <Button
                            disabled={replacingBusy}
                            onClick={() => {
                              setReplacingId(null);
                              setReplacePath("");
                              setReplaceHint(null);
                            }}
                          >
                            取消
                          </Button>
                        </div>
                        {replaceHint ? <Notice tone="info">{replaceHint}</Notice> : null}
                      </div>
                    </td>
                  </tr>
                ) : null}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </Card>
  );
}
