import { useEffect, useRef } from "react";
import type { EnterpriseRecord } from "../api/types";
import { type RouteId, ROUTES, routeFromPathname } from "../app/router";

export const HOST_BRIDGE_CHANNEL = "compliancerag:host-bridge" as const;
const HOST_BRIDGE_VERSION = 1 as const;
const FALLBACK_LOOPBACK_ORIGIN = ["http:", "//127.0.0.1:18765"].join("");

const TRUSTED_HOST_ORIGIN_RE =
  /^(?:https?:\/\/(?:127\.0\.0\.1|localhost|\[::1\])(?::\d+)?|(?:vscode-webview|tauri|app):\/\/[A-Za-z0-9._-]+(?::\d+)?)$/i;

function isTrustedHostOrigin(origin: string): boolean {
  if (!origin) return false;
  if (typeof window !== "undefined" && origin === window.location.origin) return true;
  return TRUSTED_HOST_ORIGIN_RE.test(origin);
}

function isRouteId(val: unknown): val is RouteId {
  return typeof val === "string" && ROUTES.some((r) => r.id === val);
}

export function normalizeWorkbenchTarget(rawUrlOrPath: string): { route: RouteId; search: string } | null {
  const trimmed = rawUrlOrPath.trim();
  if (!trimmed) return null;
  try {
    const base = typeof window !== "undefined" ? window.location.origin : FALLBACK_LOOPBACK_ORIGIN;
    const parsed = new URL(trimmed, base);
    if (!isTrustedHostOrigin(parsed.origin)) return null;
    const params = new URLSearchParams(parsed.search);
    const pathname = parsed.pathname;

    if (pathname === "/reader" || pathname === "/reader/") {
      const legacyUri = params.get("uri");
      if (legacyUri && !params.has("anchor_uri")) {
        params.delete("uri");
        params.set("anchor_uri", legacyUri);
      }
      const q = params.toString();
      return { route: "reader", search: q ? `?${q}` : "" };
    }

    if (pathname === "/" || pathname === "/workbench" || pathname.startsWith("/workbench/")) {
      const q = params.toString();
      return { route: routeFromPathname(pathname), search: q ? `?${q}` : "" };
    }
    return null;
  } catch {
    return null;
  }
}

interface UseHostBridgeOptions {
  route: RouteId;
  search: string;
  navigate: (route: RouteId, search?: string) => void;
  activeEnterprise: EnterpriseRecord | null;
}

export function useHostBridge({ route, search, navigate, activeEnterprise }: UseHostBridgeOptions): void {
  const hostOriginRef = useRef<string | null>(null);

  const postToHost = useRef((payload: Record<string, unknown>) => {
    if (typeof window === "undefined" || !window.parent || window.parent === window) return;
    let targetOrigin = hostOriginRef.current;
    if (!targetOrigin && typeof document !== "undefined" && document.referrer) {
      try {
        const refOrigin = new URL(document.referrer).origin;
        if (isTrustedHostOrigin(refOrigin)) {
          targetOrigin = refOrigin;
          hostOriginRef.current = refOrigin;
        }
      } catch {
        // Ignore malformed referrer
      }
    }
    window.parent.postMessage(
      { channel: HOST_BRIDGE_CHANNEL, v: HOST_BRIDGE_VERSION, ...payload },
      targetOrigin ?? "*",
    );
  });

  useEffect(() => {
    const onMessage = (event: MessageEvent<unknown>) => {
      if (!isTrustedHostOrigin(event.origin)) return;
      if (!event.data || typeof event.data !== "object") return;
      const msg = event.data as Record<string, unknown>;
      if (msg.channel !== HOST_BRIDGE_CHANNEL || msg.v !== HOST_BRIDGE_VERSION) return;

      hostOriginRef.current = event.origin;
      const msgType = msg.type;

      if (msgType === "NAVIGATE") {
        let resolved: { route: RouteId; search: string } | null = null;
        if (typeof msg.url === "string" && msg.url.trim()) {
          resolved = normalizeWorkbenchTarget(msg.url);
        } else if (isRouteId(msg.route)) {
          const rawSearch = typeof msg.search === "string" ? msg.search.trim() : "";
          const normalizedSearch = rawSearch ? (rawSearch.startsWith("?") ? rawSearch : `?${rawSearch}`) : "";
          resolved = { route: msg.route, search: normalizedSearch };
        }
        if (resolved) {
          navigate(resolved.route, resolved.search);
          postToHost.current({ type: "NAVIGATE_ACK", route: resolved.route, search: resolved.search });
        }
        return;
      }

      if (msgType === "HOST_CONTEXT" || msgType === "PING") {
        if (typeof document !== "undefined") {
          if (typeof msg.hostId === "string" && msg.hostId.trim()) {
            document.documentElement.dataset.hostId = msg.hostId.trim();
          }
          if (msg.theme === "light" || msg.theme === "dark") {
            document.documentElement.dataset.hostTheme = msg.theme;
          }
        }
        postToHost.current({
          type: msgType === "PING" ? "PONG" : "READY",
          origin: window.location.origin,
        });
      }
    };

    window.addEventListener("message", onMessage);
    postToHost.current({
      type: "READY",
      origin: window.location.origin,
    });
    return () => window.removeEventListener("message", onMessage);
  }, [navigate]);

  useEffect(() => {
    postToHost.current({ type: "ROUTE_CHANGED", route, search });
  }, [route, search]);

  useEffect(() => {
    postToHost.current({
      type: "ENTERPRISE_CHANGED",
      enterpriseId: activeEnterprise?.enterprise_id ?? null,
      enterpriseName: activeEnterprise?.enterprise_name ?? null,
      regionCode: activeEnterprise?.region_code ?? null,
    });
  }, [activeEnterprise?.enterprise_id, activeEnterprise?.enterprise_name, activeEnterprise?.region_code]);
}
