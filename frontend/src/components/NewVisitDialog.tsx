import { useEffect, useRef, useState } from "react";
import { FileImage, FileText, Upload, X } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { photosSelectedText, t } from "@/lib/i18n";
import type { LangCode } from "@/lib/types";
import { cn } from "@/lib/utils";

interface NewVisitDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  lang: LangCode;
  onCreateEmpty: () => Promise<void>;
  onAnalyzeBatch: (fd: FormData) => Promise<void>;
}

export function NewVisitDialog({
  open,
  onOpenChange,
  lang,
  onCreateEmpty,
  onAnalyzeBatch,
}: NewVisitDialogProps) {
  const [title, setTitle] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [transcript, setTranscript] = useState("");
  const [transcriptFile, setTranscriptFile] = useState<File | null>(null);
  const [dragover, setDragover] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const photoInputRef = useRef<HTMLInputElement | null>(null);
  const trFileRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (open) setError(null);
  }, [open]);

  const mergeFiles = (incoming: File[]) => {
    setFiles((prev) => {
      const seen = new Set(prev.map((f) => `${f.name}:${f.size}:${f.lastModified}`));
      const next = [...prev];
      for (const f of incoming) {
        const key = `${f.name}:${f.size}:${f.lastModified}`;
        if (!seen.has(key)) {
          seen.add(key);
          next.push(f);
        }
      }
      return next;
    });
  };

  const reset = () => {
    setTitle("");
    setFiles([]);
    setTranscript("");
    setTranscriptFile(null);
    setError(null);
    if (photoInputRef.current) photoInputRef.current.value = "";
    if (trFileRef.current) trFileRef.current.value = "";
  };

  const handleAnalyze = async () => {
    setBusy(true);
    setError(null);
    try {
      const fd = new FormData();
      files.forEach((f) => fd.append("photos", f));
      fd.append("title", title.trim());
      fd.append("transcript", transcript);
      if (transcriptFile) fd.append("transcript_file", transcriptFile);
      await onAnalyzeBatch(fd);
      reset();
      onOpenChange(false);
    } catch (e) {
      setError(e instanceof Error ? e.message : t(lang, "sendFailed"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        id="newModal"
        showCloseButton={false}
        className={cn(
          "flex max-h-[90dvh] w-[min(600px,calc(100vw-24px))] max-w-[600px] sm:max-w-[600px] flex-col gap-0 overflow-hidden rounded-xl border-border bg-card p-0 shadow-lg",
          open && "open"
        )}
      >
        <DialogHeader className="flex-row items-start justify-between gap-3 border-b border-border px-6 py-4 text-left">
          <div>
            <DialogTitle id="newModalTitle" className="text-[16px] font-semibold tracking-[-0.02em]">
              {t(lang, "modalTitle")}
            </DialogTitle>
            <DialogDescription className="mt-1 text-[13px] text-muted-foreground">
              {t(lang, "modalDesc")}
            </DialogDescription>
          </div>
          <Button
            id="btnCloseModal"
            type="button"
            variant="ghost"
            size="icon-sm"
            aria-label="Close dialog"
            onClick={() => onOpenChange(false)}
          >
            <X className="h-4 w-4" />
          </Button>
        </DialogHeader>

        <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-6 py-5">
          {error && (
            <div className="rounded-lg border border-danger-border bg-danger-bg px-3 py-2 text-[12.5px] font-medium text-danger-fg">
              {error}
            </div>
          )}

          {/* Customer / Address */}
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="newVisitTitle" className="text-[13px] font-medium">
              {t(lang, "visitLabel")}
            </Label>
            <Input
              id="newVisitTitle"
              type="text"
              maxLength={120}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder={t(lang, "visitLabelPlaceholder")}
              className="h-9 text-[13px]"
            />
          </div>

          {/* Drag-and-Drop Photo Dropzone (Dice UI / Kibo Dropzone pattern) */}
          <div className="flex flex-col gap-2">
            <span className="text-[13px] font-medium text-foreground">
              {t(lang, "sitePhotos")}
            </span>
            <label
              id="drop"
              htmlFor="photoInput"
              onDragOver={(e) => {
                e.preventDefault();
                setDragover(true);
              }}
              onDragLeave={() => setDragover(false)}
              onDrop={(e) => {
                e.preventDefault();
                setDragover(false);
                const allDropped = [...e.dataTransfer.files];
                const dropped = allDropped.filter((f) => f.type.startsWith("image/"));
                const skipped = allDropped.filter((f) => !f.type.startsWith("image/"));
                if (dropped.length) {
                  mergeFiles(dropped);
                  setError(null);
                }
                if (skipped.length) {
                  setError(
                    `${t(lang, "dropSub")}: ${skipped.map((f) => f.name).join(", ")}`
                  );
                }
              }}
              className={cn(
                "flex cursor-pointer flex-col items-center gap-2 rounded-xl border-[1.5px] border-dashed px-4 py-6 text-center transition-colors",
                dragover
                  ? "border-primary bg-secondary"
                  : "border-neutral-300 bg-canvas hover:border-primary/60 hover:bg-secondary/70"
              )}
            >
              <div className="grid h-9 w-9 place-items-center rounded-lg border border-border bg-background text-foreground shadow-xs">
                <Upload className="h-4 w-4" />
              </div>
              <span className="text-[13px] font-medium text-foreground">
                {t(lang, "dropTitle")}
              </span>
              <span className="text-[12px] text-muted-foreground">
                {t(lang, "dropSub")}
              </span>
              <input
                ref={photoInputRef}
                type="file"
                id="photoInput"
                accept="image/*"
                multiple
                onChange={(e) => {
                  const picked = [...(e.target.files || [])];
                  if (picked.length) {
                    mergeFiles(picked);
                    setError(null);
                  }
                  e.target.value = "";
                }}
                className="hidden"
              />
            </label>

            {files.length > 0 && (
              <div id="photoCount" className="flex flex-col gap-1.5">
                <span className="text-[12px] font-medium text-foreground">
                  {photosSelectedText(lang, files.length)}
                </span>
                <div className="flex flex-wrap gap-1.5">
                  {files.map((f, i) => (
                    <Badge
                      key={`${f.name}-${i}`}
                      variant="secondary"
                      className="gap-1 rounded-md border border-border pr-1 text-[11px] font-normal"
                    >
                      <FileImage className="h-3 w-3 text-muted-foreground" />
                      <span className="max-w-[160px] truncate">{f.name}</span>
                      <button
                        type="button"
                        onClick={() =>
                          setFiles((prev) => prev.filter((_, idx) => idx !== i))
                        }
                        className="ml-0.5 rounded p-0.5 hover:bg-border/60"
                      >
                        <X className="h-2.5 w-2.5" />
                      </button>
                    </Badge>
                  ))}
                </div>
              </div>
            )}
          </div>

          {/* Meeting Transcript */}
          <div className="flex flex-col gap-2">
            <Label htmlFor="transcriptInput" className="text-[13px] font-medium">
              {t(lang, "meetingTranscript")}
            </Label>
            <Textarea
              id="transcriptInput"
              value={transcript}
              onChange={(e) => setTranscript(e.target.value)}
              placeholder={t(lang, "transcriptPlaceholder")}
              className="min-h-[130px] text-[13px]"
            />
            <div className="flex items-center gap-2">
              <FileText className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
              <input
                ref={trFileRef}
                type="file"
                id="transcriptFile"
                accept=".txt,.md,.json"
                onChange={(e) => setTranscriptFile(e.target.files?.[0] || null)}
                className="min-w-0 flex-1 text-[12px] text-muted-foreground file:mr-2.5 file:cursor-pointer file:rounded-md file:border file:border-border file:bg-background file:px-2.5 file:py-1 file:text-[12px] file:font-medium file:text-foreground hover:file:bg-accent"
              />
              {transcriptFile && (
                <Button
                  type="button"
                  variant="ghost"
                  size="icon-xs"
                  aria-label={t(lang, "clear")}
                  onClick={() => {
                    setTranscriptFile(null);
                    if (trFileRef.current) trFileRef.current.value = "";
                  }}
                  className="h-6 w-6 shrink-0 text-muted-foreground hover:text-foreground"
                >
                  <X className="h-3.5 w-3.5" />
                </Button>
              )}
            </div>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border bg-canvas px-6 py-3.5">
          <Button
            id="btnEmpty"
            type="button"
            variant="ghost"
            size="sm"
            onClick={async () => {
              reset();
              onOpenChange(false);
              await onCreateEmpty();
            }}
          >
            {t(lang, "startEmpty")}
          </Button>
          <div className="flex items-center gap-2">
            <Button
              id="btnCancel"
              type="button"
              variant="outline"
              size="sm"
              onClick={() => onOpenChange(false)}
            >
              {t(lang, "cancel")}
            </Button>
            <Button
              id="btnAnalyze"
              type="button"
              size="sm"
              disabled={busy}
              onClick={handleAnalyze}
            >
              {t(lang, "analyzeVisit")}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
