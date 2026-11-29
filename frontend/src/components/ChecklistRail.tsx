import { useEffect, useMemo, useState, type RefObject } from "react";
import {
  AlertTriangle,
  ChevronDown,
  ChevronUp,
  ChevronsUpDown,
  ClipboardCheck,
  Search,
  SlidersHorizontal,
  X,
} from "lucide-react";
import { ChecklistStep } from "@/components/ChecklistStep";
import { CircularProgress } from "@/components/CircularProgress";
import { Button } from "@/components/ui/button";
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from "@/components/ui/empty";
import {
  InputGroup,
  InputGroupAddon,
  InputGroupButton,
  InputGroupInput,
} from "@/components/ui/input-group";
import { t, tf } from "@/lib/i18n";
import type {
  ChecklistSchema,
  ConflictChoice,
  LangCode,
  OrderedItem,
  VisitState,
} from "@/lib/types";
import { cn } from "@/lib/utils";

type RailFilter = "all" | "open" | "conflict" | "review" | "photos" | "filled";

interface ChecklistRailProps {
  railRef: RefObject<HTMLElement | null>;
  listRef: RefObject<HTMLDivElement | null>;
  lang: LangCode;
  tr: (text: string) => string;
  schema: ChecklistSchema | null;
  visit: VisitState | null;
  ordered: OrderedItem[];
  activeId: string | null;
  callLive: boolean;
  expandedItem: string | null;
  editingItem: string | null;
  markingNpItem: string | null;
  justDoneIds: Set<string>;
  filterResetNonce?: number;
  mobileOpen: boolean;
  onToggleMobileOpen: () => void;
  onOpenVisits: () => void;
  onSelectRoom: (segment: string, firstOpenId: string) => void;
  onJumpToItem: (itemId: string) => void;
  onOpenReport: () => void;
  onToggleExpand: (id: string) => void;
  onStartEdit: (id: string) => void;
  onCancelEdit: () => void;
  onSaveEdit: (id: string, value: unknown) => Promise<void>;
  onResetAi: (id: string) => Promise<void>;
  onQuickSelect: (id: string, opt: string) => Promise<void>;
  onResolveConflict: (id: string, choice: ConflictChoice) => Promise<void>;
  onStartNp: (id: string) => void;
  onCancelNp: () => void;
  onSaveNp: (id: string, reason: string) => Promise<void>;
  onReopenNp: (id: string) => Promise<void>;
  onUploadPhoto: (slotId: string) => void;
  onOpenSignature: (id: string) => void;
  onClearSignature: (id: string) => Promise<void>;
  onOpenLightbox: (src: string, photoName?: string) => void;
  onJumpToSegment: (segIdx: number) => void;
}

