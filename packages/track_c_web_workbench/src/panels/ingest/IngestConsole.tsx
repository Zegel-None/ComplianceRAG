import { type FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { errorMessage } from "../../api/client";
import type { AuthorityTier, BatchIngestRequest, DocRole, GenreAdapterId, IngestJobStatus } from "../../api/types";
import { useApi, useEnterprises } from "../../app/providers";
import { Badge, Button, Card, inputCls, Notice } from "../../components/ui";

type LanguageHint = NonNullable<BatchIngestRequest["language_hint"]>;

const DOC_ROLES: Array<{ value: DocRole; label: string }> = [
  { value: "EXTERNAL_NORM", label: "EXTERNAL_NORM · 外部法规标准" },
  { value: "CORP_ACTIVE_RULE", label: "CORP_ACTIVE_RULE · 本公司现行制度（须选归属企业）" },
  { value: "HISTORICAL_ARCHIVE", label: "HISTORICAL_ARCHIVE · 历史存档方案/案例" },
];
const ADAPTERS: GenreAdapterId[] = ["AUTO", "NAT_STANDARD", "STATUTE_LAW", "SDS_16SEC", "GENERIC_FALLBACK"];
const TIERS: AuthorityTier[] = ["STATUTE_MANDATORY", "CORP_BINDING", "TECH_RECOMMENDED", "PRACTICE_REFERENCE"];
const LANGS: LanguageHint[] = ["auto", "zh", "en"];

export function parsePathList(text: string): string[] {
  return [
    ...new Set(
      text
        .split(/\r?\n/)
        .map((s) => s.trim().replace(/^"|"$/g, ""))
        .filter(Boolean),
    ),
  ];
}

function JobProgress({ job }: { job: IngestJobStatus }) {
  const done = job.auto_passed_files + job.low_conf_warn_files + job.failed_files;
  const pct = job.total_files > 0 ? Math.min(100, Math.round((done / job.total_files) * 100)) : 0;
  const tone = job.job_status === "FAILED" ? "error" : job.job_status === "COMPLETED" ? "success" : "info";
  const hasTelemetry =
    typeof job.peak_gpu_memory_mb === "number" || typeof job.total_elapsed_ms === "number";
  return (
    <div className="space-y-2" data-testid="job-progress">
      <div className="flex items-center gap-2 text-sm">
        <span className="font-mono">{job.job_id}</span>
        <Badge tone={tone}>{job.job_status}</Badge>
        <span className="text-slate-500">
          {done.toLocaleString()} / {job.total_files.toLocaleString()}（{pct}%）
        </span>
      </div>
      <div
        className="h-2.5 w-full overflow-hidden rounded bg-slate-200"
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pct}
        aria-label="入库进度"
      >
        <div className="h-full bg-indigo-500 transition-all" style={{ width: `${pct}%` }} />
      </div>
      <dl className="grid grid-cols-2 gap-2 text-sm md:grid-cols-4">
        <Stat label="总文件数" value={job.total_files} />
        <Stat label="已自动入库 AUTO_PASSED" value={job.auto_passed_files} />
        <Stat label="低置信度告警 LOW_CONFIDENCE_WARN" value={job.low_conf_warn_files} warn={job.low_conf_warn_files > 0} />
        <Stat label="解析失败 PARSE_FAILED" value={job.failed_files} warn={job.failed_files > 0} />
      </dl>
      {hasTelemetry ? (
        <p className="text-xs text-slate-500" data-testid="job-telemetry">
          峰值显存 {(job.peak_gpu_memory_mb ?? 0).toFixed(1)} MB · 总耗时 {((job.total_elapsed_ms ?? 0) / 1000).toFixed(1)} s
        </p>
      ) : null}
    </div>
  );
}

function Stat({ label, value, warn = false }: { label: string; value: number; warn?: boolean }) {
  return (
    <div className={`rounded border px-2 py-1.5 ${warn ? "border-amber-300 bg-amber-50" : "border-slate-200 bg-slate-50"}`}>
      <dt className="text-xs text-slate-500">{label}</dt>
      <dd className="font-mono text-lg">{value.toLocaleString()}</dd>
    </div>
  );
}

