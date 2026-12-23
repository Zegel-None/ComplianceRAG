import { describe, expect, it } from "vitest";
import { bboxToOverlay } from "./bbox";
import {
  buildReaderSearch,
  deepLinkFromInput,
  hasReaderTarget,
  parseAnchorUriLocator,
  parseBbox,
  parseReaderDeepLink,
  resolveReaderTarget,
} from "./deeplink";

const URI = 'omega://L2/GB500162014@2018#3.4.1?loc=pdf_bbox:{"bbox":[0.1,0.2,0.88,0.35],"page":41,"rot":0}';

describe("deep link parsing", () => {
  it("parses the full cross-host parameter set", () => {
    const link = parseReaderDeepLink("?doc_id=doc_gb50016_2014&page=41&bbox=0.1,0.2,0.88,0.35&clause_id=doc_gb50016_2014%3A%3Acl_3_4_1");
    expect(link).toEqual({
      docId: "doc_gb50016_2014",
      page: 41,
      bbox: [0.1, 0.2, 0.88, 0.35],
      clauseId: "doc_gb50016_2014::cl_3_4_1",
    });
  });

  it("decodes an encoded omega anchor_uri param and extracts its locator", () => {
    const link = parseReaderDeepLink(`anchor_uri=${encodeURIComponent(URI)}`);
    expect(link.anchorUri).toBe(URI);
    expect(parseAnchorUriLocator(link.anchorUri)).toEqual({ locatorType: "pdf_bbox", page: 41, bbox: [0.1, 0.2, 0.88, 0.35], rot: 0 });
  });

  it("parses the reader_deeplink_url emitted by the contract", () => {
    const link = deepLinkFromInput("http://127.0.0.1:18765/workbench/reader?clause_id=doc_gb50016_2014%3A%3Acl_3_4_1");
    expect(link).toEqual({ clauseId: "doc_gb50016_2014::cl_3_4_1" });
  });

  it("accepts bbox as JSON array and rejects malformed values", () => {
    expect(parseBbox("[0,0.5,1,0.9]")).toEqual([0, 0.5, 1, 0.9]);
    expect(parseBbox("0.1,0.2,0.3")).toBeUndefined();
    expect(parseBbox("a,b,c,d")).toBeUndefined();
    expect(parseBbox("0.5,0.5,0.1,0.9")).toBeUndefined();
    expect(parseReaderDeepLink("?page=0&bbox=x").page).toBeUndefined();
    expect(parseReaderDeepLink("?page=-3").page).toBeUndefined();
  });

  it("handles anchor URIs without or with broken locator", () => {
    expect(parseAnchorUriLocator("omega://L2/GB1#1")).toBeNull();
    expect(parseAnchorUriLocator("omega://L2/GB1#1?loc=pdf_bbox:{broken")).toEqual({ locatorType: "pdf_bbox" });
    const encoded = `omega://L2/X#1?loc=${encodeURIComponent('pdf_bbox:{"page":3,"bbox":[0,0,0.5,0.5]}')}`;
    expect(parseAnchorUriLocator(encoded)?.page).toBe(3);
  });

  it("interprets free-form input", () => {
    expect(deepLinkFromInput(URI)).toEqual({ anchorUri: URI });
    expect(deepLinkFromInput("doc::cl_1")).toEqual({ clauseId: "doc::cl_1" });
    expect(deepLinkFromInput("?doc_id=d&page=2")).toEqual({ docId: "d", page: 2 });
    expect(hasReaderTarget(deepLinkFromInput("  "))).toBe(false);
  });

  it("round-trips through buildReaderSearch", () => {
    const link = { clauseId: "a::b", page: 3, bbox: [0.1, 0.2, 0.3, 0.4] as [number, number, number, number], highlight: "50m" };
    expect(parseReaderDeepLink(buildReaderSearch(link))).toEqual(link);
    expect(buildReaderSearch({})).toBe("");
  });
});

describe("reader target resolution", () => {
  const clause = {
    doc_id: "doc_gb50016_2014",
    anchor_uri: URI,
    locator: { page: 41, bbox: [0.1, 0.2, 0.88, 0.35], coord_origin: "TOPLEFT" },
  };

  it("prefers explicit deep-link page/bbox over the clause locator", () => {
    const t = resolveReaderTarget({ page: 7, bbox: [0, 0, 0.5, 0.5] }, clause);
    expect(t).toEqual({ docId: "doc_gb50016_2014", page: 7, bbox: [0, 0, 0.5, 0.5], origin: "TOPLEFT" });
  });

  it("falls back to clause.locator, then anchor loc, then page 1", () => {
    expect(resolveReaderTarget({}, clause).page).toBe(41);
    expect(resolveReaderTarget({}, { ...clause, locator: {} }).bbox).toEqual([0.1, 0.2, 0.88, 0.35]);
    expect(resolveReaderTarget({ docId: "d" }, null)).toEqual({ docId: "d", page: 1, origin: "TOPLEFT" });
  });

  it("honours BOTTOMLEFT coord_origin", () => {
    expect(resolveReaderTarget({}, { ...clause, locator: { ...clause.locator, coord_origin: "BOTTOMLEFT" } }).origin).toBe("BOTTOMLEFT");
  });
});

describe("bbox overlay", () => {
  it("maps normalized TOPLEFT bbox to percentages", () => {
    const r = bboxToOverlay([0.1, 0.2, 0.88, 0.35], "TOPLEFT");
    expect(r?.left).toBeCloseTo(10);
    expect(r?.top).toBeCloseTo(20);
    expect(r?.width).toBeCloseTo(78);
    expect(r?.height).toBeCloseTo(15);
  });

  it("flips BOTTOMLEFT and scales absolute PDF points", () => {
    const r = bboxToOverlay([0, 0, 306, 396], "BOTTOMLEFT", { width: 612, height: 792 });
    expect(r).toEqual({ left: 0, top: 50, width: 50, height: 50 });
    expect(bboxToOverlay([0, 0, 306, 396], "TOPLEFT")).toBeNull();
  });
});
