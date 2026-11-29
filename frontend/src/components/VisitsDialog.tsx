import { useEffect, useState } from "react";
import { FolderOpen, Plus, Trash2, X } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Empty,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from "@/components/ui/empty";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api } from "@/lib/api";
import { photoCountText, t } from "@/lib/i18n";
import type { LangCode, VisitState, VisitSummary } from "@/lib/types";
import { cn } from "@/lib/utils";

interface VisitsDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  lang: LangCode;
  visit: VisitState | null;
  onRenameVisit: (title: string) => Promise<void>;
  onSwitchVisit: (visitId: string) => Promise<void>;
  onDeleteVisit: (visitId: string) => Promise<void>;
  onCreateEmpty: () => Promise<void>;
}

export function VisitsDialog({
  open,
  onOpenChange,
  lang,
  visit,
  onRenameVisit,
  onSwitchVisit,
  onDeleteVisit,
  onCreateEmpty,
}: VisitsDialogProps) {
  const [titleInput, setTitleInput] = useState("");
  const [rows, setRows] = useState<VisitSummary[]>([]);
  const [notice, setNotice] = useState<string | null>(null);
  const [savingTitle, setSavingTitle] = useState(false);

  const loadList = async () => {
    try {
      const res = await api.listVisits();
      setRows(res.visits || []);
      setNotice(null);
    } catch (e) {
      setNotice(e instanceof Error ? e.message : t(lang, "sendFailed"));
    }
  };

  useEffect(() => {
    if (open) {
      setTitleInput(visit?.title || "");
      setNotice(null);
      loadList();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, visit?.id]);

  const handleSaveTitle = async () => {
    if (!visit) return;
    setSavingTitle(true);
    try {
      await onRenameVisit(titleInput.trim());
      await loadList();
      setNotice(null);
    } catch (e) {
      setNotice(e instanceof Error ? e.message : t(lang, "sendFailed"));
    } finally {
      setSavingTitle(false);
    }
  };

  const handleOpen = async (id: string) => {
    try {
      await onSwitchVisit(id);
      onOpenChange(false);
    } catch (e) {
      setNotice(e instanceof Error ? e.message : t(lang, "sendFailed"));
    }
  };

  const handleDelete = async (id: string) => {
    try {
      await onDeleteVisit(id);
      await loadList();
    } catch (e) {
      setNotice(e instanceof Error ? e.message : t(lang, "sendFailed"));
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        id="visitsModal"
        showCloseButton={false}
        className={cn(
          "flex max-h-[90dvh] w-[min(600px,calc(100vw-24px))] max-w-[600px] sm:max-w-[600px] flex-col gap-0 overflow-hidden rounded-xl border-border bg-card p-0 shadow-lg",
          open && "open"
        )}
      >
        <DialogHeader className="flex-row items-start justify-between gap-3 border-b border-border px-6 py-4 text-left">
          <div>
            <DialogTitle id="visitsModalTitle" className="text-[16px] font-semibold tracking-[-0.02em]">
              {t(lang, "visitsTitle")}
            </DialogTitle>
            <DialogDescription className="mt-1 text-[13px] text-muted-foreground">
              {t(lang, "visitsDesc")}
            </DialogDescription>
          </div>
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            data-close="visitsModal"
            aria-label={t(lang, "close")}
            onClick={() => onOpenChange(false)}
          >
            <X className="h-4 w-4" />
          </Button>
        </DialogHeader>

        <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-6 py-5">
          {/* Rename current visit */}
          <div className="flex flex-col gap-2">
            <Label htmlFor="visitTitleInput" className="text-[13px] font-medium">
              {t(lang, "currentVisit")}
            </Label>
            <div className="flex items-center gap-2">
              <Input
                id="visitTitleInput"
                type="text"
                maxLength={120}
                value={titleInput}
                onChange={(e) => setTitleInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") handleSaveTitle();
                }}
                placeholder={t(lang, "visitLabelPlaceholder")}
                className="h-9 flex-1 text-[13px]"
              />
              <Button
                id="btnSaveVisitTitle"
                type="button"
                variant="outline"
                size="sm"
                disabled={savingTitle}
                onClick={handleSaveTitle}
              >
                {t(lang, "save")}
              </Button>
            </div>
          </div>

          <div
            id="visitsNotice"
            hidden={!notice}
            className="modal-notice warn rounded-lg border border-warning-border bg-warning-bg px-3 py-2 text-[12.5px] font-medium text-warning-fg"
          >
            {notice || ""}
          </div>

          {/* Saved Visits List */}
          {rows.length > 0 ? (
            <div
              id="visitsList"
              className="flex flex-col overflow-hidden rounded-xl border border-border bg-card shadow-xs"
            >
              {rows.map((v) => {
                const isCur = v.id === visit?.id;
                const when = new Date((v.updated || v.created || 0) * 1000).toLocaleString(
                  lang,
                  {
                    month: "short",
                    day: "numeric",
                    hour: "2-digit",
                    minute: "2-digit",
                  }
                );
                const title = v.title || `${t(lang, "unnamedVisit")} · ${when}`;
                const conflicts = Number(v.counts?.conflict) || 0;
                return (
                  <div
                    key={v.id}
                    className={cn(
                      "flex items-center gap-2.5 border-b border-border px-3.5 py-2.5 last:border-b-0 transition-colors hover:bg-canvas",
                      isCur && "bg-canvas shadow-[inset_3px_0_0_var(--primary)]"
                    )}
                  >
                    <button
                      type="button"
                      data-open-visit={v.id}
                      onClick={() => handleOpen(v.id)}
                      className="flex min-w-0 flex-1 cursor-pointer flex-col gap-0.5 text-left"
                    >
                      <div className="flex min-w-0 items-center gap-2">
                        <span className="truncate text-[13.5px] font-semibold text-foreground">
                          {title}
                        </span>
                        {isCur && (
                          <Badge className="rounded-full px-2 py-0 text-[10.5px]">
                            {t(lang, "activeVisit")}
                          </Badge>
                        )}
                        {conflicts > 0 && (
                          <Badge
                            variant="outline"
                            className="rounded-full border-danger-border bg-danger-bg px-2 py-0 text-[10.5px] text-danger-fg"
                          >
                            {conflicts}{" "}
                            {conflicts === 1 ? t(lang, "conflict") : t(lang, "conflicts")}
                          </Badge>
                        )}
                      </div>
                      <div className="flex flex-wrap items-center gap-2 text-[12px] tabular-nums text-muted-foreground">
                        <span>
                          {v.done} / {v.total}
                        </span>
                        <span>·</span>
                        <span>{photoCountText(lang, Number(v.photo_count) || 0)}</span>
                        <span>·</span>
                        <span>{when}</span>
                      </div>
                    </button>

                    <Button
                      type="button"
                      variant="ghost"
                      size="icon-xs"
                      data-del-visit={v.id}
                      title={t(lang, "deleteVisit")}
                      aria-label={t(lang, "deleteVisit")}
                      onClick={(e) => {
                        e.stopPropagation();
                        handleDelete(v.id);
                      }}
                      className="h-7 w-7 shrink-0 text-muted-foreground hover:bg-danger-bg hover:text-danger-fg"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                );
              })}
            </div>
          ) : (
            <Empty className="border border-dashed border-border bg-canvas py-8">
              <EmptyHeader>
                <EmptyMedia variant="icon">
                  <FolderOpen className="h-5 w-5" />
                </EmptyMedia>
                <EmptyTitle>{t(lang, "noVisitsYet")}</EmptyTitle>
              </EmptyHeader>
            </Empty>
          )}
        </div>

        <div className="flex items-center justify-between gap-2 border-t border-border bg-canvas px-6 py-3.5">
          <Button
            id="btnNewEmptyFromVisits"
            type="button"
            variant="outline"
            size="sm"
            onClick={async () => {
              await onCreateEmpty();
              onOpenChange(false);
            }}
            className="gap-1.5"
          >
            <Plus className="h-3.5 w-3.5" />
            {t(lang, "newEmptyVisit")}
          </Button>
          <Button
            type="button"
            size="sm"
            data-close="visitsModal"
            onClick={() => onOpenChange(false)}
          >
            {t(lang, "close")}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
