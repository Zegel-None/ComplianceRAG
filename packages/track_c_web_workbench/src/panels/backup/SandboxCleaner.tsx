import { useState } from "react";
import { errorMessage } from "../../api/client";
import type { PurgeResult } from "../../api/types";
import { useApi } from "../../app/providers";
import { Button, Card, Notice } from "../../components/ui";

/** ephemeral 临时审稿沙盒一键物理清理（POST /api/v1/sandbox/purge）。 */
export function SandboxCleaner() {
  const api = useApi();
  const [ack, setAck] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<PurgeResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const purge = async () => {
    setBusy(true);
    setError(null);
    try {
      const r = await api.purgeSandbox();
      setResult(r);
      setAck(false);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card title="临时审稿沙盒清理（ephemeral_sandbox）">
      <div className="space-y-3 text-sm">
        <p className="text-slate-600">
          Agent 通过 MCP 暂存的待审草稿切片与审稿账本仅存放在会话级临时沙盒，TTL 到期自动销毁；也可在此立即物理清空全部临时审稿痕迹（不影响永久知识库
          kb_store）。
        </p>
        <Notice tone="info">暂存会话数与 TTL 倒计时：当前契约未提供查询端点（见 CONTRACT_RFC.md RFC-C04）。</Notice>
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
            <code className="ml-2 text-xs">{JSON.stringify(result)}</code>
          </Notice>
        ) : null}
      </div>
    </Card>
  );
}
