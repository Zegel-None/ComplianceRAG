import { ApiError } from "../api/client";
import type { ReaderLookupResponse } from "../api/types";

export type BookmarkAlertKind = "OK" | "SOURCE_REMOVED" | "SUPERSEDED" | "NOT_FOUND" | "ERROR";

export interface BookmarkAlert {
  uri: string;
  kind: BookmarkAlertKind;
  message: string;
}

/**
 * Derive the "小黄灯" revision/removal reminders for note bookmarks purely from the reader lookup
 * contract (GET /api/v1/reader/clause). No server-side alert field exists yet (see CONTRACT_RFC.md).
 */
export async function computeBookmarkAlerts(
  uris: string[],
  lookup: (key: { anchor_uri?: string; clause_id?: string }) => Promise<ReaderLookupResponse>,
): Promise<BookmarkAlert[]> {
  const unique = [...new Set(uris.map((u) => u.trim()).filter(Boolean))];
  return Promise.all(
    unique.map(async (uri): Promise<BookmarkAlert> => {
      const key = uri.startsWith("omega://") ? { anchor_uri: uri } : { clause_id: uri };
      try {
        const res = await lookup(key);
        if (res.status === "SOURCE_REMOVED_BY_USER") {
          return { uri, kind: "SOURCE_REMOVED", message: res.friendly_message || "该源文档已由用户移除。" };
        }
        const c = res.clause;
        if (c && (c.validity_status === "SUPERSEDED" || c.replaced_by_anchor_uri)) {
          const note = c.status_note ? `（${c.status_note}）` : "";
          return { uri, kind: "SUPERSEDED", message: `关联条款已换版/失效${note}，请复核笔记。` };
        }
        return { uri, kind: "OK", message: "条款有效" };
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) {
          return { uri, kind: "NOT_FOUND", message: "条款已不存在于知识库，请复核。" };
        }
        return { uri, kind: "ERROR", message: e instanceof Error ? e.message : String(e) };
      }
    }),
  );
}

export function needsAttention(kind: BookmarkAlertKind): boolean {
  return kind === "SOURCE_REMOVED" || kind === "SUPERSEDED" || kind === "NOT_FOUND";
}
