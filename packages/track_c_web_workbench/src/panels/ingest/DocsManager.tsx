import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { errorMessage } from "../../api/client";
import type { BatchIngestRequest, DocRole, DocumentListItem, GenreAdapterId, IngestJobStatus } from "../../api/types";
import { useApi, useEnterprises } from "../../app/providers";
import { useRouter } from "../../app/router";
import { SearchIcon } from "../../components/icons";
import { Button, Card, inputCls, Notice } from "../../components/ui";
import { buildReaderSearch } from "../../lib/deeplink";
import { DocRowItem } from "./DocRowItem";
import { OcrTwinPageCompare } from "./OcrTwinPageCompare";

type StatusFilter = "ALL" | "ENABLED" | "DISABLED";

function filterDocs(
  docs: DocumentListItem[],
  role: DocRole | "",
  genre: GenreAdapterId | "",
  status: StatusFilter,
  keyword: string,
): DocumentListItem[] {
  const kw = keyword.trim().toLowerCase();
  return docs.filter((d) => {
    if (role && d.doc_role !== role) return false;
    if (genre && d.genre_adapter !== genre) return false;
    const enabled = d.is_enabled ?? true;
    if (status === "ENABLED" && !enabled) return false;
    if (status === "DISABLED" && enabled) return false;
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
  onOpenTwinCompare,
  pollMs = 1500,
}: {
  refreshToken?: number;
  onDocsChanged?: () => void;
  onOpenTwinCompare?: (docId: string) => void;
  pollMs?: number;
}) {
  const api = useApi();
  const { navigate } = useRouter();
  const { enterprises } = useEnterprises();
  const [docs, setDocs] = useState<DocumentListItem[]>([]);
  const [entFilter, setEntFilter] = useState("");
  const [roleFilter, setRoleFilter] = useState<DocRole | "">("");
  const [genreFilter, setGenreFilter] = useState<GenreAdapterId | "">("");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("ALL");
  const [keyword, setKeyword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<string | null>(null);
  const [togglingId, setTogglingId] = useState<string | null>(null);

  const [replacingId, setReplacingId] = useState<string | null>(null);
  const [localTwinDocId, setLocalTwinDocId] = useState<string | null>(null);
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

  const visible = useMemo(
    () => filterDocs(docs, roleFilter, genreFilter, statusFilter, keyword),
    [docs, roleFilter, genreFilter, statusFilter, keyword],
  );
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
    <Card
      title={`文档资产管理（${visible.length}/${docs.length}）`}
      actions={<Button onClick={() => void load()}>刷新</Button>}
    >
      <div className="flex flex-col gap-3 md:flex-row">
        {/* ~168px Left Filter Rail */}
        <aside
          aria-label="知识库分面筛选"
          data-testid="docs-filter-rail"
          className="flex shrink-0 flex-col gap-2.5 rounded-md border border-[#E1E3E1] bg-[#F8FAFD] p-2.5 md:w-[172px]"
        >
          <label className="flex flex-col gap-1 text-[11.5px] font-medium text-[#444746]">
            归属企业
            <select className={inputCls} aria-label="按企业筛选" value={entFilter} onChange={(e) => setEntFilter(e.target.value)}>
              <option value="">全部（通用 + 各企业）</option>
              {enterprises.map((e) => (
                <option key={e.enterprise_id} value={e.enterprise_id}>
                  通用 + {e.enterprise_name}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-[11.5px] font-medium text-[#444746]">
            文档角色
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
          </label>
          <label className="flex flex-col gap-1 text-[11.5px] font-medium text-[#444746]">
            体裁适配器
            <select
              className={inputCls}
              aria-label="按体裁筛选"
              value={genreFilter}
              onChange={(e) => setGenreFilter(e.target.value as GenreAdapterId | "")}
            >
              <option value="">全部体裁</option>
              <option value="NAT_STANDARD">NAT_STANDARD</option>
              <option value="STATUTE_LAW">STATUTE_LAW</option>
              <option value="SDS_16SEC">SDS_16SEC</option>
              <option value="GENERIC_FALLBACK">GENERIC_FALLBACK</option>
            </select>
          </label>
          <fieldset className="flex flex-col gap-1 text-[11.5px] font-medium text-[#444746]" aria-label="按启停状态筛选">
            <legend className="mb-0.5 text-[11.5px] font-medium text-[#444746]">启停状态</legend>
            <div className="grid grid-cols-3 gap-1 rounded bg-[#F0F4F9] p-0.5">
              {([
                ["ALL", "全部"],
                ["ENABLED", "启用"],
                ["DISABLED", "停用"],
              ] as const).map(([val, lbl]) => (
                <button
                  key={val}
                  type="button"
                  onClick={() => setStatusFilter(val)}
                  className={`rounded py-1 text-[11px] font-medium transition-colors ${
                    statusFilter === val ? "bg-[#D3E3FD] font-semibold text-[#041E49]" : "text-[#444746] hover:text-[#1F1F1F]"
                  }`}
                >
                  {lbl}
                </button>
              ))}
            </div>
          </fieldset>
        </aside>

        {/* Right Sub-View: #F0F4F9 Pill Search + Clean 52px Two-Line Document List */}
        <div className="min-w-0 flex-1 space-y-2.5">
          <div className="flex items-center gap-2 rounded-full border border-[#E1E3E1] bg-[#F0F4F9] px-3 py-1.5 focus-within:border-[#0B57D0] focus-within:bg-white">
            <SearchIcon className="h-3.5 w-3.5 text-[#444746]" />
            <input
              className="w-full bg-transparent text-[12.5px] text-[#1F1F1F] placeholder:text-[#747775] focus:outline-none"
              aria-label="关键词"
              placeholder="搜索标题 / 标准号 / doc_id…"
              value={keyword}
              onChange={(e) => setKeyword(e.target.value)}
            />
          </div>
          {error ? <Notice tone="error">{error}</Notice> : null}
          {info ? <Notice tone="success">{info}</Notice> : null}
          <ul className="overflow-hidden rounded-md border border-[#E1E3E1] bg-white" aria-label="知识库文档清单">
            {visible.map((d) => (
              <DocRowItem
                key={d.doc_id}
                doc={d}
                enterpriseLabel={entName(d.enterprise_id)}
                toggling={togglingId === d.doc_id}
                confirmingDelete={confirming === d.doc_id}
                replacing={replacingId === d.doc_id}
                replacePath={replacePath}
                replaceHint={replaceHint}
                replacingBusy={replacingBusy}
                onOpenReader={() => navigate("reader", buildReaderSearch({ docId: d.doc_id }))}
                onOpenTwinCompare={() => {
                  if (onOpenTwinCompare) onOpenTwinCompare(d.doc_id);
                  else setLocalTwinDocId(d.doc_id);
                }}
                onToggleEnabled={() => void toggleEnabled(d)}
                onOpenReplace={() => openReplace(d.doc_id)}
                onChangeReplacePath={setReplacePath}
                onPickReplaceFile={() => void pickReplaceFile()}
                onSubmitReplace={() => void submitReplace(d)}
                onCancelReplace={() => {
                  setReplacingId(null);
                  setReplacePath("");
                  setReplaceHint(null);
                }}
                onAskDelete={() => setConfirming(d.doc_id)}
                onConfirmDelete={() => void doDelete(d.doc_id)}
                onCancelDelete={() => setConfirming(null)}
              />
            ))}
            {visible.length === 0 ? (
              <li className="py-6 text-center text-[12.5px] text-[#747775]">未找到匹配的入库文档。</li>
            ) : null}
          </ul>
        </div>
      </div>
      {localTwinDocId ? (
        <div className="mt-3 border-t border-[#E1E3E1] pt-3">
          <OcrTwinPageCompare
            initialDocId={localTwinDocId}
            refreshToken={refreshToken}
            onBackToDocs={() => setLocalTwinDocId(null)}
            onChanged={() => {
              void load();
              onDocsChangedRef.current?.();
            }}
          />
        </div>
      ) : null}
    </Card>
  );
}
