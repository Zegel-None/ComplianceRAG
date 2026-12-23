import { useCallback, useEffect, useState } from "react";
import { errorMessage } from "../../api/client";
import type { PurgeResult, SandboxStatusResponse } from "../../api/types";
import { useApi } from "../../app/providers";
import { Button, Card, Notice } from "../../components/ui";

function normalizeEpochSec(ts: number): number {
  return ts > 1e12 ? Math.floor(ts / 1000) : Math.floor(ts);
}

export function formatCountdown(totalSeconds: number): string {
  const s = Math.max(0, Math.floor(totalSeconds));
  const hrs = Math.floor(s / 3600);
  const mins = Math.floor((s % 3600) / 60);
  const secs = s % 60;
  return `${String(hrs).padStart(2, "0")}:${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

/** ephemeral 临时审稿沙盒状态监控、实时 TTL 倒计时与一键物理清理。 */
export function SandboxCleaner() {
  const api = useApi();
  const [status, setStatus] = useState<SandboxStatusResponse | null>(null);
  const [nowSec, setNowSec] = useState(() => Math.floor(Date.now() / 1000));
  const [ack, setAck] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<PurgeResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadStatus = useCallback(async () => {
    try {
      const s = await api.getSandboxStatus();
      setStatus(s);
      setNowSec(Math.floor(Date.now() / 1000));
      setError(null);
    } catch (e) {
      setError(errorMessage(e));
    }
  }, [api]);

  useEffect(() => {
    void loadStatus();
  }, [loadStatus]);

  const expireTs = status?.nearest_expire_ts;
  useEffect(() => {
    if (expireTs === null || expireTs === undefined) return;
    setNowSec(Math.floor(Date.now() / 1000));
    const id = setInterval(() => {
      setNowSec(Math.floor(Date.now() / 1000));
    }, 1000);
    return () => clearInterval(id);
  }, [expireTs]);

  const purge = async () => {
    setBusy(true);
    setError(null);
    try {
      const r = await api.purgeSandbox();
      setResult(r);
      setAck(false);
      await loadStatus();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  const remainingSec =
    expireTs !== null && expireTs !== undefined ? Math.max(0, normalizeEpochSec(expireTs) - nowSec) : null;

  return (
    <Card
      title="临时审稿沙盒清理（ephemeral_sandbox）"
      actions={<Button onClick={() => void loadStatus()}>刷新状态</Button>}
    >
      <div className="space-y-3 text-sm">
        <p className="text-slate-600">
          Agent 通过 MCP 暂存的待审草稿切片与审稿账本仅存放在会话级临时沙盒，TTL 到期自动销毁；也可在此立即物理清空全部临时审稿痕迹（不影响永久知识库
          kb_store）。
        </p>
        {status ? (
          <dl className="grid grid-cols-2 gap-2 md:grid-cols-4" data-testid="sandbox-status">
            <div className="rounded border border-slate-200 bg-slate-50 px-2.5 py-1.5">
              <dt className="text-xs text-slate-500">暂存审稿会话数</dt>
              <dd className="font-mono text-lg" data-testid="sandbox-sessions">
                {status.session_count.toLocaleString()}
              </dd>
            </div>
            <div className="rounded border border-slate-200 bg-slate-50 px-2.5 py-1.5">
              <dt className="text-xs text-slate-500">暂存文档数</dt>
              <dd className="font-mono text-lg" data-testid="sandbox-docs">
                {status.doc_count.toLocaleString()}
              </dd>
            </div>
            <div className="rounded border border-slate-200 bg-slate-50 px-2.5 py-1.5">
              <dt className="text-xs text-slate-500">暂存切片总数</dt>
              <dd className="font-mono text-lg" data-testid="sandbox-slices">
                {status.slice_count.toLocaleString()}
              </dd>
            </div>
            <div
              className={`rounded border px-2.5 py-1.5 ${
                remainingSec !== null ? "border-amber-300 bg-amber-50" : "border-slate-200 bg-slate-50"
              }`}
            >
              <dt className="text-xs text-slate-500">最近自动销毁倒计时</dt>
              <dd className="font-mono text-lg" data-testid="sandbox-countdown">
                {remainingSec !== null ? formatCountdown(remainingSec) : "无待销毁"}
              </dd>
              <div className="text-[11px] text-slate-500">默认 TTL {formatCountdown(status.ttl_seconds)}</div>
            </div>
          </dl>
        ) : (
          <p className="text-xs text-slate-500">正在获取沙盒状态…</p>
        )}
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={ack} onChange={(e) => setAck(e.target.checked)} />
          我确认要立即删除全部临时审稿草稿与账本（不可恢复）
        </label>
        <Button variant="danger" disabled={!ack || busy} onClick={() => void purge()}>
          {busy ? "清理中…" : "立即物理清空全部临时审稿痕迹"}
        </Button>
        {error ? <Notice tone="error">{error}</Notice> : null}
        {result ? (
          <Notice tone={result.purged === false ? "warn" : "success"}>
            {result.purged === false ? "服务返回未清理（purged=false）" : "临时审稿沙盒已清空"}
            <span className="ml-2 font-mono text-xs">purged_docs={result.purged_docs ?? 0}</span>
          </Notice>
        ) : null}
      </div>
    </Card>
  );
}
