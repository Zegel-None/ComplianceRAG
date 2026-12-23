// Lazily loaded pdf.js runtime. Worker, CMaps and standard fonts are bundled locally (no CDN),
// so the reader works fully offline. CMaps/fonts are copied to `<base>pdfjs/` by vite.config.ts.
import * as pdfjs from "pdfjs-dist";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";

pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;

const assetBase = `${import.meta.env.BASE_URL}pdfjs/`;

/** Returns the loading task; callers await `.promise` and call `.destroy()` on cleanup. */
export function openPdf(data: ArrayBuffer) {
  // pdf.js transfers the buffer to the worker; pass a copy so callers can reuse theirs.
  return pdfjs.getDocument({
    data: new Uint8Array(data.slice(0)),
    cMapUrl: `${assetBase}cmaps/`,
    cMapPacked: true,
    standardFontDataUrl: `${assetBase}standard_fonts/`,
  });
}
