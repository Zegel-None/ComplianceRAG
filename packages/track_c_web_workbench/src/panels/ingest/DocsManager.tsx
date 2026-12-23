import { useCallback, useEffect, useMemo, useState } from "react";
import { errorMessage } from "../../api/client";
import type { DocRole, KbDocRecord } from "../../api/types";
import { useApi, useEnterprises } from "../../app/providers";
import { useRouter } from "../../app/router";
import { Badge, Button, Card, inputCls, Notice } from "../../components/ui";
import { buildReaderSearch } from "../../lib/deeplink";

function filterDocs(docs: KbDocRecord[], role: DocRole | "", keyword: string): KbDocRecord[] {
  const kw = keyword.trim().toLowerCase();
  return docs.filter((d) => {
    if (role && d.doc_role !== role) return false;
    if (!kw) return true;
    return [d.title, d.std_code_raw, d.norm_std_code, d.doc_id].some((v) => typeof v === "string" && v.toLowerCase().includes(kw));
  });
}

export function DocsManager() {
  const api = useApi();
  const { navigate } = useRouter();
  const { enterprises } = useEnterprises();
  const [docs, setDocs] = useState<KbDocRecord[]>([]);
  const [entFilter, setEntFilter] = useState("");
  const [roleFilter, setRoleFilter] = useState<DocRole | "">("");
  const [keyword, setKeyword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setDocs(await api.listDocs(entFilter || null));
      setError(null);
    } catch (e) {
      setError(errorMessage(e));
    }
  }, [api, entFilter]);

  useEffect(() => {
    void load();
  }, [load]);

  const visible = useMemo(() => filterDocs(docs, roleFilter, keyword), [docs, roleFilter, keyword]);
  const entName = (id: string | null | undefined) =>
    id ? (enterprises.find((e) => e.enterprise_id === id)?.enterprise_name ?? id) : "通用";

  const doDelete = async (docId: string) => {
    setConfirming(null);
    try {
      const r = await api.deleteDoc(docId);
      setInfo(`已移除 ${r.deleted_doc_id ?? docId}：写入墓碑记录，历史深链将提示“该源文档已由用户移除”。`);
      await load();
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
            <th>启停</th>
            <th className="text-right">操作</th>
          </tr>
        </thead>
        <tbody>
          {visible.map((d) => (
            <tr key={d.doc_id} className="border-t border-slate-100" data-testid={`doc-row-${d.doc_id}`}>
              <td className="py-1.5">{d.title ?? d.doc_id}</td>
              <td className="font-mono text-xs">{d.std_code_raw || d.norm_std_code || "—"}</td>
              <td>
                <Badge tone={d.doc_role === "CORP_ACTIVE_RULE" ? "info" : "neutral"}>{d.doc_role ?? "—"}</Badge>
              </td>
              <td>{entName(d.enterprise_id)}</td>
              <td>
                <Button variant="ghost" disabled title="契约暂无文档启停端点（见 CONTRACT_RFC.md RFC-C01）">
                  启停（待契约）
                </Button>
              </td>
              <td className="space-x-1 text-right">
                <Button variant="ghost" onClick={() => navigate("reader", buildReaderSearch({ docId: d.doc_id }))}>
                  阅读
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
          ))}
        </tbody>
      </table>
    </Card>
  );
}
