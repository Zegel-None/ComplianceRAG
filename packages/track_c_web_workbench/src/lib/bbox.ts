import type { Bbox, CoordOrigin } from "./deeplink";

export interface OverlayRect {
  left: number;
  top: number;
  width: number;
  height: number;
}

/**
 * Convert a bbox into CSS percentage rect (0..100) relative to the rendered page.
 * Normalized bboxes (all values within 0..1) are used directly; otherwise values are treated as
 * PDF user-space points relative to the page size at scale 1.
 */
export function bboxToOverlay(
  bbox: Bbox,
  origin: CoordOrigin,
  pageSize?: { width: number; height: number },
): OverlayRect | null {
  const normalized = bbox.every((v) => v >= 0 && v <= 1);
  let [x0, y0, x1, y1] = bbox;
  if (!normalized) {
    if (!pageSize || pageSize.width <= 0 || pageSize.height <= 0) return null;
    x0 /= pageSize.width;
    x1 /= pageSize.width;
    y0 /= pageSize.height;
    y1 /= pageSize.height;
  }
  if (origin === "BOTTOMLEFT") {
    const t = 1 - y1;
    const b = 1 - y0;
    y0 = t;
    y1 = b;
  }
  const clamp = (v: number) => Math.min(1, Math.max(0, v));
  x0 = clamp(x0);
  x1 = clamp(x1);
  y0 = clamp(y0);
  y1 = clamp(y1);
  if (x1 <= x0 || y1 <= y0) return null;
  return { left: x0 * 100, top: y0 * 100, width: (x1 - x0) * 100, height: (y1 - y0) * 100 };
}

/**
 * Convert drag start/end pixel coordinates within a rendered PDF stage into a TOPLEFT normalized
 * `[x0, y0, x1, y1]` bbox (values in 0..1, rounded to 4 decimal places).
 */
export function normalizeDragRect(
  startX: number,
  startY: number,
  endX: number,
  endY: number,
  containerWidth: number,
  containerHeight: number,
): Bbox | null {
  if (containerWidth <= 0 || containerHeight <= 0) return null;
  const clamp = (v: number) => Math.min(1, Math.max(0, v));
  const round4 = (v: number) => Number(v.toFixed(4));
  const x0 = round4(clamp(Math.min(startX, endX) / containerWidth));
  const y0 = round4(clamp(Math.min(startY, endY) / containerHeight));
  const x1 = round4(clamp(Math.max(startX, endX) / containerWidth));
  const y1 = round4(clamp(Math.max(startY, endY) / containerHeight));
  if (x1 <= x0 || y1 <= y0) return null;
  return [x0, y0, x1, y1];
}