export function IngestConsole({
  pollMs = 1500,
  onJobFinished,
}: {
  pollMs?: number;
  onJobFinished?: (job: IngestJobStatus) => void;
}) {
  const api = useApi();
  const { enterprises, active } = useEnterprises();
  const [pathsText, setPathsText] = useState("");
  const [docRole, setDocRole] = useState<DocRole>("EXTERNAL_NORM");
  const [adapter, setAdapter] = useState<GenreAdapterId>("AUTO");
  const [tier, setTier] = useState<AuthorityTier>("TECH_RECOMMENDED");
  const [enterpriseId, setEnterpriseId] = useState("");
  const [region, setRegion] = useState("CN");
  const [lang, setLang] = useState<LanguageHint>("auto");
  const [job, setJob] = useState<IngestJobStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pickerHint, setPickerHint] = useState<string | null>(null);
  const [picking, setPicking] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [lookupId, setLookupId] = useState("");
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const aliveRef = useRef(true);
  const onFinishedRef = useRef(onJobFinished);
  onFinishedRef.current = onJobFinished;

  const stopPolling = useCallback(() => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
  }, []);

  const track = useCallback(
    (status: IngestJobStatus, notifyOnFinish: boolean) => {
      if (!aliveRef.current) return;
      setJob(status);
      stopPolling();
      if (status.job_status !== "RUNNING") {
        if (notifyOnFinish) onFinishedRef.current?.(status);
        return;
      }
      timer.current = setTimeout(async () => {
        try {
          const next = await api.getIngestJob(status.job_id);
          if (!aliveRef.current) return;
          track(next, notifyOnFinish);
        } catch (e) {
          if (aliveRef.current) setError(`进度轮询失败：${errorMessage(e)}`);
        }
      }, pollMs);
    },
    [api, pollMs, stopPolling],
  );

  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
      stopPolling();
    };
  }, [stopPolling]);

  const onRoleChange = (role: DocRole) => {
    setDocRole(role);
    if (role === "CORP_ACTIVE_RULE") {
      setTier("CORP_BINDING");
      if (!enterpriseId && active) setEnterpriseId(active.enterprise_id);
    }
  };

  const corpMissingEnterprise = docRole === "CORP_ACTIVE_RULE" && !enterpriseId;

  const pickPaths = async (mode: "folder" | "files") => {
    setPicking(true);
    setError(null);
    try {
      const res = await api.pickHostPaths({ mode });
      if (!aliveRef.current) return;
      if (res.supported) {
        setPickerHint(null);
        const picked = res.paths ?? [];
        if (picked.length > 0) {
          setPathsText((prev) => [...new Set([...parsePathList(prev), ...picked])].join("\n"));
        }
      } else {
        setPickerHint(
          `当前运行环境暂不支持本机弹窗选择路径${res.reason ? `（${res.reason}）` : ""}，请直接在下方多行粘贴绝对路径。`,
        );
      }
    } catch (e) {
      if (aliveRef.current) setError(`调用本机路径选择器失败：${errorMessage(e)}`);
    } finally {
      if (aliveRef.current) setPicking(false);
    }
  };

  const onSubmit = async (ev: FormEvent) => {
    ev.preventDefault();
    setError(null);
    const paths = parsePathList(pathsText);
    if (paths.length === 0) {
      setError("请至少填写一个本地文件夹或文件绝对路径（每行一个）。");
      return;
    }
    if (corpMissingEnterprise) {
      setError("CORP_ACTIVE_RULE 必须指定归属 enterprise_id，请先选择归属企业。");
      return;
    }
    const req: BatchIngestRequest = {
      folder_or_file_paths: paths,
      doc_role: docRole,
      adapter_hint: adapter,
      authority_tier: tier,
      enterprise_id: enterpriseId || null,
      region_code: region.trim() || "CN",
      language_hint: lang,
    };
    setSubmitting(true);
    try {
      track(await api.startBatchIngest(req), true);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setSubmitting(false);
    }
  };

  const onLookup = async () => {
    if (!lookupId.trim()) return;
    setError(null);
    try {
      const status = await api.getIngestJob(lookupId.trim());
      track(status, status.job_status === "RUNNING");
    } catch (e) {
      setError(`查询任务失败：${errorMessage(e)}`);
    }
  };

  return (
    <Card title="文件夹 / 多文件批量入库">
      <form className="grid gap-3 md:grid-cols-2" onSubmit={onSubmit} aria-label="批量入库表单">
        <div className="flex flex-col gap-1.5 text-sm md:col-span-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <label htmlFor="ingest-paths-input">本地文件夹或文件绝对路径（每行一个，支持万级目录）</label>
            <div className="flex items-center gap-2">
              <Button disabled={picking} onClick={() => void pickPaths("folder")}>
                浏览文件夹
              </Button>
              <Button disabled={picking} onClick={() => void pickPaths("files")}>
                选择文件
              </Button>
            </div>
          </div>
          <textarea
            id="ingest-paths-input"
            className={`${inputCls} h-24 font-mono`}
            value={pathsText}
            onChange={(e) => setPathsText(e.target.value)}
            placeholder={"D:\\标准库\\GB\nD:\\企业制度\\A公司\\动火安全管理规定.pdf"}
          />
          {pickerHint ? (
            <div data-testid="picker-unsupported">
              <Notice tone="info">{pickerHint}</Notice>
            </div>
          ) : null}
        </div>
        <label className="flex flex-col gap-1 text-sm">
          文档角色 doc_role
          <select className={inputCls} value={docRole} onChange={(e) => onRoleChange(e.target.value as DocRole)}>
            {DOC_ROLES.map((r) => (
              <option key={r.value} value={r.value}>
                {r.label}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-sm">
          归属企业 enterprise_id{docRole === "CORP_ACTIVE_RULE" ? "（必选）" : "（可选）"}
          <select
            className={`${inputCls} ${corpMissingEnterprise ? "border-rose-400" : ""}`}
            value={enterpriseId}
            onChange={(e) => setEnterpriseId(e.target.value)}
            aria-invalid={corpMissingEnterprise}
          >
            <option value="">— 不绑定企业 —</option>
            {enterprises.map((ent) => (
              <option key={ent.enterprise_id} value={ent.enterprise_id}>
                {ent.enterprise_name}（{ent.enterprise_id}）
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-sm">
          体裁适配器 adapter_hint
          <select className={inputCls} value={adapter} onChange={(e) => setAdapter(e.target.value as GenreAdapterId)}>
            {ADAPTERS.map((a) => (
              <option key={a} value={a}>
                {a}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-sm">
          效力层级 authority_tier
          <select className={inputCls} value={tier} onChange={(e) => setTier(e.target.value as AuthorityTier)}>
            {TIERS.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-sm">
          属地 region_code
          <input className={inputCls} value={region} onChange={(e) => setRegion(e.target.value)} />
        </label>
        <label className="flex flex-col gap-1 text-sm">
          语言 language_hint
          <select className={inputCls} value={lang} onChange={(e) => setLang(e.target.value as LanguageHint)}>
            {LANGS.map((l) => (
              <option key={l} value={l}>
                {l}
              </option>
            ))}
          </select>
        </label>
        <div className="flex items-center gap-2 md:col-span-2">
          <Button type="submit" variant="primary" disabled={submitting}>
            {submitting ? "提交中…" : "开始批量入库"}
          </Button>
          <span className="text-xs text-slate-500">全程零逐份人工确认；低置信度页自动进入下方抽检队列。</span>
        </div>
      </form>
      <div className="mt-4 flex items-center gap-2 border-t border-slate-100 pt-3">
        <input
          className={`${inputCls} max-w-xs font-mono`}
          aria-label="任务 job_id"
          placeholder="已有任务 job_id"
          value={lookupId}
          onChange={(e) => setLookupId(e.target.value)}
        />
        <Button onClick={onLookup}>查询任务进度</Button>
      </div>
      <div className="mt-3 space-y-3">
        {error ? <Notice tone="error">{error}</Notice> : null}
        {job ? <JobProgress job={job} /> : null}
      </div>
    </Card>
  );
}
