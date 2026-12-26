import { useEffect, useState } from "react";
import { useApi } from "../../app/providers";
import { Button } from "../../components/ui";
import { blobToManagedUrl, extractArtifactIdFromUrl } from "../../lib/blobUrl";
import { type Bbox, parseBbox } from "../../lib/deeplink";

interface NormalizedFigure {
  key: string;
  caption: string;
  artifactId: string | null;
  pageNo?: number;
  bbox?: Bbox;
}

function parsePositiveInt(raw: unknown): number | undefined {
  const n = typeof raw === "number" ? raw : typeof raw === "string" && raw.trim() ? Number(raw) : Number.NaN;
  return Number.isInteger(n) && n >= 1 ? n : undefined;
}

function normalizeFigureAssets(assets: Array<Record<string, unknown>>): NormalizedFigure[] {
  return assets.map((raw, idx) => {
    const directArtifactId =
      typeof raw.artifact_id === "string" && raw.artifact_id.trim() ? raw.artifact_id.trim() : null;
    const urlArtifactId =
      typeof raw.artifact_url === "string" ? extractArtifactIdFromUrl(raw.artifact_url) : null;
    const artifactId = directArtifactId ?? urlArtifactId;
    const caption = String(raw.caption ?? raw.title ?? raw.figure_id ?? raw.artifact_id ?? `附图 ${idx + 1}`);
    const pageNo = parsePositiveInt(raw.page_no ?? raw.page);
    const bbox = parseBbox(raw.bbox);
    const key = String(raw.artifact_id ?? raw.figure_id ?? raw.rel_path ?? `fig-${idx}`);
    return { key, caption, artifactId, pageNo, bbox };
  });
}

function FigureCard({
  figure,
  onOpenLightbox,
  onLocateFigure,
}: {
  figure: NormalizedFigure;
  onOpenLightbox: (fig: NormalizedFigure, src: string) => void;
  onLocateFigure: (pageNo: number, bbox?: Bbox) => void;
}) {
  const api = useApi();
  const [src, setSrc] = useState<string | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);

  useEffect(() => {
    if (!figure.artifactId) {
      setSrc(null);
      setLoadFailed(false);
      return;
    }
    let cancelled = false;
    let revoke: (() => void) | undefined;
    setSrc(null);
    setLoadFailed(false);
    (async () => {
      try {
        const blob = await api.fetchReaderArtifact(figure.artifactId as string);
        const managed = await blobToManagedUrl(blob);
        if (!managed) {
          if (!cancelled) setLoadFailed(true);
          return;
        }
        if (cancelled) {
          managed.revoke();
          return;
        }
        revoke = managed.revoke;
        setSrc(managed.url);
      } catch {
        if (!cancelled) setLoadFailed(true);
      }
    })();
    return () => {
      cancelled = true;
      revoke?.();
    };
  }, [api, figure.artifactId]);

  return (
    <div
      className="flex flex-col justify-between gap-1.5 rounded-md border border-[#E1E3E1] bg-[#F8FAFD] p-2"
      data-testid={`figure-card-${figure.key}`}
    >
      <div>
        {src ? (
          <button
            type="button"
            className="group relative block w-full overflow-hidden rounded border border-[#E1E3E1] bg-white focus:outline-none focus:ring-2 focus:ring-[#0B57D0]/30"
            onClick={() => onOpenLightbox(figure, src)}
            aria-label={`查看大图 ${figure.caption}`}
          >
            <img
              src={src}
              alt={figure.caption}
              className="h-28 w-full object-contain transition group-hover:scale-[1.02]"
              onError={() => {
                setSrc(null);
                setLoadFailed(true);
              }}
            />
          </button>
        ) : (
          <div className="flex h-20 items-center justify-center rounded border border-dashed border-[#C4C7C5] bg-white px-2 text-center text-[11px] text-[#747775]">
            {figure.artifactId && !loadFailed ? "正在加载附图缩略图…" : "未提供独立附图切片，可在原件页高亮查看"}
          </div>
        )}
        <div className="mt-1 text-[11.5px] font-medium text-[#1F1F1F]">{figure.caption}</div>
        {figure.pageNo ? <div className="font-mono text-[10.5px] text-[#747775] tabular-nums">第 {figure.pageNo} 页</div> : null}
      </div>
      <div className="flex flex-wrap gap-1">
        {src ? (
          <Button variant="ghost" className="px-2 py-1 text-xs" onClick={() => onOpenLightbox(figure, src)}>
            灯箱放大
          </Button>
        ) : null}
        {figure.pageNo ? (
          <Button
            variant="secondary"
            className="px-2 py-1 text-xs"
            onClick={() => onLocateFigure(figure.pageNo as number, figure.bbox)}
          >
            跳至第 {figure.pageNo} 页{figure.bbox ? "高亮" : ""}
          </Button>
        ) : null}
      </div>
    </div>
  );
}

