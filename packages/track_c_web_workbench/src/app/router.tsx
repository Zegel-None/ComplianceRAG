import { createContext, type ReactNode, useCallback, useContext, useMemo, useSyncExternalStore } from "react";

export type RouteId = "ingest" | "reader" | "enterprise" | "backup";

export const ROUTES: ReadonlyArray<{ id: RouteId; path: string; label: string; hint: string }> = [
  { id: "ingest", path: "", label: "① 入库与质检", hint: "批量入库 / OCR 抽检 / 文档管理" },
  { id: "reader", path: "reader", label: "② 原件阅读与热修", hint: "深链定位 / 双模热修" },
  { id: "enterprise", path: "enterprise", label: "③ 企业档案与笔记", hint: "企业切换 / 双层笔记" },
  { id: "backup", path: "backup", label: "④ 备份与沙盒", hint: "分包导出 / 沙盒清理" },
];

const BASE = "/workbench";

export function routeFromPathname(pathname: string): RouteId {
  let p = pathname;
  if (p.startsWith(BASE)) p = p.slice(BASE.length);
  p = p.replace(/^\/+|\/+$/g, "");
  const hit = ROUTES.find((r) => r.path === p);
  return hit ? hit.id : "ingest";
}

function subscribe(cb: () => void): () => void {
  window.addEventListener("popstate", cb);
  return () => window.removeEventListener("popstate", cb);
}

const getHref = () => window.location.pathname + window.location.search;

interface RouterValue {
  route: RouteId;
  search: string;
  navigate: (route: RouteId, search?: string) => void;
}

const RouterContext = createContext<RouterValue | null>(null);

export function RouterProvider({ children }: { children: ReactNode }) {
  const href = useSyncExternalStore(subscribe, getHref, getHref);
  const navigate = useCallback((route: RouteId, search = "") => {
    const def = ROUTES.find((r) => r.id === route);
    const path = `${BASE}/${def?.path ?? ""}`;
    window.history.pushState(null, "", `${path}${search}`);
    window.dispatchEvent(new PopStateEvent("popstate"));
  }, []);
  const value = useMemo<RouterValue>(() => {
    const q = href.indexOf("?");
    const pathname = q >= 0 ? href.slice(0, q) : href;
    const search = q >= 0 ? href.slice(q) : "";
    return { route: routeFromPathname(pathname), search, navigate };
  }, [href, navigate]);
  return <RouterContext.Provider value={value}>{children}</RouterContext.Provider>;
}

export function useRouter(): RouterValue {
  const v = useContext(RouterContext);
  if (!v) throw new Error("useRouter must be used within RouterProvider");
  return v;
}
