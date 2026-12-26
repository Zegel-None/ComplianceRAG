import { type FormEvent, useState } from "react";
import { errorMessage } from "../../api/client";
import type { EnterpriseRecord, EnterpriseUpsertRequest } from "../../api/types";
import { useApi, useEnterprises } from "../../app/providers";
import { BuildingIcon } from "../../components/icons";
import { Badge, Button, Card, inputCls, Notice } from "../../components/ui";
import { notifyShellSync } from "../../lib/shellSync";

const EMPTY: EnterpriseUpsertRequest = {
  enterprise_name: "",
  region_code: "",
  industry_tag: "",
  background_note: "",
};

function toForm(e: EnterpriseRecord): EnterpriseUpsertRequest {
  return {
    enterprise_id: e.enterprise_id,
    enterprise_name: e.enterprise_name,
    region_code: e.region_code,
    industry_tag: e.industry_tag ?? "",
    background_note: e.background_note ?? "",
  };
}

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
      notifyShellSync();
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
      notifyShellSync();
    } catch (e) {
      setError(errorMessage(e));
    }
  };

  const set = (k: keyof EnterpriseUpsertRequest) => (ev: { target: { value: string } }) =>
    setForm((f) => ({ ...f, [k]: ev.target.value }));

  return (
    <Card
      title="企业背景档案"
      actions={
        active ? (
          <Badge tone="success">激活：{active.enterprise_name}</Badge>
        ) : (
          <Badge tone="neutral">未激活企业</Badge>
        )
      }
    >
      {loadError ? <Notice tone="error">{loadError}</Notice> : null}
      <ul className="mb-3.5 space-y-2" aria-label="企业列表">
        {enterprises.map((e) => {
          const isActive = Boolean(e.is_active);
          return (
            <li
              key={e.enterprise_id}
              className={`flex flex-wrap items-center justify-between gap-2 rounded-md border px-3 py-2 text-[12.5px] transition-colors ${
                isActive ? "border-[#0B57D0]/40 bg-[#F0F4F9]" : "border-[#E1E3E1] bg-white hover:bg-[#F8FAFD]"
              }`}
            >
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-1.5">
                  <BuildingIcon className="h-3.5 w-3.5 text-[#0B57D0]" />
                  <span className="font-semibold text-[#1F1F1F]">{e.enterprise_name}</span>
                  {isActive ? <Badge tone="success">当前激活</Badge> : null}
                </div>
                <div className="mt-0.5 font-mono text-[11.5px] text-[#444746]">
                  {e.enterprise_id} · {e.region_code}
                  {e.industry_tag ? ` · ${e.industry_tag}` : ""}
                </div>
                {e.background_note ? (
                  <p className="mt-0.5 truncate text-[11.5px] text-[#747775]">{e.background_note}</p>
                ) : null}
              </div>
              <div className="flex shrink-0 items-center gap-1.5">
                <Button variant="ghost" onClick={() => setForm(toForm(e))}>
                  编辑
                </Button>
                <Button
                  variant={isActive ? "secondary" : "primary"}
                  disabled={isActive}
                  onClick={() => void activate(e.enterprise_id)}
                  aria-label={`激活 ${e.enterprise_name}`}
                >
                  {isActive ? "已激活" : "切换为当前"}
                </Button>
              </div>
            </li>
          );
        })}
        {enterprises.length === 0 ? (
          <li className="rounded-md border border-dashed border-[#C4C7C5] bg-[#F8FAFD] py-3 text-center text-[12.5px] text-[#747775]">
            尚无企业档案，请在下方创建。
          </li>
        ) : null}
      </ul>

      <form
        className="grid gap-2.5 rounded-md border border-[#E1E3E1] bg-[#F8FAFD] p-3 md:grid-cols-3"
        onSubmit={submit}
        aria-label="企业档案表单"
      >
        <label className="flex flex-col gap-1 text-[12px] font-medium text-[#444746]">
          企业名称*
          <input className={inputCls} value={form.enterprise_name} onChange={set("enterprise_name")} />
        </label>
        <label className="flex flex-col gap-1 text-[12px] font-medium text-[#444746]">
          属地码 region_code*（如 320571）
          <input className={`${inputCls} font-mono`} value={form.region_code} onChange={set("region_code")} />
        </label>
        <label className="flex flex-col gap-1 text-[12px] font-medium text-[#444746]">
          行业
          <input className={inputCls} value={form.industry_tag ?? ""} onChange={set("industry_tag")} />
        </label>
        <label className="flex flex-col gap-1 text-[12px] font-medium text-[#444746] md:col-span-3">
          背景备注（可选）
          <textarea className={`${inputCls} h-14`} value={form.background_note ?? ""} onChange={set("background_note")} />
        </label>
        <div className="flex items-center gap-2 md:col-span-3">
          <Button type="submit" variant="primary">
            {editing ? "保存修改" : "新建企业"}
          </Button>
          {editing ? <Button onClick={() => setForm(EMPTY)}>取消编辑</Button> : null}
        </div>
      </form>

      <div className="mt-2.5 space-y-2">
        {error ? <Notice tone="error">{error}</Notice> : null}
        {info ? <Notice tone="success">{info}</Notice> : null}
        {!active && enterprises.length > 0 ? <Notice tone="warn">当前未激活任何企业。</Notice> : null}
      </div>
    </Card>
  );
}
