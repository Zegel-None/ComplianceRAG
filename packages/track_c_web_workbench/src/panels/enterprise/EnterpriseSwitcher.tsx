import { type FormEvent, useState } from "react";
import { errorMessage } from "../../api/client";
import type { EnterpriseRecord, EnterpriseUpsertRequest } from "../../api/types";
import { useApi, useEnterprises } from "../../app/providers";
import { Badge, Button, Card, inputCls, Notice } from "../../components/ui";

const EMPTY: EnterpriseUpsertRequest = { enterprise_name: "", region_code: "", industry_tag: "", background_note: "" };

function toForm(e: EnterpriseRecord): EnterpriseUpsertRequest {
  return {
    enterprise_id: e.enterprise_id,
    enterprise_name: e.enterprise_name,
    region_code: e.region_code,
    industry_tag: e.industry_tag ?? "",
    background_note: e.background_note ?? "",
  };
}

/** 极简企业背景档案：名称 + 属地码 + 行业（备注可选），一键切换激活企业。 */
export function EnterpriseSwitcher() {
  const api = useApi();
  const { enterprises, active, refresh, error: loadError } = useEnterprises();
  const [form, setForm] = useState<EnterpriseUpsertRequest>(EMPTY);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const editing = Boolean(form.enterprise_id);

  const activate = async (id: string) => {
    setError(null);
    try {
      const r = await api.activateEnterprise(id);
      setInfo(`已切换当前激活企业：${r.enterprise_name}。Agent 的 get_active_enterprise_context 将自动对齐。`);
      await refresh();
    } catch (e) {
      setError(errorMessage(e));
    }
  };

  const submit = async (ev: FormEvent) => {
    ev.preventDefault();
    setError(null);
    if (!form.enterprise_name.trim() || !form.region_code.trim()) {
      setError("企业名称与属地码（省/市/区县/园区）为必填项。");
      return;
    }
    const req: EnterpriseUpsertRequest = {
      ...form,
      enterprise_id: form.enterprise_id || null,
      enterprise_name: form.enterprise_name.trim(),
      region_code: form.region_code.trim(),
    };
    try {
      const r = await api.upsertEnterprise(req);
      setInfo(`${editing ? "已更新" : "已新建"}企业档案：${r.enterprise_name}（${r.enterprise_id}）`);
      setForm(EMPTY);
      await refresh();
    } catch (e) {
      setError(errorMessage(e));
    }
  };

  const set = (k: keyof EnterpriseUpsertRequest) => (ev: { target: { value: string } }) =>
    setForm((f) => ({ ...f, [k]: ev.target.value }));

  return (
    <Card title="企业背景档案">
      {loadError ? <Notice tone="error">{loadError}</Notice> : null}
      <ul className="mb-4 divide-y divide-slate-100" aria-label="企业列表">
        {enterprises.map((e) => (
          <li key={e.enterprise_id} className="flex items-center justify-between gap-2 py-2 text-sm">
            <div>
              <span className="font-medium">{e.enterprise_name}</span>{" "}
              <span className="font-mono text-xs text-slate-500">
                {e.enterprise_id} · {e.region_code}
                {e.industry_tag ? ` · ${e.industry_tag}` : ""}
              </span>{" "}
              {e.is_active ? <Badge tone="success">当前激活</Badge> : null}
            </div>
            <div className="flex gap-1">
              <Button variant="ghost" onClick={() => setForm(toForm(e))}>
                编辑
              </Button>
              <Button
                variant={e.is_active ? "secondary" : "primary"}
                disabled={Boolean(e.is_active)}
                onClick={() => void activate(e.enterprise_id)}
                aria-label={`激活 ${e.enterprise_name}`}
              >
                {e.is_active ? "已激活" : "切换为当前"}
              </Button>
            </div>
          </li>
        ))}
        {enterprises.length === 0 ? <li className="py-2 text-sm text-slate-500">尚无企业档案。</li> : null}
      </ul>
      <form className="grid gap-2 md:grid-cols-3" onSubmit={submit} aria-label="企业档案表单">
        <label className="flex flex-col gap-1 text-sm">
          企业名称*
          <input className={inputCls} value={form.enterprise_name} onChange={set("enterprise_name")} />
        </label>
        <label className="flex flex-col gap-1 text-sm">
          属地码 region_code*（如 320571）
          <input className={`${inputCls} font-mono`} value={form.region_code} onChange={set("region_code")} />
        </label>
        <label className="flex flex-col gap-1 text-sm">
          行业
          <input className={inputCls} value={form.industry_tag ?? ""} onChange={set("industry_tag")} />
        </label>
        <label className="flex flex-col gap-1 text-sm md:col-span-3">
          背景备注（可选）
          <textarea className={`${inputCls} h-16`} value={form.background_note ?? ""} onChange={set("background_note")} />
        </label>
        <div className="flex gap-2 md:col-span-3">
          <Button type="submit" variant="primary">
            {editing ? "保存修改" : "新建企业"}
          </Button>
          {editing ? <Button onClick={() => setForm(EMPTY)}>取消编辑</Button> : null}
        </div>
      </form>
      <div className="mt-3 space-y-2">
        {error ? <Notice tone="error">{error}</Notice> : null}
        {info ? <Notice tone="success">{info}</Notice> : null}
        {!active && enterprises.length > 0 ? <Notice tone="warn">当前未激活任何企业。</Notice> : null}
      </div>
    </Card>
  );
}
