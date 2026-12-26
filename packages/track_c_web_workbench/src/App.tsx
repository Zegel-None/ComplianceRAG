import { useCallback, useEffect, useState } from "react";
import { useApi, useEnterprises } from "./app/providers";
import { ROUTES, useRouter } from "./app/router";
import { BuildingIcon } from "./components/icons";
import { useHostBridge } from "./lib/hostBridge";
import { SHELL_SYNC_EVENT } from "./lib/shellSync";
import { BackupPanel } from "./panels/backup/BackupPanel";
import { EnterprisePanel } from "./panels/enterprise/EnterprisePanel";
import { IngestPanel } from "./panels/ingest/IngestPanel";
import { ReaderPanel } from "./panels/reader/ReaderPanel";

export function App() {
  const api = useApi();
  const { route, search, navigate } = useRouter();
  const { active } = useEnterprises();
  useHostBridge({ route, search, navigate, activeEnterprise: active });
  const [alertNoteCount, setAlertNoteCount] = useState(0);

  const refreshShellTelemetry = useCallback(async () => {
    const activeId = active?.enterprise_id ?? null;
    try {
      const notes = await api.listNotes(activeId);
      setAlertNoteCount(notes.filter((n) => Boolean(n.has_doc_change_alert)).length);
    } catch {
      // Keep existing badge count if transient telemetry poll fails.
    }
  }, [api, active?.enterprise_id]);

  useEffect(() => {
    void refreshShellTelemetry();
  }, [refreshShellTelemetry]);

  useEffect(() => {
    const handler = () => void refreshShellTelemetry();
    window.addEventListener(SHELL_SYNC_EVENT, handler);
    return () => window.removeEventListener(SHELL_SYNC_EVENT, handler);
  }, [refreshShellTelemetry]);

  return (
    <div className="flex min-h-screen flex-col bg-[#F8FAFD] text-[#1F1F1F]">
      <header className="sticky top-0 z-30 bg-[#F8FAFD]">
        {/* 32px Top Slim Context Bar */}
        <div className="flex h-8 items-center justify-between gap-2 border-b border-[#E1E3E1] bg-[#F8FAFD] px-2.5 text-[12px]">
          <button
            type="button"
            onClick={() => navigate("enterprise")}
            data-testid="active-enterprise"
            title="点击管理或切换当前激活企业"
            className="inline-flex max-w-[62%] items-center gap-1.5 truncate rounded-full border border-[#E1E3E1] bg-white px-2.5 py-0.5 text-[11.5px] font-medium text-[#1F1F1F] transition-colors hover:border-[#0B57D0] hover:bg-[#F0F4F9]"
          >
            <span
              className={`h-1.5 w-1.5 shrink-0 rounded-full ${active ? "bg-[#137333]" : "bg-[#747775]"}`}
              aria-hidden="true"
            />
            <BuildingIcon className="h-3 w-3 text-[#444746]" />
            {active ? (
              <span className="truncate">
                {active.enterprise_name}
                <span className="ml-1 font-mono text-[11px] text-[#444746]">· {active.region_code}</span>
              </span>
            ) : (
              <span className="text-[#747775]">未激活企业</span>
            )}
          </button>
        </div>

        {/* 36px Google Workspace Raised Folder-Tab Strip */}
        <nav
          aria-label="面板导航"
          className="flex h-9 items-end gap-1 border-b border-[#E1E3E1] bg-[#F0F4F9] px-2 pt-1"
        >
          {ROUTES.map((r) => {
            const isCurrent = route === r.id;
            const showAlertDot = r.id === "enterprise" && alertNoteCount > 0;
            return (
              <button
                key={r.id}
                type="button"
                title={r.hint}
                aria-current={isCurrent ? "page" : undefined}
                onClick={() => navigate(r.id)}
                className={`relative inline-flex h-[31px] items-center gap-1.5 rounded-t-md px-3 text-[12.5px] transition-colors ${
                  isCurrent
                    ? "-mb-px border border-[#E1E3E1] border-b-white bg-white font-semibold text-[#0B57D0]"
                    : "border border-transparent font-medium text-[#444746] hover:bg-[#E4ECF7] hover:text-[#1F1F1F]"
                }`}
              >
                {isCurrent ? (
                  <span className="absolute inset-x-0 top-0 h-[2px] rounded-t-md bg-[#0B57D0]" aria-hidden="true" />
                ) : null}
                <span>{r.label}</span>
                {showAlertDot ? (
                  <span
                    data-testid="tab-notes-alert-badge"
                    title={`${alertNoteCount} 条笔记存在条款换版/移除黄灯提醒`}
                    className="inline-flex h-4 min-w-4 items-center justify-center rounded-full bg-[#F9AB00] px-1 font-mono text-[10px] font-bold text-[#1F1F1F]"
                  >
                    {alertNoteCount}
                  </span>
                ) : null}
              </button>
            );
          })}
        </nav>
      </header>

      <main
        className={
          route === "reader"
            ? "flex min-h-0 flex-1 flex-col bg-[#EDF2FA]"
            : "mx-auto w-full max-w-6xl flex-1 px-3 py-3"
        }
      >
        {route === "ingest" ? <IngestPanel /> : null}
        {route === "reader" ? <ReaderPanel /> : null}
        {route === "enterprise" ? <EnterprisePanel /> : null}
        {route === "backup" ? <BackupPanel /> : null}
      </main>
    </div>
  );
}