export function FigureGallery({
  assets,
  onLocateFigure,
}: {
  assets: Array<Record<string, unknown>>;
  onLocateFigure: (pageNo: number, bbox?: Bbox) => void;
}) {
  const figures = normalizeFigureAssets(assets);
  const [lightbox, setLightbox] = useState<{ figure: NormalizedFigure; src: string } | null>(null);
  const [zoom, setZoom] = useState(1);

  useEffect(() => {
    if (!lightbox) return;
    const onKeyDown = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") setLightbox(null);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [lightbox]);

  if (figures.length === 0) return null;

  const openLightbox = (figure: NormalizedFigure, src: string) => {
    setZoom(1);
    setLightbox({ figure, src });
  };

  return (
    <div className="space-y-1.5 border-t border-[#E1E3E1] pt-2 text-[12px]" data-testid="figure-gallery">
      <div className="text-[11px] font-semibold text-[#444746]">关联工程附图（{figures.length}）</div>
      <div className="grid grid-cols-1 gap-1.5">
        {figures.map((fig) => (
          <FigureCard
            key={fig.key}
            figure={fig}
            onOpenLightbox={openLightbox}
            onLocateFigure={onLocateFigure}
          />
        ))}
      </div>
      {lightbox ? (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="附图高清灯箱"
          data-testid="figure-lightbox"
          className="fixed inset-0 z-40 flex flex-col bg-slate-950/80 p-4"
        >
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-lg bg-white px-4 py-2 text-sm shadow">
            <div className="font-semibold text-slate-900">
              {lightbox.figure.caption}
              {lightbox.figure.pageNo ? <span className="ml-2 font-normal text-slate-500">第 {lightbox.figure.pageNo} 页</span> : null}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Button onClick={() => setZoom((z) => Math.max(0.5, Number((z - 0.25).toFixed(2))))} aria-label="缩小附图">
                缩小 -
              </Button>
              <span className="min-w-12 text-center font-mono text-xs" data-testid="lightbox-zoom">
                {Math.round(zoom * 100)}%
              </span>
              <Button onClick={() => setZoom((z) => Math.min(3, Number((z + 0.25).toFixed(2))))} aria-label="放大附图">
                放大 +
              </Button>
              <Button variant="ghost" onClick={() => setZoom(1)}>
                100%
              </Button>
              {lightbox.figure.pageNo ? (
                <Button
                  variant="secondary"
                  onClick={() => {
                    onLocateFigure(lightbox.figure.pageNo as number, lightbox.figure.bbox);
                    setLightbox(null);
                  }}
                >
                  跳至原件第 {lightbox.figure.pageNo} 页
                </Button>
              ) : null}
              <Button variant="primary" onClick={() => setLightbox(null)}>
                关闭灯箱
              </Button>
            </div>
          </div>
          <div className="flex flex-1 items-start justify-center overflow-auto rounded-lg bg-slate-900/60 p-4">
            <img
              src={lightbox.src}
              alt={lightbox.figure.caption}
              style={{ width: `${Math.round(zoom * 100)}%`, maxWidth: "none" }}
              className="rounded bg-white shadow-xl"
            />
          </div>
        </div>
      ) : null}
    </div>
  );
}
