import { Fragment, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  Camera,
  Check,
  CheckCircle2,
  ClipboardCopy,
  Copy,
  Download,
  FileWarning,
  Info,
  MessageSquareShare,
  Printer,
  Search,
  Send,
  X,
} from "lucide-react";
import { CircularProgress } from "@/components/CircularProgress";
import { Alert, AlertDescription } from "@/components/ui/alert";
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
  InputGroup,
  InputGroupAddon,
  InputGroupButton,
  InputGroupInput,
} from "@/components/ui/input-group";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import {
  cleanLabel,
  fmtDisplayValue,
  photoCountText,
  t,
  tf,
} from "@/lib/i18n";
import type {
  ChecklistSchema,
  ItemResult,
  ItemStatus,
  LangCode,
  SchemaItem,
  VisitState,
} from "@/lib/types";
import { cn } from "@/lib/utils";

interface ReportDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  lang: LangCode;
  tr: (text: string) => string;
  schema: ChecklistSchema | null;
  visit: VisitState | null;
  onJumpToItem: (itemId: string) => void;
  onOpenLightbox: (src: string, photoName?: string) => void;
  onError?: (msg: string) => void;
}

function statusBadgeTone(s: ItemStatus): string {
  switch (s) {
    case "filled":
      return "border-success-border bg-success-bg text-success-fg";
    case "conflict":
      return "border-danger-border bg-danger-bg text-danger-fg";
    case "needs human":
      return "border-warning-border bg-warning-bg text-warning-fg";
    case "not possible":
      return "border-info-border bg-info-bg text-info-fg";
    default:
      return "border-border bg-secondary text-muted-foreground";
  }
}

function statusText(lang: LangCode, s: ItemStatus): string {
  switch (s) {
    case "filled":
      return t(lang, "filled");
    case "missing":
      return t(lang, "missing");
    case "conflict":
      return t(lang, "conflict");
    case "needs human":
      return t(lang, "needsReview");
    case "not possible":
      return t(lang, "notPossible");
    default:
      return s;
  }
}