export function ChecklistRail({
  railRef,
  listRef,
  lang,
  tr,
  schema,
  visit,
  ordered,
  activeId,
  callLive,
  expandedItem,
  editingItem,
  markingNpItem,
  justDoneIds,
  filterResetNonce = 0,
  mobileOpen,
  onToggleMobileOpen,
  onOpenVisits,
  onSelectRoom,
  onJumpToItem,
  onOpenReport,
  onToggleExpand,
  onStartEdit,
  onCancelEdit,
  onSaveEdit,
  onResetAi,
  onQuickSelect,
  onResolveConflict,
  onStartNp,
  onCancelNp,
  onSaveNp,
  onReopenNp,
  onUploadPhoto,
  onOpenSignature,
  onClearSignature,
  onOpenLightbox,
  onJumpToSegment,
}: ChecklistRailProps) {
  const [flagsOpen, setFlagsOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<RailFilter>("all");

  useEffect(() => {
    setSearchQuery("");
    setStatusFilter("all");
    setFlagsOpen(false);
  }, [visit?.id, filterResetNonce]);

  const doneCount = useMemo(
    () =>
      ordered.filter(
        ({ r }) => r.status === "filled" || r.status === "not possible"
      ).length,
    [ordered]
  );
  const totalCount = ordered.length;
  const conflictCount = useMemo(
    () => ordered.filter(({ r }) => r.status === "conflict").length,
    [ordered]
  );
  const reviewCount = useMemo(
    () => ordered.filter(({ r }) => r.status === "needs human").length,
    [ordered]
  );
  const openCount = totalCount - doneCount;
  const pct = totalCount ? Math.round((doneCount / totalCount) * 100) : 0;

  const busyPhotos =
    visit?.progress?.stage === "photos" && (visit.progress.total || 0) > 0;
  const barWidth = busyPhotos
    ? Math.max(8, Math.round((visit!.progress.done / visit!.progress.total) * 100))
    : pct;

  const readiness = visit?.readiness;
  const readinessScore = readiness?.score ?? pct;
  const readinessTone = readiness?.status ?? "default";

  const flags = useMemo(
    () =>
      (visit?.result?.flags || []).filter(
        (f) => f.level === "high" || (f.level === "medium" && f.source !== "gaps")
      ),
    [visit]
  );

  const activeIdx = activeId
    ? ordered.findIndex((x) => x.it.id === activeId)
    : -1;
  const activeSegId = activeIdx >= 0 ? ordered[activeIdx].seg.id : null;
  const activeSegTitle = activeIdx >= 0 ? ordered[activeIdx].seg.title : null;
  const segByItemId = useMemo(
    () => new Map(ordered.map((x) => [x.it.id, x.seg])),
    [ordered]
  );

  const openSegs = visit?.segments_open || [];
  const hasFilters = statusFilter !== "all" || searchQuery.trim().length > 0;

  // Group filtered items by segment (strict 1:1 count match with every pill!)
  const groupedSections = useMemo(() => {
    if (!schema || !visit) return [];
    const itemsMap = visit.result?.items || {};
    const q = searchQuery.trim().toLowerCase();
    const keySet = new Set(ordered.filter((o) => o.isKey).map((o) => o.it.id));

    const sections: Array<{
      segId: string;
      title: string;
      done: number;
      total: number;
      rows: Array<{ it: OrderedItem["it"]; r: OrderedItem["r"]; isKey: boolean }>;
    }> = [];

    for (const b of schema.blocks) {
      for (const seg of b.segments) {
        const present = seg.items.filter((i) => itemsMap[i.id]);
        if (!present.length) continue;
        const segDone = present.filter((i) =>
          ["filled", "not possible"].includes(itemsMap[i.id].status)
        ).length;

        const filtered = present.filter((it) => {
          const r = itemsMap[it.id];
          if (
            statusFilter === "open" &&
            (r.status === "filled" || r.status === "not possible")
          )
            return false;
          if (statusFilter === "conflict" && r.status !== "conflict")
            return false;
          if (statusFilter === "review" && r.status !== "needs human")
            return false;
          if (statusFilter === "photos" && it.type !== "image") return false;
          if (
            statusFilter === "filled" &&
            r.status !== "filled" &&
            r.status !== "not possible"
          )
            return false;
          if (q) {
            const hay = `${it.label} ${seg.title} ${
              Array.isArray(r.value) ? r.value.join(" ") : (r.value ?? "")
            }`.toLowerCase();
            if (!hay.includes(q)) return false;
          }
          return true;
        });

        if (filtered.length > 0) {
          sections.push({
            segId: seg.id,
            title: seg.title,
            done: segDone,
            total: present.length,
            rows: filtered.map((it) => ({
              it,
              r: itemsMap[it.id],
              isKey: keySet.has(it.id),
            })),
          });
        }
      }
    }
    return sections;
  }, [schema, visit, searchQuery, statusFilter, ordered]);

  // Compute mobile compact IDs from currently visible filtered rows so compact mode is NEVER blank!
  const compactIds = useMemo(() => {
    const visible = groupedSections.flatMap((sec) => sec.rows);
    const ids = new Set<string>();
    if (!visible.length) return ids;
    const visActiveIdx = activeId
      ? visible.findIndex((x) => x.it.id === activeId)
      : -1;
    if (visActiveIdx >= 0) {
      ids.add(visible[visActiveIdx].it.id);
      if (visActiveIdx + 1 < visible.length) ids.add(visible[visActiveIdx + 1].it.id);
    } else {
      visible.slice(0, 2).forEach((x) => ids.add(x.it.id));
    }
    return ids;
  }, [groupedSections, activeId]);

  const filterPills = useMemo(() => {
    const list: Array<{
      id: RailFilter;
      label: string;
      count: number | null;
      tone?: "danger" | "warning";
    }> = [
      { id: "all", label: t(lang, "all"), count: totalCount },
      { id: "open", label: t(lang, "openFilter"), count: openCount },
      {
        id: "conflict",
        label: t(lang, "conflicts"),
        count: conflictCount,
        tone: conflictCount > 0 ? "danger" : undefined,
      },
    ];
    if (reviewCount > 0) {
      list.push({
        id: "review",
        label: t(lang, "needsReview"),
        count: reviewCount,
        tone: "warning",
      });
    }
    list.push(
      { id: "photos", label: t(lang, "tabPhotos"), count: null },
      { id: "filled", label: t(lang, "filled"), count: doneCount }
    );
    return list;
  }, [lang, totalCount, openCount, conflictCount, reviewCount, doneCount]);

  const visitTitle = visit?.title || t(lang, "unnamedVisit");

  return (
    <aside
      ref={railRef}
      id="rail"
      aria-label="Checklist"
      className={cn(
        "kyc-rail no-print fixed z-[12] flex flex-col overflow-hidden rounded-xl border border-white/75 bg-background/95 shadow-lg backdrop-blur-xl transition-[height] duration-250 ease-out",
        "top-[max(16px,env(safe-area-inset-top))] right-4 bottom-[max(16px,env(safe-area-inset-bottom))] w-[408px]",
        "max-[859px]:top-[calc(max(12px,env(safe-area-inset-top))+46px)] max-[859px]:left-3 max-[859px]:right-3 max-[859px]:bottom-auto max-[859px]:w-auto max-[859px]:max-w-[calc(100vw-24px)]",
        mobileOpen &&
          "mobile-open max-[859px]:h-[calc(100dvh-max(12px,env(safe-area-inset-top))-132px)] max-[859px]:max-h-[calc(100dvh-max(12px,env(safe-area-inset-top))-132px)] max-[859px]:bg-background/98"
      )}
    >
      {/* Rail Header */}
      <div className="flex shrink-0 flex-col gap-2 border-b border-border bg-background/85 px-4 pt-3 pb-2.5 max-[859px]:gap-1.5 max-[859px]:px-3 max-[859px]:py-2.5">
        {/* Top Row: Readiness Ring + Title / Visit Switcher + Progress Counter + Mobile Expand */}
        <div className="flex items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2.5">
            <CircularProgress
              value={readinessScore}
              size={32}
              strokeWidth={3}
              tone={readinessTone}
              showLabel={false}
              className="hidden sm:inline-flex"
            />
            <div className="flex min-w-0 flex-col">
              <div className="flex items-center gap-2">
                <span className="text-[14px] font-semibold tracking-[-0.02em] text-foreground">
                  {t(lang, "tabChecklist")}
                </span>
                <span
                  id="railCounter"
                  className="rounded-full border border-border bg-secondary px-2 py-0 text-[11px] font-medium tabular-nums text-muted-foreground"
                >
                  <b className="font-semibold text-foreground">{doneCount}</b> / {totalCount}
                </span>
              </div>
              {visit && (
                <button
                  type="button"
                  onClick={onOpenVisits}
                  title={t(lang, "visitsTitle")}
                  className="hidden max-w-[270px] items-center gap-1 truncate text-left text-[11.5px] text-muted-foreground transition-colors hover:text-foreground sm:inline-flex"
                >
                  <span className="truncate">{visitTitle}</span>
                  <ChevronsUpDown className="h-3 w-3 shrink-0 opacity-60" />
                </button>
              )}
            </div>
          </div>

          <button
            id="btnMobileExpand"
            type="button"
            onClick={onToggleMobileOpen}
            className="hidden h-[26px] shrink-0 items-center gap-1 rounded-full border border-border bg-background px-2.5 text-xs font-medium text-foreground max-[859px]:inline-flex"
          >
            <span id="mobileExpandLabel">
              {mobileOpen ? t(lang, "hide") : t(lang, "all")}
            </span>
            {mobileOpen ? (
              <ChevronUp className="h-3 w-3" />
            ) : (
              <ChevronDown className="h-3 w-3" />
            )}
          </button>
        </div>

        {/* Progress Bar */}
        <div
          id="railProgress"
          className={cn(
            "h-1 overflow-hidden rounded-full bg-secondary",
            busyPhotos && "busy"
          )}
        >
          <div
            id="progressBar"
            style={{ width: `${barWidth}%` }}
            className={cn(
              "h-full rounded-full transition-[width] duration-300 ease-out",
              busyPhotos ? "animate-progress-shimmer" : "bg-success"
            )}
          />
        </div>

        {/* Search & Faceted Status Filters (Desktop always; Mobile when expanded) */}
        <div
          className={cn(
            "flex flex-col gap-1.5",
            !mobileOpen && "max-[859px]:hidden"
          )}
        >
          <InputGroup className="h-8 rounded-lg bg-canvas">
            <InputGroupAddon align="inline-start">
              <Search className="h-3.5 w-3.5 text-muted-foreground" />
            </InputGroupAddon>
            <InputGroupInput
              id="checklistSearch"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder={t(lang, "searchChecklist")}
              className="h-8 text-[12.5px]"
            />
            {searchQuery && (
              <InputGroupAddon align="inline-end">
                <InputGroupButton
                  size="icon-xs"
                  onClick={() => setSearchQuery("")}
                  aria-label={t(lang, "clear")}
                >
                  <X className="h-3 w-3" />
                </InputGroupButton>
              </InputGroupAddon>
            )}
          </InputGroup>

          <div className="no-scrollbar scroll-fade-x flex items-center gap-1 overflow-x-auto pb-0.5 pr-5">
            {filterPills.map((pill) => {
              const active = statusFilter === pill.id;
              return (
                <button
                  key={pill.id}
                  type="button"
                  data-filter={pill.id}
                  onClick={() => setStatusFilter(pill.id)}
                  className={cn(
                    "inline-flex h-6 shrink-0 items-center gap-1 rounded-full border px-2.5 text-[11px] font-medium tabular-nums transition-colors",
                    active
                      ? "border-primary bg-primary text-primary-foreground"
                      : pill.tone === "danger"
                        ? "border-danger-border bg-danger-bg text-danger-fg hover:bg-[#fee2e2]"
                        : pill.tone === "warning"
                          ? "border-warning-border bg-warning-bg text-warning-fg hover:bg-[#fef3c7]"
                          : "border-border bg-background text-muted-foreground hover:border-neutral-400 hover:text-foreground"
                  )}
                >
                  <span>{pill.label}</span>
                  {pill.count !== null && (
                    <span
                      className={cn(
                        "font-mono text-[10px]",
                        active
                          ? "opacity-80"
                          : pill.tone === "danger"
                            ? "font-semibold text-danger-fg"
                            : pill.tone === "warning"
                              ? "font-semibold text-warning-fg"
                              : "text-muted-foreground"
                      )}
                    >
                      {pill.count}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        </div>

        {/* Room / Section Quick-Jump Strip (hidden while actively filtering to reduce header noise) */}
        <div
          id="roomStrip"
          aria-label="Sections"
          className={cn(
            "kyc-room-strip no-scrollbar scroll-fade-x gap-1.5 overflow-x-auto pb-0.5 pr-4",
            openSegs.length > 1 && !hasFilters ? "show flex" : "hidden",
            !mobileOpen && "max-[859px]:hidden"
          )}
        >
          {openSegs.map((sg) => {
            const localSeg = sg.first_open_id ? segByItemId.get(sg.first_open_id) : null;
            const displayTitle = localSeg?.title || sg.segment || "";
            const short = String(displayTitle).includes(": ")
              ? String(displayTitle).split(": ").slice(1).join(": ")
              : displayTitle;
            const isAct =
              localSeg && activeSegId
                ? localSeg.id === activeSegId
                : Boolean(activeSegTitle && sg.segment === activeSegTitle);
            return (
              <button
                key={sg.segment}
                type="button"
                data-room-seg={sg.segment}
                data-room-first={sg.first_open_id || ""}
                onClick={() => onSelectRoom(sg.segment, sg.first_open_id)}
                className={cn(
                  "kyc-room-chip h-6 shrink-0 whitespace-nowrap rounded-full border px-2.5 text-[11px] font-medium transition-colors",
                  isAct
                    ? "active border-primary bg-primary text-primary-foreground"
                    : "border-border bg-background text-muted-foreground hover:border-neutral-400 hover:text-foreground"
                )}
              >
                {short} ({sg.open})
              </button>
            );
          })}
        </div>

        {/* Compact High-Risk Alert Banner */}
        {flags.length > 0 && (
          <button
            id="flagBar"
            type="button"
            onClick={() => setFlagsOpen((prev) => !prev)}
            className={cn(
              "kyc-flag-bar show flex w-full min-w-0 items-center gap-2 rounded-lg border px-2.5 py-1.5 text-left text-[12px] font-medium transition-colors",
              flags[0].level === "high"
                ? "border-danger-border bg-danger-bg text-danger-fg hover:bg-[#fee2e2]"
                : "medium border-warning-border bg-warning-bg text-warning-fg hover:bg-[#fef3c7]"
            )}
          >
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
            <span id="flagBarText" className="min-w-0 flex-1 truncate">
              {tr(flags[0].text)}
            </span>
            <small id="flagBarCount" className="shrink-0 font-semibold tabular-nums">
              {flags.length > 1 ? `+${flags.length - 1}` : "1"}
            </small>
          </button>
        )}
      </div>

      {/* Expandable Flags Drawer */}
      {flags.length > 0 && flagsOpen && (
        <div
          id="flagsDrawer"
          className="open flex max-h-[175px] shrink-0 flex-col gap-1.5 overflow-y-auto border-b border-border bg-canvas px-3 py-2.5"
        >
          {flags.map((f, i) => (
            <button
              key={`${f.text}-${i}`}
              type="button"
              data-jump={f.item_id || ""}
              onClick={() => {
                setFlagsOpen(false);
                setStatusFilter("all");
                setSearchQuery("");
                if (f.item_id) onJumpToItem(f.item_id);
              }}
              className={cn(
                "kyc-flag-item w-full rounded-md border border-border bg-background px-2.5 py-1.5 text-left text-[12px] leading-[1.35] text-foreground transition-colors hover:border-neutral-400",
                f.level === "high"
                  ? "high border-l-[3px] border-l-destructive"
                  : "medium border-l-[3px] border-l-warning"
              )}
            >
              {tr(f.text)}
            </button>
          ))}
        </div>
      )}

      {/* Checklist Stream Body */}
      <div
        ref={listRef}
        id="checklist"
        className={cn(
          "kyc-rail-body flex-1 overflow-x-hidden overflow-y-auto scroll-smooth px-3 pt-2 pb-4",
          !mobileOpen && "max-[859px]:overflow-visible max-[859px]:px-2.5 max-[859px]:py-1.5"
        )}
      >
        {groupedSections.length === 0 ? (
          hasFilters ? (
            <Empty className="my-4 border border-dashed border-border bg-canvas py-8">
              <EmptyHeader>
                <EmptyMedia variant="icon">
                  <SlidersHorizontal className="h-4 w-4" />
                </EmptyMedia>
                <EmptyTitle className="text-sm">{t(lang, "noMatches")}</EmptyTitle>
                <EmptyDescription className="text-xs">
                  {t(lang, "noMatchesDesc")}
                </EmptyDescription>
              </EmptyHeader>
              <EmptyContent>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => {
                    setSearchQuery("");
                    setStatusFilter("all");
                  }}
                >
                  {t(lang, "clearFilters")}
                </Button>
              </EmptyContent>
            </Empty>
          ) : null
        ) : (
          groupedSections.map((sec) => {
            const visibleInMobileCompact = sec.rows.some((row) =>
              compactIds.has(row.it.id)
            );
            return (
              <div
                key={sec.segId}
                className={cn(
                  "kyc-sec mb-3.5 last:mb-1",
                  !mobileOpen && "max-[859px]:mb-0",
                  !mobileOpen && !visibleInMobileCompact && "max-[859px]:hidden"
                )}
              >
                <div
                  className={cn(
                    "kyc-sec-head flex items-center justify-between px-2 pt-1 pb-1.5 text-[10.5px] font-semibold uppercase tracking-[0.06em] text-muted-foreground",
                    !mobileOpen && "max-[859px]:hidden"
                  )}
                >
                  <span className="truncate">{sec.title}</span>
                  <span className="ml-2 shrink-0 font-mono font-medium tabular-nums">
                    {sec.done}/{sec.total}
                  </span>
                </div>

                {sec.rows.map(({ it, r, isKey }) => {
                  const isCompact = compactIds.has(it.id);
                  return (
                    <div
                      key={it.id}
                      className={cn(
                        !mobileOpen && !isCompact && "max-[859px]:hidden"
                      )}
                    >
                      <ChecklistStep
                        it={it}
                        r={r}
                        visitId={visit!.id}
                        visitVersion={visit!.version}
                        lang={lang}
                        tr={tr}
                        isKey={isKey}
                        isCurrent={callLive && it.id === activeId}
                        isNextUp={!callLive && it.id === activeId}
                        isCompact={isCompact}
                        isExpanded={expandedItem === it.id}
                        isEditing={editingItem === it.id}
                        isMarkingNp={markingNpItem === it.id}
                        isJustDone={justDoneIds.has(it.id)}
                        onToggleExpand={onToggleExpand}
                        onStartEdit={onStartEdit}
                        onCancelEdit={onCancelEdit}
                        onSaveEdit={onSaveEdit}
                        onResetAi={onResetAi}
                        onQuickSelect={onQuickSelect}
                        onResolveConflict={onResolveConflict}
                        onStartNp={onStartNp}
                        onCancelNp={onCancelNp}
                        onSaveNp={onSaveNp}
                        onReopenNp={onReopenNp}
                        onUploadPhoto={onUploadPhoto}
                        onOpenSignature={onOpenSignature}
                        onClearSignature={onClearSignature}
                        onOpenLightbox={onOpenLightbox}
                        onJumpToSegment={onJumpToSegment}
                      />
                    </div>
                  );
                })}
              </div>
            );
          })
        )}
      </div>

      {/* Footer CTA inside checklist card once answers exist */}
      {doneCount > 0 && (
        <div
          id="railFoot"
          className={cn(
            "show flex shrink-0 items-center gap-2 border-t border-border bg-canvas px-3 py-2.5",
            !mobileOpen && "max-[859px]:hidden"
          )}
        >
          <Button
            id="btnRailReport"
            type="button"
            size="sm"
            onClick={onOpenReport}
            className="w-full gap-2 font-medium"
          >
            <ClipboardCheck className="h-4 w-4" />
            <span>
              {doneCount === totalCount && totalCount > 0
                ? t(lang, "sendToReonic")
                : tf(lang, "reviewReport", { a: doneCount, b: totalCount })}
            </span>
          </Button>
        </div>
      )}
    </aside>
  );
}
