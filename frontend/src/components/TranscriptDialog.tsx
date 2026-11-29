import { useEffect, useMemo, useState } from "react";
import { MessageSquareText, Search, X } from "lucide-react";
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
import {
  InputGroup,
  InputGroupAddon,
  InputGroupButton,
  InputGroupInput,
} from "@/components/ui/input-group";
import { t } from "@/lib/i18n";
import type { LangCode, VisitState } from "@/lib/types";
import { cn } from "@/lib/utils";

interface TranscriptDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  lang: LangCode;
  visit: VisitState | null;
  highlightSegIdx: number | null;
}

export function TranscriptDialog({
  open,
  onOpenChange,
  lang,
  visit,
  highlightSegIdx,
}: TranscriptDialogProps) {
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<"all" | "cited" | "live">("all");

  useEffect(() => {
    if (!open) {
      setQuery("");
      setFilter("all");
    }
  }, [open, visit?.id]);

  const citedSet = useMemo(() => {
    const items = visit?.result?.items || {};
    return new Set(
      Object.values(items).flatMap((r) =>
        (r.evidence || [])
          .filter((e) => e.type === "transcript" && e.segment != null)
          .map((e) => e.segment as number)
      )
    );
  }, [visit]);

  const segments = visit?.segments || [];

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return segments.filter((g) => {
      if (filter === "cited" && !citedSet.has(g.idx)) return false;
      if (filter === "live" && g.source !== "live") return false;
      if (q && !`${g.speaker || ""} ${g.text}`.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [segments, citedSet, filter, query]);

  useEffect(() => {
    if (open && highlightSegIdx !== null) {
      setFilter("all");
      setQuery("");
      const timer = setTimeout(() => {
        document
          .getElementById(`seg-${highlightSegIdx}`)
          ?.scrollIntoView({ block: "center", behavior: "smooth" });
      }, 90);
      return () => clearTimeout(timer);
    }
  }, [open, highlightSegIdx]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        id="transcriptModal"
        showCloseButton={false}
        className={cn(
          "flex max-h-[90dvh] w-[min(860px,calc(100vw-24px))] max-w-[860px] sm:max-w-[860px] flex-col gap-0 overflow-hidden rounded-xl border-border bg-card p-0 shadow-lg",
          open && "open"
        )}
      >
        <DialogHeader className="flex-row items-center justify-between gap-3 border-b border-border px-6 py-4 text-left">
          <div className="flex flex-wrap items-center gap-3">
            <DialogTitle className="text-[16px] font-semibold tracking-[-0.02em]">
              {t(lang, "tabConversation")}
            </DialogTitle>
            {segments.length > 0 && (
              <div className="flex items-center gap-1">
                {(
                  [
                    { id: "all", label: t(lang, "all") },
                    { id: "cited", label: t(lang, "filterCited") },
                    { id: "live", label: t(lang, "filterLive") },
                  ] as const
                ).map((p) => (
                  <button
                    key={p.id}
                    type="button"
                    onClick={() => setFilter(p.id)}
                    className={cn(
                      "h-6 rounded-full border px-2.5 text-[11px] font-medium transition-colors",
                      filter === p.id
                        ? "border-primary bg-primary text-primary-foreground"
                        : "border-border bg-background text-muted-foreground hover:text-foreground"
                    )}
                  >
                    {p.label}
                  </button>
                ))}
              </div>
            )}
          </div>
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            data-close="transcriptModal"
            aria-label={t(lang, "close")}
            onClick={() => onOpenChange(false)}
          >
            <X className="h-4 w-4" />
          </Button>
        </DialogHeader>

        <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto bg-canvas px-6 py-4">
          {segments.length > 0 && (
            <InputGroup className="h-9 bg-background">
              <InputGroupAddon align="inline-start">
                <Search className="h-3.5 w-3.5 text-muted-foreground" />
              </InputGroupAddon>
              <InputGroupInput
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder={t(lang, "searchTranscript")}
                className="h-9 text-[13px]"
              />
              {query && (
                <InputGroupAddon align="inline-end">
                  <InputGroupButton size="icon-xs" onClick={() => setQuery("")}>
                    <X className="h-3.5 w-3.5" />
                  </InputGroupButton>
                </InputGroupAddon>
              )}
            </InputGroup>
          )}

          {filtered.length > 0 ? (
            <div
              id="segments"
              className="overflow-hidden rounded-xl border border-border bg-card shadow-xs"
            >
              {filtered.map((g) => {
                const isCited = citedSet.has(g.idx);
                const isLive = g.source === "live";
                const isHi = highlightSegIdx === g.idx;
                return (
                  <div
                    key={g.idx}
                    id={`seg-${g.idx}`}
                    className={cn(
                      "grid grid-cols-[44px_1fr_auto] items-baseline gap-2.5 border-b border-border px-4 py-2.5 text-[13.5px] leading-relaxed last:border-b-0 transition-colors",
                      isCited && "bg-canvas shadow-[inset_3px_0_0_var(--primary)]",
                      isLive && !isCited && "shadow-[inset_3px_0_0_#a3a3a3]",
                      isHi && "bg-warning-bg/60"
                    )}
                  >
                    <span className="font-mono text-[11.5px] tabular-nums text-muted-foreground">
                      #{g.idx}
                    </span>
                    <div className="min-w-0 text-foreground">
                      {g.speaker && (
                        <span className="mr-1.5 font-semibold text-foreground">
                          {g.speaker}
                        </span>
                      )}
                      {g.text}
                    </div>
                    <div className="flex items-center gap-1">
                      {isCited && (
                        <Badge
                          variant="outline"
                          className="rounded-full bg-background px-2 py-0 text-[10.5px] font-semibold"
                        >
                          {t(lang, "cited")}
                        </Badge>
                      )}
                      {isLive && (
                        <Badge
                          variant="secondary"
                          className="rounded-full px-2 py-0 text-[10.5px] font-semibold"
                        >
                          {t(lang, "live")}
                        </Badge>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          ) : (
            <Empty className="border border-dashed border-border bg-card py-12">
              <EmptyHeader>
                <EmptyMedia variant="icon">
                  <MessageSquareText className="h-5 w-5" />
                </EmptyMedia>
                <EmptyTitle>
                  {segments.length === 0 ? t(lang, "noConvTitle") : t(lang, "noMatches")}
                </EmptyTitle>
                <EmptyDescription>
                  {segments.length === 0 ? t(lang, "noConvDesc") : t(lang, "noMatchesDesc")}
                </EmptyDescription>
              </EmptyHeader>
              {segments.length > 0 && (
                <EmptyContent>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => {
                      setQuery("");
                      setFilter("all");
                    }}
                  >
                    {t(lang, "clearFilters")}
                  </Button>
                </EmptyContent>
              )}
            </Empty>
          )}
        </div>

        <div className="flex items-center justify-end border-t border-border bg-card px-6 py-3.5">
          <Button
            type="button"
            size="sm"
            data-close="transcriptModal"
            onClick={() => onOpenChange(false)}
          >
            {t(lang, "close")}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
