import type { IngestJobStatus } from "../../api/types";
import { Badge } from "../../components/ui";

function StatTile({
  label,
  value,
  tone = "neutral",
}: {
  label: string;
  value: number;
  tone?: "neutral" | "success" | "warn" | "error";
}) {
  const cls =
    tone === "error"
      ? "border-[#F2B8B5] bg-[#FCE8E6] text-[#B3261E]"
      : tone === "warn"
        ? "border-[#F9AB00] bg-[#FEF7E0] text-[#B06000]"
        : tone === "success"
          ? "border-[#CEEAD6] bg-[#E6F4EA]/60 text-[#137333]"
          : "border-[#E1E3E1] bg-[#F8FAFD] text-[#1F1F1F]";
  return (
    <div className={`rounded-md border px-2.5 py-1.5 ${cls}`}>
      <dt className="text-[11px] text-[#444746]">{label}</dt>
      <dd className="font-mono text-base font-semibold tabular-nums">{value.toLocaleString()}</dd>
    </div>
  );
}

export function IngestJobTelemetry({ job }: { job: IngestJobStatus }) {
  const done = job.auto_passed_files + job.low_conf_warn_files + job.failed_files;
  const pct = job.total_files > 0 ? Math.min(100, Math.round((done / job.total_files) * 100)) : 0;
  const tone = job.job_status === "FAILED" ? "error" : job.job_status === "COMPLETED" ? "success" : "info";
  const hasTelemetry =
    typeof job.peak_gpu_memory_mb === "number" || typeof job.total_elapsed_ms === "number";

  return (
    <div className="space-y-2 rounded-md border border-[#E1E3E1] bg-[#F8FAFD] p-3" data-testid="job-progress">
      <div className="flex flex-wrap items-center gap-2 text-[12px]">
        <span className="font-mono font-semibold text-[#1F1F1F]">{job.job_id}</span>
        <Badge tone={tone}>{job.job_status}</Badge>
        <span className="font-mono text-[#444746] tabular-nums">
          {done.toLocaleString()} / {job.total_files.toLocaleString()}（{pct}%）
        </span>
        {hasTelemetry ? (
          <span className="ml-auto font-mono text-[11px] text-[#444746] tabular-nums" data-testid="job-telemetry">
            峰值显存 {(job.peak_gpu_memory_mb ?? 0).toFixed(1)} MB · 总耗时 {((job.total_elapsed_ms ?? 0) / 1000).toFixed(1)} s
          </span>
        ) : null}
      </div>
      <div
        className="h-2 w-full overflow-hidden rounded-full bg-[#E1E3E1]"
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pct}
        aria-label="入库进度"
      >
        <div className="h-full bg-[#0B57D0] transition-all" style={{ width: `${pct}%` }} />
      </div>
      <dl className="grid grid-cols-2 gap-2 md:grid-cols-4">
        <StatTile label="总文件数" value={job.total_files} />
        <StatTile label="已自动入库 AUTO_PASSED" value={job.auto_passed_files} tone="success" />
        <StatTile
          label="低置信度告警 LOW_CONFIDENCE_WARN"
          value={job.low_conf_warn_files}
          tone={job.low_conf_warn_files > 0 ? "warn" : "neutral"}
        />
        <StatTile
          label="解析失败 PARSE_FAILED"
          value={job.failed_files}
          tone={job.failed_files > 0 ? "error" : "neutral"}
        />
      </dl>
    </div>
  );
}