export function ReportDialog({
  open,
  onOpenChange,
  lang,
  tr,
  schema,
  visit,
  onJumpToItem,
  onOpenLightbox,
  onError,
}: ReportDialogProps) {
  const [activeTab, setActiveTab] = useState<"answers" | "flags" | "payload">("answers");
  const [tableQuery, setTableQuery] = useState("");
  const [tableFilter, setTableFilter] = useState<"all" | "open" | "conflict" | "review" | "filled">("all");
  const [followupLoading, setFollowupLoading] = useState(false);
  const [followupText, setFollowupText] = useState<string | null>(null);
  const [followupCopied, setFollowupCopied] = useState(false);
  const [pushLoading, setPushLoading] = useState(false);
  const [pushResult, setPushResult] = useState<{
    sent: boolean;
    answers: number;
    status?: number | string;
    target: string | null;
    payload?: unknown;
    error?: boolean;
  } | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [isWide, setIsWide] = useState(() =>
    typeof window !== "undefined" ? window.matchMedia("(min-width: 640px)").matches : true
  );

  useEffect(() => {
    const mq = window.matchMedia("(min-width: 640px)");
    const onChange = (e: MediaQueryListEvent) => setIsWide(e.matches);
    setIsWide(mq.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  // Clear visit-specific generated outputs whenever the visit, its version, or language changes
  useEffect(() => {
    setFollowupText(null);
    setFollowupCopied(false);
    setPushResult(null);
  }, [visit?.id, visit?.version, lang]);

  // Reset tab & table filters when switching visits or closing the report
  useEffect(() => {
    if (!open) {
      setActiveTab("answers");
      setTableQuery("");
      setTableFilter("all");
    }
  }, [open, visit?.id]);

  const itemLookup = useMemo(() => {
    const map = new Map<string, SchemaItem>();
    if (!schema) return map;
    for (const b of schema.blocks) {
      for (const seg of b.segments) {
        for (const it of seg.items) map.set(it.id, it);
      }
    }
    return map;
  }, [schema]);

  const sections = useMemo(() => {
    if (!schema || !visit) return [];
    const items = visit.result.items || {};
    const q = tableQuery.trim().toLowerCase();
    const out: Array<{
      segId: string;
      title: string;
      rows: Array<{ it: SchemaItem; r: ItemResult }>;
    }> = [];

    for (const b of schema.blocks) {
      for (const seg of b.segments) {
        const rows = seg.items
          .filter((it) => items[it.id])
          .map((it) => ({ it, r: items[it.id] }))
          .filter(({ it, r }) => {
            if (tableFilter === "open" && ["filled", "not possible"].includes(r.status))
              return false;
            if (tableFilter === "conflict" && r.status !== "conflict")
              return false;
            if (tableFilter === "review" && r.status !== "needs human")
              return false;
            if (tableFilter === "filled" && !["filled", "not possible"].includes(r.status))
              return false;
            if (q) {
              const hay = `${it.label} ${seg.title} ${Array.isArray(r.value) ? r.value.join(" ") : (r.value ?? "")}`.toLowerCase();
              if (!hay.includes(q)) return false;
            }
            return true;
          });
        if (rows.length) out.push({ segId: seg.id, title: seg.title, rows });
      }
    }
    return out;
  }, [schema, visit, tableQuery, tableFilter]);

  if (!visit || !schema) return null;

  const items = visit.result.items || {};
  const counts = visit.counts || {
    filled: 0,
    missing: 0,
    conflict: 0,
    "needs human": 0,
    "not possible": 0,
  };
  const asked = Object.keys(items);
  const done = asked.filter((id) =>
    ["filled", "not possible"].includes(items[id].status)
  ).length;
  const rd = visit.readiness || {
    status: "blocked" as const,
    score: 0,
    key_done: 0,
    key_total: 0,
    optional_open: 0,
    blockers: [],
  };
  const rdTitle =
    rd.status === "ready"
      ? t(lang, "readyQuote")
      : rd.status === "needs_review"
        ? t(lang, "readyReview")
        : t(lang, "readyBlocked");
  const flags = visit.result.flags || [];

  const handleFollowup = async () => {
    setFollowupLoading(true);
    try {
      const d = await api.getFollowup(visit.id, lang);
      if (d?.text) {
        setFollowupText(d.text);
        try {
          await navigator.clipboard?.writeText(d.text);
          setFollowupCopied(true);
          setTimeout(() => setFollowupCopied(false), 2500);
        } catch {
          // clipboard optional
        }
      }
    } catch (e) {
      onError?.(e instanceof Error ? e.message : t(lang, "sendFailed"));
    } finally {
      setFollowupLoading(false);
    }
  };

  const handleCopyFollowup = async () => {
    if (!followupText) return;
    try {
      await navigator.clipboard?.writeText(followupText);
    } catch {
      // ignore
    }
    setFollowupCopied(true);
    setTimeout(() => setFollowupCopied(false), 2500);
  };

  const handlePush = async () => {
    setPushLoading(true);
    try {
      const r = await api.pushToReonic(visit.id);
      setPushResult(r);
      setActiveTab("payload");
    } catch {
      setPushResult({ sent: false, answers: 0, target: null, error: true });
      setActiveTab("payload");
    } finally {
      setPushLoading(false);
    }
  };

  const copyCode = (it: SchemaItem) => {
    if (!it.code) return;
    const full = it.code + (it.part ? "/" + it.part : "");
    navigator.clipboard?.writeText(full)?.catch(() => {});
    setCopiedId(it.id);
    setTimeout(() => setCopiedId(null), 1000);
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        id="reportModal"
        showCloseButton={false}
        className={cn(
          "print-only-report flex max-h-[90dvh] w-[min(980px,calc(100vw-24px))] max-w-[980px] sm:max-w-[980px] flex-col gap-0 overflow-hidden rounded-xl border-border bg-card p-0 shadow-lg",
          open && "open"
        )}
      >
        <div id="reportCard" className="flex min-h-0 flex-1 flex-col overflow-hidden">
          {/* Sticky Dialog Header */}
          <DialogHeader className="flex-row items-start justify-between gap-4 border-b border-border bg-card px-6 py-4 text-left">
            <div className="min-w-0">
              <DialogTitle className="dialog-title text-[16px] font-semibold tracking-[-0.02em] text-foreground">
                {visit.title
                  ? `${t(lang, "reportTitle")} · ${visit.title}`
                  : t(lang, "reportTitle")}
              </DialogTitle>
              <DialogDescription className="mt-0.5 text-[12.5px] text-muted-foreground tabular-nums">
                {new Date().toLocaleString(lang)} ·{" "}
                {tf(lang, "questionsDone", { d: done, total: asked.length })}
              </DialogDescription>
            </div>
            <Button
              id="rX"
              type="button"
              variant="ghost"
              size="icon-sm"
              aria-label={t(lang, "close")}
              onClick={() => onOpenChange(false)}
              className="no-print shrink-0"
            >
              <X className="h-4 w-4" />
            </Button>
          </DialogHeader>

          {/* Scrollable Body */}
          <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-6 py-4">
            {/* Hero Readiness Card (Dice UI CircularProgress + Blocker Chips + Follow-up) */}
            <div
              id="rReadyCard"
              className={cn(
                "flex flex-col gap-3 rounded-xl border p-4",
                rd.status === "ready" && "border-success-border bg-success-bg",
                rd.status === "needs_review" && "border-warning-border bg-warning-bg",
                rd.status === "blocked" && "border-danger-border bg-danger-bg"
              )}
            >
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex min-w-0 items-center gap-3.5">
                  <CircularProgress
                    value={rd.score}
                    size={50}
                    strokeWidth={4}
                    tone={rd.status}
                    className="rounded-full bg-background shadow-xs"
                  />
                  <div className="min-w-0">
                    <div
                      className={cn(
                        "text-[15px] font-semibold tracking-[-0.015em]",
                        rd.status === "ready" && "text-success-fg",
                        rd.status === "needs_review" && "text-warning-fg",
                        rd.status === "blocked" && "text-danger-fg"
                      )}
                    >
                      {rdTitle}
                    </div>
                    <div className="text-[12.5px] text-muted-foreground tabular-nums">
                      {tf(lang, "readySub", {
                        kd: rd.key_done,
                        kt: rd.key_total,
                        opt: rd.optional_open,
                      })}
                    </div>
                  </div>
                </div>

                <Button
                  id="rFollowup"
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={followupLoading}
                  onClick={handleFollowup}
                  className="no-print gap-1.5 bg-background shadow-xs"
                >
                  <MessageSquareShare className="h-3.5 w-3.5" />
                  <span>{t(lang, "followupBtn")}</span>
                </Button>
              </div>

              {/* Clickable Offer Blocker Chips */}
              {rd.blockers.length > 0 && (
                <div className="flex flex-wrap gap-1.5">
                  {rd.blockers.map((b) => {
                    const schemaIt = itemLookup.get(b.item_id);
                    const isPhotoBlocker = (schemaIt?.type || b.type) === "image";
                    return (
                      <button
                        key={b.item_id}
                        type="button"
                        data-report-jump={b.item_id}
                        onClick={() => {
                          onOpenChange(false);
                          onJumpToItem(b.item_id);
                        }}
                        className="inline-flex items-center gap-1.5 rounded-md border border-border bg-background px-2.5 py-1 text-left text-[12px] font-medium text-foreground shadow-xs transition-colors hover:border-primary"
                      >
                        {isPhotoBlocker && (
                          <Camera className="h-3 w-3 shrink-0 text-muted-foreground" />
                        )}
                        <span>
                          {cleanLabel(schemaIt?.label || b.label)}
                        </span>
                        <span
                          className={cn(
                            "text-[10.5px] font-semibold",
                            b.status === "conflict"
                              ? "text-danger-fg"
                              : "text-muted-foreground"
                          )}
                        >
                          {statusText(lang, b.status)}
                        </span>
                      </button>
                    );
                  })}
                </div>
              )}

              {/* Homeowner Follow-up Box */}
              {followupText !== null && (
                <div
                  id="followupBox"
                  className="no-print flex flex-col gap-2 border-t border-border/70 pt-3"
                >
                  <Textarea
                    id="followupText"
                    value={followupText}
                    onChange={(e) => setFollowupText(e.target.value)}
                    className="min-h-[150px] bg-background text-[12.5px] leading-relaxed"
                  />
                  <div className="flex items-center justify-between gap-2">
                    <span
                      id="followupStatus"
                      className="text-[12px] font-medium text-success-fg"
                    >
                      {followupCopied ? t(lang, "followupCopied") : ""}
                    </span>
                    <Button
                      id="btnCopyFollowup"
                      type="button"
                      size="sm"
                      onClick={handleCopyFollowup}
                      className="h-7 gap-1.5 text-xs"
                    >
                      {followupCopied ? (
                        <Check className="h-3.5 w-3.5" />
                      ) : (
                        <ClipboardCopy className="h-3.5 w-3.5" />
                      )}
                      {t(lang, "copyFollowup")}
                    </Button>
                  </div>
                </div>
              )}
            </div>

            {/* 4-Column shadcn KPI Stat Cards (Dashboard-01 / Dice UI Stat pattern) */}
            <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
              <div className="flex flex-col gap-1 rounded-xl border border-border bg-card px-3.5 py-3 shadow-xs">
                <div className="flex items-center justify-between text-[11.5px] font-medium text-muted-foreground">
                  <span>{t(lang, "filled")}</span>
                  <span className="h-2 w-2 rounded-full bg-success" />
                </div>
                <div className="font-mono text-xl font-semibold tabular-nums text-foreground">
                  {counts.filled}
                </div>
              </div>

              <div className="flex flex-col gap-1 rounded-xl border border-border bg-card px-3.5 py-3 shadow-xs">
                <div className="flex items-center justify-between text-[11.5px] font-medium text-muted-foreground">
                  <span>{t(lang, "missing")}</span>
                  <span className="h-2 w-2 rounded-full bg-neutral-400" />
                </div>
                <div className="font-mono text-xl font-semibold tabular-nums text-foreground">
                  {counts.missing}
                </div>
              </div>

              <div
                className={cn(
                  "flex flex-col gap-1 rounded-xl border px-3.5 py-3 shadow-xs",
                  counts.conflict > 0
                    ? "border-danger-border bg-danger-bg/60"
                    : "border-border bg-card"
                )}
              >
                <div className="flex items-center justify-between text-[11.5px] font-medium text-muted-foreground">
                  <span>{t(lang, "conflicts")}</span>
                  <span className="h-2 w-2 rounded-full bg-destructive" />
                </div>
                <div
                  className={cn(
                    "font-mono text-xl font-semibold tabular-nums",
                    counts.conflict > 0 ? "text-danger-fg" : "text-foreground"
                  )}
                >
                  {counts.conflict}
                </div>
              </div>

              <div className="flex flex-col gap-1 rounded-xl border border-border bg-card px-3.5 py-3 shadow-xs">
                <div className="flex items-center justify-between text-[11.5px] font-medium text-muted-foreground">
                  <span>
                    {t(lang, "needHuman")} / {t(lang, "notPossible")}
                  </span>
                  <span className="h-2 w-2 rounded-full bg-warning" />
                </div>
                <div className="flex items-baseline gap-2 font-mono text-xl font-semibold tabular-nums">
                  <span className={counts["needs human"] > 0 ? "text-warning-fg" : "text-foreground"}>
                    {counts["needs human"]}
                  </span>
                  <span className="text-xs font-normal text-muted-foreground">
                    · {counts["not possible"]} N/A
                  </span>
                </div>
              </div>
            </div>

            {/* Tabbed Report Sections (Answers immediately visible without scrolling past walls of alerts!) */}
            <Tabs
              value={activeTab}
              onValueChange={(v) => setActiveTab(v as "answers" | "flags" | "payload")}
              className="flex min-h-0 flex-1 flex-col gap-3"
            >
              <div className="no-print flex flex-wrap items-center justify-between gap-2">
                <TabsList className="h-9 bg-muted p-1">
                  <TabsTrigger value="answers" className="gap-1.5 text-xs">
                    <span>{t(lang, "tabAnswers")}</span>
                    <span className="font-mono text-[10.5px] text-muted-foreground">
                      {asked.length}
                    </span>
                  </TabsTrigger>
                  <TabsTrigger value="flags" className="gap-1.5 text-xs">
                    <span>{t(lang, "tabFlags")}</span>
                    <span
                      className={cn(
                        "rounded-full px-1.5 font-mono text-[10.5px]",
                        flags.some((f) => f.level === "high")
                          ? "bg-danger-bg text-danger-fg"
                          : "text-muted-foreground"
                      )}
                    >
                      {flags.length}
                    </span>
                  </TabsTrigger>
                  <TabsTrigger value="payload" className="gap-1.5 text-xs">
                    <span>{t(lang, "tabPayload")}</span>
                  </TabsTrigger>
                </TabsList>

                {activeTab === "answers" && (
                  <div className="flex flex-wrap items-center gap-1.5">
                    <InputGroup className="h-8 w-[200px] rounded-lg bg-background">
                      <InputGroupAddon align="inline-start">
                        <Search className="h-3.5 w-3.5 text-muted-foreground" />
                      </InputGroupAddon>
                      <InputGroupInput
                        value={tableQuery}
                        onChange={(e) => setTableQuery(e.target.value)}
                        placeholder={t(lang, "searchChecklist")}
                        className="h-8 text-xs"
                      />
                      {tableQuery && (
                        <InputGroupAddon align="inline-end">
                          <InputGroupButton
                            size="icon-xs"
                            onClick={() => setTableQuery("")}
                          >
                            <X className="h-3 w-3" />
                          </InputGroupButton>
                        </InputGroupAddon>
                      )}
                    </InputGroup>

                    {(
                      counts["needs human"] > 0
                        ? (["all", "open", "conflict", "review", "filled"] as const)
                        : (["all", "open", "conflict", "filled"] as const)
                    ).map((f) => (
                      <button
                        key={f}
                        type="button"
                        onClick={() => setTableFilter(f)}
                        className={cn(
                          "h-7 rounded-full border px-2.5 text-[11.5px] font-medium transition-colors",
                          tableFilter === f
                            ? "border-primary bg-primary text-primary-foreground"
                            : "border-border bg-background text-muted-foreground hover:text-foreground"
                        )}
                      >
                        {f === "all"
                          ? t(lang, "all")
                          : f === "open"
                            ? t(lang, "openFilter")
                            : f === "conflict"
                              ? t(lang, "conflicts")
                              : f === "review"
                                ? t(lang, "needsReview")
                                : t(lang, "filled")}
                      </button>
                    ))}
                  </div>
                )}
              </div>

              {/* TAB 1: Answers Data Table */}
              <TabsContent value="answers" className="m-0">
                <div className="r-table-wrap min-h-[260px] overflow-x-auto rounded-xl border border-border bg-card">
                  <Table className="r-table text-[12.5px]">
                    <TableHeader className="bg-canvas">
                      <TableRow>
                        <TableHead className="w-[32%] text-[11.5px] font-medium text-muted-foreground">
                          {t(lang, "question")}
                        </TableHead>
                        <TableHead className={cn("text-[11.5px] font-medium text-muted-foreground", isWide ? "w-[24%]" : "w-[44%]")}>
                          {t(lang, "answer")}
                        </TableHead>
                        <TableHead className={cn("text-[11.5px] font-medium text-muted-foreground", isWide ? "w-[14%]" : "w-[24%]")}>
                          {t(lang, "statusCol")}
                        </TableHead>
                        {isWide && (
                          <TableHead className="w-[30%] text-[11.5px] font-medium text-muted-foreground">
                            {t(lang, "evidence")}
                          </TableHead>
                        )}
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {sections.length === 0 ? (
                        <TableRow>
                          <TableCell colSpan={isWide ? 4 : 3} className="py-10 text-center">
                            <div className="flex flex-col items-center gap-2">
                              <span className="text-[13px] font-medium text-foreground">
                                {t(lang, "noMatches")}
                              </span>
                              <span className="text-[12px] text-muted-foreground">
                                {t(lang, "noMatchesDesc")}
                              </span>
                              {(tableQuery || tableFilter !== "all") && (
                                <Button
                                  type="button"
                                  variant="outline"
                                  size="sm"
                                  onClick={() => {
                                    setTableQuery("");
                                    setTableFilter("all");
                                  }}
                                  className="mt-1 h-7 text-xs"
                                >
                                  {t(lang, "clearFilters")}
                                </Button>
                              )}
                            </div>
                          </TableCell>
                        </TableRow>
                      ) : (
                        sections.map((sec) => (
                        <Fragment key={sec.segId}>
                          <TableRow
                            className="bg-canvas/70 hover:bg-canvas/70"
                          >
                            <TableCell
                              colSpan={isWide ? 4 : 3}
                              className="py-2 text-[11px] font-semibold uppercase tracking-[0.05em] text-muted-foreground"
                            >
                              {sec.title}
                            </TableCell>
                          </TableRow>
                          {sec.rows.map(({ it, r }) => {
                            const empty =
                              r.value == null ||
                              r.value === "" ||
                              (Array.isArray(r.value) && r.value.length === 0);
                            const renderEvidence = () => (
                              <div className="flex flex-wrap items-start gap-1.5">
                                {(r.evidence || []).map((e, idx) => {
                                  if (e.type === "photo" && e.file) {
                                    const url = api.photoUrl(visit.id, e.file);
                                    return (
                                      <img
                                        key={`rep-p-${idx}`}
                                        src={url}
                                        alt={e.file}
                                        onClick={() => onOpenLightbox(url, e.file)}
                                        className="h-[34px] w-[46px] cursor-zoom-in rounded-sm border border-border object-cover"
                                      />
                                    );
                                  }
                                  if (e.type === "signature" && e.item_id) {
                                    const sigUrl = api.signatureUrl(
                                      visit.id,
                                      e.item_id,
                                      visit.version
                                    );
                                    return (
                                      <div key={`rep-s-${idx}`} className="flex flex-col gap-0.5">
                                        <img
                                          src={sigUrl}
                                          alt="Signature"
                                          onClick={() => onOpenLightbox(sigUrl)}
                                          className="r-sig-img h-[42px] max-w-[140px] cursor-zoom-in rounded-sm border border-border bg-white object-contain px-1.5 py-0.5"
                                        />
                                        {e.signer && (
                                          <span className="text-[11px] text-muted-foreground">
                                            {e.signer}
                                          </span>
                                        )}
                                      </div>
                                    );
                                  }
                                  if (e.type === "transcript" && e.quote) {
                                    return (
                                      <div
                                        key={`rep-t-${idx}`}
                                        className="text-[11.5px] leading-snug text-muted-foreground"
                                      >
                                        <span className="font-mono">#{e.segment}</span>{" "}
                                        “{e.quote}”
                                        {e.translation && (
                                          <i className="ml-1 text-foreground/75">
                                            → {e.translation}
                                          </i>
                                        )}
                                      </div>
                                    );
                                  }
                                  if (e.type === "human") {
                                    return (
                                      <div
                                        key={`rep-h-${idx}`}
                                        className="text-[11.5px] text-muted-foreground"
                                      >
                                        {e.note ? tr(e.note) : t(lang, "confirmed")}
                                      </div>
                                    );
                                  }
                                  return null;
                                })}
                              </div>
                            );
                            return (
                              <TableRow key={it.id} className="align-top">
                                <TableCell className="whitespace-normal font-medium text-foreground">
                                  <div className="flex flex-col items-start gap-1">
                                    <button
                                      type="button"
                                      onClick={() => {
                                        onOpenChange(false);
                                        onJumpToItem(it.id);
                                      }}
                                      className="text-left hover:underline"
                                    >
                                      {it.label}
                                    </button>
                                    {it.code && (
                                      <button
                                        type="button"
                                        onClick={() => copyCode(it)}
                                        className="inline-flex items-center gap-0.5 rounded border border-border bg-secondary px-1.5 py-0 font-mono text-[10px] font-medium text-muted-foreground hover:text-foreground"
                                      >
                                        <Copy className="h-2.5 w-2.5" />
                                        {copiedId === it.id
                                          ? t(lang, "copied")
                                          : `#${it.code.slice(0, 8)}`}
                                      </button>
                                    )}
                                  </div>
                                </TableCell>

                                <TableCell className="whitespace-normal">
                                  {r.status === "not possible" ? (
                                    <span className="font-medium text-info-fg">
                                      {t(lang, "notPossible")}:{" "}
                                      {tr(
                                        (r.note || "").replace(
                                          /^Not possible on site: /,
                                          ""
                                        )
                                      )}
                                    </span>
                                  ) : it.type === "image" ? (
                                    empty ? (
                                      <span className="text-muted-foreground">—</span>
                                    ) : (
                                      <span className="font-medium text-foreground">
                                        {photoCountText(
                                          lang,
                                          Array.isArray(r.value) ? r.value.length : 1
                                        )}
                                      </span>
                                    )
                                  ) : empty ? (
                                    <span className="text-muted-foreground">—</span>
                                  ) : (
                                    <span className="font-medium text-foreground">
                                      {fmtDisplayValue(it.option_labels, r.value)}
                                    </span>
                                  )}
                                  {r.note && r.status !== "not possible" && (
                                    <div className="mt-0.5 text-[11.5px] text-muted-foreground">
                                      {tr(r.note)}
                                    </div>
                                  )}
                                  {!isWide && (r.evidence || []).length > 0 && (
                                    <div className="mt-1.5">{renderEvidence()}</div>
                                  )}
                                </TableCell>

                                <TableCell>
                                  <Badge
                                    variant="outline"
                                    className={cn(
                                      "rounded-full text-[11px] font-medium",
                                      statusBadgeTone(r.status)
                                    )}
                                  >
                                    {statusText(lang, r.status)}
                                  </Badge>
                                </TableCell>

                                {isWide && (
                                  <TableCell className="whitespace-normal">
                                    {renderEvidence()}
                                  </TableCell>
                                )}
                              </TableRow>
                            );
                          })}
                        </Fragment>
                      ))
                      )}
                    </TableBody>
                  </Table>
                </div>
              </TabsContent>

              {/* TAB 2: Planner Flags */}
              <TabsContent value="flags" className="m-0">
                <div className="flex flex-col gap-2">
                  {flags.length === 0 ? (
                    <Alert className="border-success-border bg-success-bg text-success-fg">
                      <CheckCircle2 className="h-4 w-4" />
                      <AlertDescription className="text-success-fg">
                        {t(lang, "noWarnings")}
                      </AlertDescription>
                    </Alert>
                  ) : (
                    flags.map((f, idx) => (
                      <button
                        key={`flg-${idx}`}
                        type="button"
                        disabled={!f.item_id}
                        onClick={() => {
                          if (!f.item_id) return;
                          onOpenChange(false);
                          onJumpToItem(f.item_id);
                        }}
                        className={cn(
                          "flex w-full items-start gap-2.5 rounded-lg border px-3.5 py-2.5 text-left text-[13px] leading-snug transition-colors",
                          f.level === "high" &&
                            "border-danger-border bg-danger-bg text-danger-fg hover:bg-[#fee2e2]",
                          f.level === "medium" &&
                            "border-warning-border bg-warning-bg text-warning-fg hover:bg-[#fef3c7]",
                          f.level === "low" &&
                            "border-border bg-card text-muted-foreground hover:bg-canvas",
                          !f.item_id && "cursor-default"
                        )}
                      >
                        {f.level === "high" ? (
                          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                        ) : f.level === "medium" ? (
                          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                        ) : (
                          <Info className="mt-0.5 h-4 w-4 shrink-0" />
                        )}
                        <span className="flex-1">{tr(f.text)}</span>
                        {f.source && (
                          <Badge
                            variant="secondary"
                            className="shrink-0 rounded-full text-[10.5px] font-medium"
                          >
                            {f.source}
                          </Badge>
                        )}
                      </button>
                    ))
                  )}
                </div>
              </TabsContent>

              {/* TAB 3: Reonic Payload */}
              <TabsContent value="payload" className="m-0">
                <div id="pushResult" className="flex flex-col gap-3">
                  {!pushResult ? (
                    <div className="flex flex-col items-center justify-center gap-3 rounded-xl border border-dashed border-border bg-canvas px-6 py-10 text-center">
                      <FileWarning className="h-6 w-6 text-muted-foreground" />
                      <p className="max-w-md text-[13px] text-muted-foreground">
                        {t(lang, "payloadEmptyHint")}
                      </p>
                      <Button
                        type="button"
                        size="sm"
                        disabled={pushLoading}
                        onClick={handlePush}
                        className="gap-1.5"
                      >
                        <Send className="h-3.5 w-3.5" />
                        {t(lang, "sendToReonic")}
                      </Button>
                    </div>
                  ) : pushResult.error ? (
                    <Alert variant="destructive">
                      <AlertCircle className="h-4 w-4" />
                      <AlertDescription>{t(lang, "sendFailed")}</AlertDescription>
                    </Alert>
                  ) : pushResult.sent ? (
                    <Alert className="border-success-border bg-success-bg text-success-fg">
                      <CheckCircle2 className="h-4 w-4" />
                      <AlertDescription className="text-success-fg">
                        {tf(lang, "sentN", { n: pushResult.answers })}
                      </AlertDescription>
                    </Alert>
                  ) : pushResult.target ? (
                    <Alert variant="destructive">
                      <AlertCircle className="h-4 w-4" />
                      <AlertDescription>
                        {tf(lang, "reonicAnswered", { s: String(pushResult.status ?? "") })}
                      </AlertDescription>
                    </Alert>
                  ) : (
                    <>
                      <div className="text-[12px] font-semibold uppercase tracking-[0.04em] text-muted-foreground">
                        {tf(lang, "readyForReonic", { n: pushResult.answers })}
                      </div>
                      <p className="m-0 text-[12.5px] text-muted-foreground">
                        {t(lang, "demoNote")}
                      </p>
                      <pre className="max-h-[300px] overflow-auto rounded-lg border border-border bg-secondary p-3.5 font-mono text-[11px] leading-relaxed whitespace-pre-wrap text-foreground">
                        {JSON.stringify(pushResult.payload, null, 2)}
                      </pre>
                    </>
                  )}
                </div>
              </TabsContent>
            </Tabs>
          </div>

          {/* Sticky Footer — crisp 2-row layout on mobile, single row on desktop */}
          <div className="no-print flex flex-col-reverse gap-2 border-t border-border bg-canvas px-5 py-3 sm:flex-row sm:items-center sm:justify-between sm:px-6 sm:py-3.5">
            <div className="flex items-center justify-between gap-2 sm:justify-start">
              <Button
                id="rClose"
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => onOpenChange(false)}
              >
                {t(lang, "close")}
              </Button>
              <div className="flex items-center gap-1.5 sm:hidden">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => window.print()}
                  className="h-8 gap-1 px-2.5 text-xs"
                >
                  <Printer className="h-3.5 w-3.5" />
                  <span>PDF</span>
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => {
                    window.location.href = api.exportUrl(visit.id);
                  }}
                  className="h-8 gap-1 px-2.5 text-xs"
                >
                  <Download className="h-3.5 w-3.5" />
                  <span>JSON</span>
                </Button>
              </div>
            </div>
            <div className="flex items-center gap-2">
              <Button
                id="rPrint"
                type="button"
                variant="outline"
                size="sm"
                onClick={() => window.print()}
                className="hidden gap-1.5 sm:inline-flex"
              >
                <Printer className="h-3.5 w-3.5" />
                <span>{t(lang, "printPdf")}</span>
              </Button>
              <Button
                id="rJson"
                type="button"
                variant="outline"
                size="sm"
                onClick={() => {
                  window.location.href = api.exportUrl(visit.id);
                }}
                className="hidden gap-1.5 sm:inline-flex"
              >
                <Download className="h-3.5 w-3.5" />
                <span>{t(lang, "exportJson")}</span>
              </Button>
              <Button
                id="rPush"
                type="button"
                size="sm"
                disabled={pushLoading}
                onClick={handlePush}
                className="w-full gap-1.5 sm:w-auto"
              >
                <Send className="h-3.5 w-3.5" />
                <span>{t(lang, "sendToReonic")}</span>
              </Button>
            </div>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
