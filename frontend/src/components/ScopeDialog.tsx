import { Check, Plus, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { t, tf } from "@/lib/i18n";
import type { ChecklistSchema, LangCode, VisitState } from "@/lib/types";
import { cn } from "@/lib/utils";

interface ScopeDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  lang: LangCode;
  schema: ChecklistSchema | null;
  visit: VisitState | null;
  onToggleBlock: (blockId: string, on: boolean) => Promise<void>;
}

export function ScopeDialog({
  open,
  onOpenChange,
  lang,
  schema,
  visit,
  onToggleBlock,
}: ScopeDialogProps) {
  const blocks = schema?.blocks || [];
  const titles = blocks.map((b) => b.title);
  const off = new Set(visit?.blocks_off || []);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        id="scopeModal"
        showCloseButton={false}
        className={cn(
          "flex max-h-[90dvh] w-[min(560px,calc(100vw-24px))] max-w-[560px] sm:max-w-[560px] flex-col gap-0 overflow-hidden rounded-xl border-border bg-card p-0 shadow-lg",
          open && "open"
        )}
      >
        <DialogHeader className="flex-row items-start justify-between gap-3 border-b border-border px-6 py-4 text-left">
          <div>
            <DialogTitle className="text-[16px] font-semibold tracking-[-0.02em]">
              {t(lang, "projectScope")}
            </DialogTitle>
            <DialogDescription className="mt-1 text-[13px] text-muted-foreground">
              {t(lang, "projectScopeDesc")}
            </DialogDescription>
          </div>
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            data-close="scopeModal"
            aria-label={t(lang, "close")}
            onClick={() => onOpenChange(false)}
          >
            <X className="h-4 w-4" />
          </Button>
        </DialogHeader>

        <div className="flex min-h-0 flex-1 flex-col gap-2.5 overflow-y-auto px-6 py-5">
          {/* Kibo Choicebox-inspired toggle cards per checklist block */}
          <div id="scope" className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {blocks.map((b) => {
              const dup = titles.filter((x) => x === b.title).length > 1;
              const name = dup
                ? `${b.title.replace(/^[^-]*\d+\s*-\s*/, "")} · ${b.segments[0]?.title || ""}`
                : b.title;
              const on = !off.has(b.id);
              const itemCount = b.segments.reduce(
                (acc, seg) => acc + seg.items.length,
                0
              );

              return (
                <button
                  key={b.id}
                  type="button"
                  data-scope={b.id}
                  data-on={on ? "0" : "1"}
                  onClick={() => onToggleBlock(b.id, !on)}
                  className={cn(
                    "scope-chip flex cursor-pointer items-center justify-between gap-2.5 rounded-xl border px-3.5 py-3 text-left transition-all",
                    on
                      ? "on border-success-border bg-success-bg/70 text-foreground shadow-xs"
                      : "border-dashed border-border bg-background text-muted-foreground hover:border-neutral-400 hover:bg-canvas"
                  )}
                >
                  <div className="min-w-0">
                    <div className="truncate text-[13px] font-semibold text-foreground">
                      {name}
                    </div>
                    <div className="text-[11.5px] text-muted-foreground">
                      {tf(lang, "itemsActive", { n: itemCount })}
                    </div>
                  </div>
                  <div
                    className={cn(
                      "grid h-6 w-6 shrink-0 place-items-center rounded-full border",
                      on
                        ? "border-success bg-success text-white"
                        : "border-border bg-background text-muted-foreground"
                    )}
                  >
                    {on ? (
                      <Check className="h-3.5 w-3.5 stroke-[2.5]" />
                    ) : (
                      <Plus className="h-3.5 w-3.5" />
                    )}
                  </div>
                </button>
              );
            })}
          </div>
        </div>

        <div className="flex items-center justify-end border-t border-border bg-canvas px-6 py-3.5">
          <Button
            type="button"
            size="sm"
            data-close="scopeModal"
            onClick={() => onOpenChange(false)}
          >
            {t(lang, "close")}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
