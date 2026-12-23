/** Cross-host deep link parsing for the reader panel (/workbench/reader?...). */

export type Bbox = [number, number, number, number];
export type CoordOrigin = "TOPLEFT" | "BOTTOMLEFT";

export interface ReaderDeepLink {
  clauseId?: string;
  anchorUri?: string;
  docId?: string;
  page?: number;
  bbox?: Bbox;
  highlight?: string;
}

export interface AnchorLocator {
  locatorType: string;
  page?: number;
  bbox?: Bbox;
  rot?: number;
}

export function parseBbox(raw: unknown): Bbox | undefined {
  let arr: unknown = raw;
  if (typeof raw === "string") {
    const s = raw.trim();
    if (!s) return undefined;
    if (s.startsWith("[")) {
      try {
        arr = JSON.parse(s);
      } catch {
        return undefined;
      }
    } else {
      arr = s.split(/[,\s]+/).filter(Boolean).map(Number);
    }
  }
  if (!Array.isArray(arr) || arr.length !== 4) return undefined;
  const nums = arr.map((v) => (typeof v === "number" ? v : Number(v)));
  if (!nums.every((n) => Number.isFinite(n))) return undefined;
  const [x0, y0, x1, y1] = nums as Bbox;
  if (x1 <= x0 || y1 <= y0) return undefined;
  return [x0, y0, x1, y1];
}

function parsePage(raw: unknown): number | undefined {
  const n = typeof raw === "number" ? raw : typeof raw === "string" && raw.trim() ? Number(raw) : Number.NaN;
  return Number.isInteger(n) && n >= 1 ? n : undefined;
}

/**
 * omega anchor URIs carry an optional locator after the fragment, e.g.
 * `omega://L2/GB500162014@2018#3.4.1?loc=pdf_bbox:{"bbox":[0.1,0.2,0.88,0.35],"page":41,"rot":0}`
 */
export function parseAnchorUriLocator(anchorUri: string | null | undefined): AnchorLocator | null {
  if (!anchorUri) return null;
  const idx = anchorUri.indexOf("loc=");
  if (idx < 0) return null;
  let rest = anchorUri.slice(idx + 4);
  if (/%[0-9A-Fa-f]{2}/.test(rest)) {
    try {
      rest = decodeURIComponent(rest);
    } catch {
      /* keep raw */
    }
  }
  const colon = rest.indexOf(":");
  if (colon < 0) return null;
  const locatorType = rest.slice(0, colon);
  const json = rest.slice(colon + 1);
  try {
    const obj = JSON.parse(json) as Record<string, unknown>;
    const out: AnchorLocator = { locatorType };
    const page = parsePage(obj.page);
    if (page) out.page = page;
    const bbox = parseBbox(obj.bbox);
    if (bbox) out.bbox = bbox;
    if (typeof obj.rot === "number") out.rot = obj.rot;
    return out;
  } catch {
    return { locatorType };
  }
}

export function parseReaderDeepLink(search: string): ReaderDeepLink {
  const p = new URLSearchParams(search.startsWith("?") ? search.slice(1) : search);
  const out: ReaderDeepLink = {};
  const clauseId = p.get("clause_id")?.trim();
  if (clauseId) out.clauseId = clauseId;
  const anchorUri = p.get("anchor_uri")?.trim();
  if (anchorUri) out.anchorUri = anchorUri;
  const docId = p.get("doc_id")?.trim();
  if (docId) out.docId = docId;
  const page = parsePage(p.get("page"));
  if (page) out.page = page;
  const bbox = parseBbox(p.get("bbox"));
  if (bbox) out.bbox = bbox;
  const highlight = p.get("highlight")?.trim();
  if (highlight) out.highlight = highlight;
  return out;
}

export function hasReaderTarget(link: ReaderDeepLink): boolean {
  return Boolean(link.clauseId || link.anchorUri || link.docId);
}

export function buildReaderSearch(link: ReaderDeepLink): string {
  const p = new URLSearchParams();
  if (link.clauseId) p.set("clause_id", link.clauseId);
  if (link.anchorUri) p.set("anchor_uri", link.anchorUri);
  if (link.docId) p.set("doc_id", link.docId);
  if (link.page) p.set("page", String(link.page));
  if (link.bbox) p.set("bbox", link.bbox.join(","));
  if (link.highlight) p.set("highlight", link.highlight);
  const s = p.toString();
  return s ? `?${s}` : "";
}

/** Interpret free-form user input (full deep link URL, omega:// URI, or bare clause_id). */
export function deepLinkFromInput(input: string): ReaderDeepLink {
  const s = input.trim();
  if (!s) return {};
  if (/^https?:\/\//i.test(s)) {
    try {
      return parseReaderDeepLink(new URL(s).search);
    } catch {
      return {};
    }
  }
  if (s.startsWith("omega://")) return { anchorUri: s };
  if (s.startsWith("?") || s.includes("clause_id=") || s.includes("anchor_uri=") || s.includes("doc_id=")) {
    return parseReaderDeepLink(s.includes("?") ? s.slice(s.indexOf("?")) : s);
  }
  return { clauseId: s };
}

export interface ResolvedTarget {
  docId?: string;
  page: number;
  bbox?: Bbox;
  origin: CoordOrigin;
}

/** Priority: explicit deep-link params > clause.locator > anchor_uri `loc=` payload > page 1. */
export function resolveReaderTarget(
  link: ReaderDeepLink,
  clause?: { doc_id?: string; anchor_uri?: string; locator?: Record<string, unknown> } | null,
): ResolvedTarget {
  const locator = clause?.locator ?? {};
  const anchorLoc = parseAnchorUriLocator(clause?.anchor_uri ?? link.anchorUri);
  const origin: CoordOrigin = locator.coord_origin === "BOTTOMLEFT" ? "BOTTOMLEFT" : "TOPLEFT";
  const target: ResolvedTarget = {
    page: link.page ?? parsePage(locator.page) ?? anchorLoc?.page ?? 1,
    origin,
  };
  const docId = clause?.doc_id ?? link.docId;
  if (docId) target.docId = docId;
  const bbox = link.bbox ?? parseBbox(locator.bbox) ?? anchorLoc?.bbox;
  if (bbox) target.bbox = bbox;
  return target;
}
