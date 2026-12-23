import { type ChangeEvent, useRef, useState } from "react";
import { errorMessage } from "../../api/client";
import type { BackupRestoreResponse } from "../../api/types";
import { useApi, useEnterprises } from "../../app/providers";
import { Button, Card, Notice } from "../../components/ui";

/** 备份 .zip 一键挂载还原（POST /api/v1/backup/restore）。 */
export function BackupRestore() {
  const api = useApi();
  const { refresh: refreshEnterprises } = useEnterprises();
  const inputRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<BackupRestoreResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  const onFileChange = (ev: ChangeEvent<HTMLInputElement>) => {
    setError(null);
    setResult(null);
    setFile(ev.target.files?.[0] ?? null);
  };

  const restore = async () => {
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      const res = await api.restoreBackup(file);
      setResult(res);
      setFile(null);
      if (inputRef.current) inputRef.current.value = "";
      await refreshEnterprises();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card title="备份包一键挂载还原">
      <div className="space-y-3 text-sm">
        <p className="text-slate-600">
          选择历史导出的个人通用包或完整工作区备份 <code>.zip</code>，一键合并还原企业档案、书签笔记与 OCR 热修补丁并重放至本地知识库。
        </p>
        <div className="flex flex-wrap items-center gap-3">
          <input
            ref={inputRef}
            type="file"
            accept=".zip,application/zip"
            aria-label="选择备份 .zip 文件"
            onChange={onFileChange}
            className="text-sm file:mr-3 file:rounded-md file:border file:border-slate-300 file:bg-white file:px-3 file:py-1.5 file:text-sm file:font-medium file:text-slate-700 hover:file:bg-slate-100"
          />
          <Button variant="primary" disabled={!file || busy} onClick={() => void restore()}>
            {busy ? "挂载还原中…" : "一键挂载还原"}
          </Button>
        </div>
        {file ? (
          <p className="font-mono text-xs text-slate-500">
            已选择：{file.name}（{(file.size / 1024).toFixed(1)} KB）
          </p>
        ) : null}
        {error ? <Notice tone="error">{error}</Notice> : null}
        {result ? (
          <div className="space-y-2" data-testid="restore-result">
            <Notice tone="success">备份包已成功挂载还原并完成热修重放。</Notice>
            <dl className="grid grid-cols-2 gap-2 md:grid-cols-4">
              <div className="rounded border border-emerald-200 bg-emerald-50/60 px-2.5 py-1.5">
                <dt className="text-xs text-slate-500">还原企业档案</dt>
                <dd className="font-mono text-lg" data-testid="restore-enterprises">
                  {result.enterprises ?? 0}
                </dd>
              </div>
              <div className="rounded border border-emerald-200 bg-emerald-50/60 px-2.5 py-1.5">
                <dt className="text-xs text-slate-500">还原笔记数</dt>
                <dd className="font-mono text-lg" data-testid="restore-notes">
                  {result.notes ?? 0}
                </dd>
              </div>
              <div className="rounded border border-emerald-200 bg-emerald-50/60 px-2.5 py-1.5">
                <dt className="text-xs text-slate-500">OCR 热修补丁</dt>
                <dd className="font-mono text-lg" data-testid="restore-override-ops">
                  {result.override_ops ?? 0}
                </dd>
              </div>
              <div className="rounded border border-emerald-200 bg-emerald-50/60 px-2.5 py-1.5">
                <dt className="text-xs text-slate-500">重放生效条款</dt>
                <dd className="font-mono text-lg" data-testid="restore-replayed">
                  {result.replayed_clauses ?? 0}
                </dd>
              </div>
            </dl>
          </div>
        ) : null}
      </div>
    </Card>
  );
}
