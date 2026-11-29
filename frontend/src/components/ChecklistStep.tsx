import { useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  Camera,
  Check,
  CheckCircle2,
  Copy,
  MessageSquareQuote,
  Minus,
  Pencil,
  PenTool,
  RotateCcw,
  Upload,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  cleanLabel,
  fmtDisplayValue,
  photoCountText,
  t,
  tf,
} from "@/lib/i18n";
import { api } from "@/lib/api";
import type {
  ConflictChoice,
  ItemResult,
  LangCode,
  SchemaItem,
} from "@/lib/types";
import { cn } from "@/lib/utils";

interface ChecklistStepProps {
  it: SchemaItem;
  r: ItemResult;
  visitId: string;
  visitVersion: number;
  lang: LangCode;
  tr: (text: string) => string;
  isKey: boolean;
  isCurrent: boolean;
  isNextUp: boolean;
  isCompact: boolean;
  isExpanded: boolean;
  isEditing: boolean;
  isMarkingNp: boolean;
  isJustDone: boolean;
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

function stepStatusClass(status: string): string {
  if (status === "needs human") return "st-needs";
  if (status === "not possible") return "st-np";
  return `st-${status}`;
}

export function ChecklistStep({
  it,
  r,
  visitId,
  visitVersion,
  lang,
  tr,
  isKey,
  isCurrent,
  isNextUp,
  isCompact,
  isExpanded,
  isEditing,
  isMarkingNp,
  isJustDone,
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
}: ChecklistStepProps) {
  const [copiedCode, setCopiedCode] = useState(false);
  const [editText, setEditText] = useState("");
  const [editChecks, setEditChecks] = useState<string[]>([]);
  const [npReason, setNpReason] = useState("");
  const editInputRef = useRef<HTMLInputElement | HTMLSelectElement | null>(null);
  const npInputRef = useRef<HTMLInputElement | null>(null);
  const wasEditingRef = useRef(false);

  useEffect(() => {
    // Only seed the inline editor when entering edit mode so background visit polls
    // (which return fresh r.value array references) never wipe unsaved edits or steal focus.
    if (isEditing && !wasEditingRef.current) {
      if (it.type === "checkbox") {
        setEditChecks(Array.isArray(r.value) ? [...r.value] : []);
      } else {
        setEditText(
          Array.isArray(r.value) ? r.value.join(", ") : String(r.value ?? "")
        );
      }
      requestAnimationFrame(() => editInputRef.current?.focus());
    }
    wasEditingRef.current = isEditing;
  }, [isEditing, it.type, r.value]);

  useEffect(() => {
    if (isMarkingNp) {
      setNpReason("");
      requestAnimationFrame(() => npInputRef.current?.focus());
    }
  }, [isMarkingNp]);

  const empty =
    r.value == null ||
    (Array.isArray(r.value) && r.value.length === 0) ||
    r.value === "";
  const isNp = r.status === "not possible";
  const isPhoto = it.type === "image";
  const isSig = it.type === "signature";
  const label = cleanLabel(it.label);
  const optLabels = it.option_labels || {};

  const sigUrl =
    isSig && r.signed ? api.signatureUrl(visitId, it.id, visitVersion) : "";
  const firstPhoto =
    isPhoto && Array.isArray(r.value) && r.value.length > 0 ? r.value[0] : "";

  const selectedOpts = Array.isArray(r.value)
    ? r.value
    : r.value != null
      ? [r.value]
      : [];

  // Show tactile 1-tap Choicebox chips on the active/next item OR whenever expanded!
  const showQuickOpts =
    !isPhoto &&
    !isSig &&
    !isEditing &&
    Array.isArray(it.options) &&
    it.options.length > 0 &&
    r.status !== "conflict" &&
    (isCurrent ||
      isNextUp ||
      isExpanded) &&
    (r.status !== "filled" || isExpanded || (isCurrent && it.type === "checkbox"));

  const showDetail = isExpanded || isEditing || isMarkingNp;

  const handleCopyCode = (e: React.MouseEvent) => {
    e.stopPropagation();
    if (!it.code) return;
    const full = it.code + (it.part ? "/" + it.part : "");
    navigator.clipboard?.writeText(full)?.catch(() => {});
    setCopiedCode(true);
    setTimeout(() => setCopiedCode(false), 1100);
  };

  const handleNpSubmit = async () => {
    const trimmed = npReason.trim();
    if (!trimmed) {
      npInputRef.current?.focus();
      return;
    }
    await onSaveNp(it.id, trimmed);
  };

  const handleEditSubmit = async () => {
    const val = it.type === "checkbox" ? editChecks : editText;
    await onSaveEdit(it.id, val);
  };

  let valLine: string | null = null;
  if (isNp) {
    valLine =
      tr((r.note || "").replace(/^Not possible on site: /, "")) ||
      t(lang, "notPossible");
  } else if (isPhoto && !empty && Array.isArray(r.value)) {
    valLine = photoCountText(lang, r.value.length);
  } else if (!empty) {
    valLine = fmtDisplayValue(it.option_labels, r.value);
  }

  return (
    <div
      data-id={it.id}
      className={cn(
        "step group flex flex-col rounded-lg border border-transparent px-2.5 py-2 mb-1 transition-all duration-150",
        stepStatusClass(r.status),
        `kind-${it.type}`,
        isCurrent && "current my-1.5 border-primary bg-background px-3 py-2.5 shadow-sm",
        isNextUp && !isCurrent && "next-up border-border bg-canvas",
        !isCurrent && !isNextUp && "hover:bg-canvas",
        isCompact && "mobile-compact",
        isExpanded && "expanded bg-canvas/80 border-border/70",
        isEditing && "editing",
        isMarkingNp && "marking-np",
        isJustDone && "just-done animate-step-done"
      )}
    >
      {/* Main clickable step row */}
      <div
        className="step-main grid cursor-pointer grid-cols-[20px_1fr_auto] items-start gap-2.5"
        onClick={() => onToggleExpand(it.id)}
      >
        {/* Status Indicator Circle */}
        <div
          className={cn(
            "step-ico mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full border-[1.5px] transition-all duration-200",
            r.status === "filled" &&
              "border-success bg-success text-white",
            isJustDone && "animate-pop-check",
            r.status === "conflict" &&
              "border-destructive bg-danger-bg text-destructive",
            r.status === "needs human" &&
              "border-warning bg-warning-bg text-warning",
            isNp && "border-info-border bg-info-bg text-info-fg",
            r.status === "missing" &&
              !isCurrent &&
              "border-neutral-300 bg-background text-muted-foreground",
            isCurrent &&
              r.status !== "filled" &&
              "border-primary bg-primary text-primary-foreground shadow-[0_0_0_3px_rgba(23,23,23,0.12)]"
          )}
        >
          {r.status === "filled" ? (
            <Check className="h-3 w-3 stroke-[3]" />
          ) : isSig ? (
            <PenTool className="h-2.5 w-2.5" />
          ) : r.status === "conflict" || r.status === "needs human" ? (
            <AlertCircle className="h-3 w-3 stroke-[2.5]" />
          ) : isNp ? (
            <Minus className="h-3 w-3 stroke-[2.5]" />
          ) : isPhoto ? (
            <Camera className="h-2.5 w-2.5" />
          ) : isCurrent ? (
            <span className="h-1.5 w-1.5 rounded-full bg-white" />
          ) : null}
        </div>

        {/* Center text & inline quick controls */}
        <div className="min-w-0">
          {isCurrent && (
            <div className="mb-0.5 text-[10px] font-semibold uppercase tracking-[0.06em] text-success-fg">
              {isPhoto ? t(lang, "showMe") : t(lang, "nowChecking")}
            </div>
          )}

          <div className="flex items-start gap-1.5">
            <div
              className={cn(
                "step-label text-[13.5px] leading-[1.34] font-medium",
                isCurrent
                  ? "text-[14px] font-semibold text-foreground"
                  : r.status === "missing" && !isNextUp
                    ? "text-neutral-600"
                    : "text-foreground"
              )}
            >
              {label}
            </div>
            {isKey && r.status !== "filled" && !isNp && (
              <span
                title={t(lang, "offerBlockers")}
                className="mt-0.5 shrink-0 rounded-full border border-border bg-secondary px-1.5 py-0 text-[9.5px] font-semibold uppercase tracking-wider text-muted-foreground"
              >
                {t(lang, "keyBadge")}
              </span>
            )}
          </div>

          {valLine && (
            <div
              className={cn(
                "step-val mt-0.5 break-words text-[12.5px] font-medium",
                r.status === "conflict"
                  ? "text-danger-fg"
                  : r.status === "needs human"
                    ? "text-warning-fg"
                    : isNp
                      ? "text-info-fg"
                      : "text-success-fg"
              )}
            >
              {valLine}
            </div>
          )}

          {r.note && !isNp && (
            <div
              className={cn(
                "mt-0.5 text-[11.5px] leading-[1.35]",
                r.status === "conflict" ? "text-danger-fg" : "text-warning-fg"
              )}
            >
              {tr(r.note)}
            </div>
          )}

          {/* 1-Click Conflict Resolution Bar */}
          {r.status === "conflict" &&
            Array.isArray(r.conflict_choices) &&
            r.conflict_choices.length > 0 && (
              <div
                className="step-conflict-bar mt-2 flex flex-wrap gap-1.5"
                onClick={(e) => e.stopPropagation()}
              >
                {r.conflict_choices.map((ch, idx) => {
                  const disp = fmtDisplayValue(it.option_labels, ch.value);
                  const txt =
                    ch.source === "photo"
                      ? tf(lang, "usePhoto", { v: disp })
                      : tf(lang, "useConversation", { v: disp });
                  return (
                    <button
                      key={`${ch.source}-${idx}`}
                      type="button"
                      data-resolve-item={it.id}
                      data-resolve-idx={idx}
                      onClick={() => onResolveConflict(it.id, ch)}
                      className="conflict-btn inline-flex items-center gap-1.5 rounded-md border border-border bg-background px-2.5 py-1 text-[11.5px] font-medium text-foreground shadow-xs transition-colors hover:border-primary hover:bg-secondary"
                    >
                      {ch.source === "photo" ? (
                        <Camera className="h-3 w-3 shrink-0 text-muted-foreground" />
                      ) : (
                        <MessageSquareQuote className="h-3 w-3 shrink-0 text-muted-foreground" />
                      )}
                      <span>{txt}</span>
                    </button>
                  );
                })}
              </div>
            )}

          {/* Tactile Kibo/shadcn Choicebox Quick-Tap Option Chips */}
          {showQuickOpts && (
            <div
              className="step-opts mt-2 flex flex-wrap gap-1.5"
              onClick={(e) => e.stopPropagation()}
            >
              {it.options!.map((opt) => {
                const selected = selectedOpts.includes(opt);
                return (
                  <button
                    key={opt}
                    type="button"
                    data-quick-item={it.id}
                    data-quick-opt={opt}
                    onClick={() => onQuickSelect(it.id, opt)}
                    className={cn(
                      "step-opt-chip inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-[11.5px] font-medium leading-tight transition-all active:scale-[0.97]",
                      selected
                        ? "selected border-primary bg-primary text-primary-foreground shadow-xs"
                        : "border-border bg-background text-foreground hover:border-neutral-400 hover:bg-secondary"
                    )}
                  >
                    {selected && <Check className="h-3 w-3 stroke-[2.5]" />}
                    {optLabels[opt] || opt}
                  </button>
                );
              })}
            </div>
          )}

          {/* Live camera prompt cue */}
          {isCurrent && isPhoto && r.status !== "filled" && (
            <div className="step-cam-cue mt-2 inline-flex items-center gap-1.5 rounded-md border border-border bg-secondary px-2.5 py-1 text-[12px] font-medium text-foreground">
              <Camera className="h-3.5 w-3.5 text-muted-foreground" />
              <span>{t(lang, "pointCamera")}</span>
            </div>
          )}

          {/* Customer Signature CTA */}
          {isSig && !r.signed && (
            <div className="step-sign-row mt-2" onClick={(e) => e.stopPropagation()}>
              <Button
                type="button"
                variant="outline"
                size="sm"
                data-sign={it.id}
                onClick={() => onOpenSignature(it.id)}
                className="h-7 gap-1.5 px-2.5 text-xs"
              >
                <PenTool className="h-3 w-3" />
                {t(lang, "signBtn")}
              </Button>
            </div>
          )}
        </div>

        {/* Right thumbnail preview (photo or signature) */}
        {firstPhoto ? (
          <img
            src={api.photoUrl(visitId, firstPhoto)}
            alt=""
            data-zoom=""
            data-photo-name={firstPhoto}
            onClick={(e) => {
              e.stopPropagation();
              onOpenLightbox(api.photoUrl(visitId, firstPhoto), firstPhoto);
            }}
            className="h-[30px] w-10 shrink-0 cursor-zoom-in rounded-sm border border-border object-cover shadow-xs transition-transform hover:scale-105"
          />
        ) : sigUrl ? (
          <img
            src={sigUrl}
            alt={label}
            data-zoom=""
            onClick={(e) => {
              e.stopPropagation();
              onOpenLightbox(sigUrl);
            }}
            className="h-[30px] w-[58px] shrink-0 cursor-zoom-in rounded-sm border border-border bg-white object-contain p-0.5 shadow-xs"
          />
        ) : null}
      </div>

      {/* Collapsible Inline Inspector Drawer (evidence, actions, Reonic ID, inline editor) */}
      {showDetail && (
        <div
          className="step-detail mt-2.5 ml-[30px] flex flex-col gap-2 border-t border-border pt-2.5"
          onClick={(e) => e.stopPropagation()}
        >
          {/* Evidence Strip (Photos, Prompt-Kit Quote Pills, Human Confirmation) */}
          {r.evidence && r.evidence.length > 0 ? (
            <div className="ev flex flex-wrap items-center gap-1.5">
              {r.evidence.map((e, idx) => {
                if (e.type === "photo" && e.file) {
                  const url = api.photoUrl(visitId, e.file);
                  return (
                    <img
                      key={`ev-p-${idx}`}
                      src={url}
                      alt={e.file}
                      title={e.detail || e.file}
                      data-zoom=""
                      data-photo-name={e.file}
                      onClick={() => onOpenLightbox(url, e.file)}
                      className="h-[42px] w-14 cursor-zoom-in rounded-sm border border-border object-cover shadow-xs transition-all hover:scale-105 hover:border-primary"
                    />
                  );
                }
                if (e.type === "transcript" && e.quote) {
                  return (
                    <button
                      key={`ev-t-${idx}`}
                      type="button"
                      data-seg={e.segment}
                      onClick={() =>
                        e.segment != null && onJumpToSegment(e.segment)
                      }
                      className="quote inline-flex max-w-full flex-wrap items-center gap-1.5 rounded-md border border-border bg-secondary px-2 py-1 text-left text-[12px] text-foreground transition-colors hover:border-neutral-400 hover:bg-accent"
                    >
                      <span className="font-mono text-[10.5px] text-muted-foreground">
                        #{e.segment}
                      </span>
                      <span>“{e.quote}”</span>
                      {e.translation && (
                        <span className="block w-full text-[11.5px] italic text-muted-foreground">
                          → {e.translation}
                        </span>
                      )}
                    </button>
                  );
                }
                if (e.type === "signature" && sigUrl) {
                  return (
                    <img
                      key={`ev-s-${idx}`}
                      src={sigUrl}
                      alt={label}
                      onClick={() => onOpenLightbox(sigUrl)}
                      className="h-[34px] w-[68px] cursor-zoom-in rounded-sm border border-border bg-white object-contain p-0.5"
                    />
                  );
                }
                if (e.type === "human") {
                  return (
                    <Badge
                      key={`ev-h-${idx}`}
                      variant="outline"
                      className="gap-1 rounded-full bg-background text-[11px] font-medium"
                    >
                      <CheckCircle2 className="h-3 w-3 text-success" />
                      {e.note ? tr(e.note) : t(lang, "confirmedByYou")}
                    </Badge>
                  );
                }
                return null;
              })}
            </div>
          ) : (
            <div className="text-[11.5px] text-muted-foreground">
              {it.hint || t(lang, "noEvidence")}
            </div>
          )}

          {/* Action Buttons + Copyable Reonic Code */}
          <div className="step-actions flex flex-wrap items-center gap-1.5">
            {isSig ? (
              r.signed && (
                <>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    data-sign={it.id}
                    onClick={() => onOpenSignature(it.id)}
                    className="h-7 gap-1 px-2 text-xs"
                  >
                    <PenTool className="h-3 w-3" />
                    {t(lang, "resignBtn")}
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    data-clear-sig={it.id}
                    onClick={() => onClearSignature(it.id)}
                    className="h-7 px-2 text-xs text-muted-foreground"
                  >
                    {t(lang, "clear")}
                  </Button>
                </>
              )
            ) : (
              <>
                {!isPhoto ? (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    data-edit={it.id}
                    onClick={() => onStartEdit(it.id)}
                    className="h-7 gap-1 px-2 text-xs"
                  >
                    <Pencil className="h-3 w-3" />
                    {t(lang, "edit")}
                  </Button>
                ) : (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    data-upload={it.id}
                    onClick={() => onUploadPhoto(it.id)}
                    className="h-7 gap-1 px-2 text-xs"
                  >
                    <Upload className="h-3 w-3" />
                    {t(lang, "addPhoto")}
                  </Button>
                )}

                {isNp ? (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    data-clear-np={it.id}
                    onClick={() => onReopenNp(it.id)}
                    className="h-7 gap-1 px-2 text-xs"
                  >
                    <RotateCcw className="h-3 w-3" />
                    {t(lang, "reopen")}
                  </Button>
                ) : (
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    data-np-open={it.id}
                    onClick={() => onStartNp(it.id)}
                    className="h-7 px-2 text-xs text-muted-foreground hover:text-foreground"
                  >
                    {t(lang, "notPossible")}
                  </Button>
                )}
              </>
            )}

            {it.code && (
              <button
                type="button"
                data-code={it.code + (it.part ? "/" + it.part : "")}
                title={`Reonic code: ${it.code}${it.part ? " / slot " + it.part : ""}`}
                onClick={handleCopyCode}
                className="ml-auto inline-flex items-center gap-1 rounded border border-border bg-secondary px-1.5 py-0.5 font-mono text-[10.5px] font-medium text-muted-foreground transition-colors hover:border-ring hover:text-foreground"
              >
                <Copy className="h-2.5 w-2.5" />
                {copiedCode ? t(lang, "copied") : `#${it.code.slice(0, 8)}`}
              </button>
            )}
          </div>

          {/* Inline Editor */}
          {isEditing && !isPhoto && !isSig && (
            <div className="step-edit-box flex flex-col gap-2 rounded-lg border border-border bg-background p-2.5">
              {it.type === "radio" && it.options ? (
                <select
                  ref={(el) => {
                    editInputRef.current = el;
                  }}
                  data-input=""
                  value={editText}
                  onChange={(e) => setEditText(e.target.value)}
                  className="h-8 w-full rounded-md border border-input bg-background px-2.5 text-[13px] text-foreground outline-none focus:border-primary"
                >
                  <option value="">{t(lang, "selectOption")}</option>
                  {it.options.map((o) => (
                    <option key={o} value={o}>
                      {optLabels[o] || o}
                    </option>
                  ))}
                </select>
              ) : it.type === "checkbox" && it.options ? (
                <div className="flex flex-wrap gap-1.5">
                  {it.options.map((o) => {
                    const checked = editChecks.includes(o);
                    return (
                      <label
                        key={o}
                        className={cn(
                          "inline-flex cursor-pointer items-center gap-1.5 rounded-md border px-2.5 py-1 text-[12px] transition-colors select-none",
                          checked
                            ? "border-primary bg-secondary font-medium text-foreground"
                            : "border-border bg-background text-foreground hover:border-neutral-400"
                        )}
                      >
                        <input
                          type="checkbox"
                          data-opt=""
                          value={o}
                          checked={checked}
                          onChange={() =>
                            setEditChecks((prev) =>
                              prev.includes(o)
                                ? prev.filter((x) => x !== o)
                                : [...prev, o]
                            )
                          }
                          className="h-3.5 w-3.5 accent-primary"
                        />
                        <span>{optLabels[o] || o}</span>
                      </label>
                    );
                  })}
                </div>
              ) : (
                <Input
                  ref={(el) => {
                    editInputRef.current = el;
                  }}
                  data-input=""
                  type="text"
                  value={editText}
                  onChange={(e) => setEditText(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") handleEditSubmit();
                  }}
                  placeholder={t(lang, "enterAnswer")}
                  className="h-8 text-[13px]"
                />
              )}

              <div className="flex flex-wrap items-center gap-1.5">
                <Button
                  type="button"
                  size="sm"
                  data-save={it.id}
                  onClick={handleEditSubmit}
                  className="h-7 px-2.5 text-xs"
                >
                  {t(lang, "save")}
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  data-reset={it.id}
                  onClick={() => onResetAi(it.id)}
                  className="h-7 px-2.5 text-xs"
                >
                  {t(lang, "resetToAi")}
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  data-cancel-edit="1"
                  onClick={onCancelEdit}
                  className="h-7 px-2 text-xs text-muted-foreground"
                >
                  {t(lang, "cancel")}
                </Button>
              </div>
            </div>
          )}

          {/* Inline Not-Possible Reason Box */}
          {isMarkingNp && !isSig && (
            <div className="step-np-box flex flex-col gap-2 rounded-lg border border-border bg-background p-2.5">
              <Input
                ref={npInputRef}
                data-np-input=""
                type="text"
                maxLength={300}
                value={npReason}
                onChange={(e) => setNpReason(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") handleNpSubmit();
                }}
                placeholder={t(lang, "npReasonPlaceholder")}
                className="h-8 text-[13px]"
              />
              <div className="flex items-center gap-1.5">
                <Button
                  type="button"
                  size="sm"
                  data-np-save={it.id}
                  onClick={handleNpSubmit}
                  className="h-7 px-2.5 text-xs"
                >
                  {t(lang, "save")}
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  data-np-cancel="1"
                  onClick={onCancelNp}
                  className="h-7 px-2 text-xs text-muted-foreground"
                >
                  {t(lang, "cancel")}
                </Button>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
