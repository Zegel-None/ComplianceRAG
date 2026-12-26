import { useState } from "react";
import { errorMessage } from "../../api/client";
import type { BackupExportScope } from "../../api/types";
import { useApi, useEnterprises } from "../../app/providers";
import { Badge, Button, Card, inputCls, Notice } from "../../components/ui";
import { triggerDownload } from "../../lib/download";

const SCOPES: Array<{ value: BackupExportScope; title: string; desc: string; includes: string[]; excludes: string[] }> = [
  {
    value: "PERSONAL_GENERAL_ONLY",
    title: "模式 A · 仅导出个人通用资产包",
    desc: "换工作 / 跨机迁移。物理剔除一切企业档案、企业现行家规与企业私有笔记。",
    includes: ["个人 override_ops 热修补丁", "个人跨企业通用经验笔记", "通用外部标准"],
    excludes: ["企业档案", "企业现行制度（CORP_ACTIVE_RULE）", "企业私有笔记"],
  },
  {
    value: "WITH_ENTERPRISE_PRIVATE",
    title: "模式 B · 完整工作区备份包",
    desc: "本机重装系统备份。包含指定或全部企业的私有档案与制度，请妥善保管。",
    includes: ["模式 A 全部内容", "指定/全部企业档案与现行制度", "企业私有笔记与整改待办"],
    excludes: [],
  },
];

/** 分包脱敏导出向导：选模式 → (模式 B 选企业) → 确认并下载 .zip */
export function BackupWizard() {
  const api = useApi();
  const { enterprises } = useEnterprises();
  const [step, setStep] = useState<1 | 2 | 3>(1);
  const [scope, setScope] = useState<BackupExportScope | null>(null);
  const [enterpriseId, setEnterpriseId] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  const chosen = SCOPES.find((s) => s.value === scope);
  const next = () => setStep(scope === "WITH_ENTERPRISE_PRIVATE" && step === 1 ? 2 : 3);
  const reset = () => {
    setStep(1);
    setScope(null);
    setEnterpriseId("");
    setError(null);
  };

  const download = async () => {
    if (!scope) return;
    setBusy(true);
    setError(null);
    try {
      const file = await api.exportBackup(scope, scope === "WITH_ENTERPRISE_PRIVATE" ? enterpriseId || null : null);
      triggerDownload(file.blob, file.filename);
      setDone(file.filename);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card title="分包脱敏备份导出" actions={<Badge tone="info">步骤 {step} / {scope === "WITH_ENTERPRISE_PRIVATE" ? 3 : 2}</Badge>}>
      {step === 1 ? (
        <div className="space-y-3">
          <div className="grid gap-2.5 md:grid-cols-2" role="radiogroup" aria-label="备份范围">
            {SCOPES.map((s) => (
              <label
                key={s.value}
                className={`cursor-pointer rounded-lg border p-3 text-[12.5px] transition-colors ${
                  scope === s.value
                    ? "border-[#0B57D0] bg-[#F0F4F9] ring-1 ring-[#0B57D0]"
                    : "border-[#E1E3E1] bg-white hover:bg-[#F8FAFD]"
                }`}
              >
                <div className="flex items-center gap-2">
                  <input
                    type="radio"
                    name="backup-scope"
                    aria-label={s.title}
                    checked={scope === s.value}
                    onChange={() => setScope(s.value)}
                    className="accent-[#0B57D0]"
                  />
                  <span className="font-semibold text-[#1F1F1F]">{s.title}</span>
                </div>
                <code className="mt-0.5 block text-[11px] text-[#444746]">{s.value}</code>
                <p className="mt-1.5 text-[#444746]">{s.desc}</p>
                <p className="mt-1.5 text-[11.5px] font-medium text-[#137333]">包含：{s.includes.join("、")}</p>
                {s.excludes.length > 0 ? (
                  <p className="mt-0.5 text-[11.5px] font-medium text-[#B3261E]">零残留：{s.excludes.join("、")}</p>
                ) : null}
              </label>
            ))}
          </div>
          <Button variant="primary" disabled={!scope} onClick={next}>
            下一步
          </Button>
        </div>
      ) : null}
      {step === 2 ? (
        <div className="space-y-3">
          <label className="flex max-w-md flex-col gap-1 text-sm">
            选择要打包的企业私有资产
            <select className={inputCls} value={enterpriseId} onChange={(e) => setEnterpriseId(e.target.value)}>
              <option value="">全部企业</option>
              {enterprises.map((e) => (
                <option key={e.enterprise_id} value={e.enterprise_id}>
                  {e.enterprise_name}（{e.enterprise_id}）
                </option>
              ))}
            </select>
          </label>
          <div className="flex gap-2">
            <Button onClick={() => setStep(1)}>上一步</Button>
            <Button variant="primary" onClick={next}>
              下一步
            </Button>
          </div>
        </div>
      ) : null}
      {step === 3 && chosen ? (
        <div className="space-y-3" data-testid="backup-confirm">
          <Notice tone={chosen.value === "PERSONAL_GENERAL_ONLY" ? "success" : "warn"}>
            即将导出：<b>{chosen.title}</b>（<code>{chosen.value}</code>）
            {chosen.value === "WITH_ENTERPRISE_PRIVATE"
              ? ` · 企业范围：${enterpriseId ? (enterprises.find((e) => e.enterprise_id === enterpriseId)?.enterprise_name ?? enterpriseId) : "全部企业"}。包内含企业机密，请勿外发。`
              : " · 不携带任何企业 enterprise_id，包内零企业机密。"}
          </Notice>
          <div className="flex gap-2">
            <Button onClick={() => setStep(chosen.value === "WITH_ENTERPRISE_PRIVATE" ? 2 : 1)}>上一步</Button>
            <Button variant="primary" disabled={busy} onClick={() => void download()}>
              {busy ? "打包中…" : "下载 .zip"}
            </Button>
            <Button variant="ghost" onClick={reset}>
              重新选择
            </Button>
          </div>
        </div>
      ) : null}
      <div className="mt-3 space-y-2">
        {error ? <Notice tone="error">{error}</Notice> : null}
        {done ? <Notice tone="success">已生成并下载：{done}</Notice> : null}
      </div>
    </Card>
  );
}
