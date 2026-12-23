import { useEnterprises } from "./app/providers";
import { ROUTES, useRouter } from "./app/router";
import { Badge } from "./components/ui";
import { BackupPanel } from "./panels/backup/BackupPanel";
import { EnterprisePanel } from "./panels/enterprise/EnterprisePanel";
import { IngestPanel } from "./panels/ingest/IngestPanel";
import { ReaderPanel } from "./panels/reader/ReaderPanel";

export function App() {
  const { route, navigate } = useRouter();
  const { active } = useEnterprises();
  return (
    <div className="min-h-screen">
      <header className="sticky top-0 z-10 border-b border-slate-200 bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center gap-4 px-4 py-2">
          <h1 className="text-lg font-bold text-indigo-700">ComplianceRAG 本地合规工作台</h1>
          <nav className="flex flex-wrap gap-1" aria-label="面板导航">
            {ROUTES.map((r) => (
              <button
                key={r.id}
                type="button"
                title={r.hint}
                aria-current={route === r.id ? "page" : undefined}
                onClick={() => navigate(r.id)}
                className={`rounded-md px-3 py-1.5 text-sm ${
                  route === r.id ? "bg-indigo-600 text-white" : "text-slate-700 hover:bg-slate-100"
                }`}
              >
                {r.label}
              </button>
            ))}
          </nav>
          <div className="ml-auto text-sm" data-testid="active-enterprise">
            当前企业：{active ? <Badge tone="info">{active.enterprise_name}</Badge> : <Badge>未激活</Badge>}
          </div>
        </div>
      </header>
      <main className="mx-auto max-w-7xl px-4 py-4">
        {route === "ingest" ? <IngestPanel /> : null}
        {route === "reader" ? <ReaderPanel /> : null}
        {route === "enterprise" ? <EnterprisePanel /> : null}
        {route === "backup" ? <BackupPanel /> : null}
      </main>
    </div>
  );
}
