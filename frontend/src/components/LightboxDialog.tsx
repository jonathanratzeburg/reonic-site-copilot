import { useEffect, useState } from "react";
import { ChevronLeft, ChevronRight, Eye, EyeOff, X } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogTitle,
} from "@/components/ui/dialog";
import { api } from "@/lib/api";
import { t } from "@/lib/i18n";
import type { LangCode, PhotoMeta } from "@/lib/types";
import { cn } from "@/lib/utils";

interface LightboxDialogProps {
  open: boolean;
  src: string;
  photoName: string;
  visitId: string;
  photos: PhotoMeta[];
  lang: LangCode;
  tr: (text: string) => string;
  onClose: () => void;
  onSelectPhoto: (src: string, name: string) => void;
}

export function LightboxDialog({
  open,
  src,
  photoName,
  visitId,
  photos,
  lang,
  tr,
  onClose,
  onSelectPhoto,
}: LightboxDialogProps) {
  const [hideBoxes, setHideBoxes] = useState(false);

  useEffect(() => {
    setHideBoxes(false);
  }, [src, photoName, open]);

  const currentIdx = photoName
    ? photos.findIndex((p) => p.name === photoName)
    : -1;
  const photo = currentIdx >= 0 ? photos[currentIdx] : null;
  const boxes = photo?.boxes || [];
  const specs = photo?.specs || [];

  // Sort ascending by severity so red high-risk boxes render on top; stagger overlapping top-left tags downward
  const lvlRank: Record<string, number> = { info: 0, low: 1, medium: 2, high: 3 };
  const sortedBoxes = [...boxes].sort(
    (a, b) => (lvlRank[a.level] ?? 0) - (lvlRank[b.level] ?? 0)
  );
  const placedTags: Array<{ y1: number; x1: number }> = [];
  const tagOffsets = new Array<number>(sortedBoxes.length).fill(0);
  for (let i = sortedBoxes.length - 1; i >= 0; i--) {
    const [y1, x1] = sortedBoxes[i].box || [0, 0];
    const overlaps = placedTags.filter(
      (p) => Math.abs(p.y1 - y1) < 60 && Math.abs(p.x1 - x1) < 160
    ).length;
    tagOffsets[i] = overlaps;
    placedTags.push({ y1, x1 });
  }

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "ArrowLeft" && currentIdx > 0) {
        const prev = photos[currentIdx - 1];
        onSelectPhoto(api.photoUrl(visitId, prev.name), prev.name);
      }
      if (e.key === "ArrowRight" && currentIdx >= 0 && currentIdx < photos.length - 1) {
        const nxt = photos[currentIdx + 1];
        onSelectPhoto(api.photoUrl(visitId, nxt.name), nxt.name);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, currentIdx, photos, visitId, onSelectPhoto]);

  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent
        id="lightbox"
        showCloseButton={false}
        className={cn(
          "lightbox fixed top-0 left-0 z-[70] flex h-[100dvh] w-[100vw] max-w-none sm:max-w-none translate-x-0 translate-y-0 flex-col items-center justify-center border-0 bg-neutral-950/88 p-4 shadow-none backdrop-blur-sm",
          open && "open"
        )}
        onClick={(e) => {
          if (e.target === e.currentTarget) onClose();
        }}
      >
        <DialogTitle className="sr-only">Photo preview</DialogTitle>

        <button
          id="lightboxClose"
          type="button"
          aria-label="Close preview"
          onClick={onClose}
          className="fixed top-4 right-4 z-[72] grid h-9 w-9 cursor-pointer place-items-center rounded-full border border-white/20 bg-white/15 text-white transition-colors hover:bg-white/25"
        >
          <X className="h-[18px] w-[18px]" />
        </button>

        {currentIdx > 0 && (
          <button
            type="button"
            aria-label="Previous photo"
            onClick={() => {
              const prev = photos[currentIdx - 1];
              onSelectPhoto(api.photoUrl(visitId, prev.name), prev.name);
            }}
            className="fixed left-4 top-1/2 z-[72] grid h-10 w-10 -translate-y-1/2 cursor-pointer place-items-center rounded-full border border-white/20 bg-white/15 text-white transition-colors hover:bg-white/25"
          >
            <ChevronLeft className="h-5 w-5" />
          </button>
        )}

        {currentIdx >= 0 && currentIdx < photos.length - 1 && (
          <button
            type="button"
            aria-label="Next photo"
            onClick={() => {
              const nxt = photos[currentIdx + 1];
              onSelectPhoto(api.photoUrl(visitId, nxt.name), nxt.name);
            }}
            className="fixed right-4 top-1/2 z-[72] grid h-10 w-10 -translate-y-1/2 cursor-pointer place-items-center rounded-full border border-white/20 bg-white/15 text-white transition-colors hover:bg-white/25"
          >
            <ChevronRight className="h-5 w-5" />
          </button>
        )}

        <div className="flex max-h-[90dvh] max-w-[92vw] flex-col items-center gap-2.5">
          <div
            id="lightStage"
            className="relative inline-block max-h-[74dvh] max-w-[92vw] leading-none"
          >
            <img
              id="lightImg"
              src={src}
              alt="Site photo preview"
              className="block max-h-[74dvh] max-w-[92vw] rounded-xl border border-white/15 shadow-lg"
            />
            <div
              id="lightBoxes"
              className={cn(
                "pointer-events-none absolute inset-0 overflow-hidden rounded-xl",
                hideBoxes && "hidden-boxes hidden"
              )}
            >
              {sortedBoxes.map((b, i) => {
                const [y1, x1, y2, x2] = b.box || [0, 0, 0, 0];
                const lvl = ["high", "medium", "low", "info"].includes(b.level)
                  ? b.level
                  : "info";
                const tagOffset = tagOffsets[i] || 0;
                return (
                  <div
                    key={i}
                    style={{
                      top: `${(Number(y1) / 10).toFixed(1)}%`,
                      left: `${(Number(x1) / 10).toFixed(1)}%`,
                      height: `${(Math.max(15, Number(y2) - Number(y1)) / 10).toFixed(1)}%`,
                      width: `${(Math.max(15, Number(x2) - Number(x1)) / 10).toFixed(1)}%`,
                    }}
                    className={cn(
                      "lb-box absolute rounded-md border-2 shadow-[0_0_0_1px_rgba(0,0,0,0.35)]",
                      lvl === "high"
                        ? "high z-[3] border-[#ef4444] bg-[#ef4444]/16"
                        : lvl === "medium"
                          ? "medium z-[2] border-[#f59e0b] bg-[#f59e0b]/16"
                          : "info z-[1] border-[#22c55e] bg-[#22c55e]/12"
                    )}
                  >
                    <span
                      style={tagOffset > 0 ? { top: `${tagOffset * 22}px` } : undefined}
                      className={cn(
                        "lb-box-tag absolute -top-[1px] -left-[1px] max-w-[240px] truncate rounded-tl-[4px] rounded-br-[6px] px-1.5 py-0.5 text-[11px] font-medium leading-[1.3] text-white",
                        lvl === "high"
                          ? "bg-[#dc2626]"
                          : lvl === "medium"
                            ? "bg-[#d97706]"
                            : "bg-neutral-950/86"
                      )}
                    >
                      {tr(b.label)}
                    </span>
                  </div>
                );
              })}
            </div>
          </div>

          {photo && (photo.caption || boxes.length > 0 || specs.length > 0) && (
            <div
              id="lightMeta"
              className="flex w-[min(760px,92vw)] flex-col gap-2 rounded-lg border border-white/15 bg-neutral-950/90 px-3.5 py-2.5 text-[12.5px] text-neutral-50"
            >
              <div className="flex items-center justify-between gap-2.5">
                <span className="font-medium text-neutral-200">
                  {photo.caption ? tr(photo.caption) : photo.name}
                </span>
                {boxes.length > 0 && (
                  <button
                    id="btnToggleBoxes"
                    type="button"
                    onClick={() => setHideBoxes((v) => !v)}
                    className="inline-flex h-[26px] shrink-0 cursor-pointer items-center gap-1.5 rounded-full border border-white/25 bg-white/10 px-2.5 text-[11.5px] font-medium text-white transition-colors hover:bg-white/20"
                  >
                    {hideBoxes ? (
                      <Eye className="h-3 w-3" />
                    ) : (
                      <EyeOff className="h-3 w-3" />
                    )}
                    <span>{hideBoxes ? t(lang, "showBoxes") : t(lang, "hideBoxes")}</span>
                  </button>
                )}
              </div>

              {(specs.length > 0 || boxes.length > 0) && (
                <div className="flex flex-wrap gap-1.5">
                  {specs.map((sp, i) => (
                    <span
                      key={`sp-${i}`}
                      className="inline-flex items-center gap-1 rounded-full border border-white/15 bg-white/10 px-2 py-0.5 text-[11.5px] text-neutral-100"
                    >
                      <b className="font-medium text-neutral-400">{sp.label}:</b>{" "}
                      {sp.value}
                    </span>
                  ))}
                  {boxes.map((b, i) => (
                    <span
                      key={`bx-${i}`}
                      className={cn(
                        "inline-flex items-center rounded-full border px-2 py-0.5 text-[11.5px]",
                        b.level === "high"
                          ? "border-[#ef4444]/45 bg-[#ef4444]/20 text-[#fecaca]"
                          : b.level === "medium"
                            ? "border-[#f59e0b]/45 bg-[#f59e0b]/20 text-[#fde68a]"
                            : "border-[#22c55e]/35 bg-[#22c55e]/18 text-[#bbf7d0]"
                      )}
                    >
                      {tr(b.label)}
                    </span>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
