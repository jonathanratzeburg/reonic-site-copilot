import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  Eye,
  EyeOff,
  Image as ImageIcon,
  Maximize2,
  Plus,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from "@/components/ui/empty";
import { api } from "@/lib/api";
import { cleanLabel, t } from "@/lib/i18n";
import type { LangCode, OrderedItem, VisitState } from "@/lib/types";
import { cn } from "@/lib/utils";

interface PhotosDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  lang: LangCode;
  tr: (text: string) => string;
  visit: VisitState | null;
  ordered: OrderedItem[];
  notice: { text: string; warn: boolean } | null;
  onAddPhotos: () => void;
  onReassignSlot: (name: string, itemId: string | null) => Promise<void>;
  onDeletePhoto: (name: string) => Promise<void>;
  onOpenLightbox: (src: string, photoName?: string) => void;
}

export function PhotosDialog({
  open,
  onOpenChange,
  lang,
  tr,
  visit,
  ordered,
  notice,
  onAddPhotos,
  onReassignSlot,
  onDeletePhoto,
  onOpenLightbox,
}: PhotosDialogProps) {
  const [filter, setFilter] = useState<"all" | "callouts" | "retake">("all");
  const [selectedName, setSelectedName] = useState<string | null>(null);
  const [showInspectorBoxes, setShowInspectorBoxes] = useState(true);

  useEffect(() => {
    setFilter("all");
    setSelectedName(null);
    setShowInspectorBoxes(true);
  }, [visit?.id]);

  const photoSlots = useMemo(
    () => ordered.filter(({ it }) => it.type === "image").map(({ it }) => it),
    [ordered]
  );

  const slotLabelMap = useMemo(
    () => Object.fromEntries(photoSlots.map((it) => [it.id, cleanLabel(it.label)])),
    [photoSlots]
  );

  const photos = visit?.photos || [];
  const calloutPhotosCount = photos.filter((p) => (p.boxes || []).length > 0).length;
  const retakePhotosCount = photos.filter((p) => p.quality?.usable === false).length;

  const filteredPhotos = useMemo(() => {
    if (filter === "callouts") return photos.filter((p) => (p.boxes || []).length > 0);
    if (filter === "retake") return photos.filter((p) => p.quality?.usable === false);
    return photos;
  }, [photos, filter]);

  useEffect(() => {
    if (!filteredPhotos.length) {
      setSelectedName(null);
      return;
    }
    if (!selectedName || !filteredPhotos.some((p) => p.name === selectedName)) {
      setSelectedName(filteredPhotos[0].name);
    }
  }, [filteredPhotos, selectedName]);

  const selectedPhoto =
    filteredPhotos.find((p) => p.name === selectedName) || filteredPhotos[0] || null;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        id="photosModal"
        showCloseButton={false}
        className={cn(
          "flex max-h-[90dvh] w-[min(980px,calc(100vw-24px))] max-w-[980px] sm:max-w-[980px] flex-col gap-0 overflow-hidden rounded-xl border-border bg-card p-0 shadow-lg",
          open && "open"
        )}
      >
        <DialogHeader className="flex-row items-center justify-between gap-3 border-b border-border px-6 py-4 text-left">
          <div className="flex flex-wrap items-center gap-3">
            <DialogTitle className="text-[16px] font-semibold tracking-[-0.02em]">
              {t(lang, "tabPhotos")}
            </DialogTitle>

            {photos.length > 0 && (
              <div className="flex items-center gap-1">
                {(
                  [
                    { id: "all", label: t(lang, "all"), count: photos.length },
                    {
                      id: "callouts",
                      label: t(lang, "filterWithCallouts"),
                      count: calloutPhotosCount,
                    },
                    {
                      id: "retake",
                      label: t(lang, "filterNeedsRetake"),
                      count: retakePhotosCount,
                    },
                  ] as const
                ).map((pill) => (
                  <button
                    key={pill.id}
                    type="button"
                    onClick={() => setFilter(pill.id)}
                    className={cn(
                      "inline-flex h-6 items-center gap-1 rounded-full border px-2.5 text-[11px] font-medium transition-colors",
                      filter === pill.id
                        ? "border-primary bg-primary text-primary-foreground"
                        : "border-border bg-background text-muted-foreground hover:text-foreground"
                    )}
                  >
                    <span>{pill.label}</span>
                    <span className="font-mono text-[10px] opacity-80">{pill.count}</span>
                  </button>
                ))}
              </div>
            )}
          </div>

          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            data-close="photosModal"
            aria-label={t(lang, "close")}
            onClick={() => onOpenChange(false)}
          >
            <X className="h-4 w-4" />
          </Button>
        </DialogHeader>

        <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto bg-canvas px-6 py-4">
          {/* Inline Notice / Error Banner */}
          <div
            id="photosNotice"
            hidden={!notice?.text}
            className={cn(
              "modal-notice rounded-lg border px-3 py-2 text-[12.5px] font-medium",
              notice?.warn
                ? "warn border-warning-border bg-warning-bg text-warning-fg"
                : "border-border bg-secondary text-foreground"
            )}
          >
            {notice?.text || ""}
          </div>

          {filteredPhotos.length > 0 && visit ? (
            <div className="grid min-h-0 flex-1 grid-cols-1 gap-4 lg:grid-cols-[1fr_360px]">
              {/* Left: Photo Card Grid + Add More Tile */}
              <div
                id="gallery"
                className="grid auto-rows-max grid-cols-1 gap-3.5 sm:grid-cols-2"
              >
                {filteredPhotos.map((p) => {
                  const bad = p.quality && p.quality.usable === false;
                  const issuesText = (p.quality?.issues || [])
                    .map((iss) => tr(iss))
                    .join(", ");
                  const aiSlots = (p.assigned_slots || [])
                    .map((id) => slotLabelMap[id])
                    .filter(Boolean);
                  const autoText =
                    !p.slot_id && aiSlots.length
                      ? `${t(lang, "slotAuto")} · ${aiSlots[0]}`
                      : t(lang, "slotAuto");
                  const boxes = p.boxes || [];
                  const specs = p.specs || [];
                  const hasHighBox = boxes.some(
                    (b) => b.level === "high" || b.level === "medium"
                  );
                  const imgUrl = api.photoUrl(visit.id, p.name);
                  const isSelected = selectedPhoto?.name === p.name;

                  return (
                    <figure
                      key={p.name}
                      onClick={() => setSelectedName(p.name)}
                      className={cn(
                        "group m-0 flex cursor-pointer flex-col overflow-hidden rounded-xl border bg-card shadow-xs transition-all",
                        isSelected
                          ? "border-primary ring-2 ring-primary/15 shadow-sm"
                          : "border-border hover:border-neutral-300 hover:shadow-sm"
                      )}
                    >
                      <div className="relative aspect-[4/3] overflow-hidden border-b border-border bg-secondary">
                        <img
                          src={imgUrl}
                          alt={p.name}
                          data-zoom=""
                          data-photo-name={p.name}
                          onClick={(e) => {
                            e.stopPropagation();
                            setSelectedName(p.name);
                            onOpenLightbox(imgUrl, p.name);
                          }}
                          className="block h-full w-full cursor-zoom-in object-cover transition-transform duration-200 group-hover:scale-[1.03]"
                        />
                        {p.source === "live" && (
                          <span className="absolute top-2 left-2 rounded-full bg-neutral-950/80 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-white">
                            {t(lang, "live")}
                          </span>
                        )}
                        {boxes.length > 0 && (
                          <span
                            className={cn(
                              "photo-box-tag pointer-events-none absolute top-2 right-2 rounded-full px-2 py-0.5 text-[10.5px] font-semibold text-white shadow-xs",
                              hasHighBox ? "bg-destructive/90" : "info bg-primary/85"
                            )}
                          >
                            {boxes.length}{" "}
                            {boxes.length === 1 ? t(lang, "callout") : t(lang, "callouts")}
                          </span>
                        )}
                      </div>

                      <figcaption className="flex flex-1 flex-col gap-1.5 p-3">
                        <div
                          className="truncate font-mono text-[11px] font-medium text-foreground"
                          title={p.name}
                        >
                          {p.name}
                        </div>
                        <div className="line-clamp-2 text-[12px] leading-snug text-muted-foreground">
                          {p.caption ? tr(p.caption) : t(lang, "analyzing")}
                        </div>

                        {specs.length > 0 && (
                          <div className="mt-0.5 flex flex-wrap gap-1">
                            {specs.slice(0, 4).map((sp, i) => (
                              <Badge
                                key={`${sp.label}-${i}`}
                                variant="secondary"
                                className="rounded-sm border border-border px-1.5 py-0 font-mono text-[10.5px] font-normal text-foreground"
                              >
                                {sp.label}: {sp.value}
                              </Badge>
                            ))}
                          </div>
                        )}

                        {bad && (
                          <Alert className="mt-1 border-warning-border bg-warning-bg px-2 py-1 text-warning-fg">
                            <AlertTriangle className="h-3.5 w-3.5" />
                            <AlertDescription className="text-[11px] font-medium text-warning-fg">
                              {issuesText}
                            </AlertDescription>
                          </Alert>
                        )}

                        <div
                          className="mt-auto flex items-center gap-1.5 pt-2"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <select
                            aria-label="Photo slot"
                            data-photo-slot={p.name}
                            value={p.slot_id || ""}
                            onChange={(e) =>
                              onReassignSlot(p.name, e.target.value || null)
                            }
                            className="h-7 min-w-0 flex-1 rounded-md border border-input bg-background px-2 text-[11.5px] text-foreground outline-none focus:border-primary"
                          >
                            <option value="">{autoText}</option>
                            {photoSlots.map((sl) => (
                              <option key={sl.id} value={sl.id}>
                                {cleanLabel(sl.label)}
                              </option>
                            ))}
                          </select>

                          <Button
                            type="button"
                            variant="ghost"
                            size="icon-xs"
                            data-photo-del={p.name}
                            title={t(lang, "deletePhoto")}
                            aria-label={t(lang, "deletePhoto")}
                            onClick={() => onDeletePhoto(p.name)}
                            className="h-7 w-7 shrink-0 text-muted-foreground hover:bg-danger-bg hover:text-danger-fg"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </Button>
                        </div>
                      </figcaption>
                    </figure>
                  );
                })}

                {/* Quick Add Photo Dropzone Card */}
                <button
                  type="button"
                  onClick={onAddPhotos}
                  className="flex min-h-[210px] cursor-pointer flex-col items-center justify-center gap-2 rounded-xl border-[1.5px] border-dashed border-neutral-300 bg-background/70 p-4 text-center text-muted-foreground transition-colors hover:border-primary/60 hover:bg-background hover:text-foreground"
                >
                  <div className="grid h-9 w-9 place-items-center rounded-lg border border-border bg-canvas">
                    <Plus className="h-4 w-4" />
                  </div>
                  <span className="text-[12.5px] font-medium text-foreground">
                    {t(lang, "addPhotos")}
                  </span>
                  <span className="text-[11.5px] text-muted-foreground">
                    {t(lang, "dropSub")}
                  </span>
                </button>
              </div>

              {/* Right: Live Selected Photo Inspector (Desktop lg+, sticky while scrolling gallery) */}
              {selectedPhoto && (
                <div className="hidden flex-col overflow-hidden rounded-xl border border-border bg-card shadow-xs lg:sticky lg:top-0 lg:flex lg:self-start">
                  <div className="flex items-center justify-between gap-2 border-b border-border px-3.5 py-2.5">
                    <span className="truncate font-mono text-[11.5px] font-medium text-foreground">
                      {selectedPhoto.name}
                    </span>
                    <div className="flex items-center gap-1">
                      {(selectedPhoto.boxes || []).length > 0 && (
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          onClick={() => setShowInspectorBoxes((v) => !v)}
                          className="h-6 gap-1 px-2 text-[11px] text-muted-foreground"
                        >
                          {showInspectorBoxes ? (
                            <EyeOff className="h-3 w-3" />
                          ) : (
                            <Eye className="h-3 w-3" />
                          )}
                          <span>
                            {showInspectorBoxes ? t(lang, "hideBoxes") : t(lang, "showBoxes")}
                          </span>
                        </Button>
                      )}
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon-xs"
                        onClick={() =>
                          onOpenLightbox(
                            api.photoUrl(visit.id, selectedPhoto.name),
                            selectedPhoto.name
                          )
                        }
                        aria-label={t(lang, "inspectPhoto")}
                        className="h-6 w-6"
                      >
                        <Maximize2 className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  </div>

                  {/* Annotated Photo Preview (bounded stage + tight image wrapper so boxes align for portrait & landscape) */}
                  <div className="flex h-[260px] shrink-0 items-center justify-center bg-neutral-950 p-2">
                    <div className="relative inline-block max-h-full max-w-full leading-none">
                      <img
                        src={api.photoUrl(visit.id, selectedPhoto.name)}
                        alt={selectedPhoto.name}
                        onClick={() =>
                          onOpenLightbox(
                            api.photoUrl(visit.id, selectedPhoto.name),
                            selectedPhoto.name
                          )
                        }
                        className="block max-h-[244px] max-w-full w-auto h-auto cursor-zoom-in rounded-sm object-contain"
                      />
                      {showInspectorBoxes && (selectedPhoto.boxes || []).length > 0 && (() => {
                        const lvlRank: Record<string, number> = { info: 0, low: 1, medium: 2, high: 3 };
                        const sorted = [...selectedPhoto.boxes].sort(
                          (a, b) => (lvlRank[a.level] ?? 0) - (lvlRank[b.level] ?? 0)
                        );
                        const placed: Array<{ y1: number; x1: number }> = [];
                        const offsets = new Array<number>(sorted.length).fill(0);
                        for (let i = sorted.length - 1; i >= 0; i--) {
                          const [y1, x1] = sorted[i].box || [0, 0];
                          offsets[i] = placed.filter(
                            (p) => Math.abs(p.y1 - y1) < 60 && Math.abs(p.x1 - x1) < 160
                          ).length;
                          placed.push({ y1, x1 });
                        }
                        return (
                          <div className="pointer-events-none absolute inset-0 overflow-hidden rounded-sm">
                            {sorted.map((b, i) => {
                              const [y1, x1, y2, x2] = b.box || [0, 0, 0, 0];
                              const lvl = ["high", "medium", "low", "info"].includes(b.level)
                                ? b.level
                                : "info";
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
                                    "absolute rounded border-2",
                                    lvl === "high"
                                      ? "z-[3] border-[#ef4444] bg-[#ef4444]/15"
                                      : lvl === "medium"
                                        ? "z-[2] border-[#f59e0b] bg-[#f59e0b]/15"
                                        : "z-[1] border-[#22c55e] bg-[#22c55e]/12"
                                  )}
                                >
                                  <span
                                    style={offsets[i] > 0 ? { top: `${offsets[i] * 20}px` } : undefined}
                                    className={cn(
                                      "absolute -top-[1px] -left-[1px] max-w-[180px] truncate rounded-br px-1.5 py-0.5 text-[10px] font-medium text-white",
                                      lvl === "high"
                                        ? "bg-[#dc2626]"
                                        : lvl === "medium"
                                          ? "bg-[#d97706]"
                                          : "bg-neutral-950/85"
                                    )}
                                  >
                                    {tr(b.label)}
                                  </span>
                                </div>
                              );
                            })}
                          </div>
                        );
                      })()}
                    </div>
                  </div>

                  {/* Metadata & Callout List */}
                  <div className="flex flex-1 flex-col gap-3 p-3.5 text-[12.5px]">
                    <p className="m-0 font-medium text-foreground">
                      {selectedPhoto.caption
                        ? tr(selectedPhoto.caption)
                        : t(lang, "analyzing")}
                    </p>

                    {(selectedPhoto.specs || []).length > 0 && (
                      <div className="flex flex-wrap gap-1.5">
                        {selectedPhoto.specs.map((sp, i) => (
                          <Badge
                            key={`isp-${i}`}
                            variant="secondary"
                            className="rounded-md border border-border px-2 py-0.5 font-mono text-[11px] font-normal text-foreground"
                          >
                            <span className="mr-1 text-muted-foreground">{sp.label}:</span>
                            {sp.value}
                          </Badge>
                        ))}
                      </div>
                    )}

                    {(selectedPhoto.boxes || []).length > 0 && (
                      <div className="flex flex-col gap-1.5">
                        {selectedPhoto.boxes.map((b, i) => (
                          <div
                            key={`ibx-${i}`}
                            className={cn(
                              "rounded-md border px-2.5 py-1.5 text-[11.5px] font-medium",
                              b.level === "high"
                                ? "border-danger-border bg-danger-bg text-danger-fg"
                                : b.level === "medium"
                                  ? "border-warning-border bg-warning-bg text-warning-fg"
                                  : "border-success-border bg-success-bg text-success-fg"
                            )}
                          >
                            {tr(b.label)}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              )}
            </div>
          ) : (
            <div id="gallery">
              <Empty className="border border-dashed border-border bg-card py-12">
                <EmptyHeader>
                  <EmptyMedia variant="icon">
                    <ImageIcon className="h-5 w-5" />
                  </EmptyMedia>
                  <EmptyTitle>
                    {photos.length === 0 ? t(lang, "noPhotosTitle") : t(lang, "noMatches")}
                  </EmptyTitle>
                  <EmptyDescription>
                    {photos.length === 0 ? t(lang, "noPhotosDesc") : t(lang, "noMatchesDesc")}
                  </EmptyDescription>
                </EmptyHeader>
                <EmptyContent>
                  {photos.length === 0 ? (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={onAddPhotos}
                      className="gap-1.5"
                    >
                      <Upload className="h-3.5 w-3.5" />
                      {t(lang, "uploadPhotos")}
                    </Button>
                  ) : (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() => setFilter("all")}
                    >
                      {t(lang, "clearFilters")}
                    </Button>
                  )}
                </EmptyContent>
              </Empty>
            </div>
          )}
        </div>

        <div className="flex items-center justify-between gap-2 border-t border-border bg-card px-6 py-3.5">
          <Button
            id="btnAddPhotos"
            type="button"
            variant="outline"
            size="sm"
            onClick={onAddPhotos}
            className="gap-1.5"
          >
            <Upload className="h-3.5 w-3.5" />
            {t(lang, "addPhotos")}
          </Button>
          <Button
            type="button"
            size="sm"
            data-close="photosModal"
            onClick={() => onOpenChange(false)}
          >
            {t(lang, "close")}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
