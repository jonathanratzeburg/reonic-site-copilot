import {
  Camera,
  ChevronDown,
  ClipboardCheck,
  Download,
  Flashlight,
  FolderOpen,
  Globe,
  Image as ImageIcon,
  MessageSquareText,
  MoreHorizontal,
  Search,
  SlidersHorizontal,
  Sparkles,
  SwitchCamera,
  Upload,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Kbd } from "@/components/ui/kbd";
import { Separator } from "@/components/ui/separator";
import { Switch } from "@/components/ui/switch";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { DEFAULT_LANG_META, SUPPORTED_LANGS, t } from "@/lib/i18n";
import type { ActiveModal, HealthInfo, LangCode, VisitState } from "@/lib/types";
import { cn } from "@/lib/utils";

interface TopBarProps {
  lang: LangCode;
  langLoading: boolean;
  onChangeLang: (lang: LangCode) => void;
  visit: VisitState | null;
  callLive: boolean;
  camOn: boolean;
  statusText: string;
  torchSupported: boolean;
  torchOn: boolean;
  torchHint: boolean;
  onToggleTorch: () => void;
  canFlipCam: boolean;
  onFlipCam: () => void;
  activeModal: ActiveModal;
  onOpenModal: (m: ActiveModal) => void;
  onOpenCommand: () => void;
  onLoadSample: () => void;
  onExportJson: () => void;
  watchEnabled: boolean;
  onToggleWatch: (checked: boolean) => void;
  health: HealthInfo | null;
  menuOpen: boolean;
  onMenuOpenChange: (open: boolean) => void;
}

export function TopBar({
  lang,
  langLoading,
  onChangeLang,
  visit,
  callLive,
  camOn,
  statusText,
  torchSupported,
  torchOn,
  torchHint,
  onToggleTorch,
  canFlipCam,
  onFlipCam,
  activeModal,
  onOpenModal,
  onOpenCommand,
  onLoadSample,
  onExportJson,
  watchEnabled,
  onToggleWatch,
  health,
  menuOpen,
  onMenuOpenChange,
}: TopBarProps) {
  const photoCount = visit?.photos?.length ?? 0;
  const segCount = visit?.segments?.length ?? 0;
  const readinessScore = visit?.readiness?.score ?? 0;
  const readinessStatus = visit?.readiness?.status ?? "blocked";

  return (
    <header className="kyc-topbar no-print relative z-20 flex min-w-0 items-center justify-between gap-2">
      {/* Left: Brand + Always-Visible Live Status Pill */}
      <div className="flex min-w-0 shrink items-center gap-2">
        <div
          className={cn(
            "kyc-brand-pill inline-flex h-9 min-w-0 max-w-full items-center gap-2 overflow-hidden rounded-full border border-white/75 bg-background/95 pl-1.5 pr-3 shadow-md backdrop-blur-md",
            "max-sm:h-[34px] max-sm:gap-1.5 max-sm:pl-1 max-sm:pr-2"
          )}
        >
          <div
            className="grid h-6 w-6 shrink-0 place-items-center rounded-full bg-primary text-primary-foreground shadow-xs"
            aria-hidden="true"
          >
            <svg
              width="13"
              height="13"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.2"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <path d="M12 3v3m0 12v3M3 12h3m12 0h3" />
              <circle cx="12" cy="12" r="4" />
            </svg>
          </div>

          <h1
            className={cn(
              "m-0 shrink-0 whitespace-nowrap text-[13.5px] font-semibold tracking-[-0.02em] text-foreground max-sm:text-[12px]",
              callLive && "hidden @[640px]:block @[920px]:hidden @[1060px]:block"
            )}
          >
            Site Visit{" "}
            <span
              className={cn(
                "hidden font-medium text-muted-foreground",
                callLive
                  ? "@[680px]:inline @[920px]:hidden @[1160px]:inline"
                  : "@[540px]:inline @[920px]:hidden @[1080px]:inline"
              )}
            >
              Copilot
            </span>
          </h1>

          <Separator
            orientation="vertical"
            className={cn(
              "h-3.5 shrink-0",
              callLive && "hidden @[640px]:block @[920px]:hidden @[1060px]:block"
            )}
          />

          <span
            id="statusChip"
            className={cn(
              "inline-flex min-w-0 items-center gap-1.5 whitespace-nowrap text-[12px] font-medium tabular-nums max-sm:gap-1 max-sm:text-[11.5px]",
              callLive ? "font-semibold text-success-fg" : "text-muted-foreground"
            )}
          >
            <span
              id="statusDot"
              className={cn(
                "h-[7px] w-[7px] shrink-0 rounded-full",
                callLive
                  ? "bg-success animate-live-dot"
                  : camOn
                    ? "bg-success"
                    : "bg-neutral-400"
              )}
            />
            <span id="statusText" className="truncate">{statusText}</span>
          </span>
        </div>
      </div>

      {/* Center: Container-responsive Workspace Nav (shows only when stage width >= 920px — zero crowding at 1024px & 1280px!) */}
      <nav
        aria-label="Workspace views"
        className="hidden shrink-0 items-center gap-0.5 rounded-full border border-white/75 bg-background/95 p-1 shadow-md backdrop-blur-md @[920px]:inline-flex"
      >
        <button
          type="button"
          onClick={() => onOpenModal(null)}
          className={cn(
            "inline-flex h-7 items-center gap-1 rounded-full px-2 text-[11.5px] font-medium transition-colors @[1040px]:gap-1.5 @[1040px]:px-2.5 @[1040px]:text-xs",
            activeModal === null
              ? "bg-primary text-primary-foreground shadow-xs"
              : "text-muted-foreground hover:bg-accent hover:text-foreground"
          )}
        >
          <Camera className="h-3.5 w-3.5" />
          <span>{t(lang, "tabCamera")}</span>
        </button>

        <button
          type="button"
          onClick={() => onOpenModal("photos")}
          className={cn(
            "inline-flex h-7 items-center gap-1 rounded-full px-2 text-[11.5px] font-medium transition-colors @[1040px]:gap-1.5 @[1040px]:px-2.5 @[1040px]:text-xs",
            activeModal === "photos"
              ? "bg-primary text-primary-foreground shadow-xs"
              : "text-muted-foreground hover:bg-accent hover:text-foreground"
          )}
        >
          <ImageIcon className="h-3.5 w-3.5" />
          <span>{t(lang, "tabPhotos")}</span>
          <span
            className={cn(
              "rounded-full px-1.5 py-0 font-mono text-[10.5px] tabular-nums",
              activeModal === "photos"
                ? "bg-white/20 text-primary-foreground"
                : "bg-secondary text-muted-foreground"
            )}
          >
            {photoCount}
          </span>
        </button>

        <button
          type="button"
          onClick={() => onOpenModal("transcript")}
          className={cn(
            "inline-flex h-7 items-center gap-1 rounded-full px-2 text-[11.5px] font-medium transition-colors @[1040px]:gap-1.5 @[1040px]:px-2.5 @[1040px]:text-xs",
            activeModal === "transcript"
              ? "bg-primary text-primary-foreground shadow-xs"
              : "text-muted-foreground hover:bg-accent hover:text-foreground"
          )}
        >
          <MessageSquareText className="h-3.5 w-3.5" />
          <span>{t(lang, "tabConversation")}</span>
          <span
            className={cn(
              "rounded-full px-1.5 py-0 font-mono text-[10.5px] tabular-nums",
              activeModal === "transcript"
                ? "bg-white/20 text-primary-foreground"
                : "bg-secondary text-muted-foreground"
            )}
          >
            {segCount}
          </span>
        </button>

        <button
          type="button"
          disabled={!visit}
          onClick={() => onOpenModal("report")}
          className={cn(
            "inline-flex h-7 items-center gap-1 rounded-full px-2 text-[11.5px] font-medium transition-colors disabled:opacity-45 @[1040px]:gap-1.5 @[1040px]:px-2.5 @[1040px]:text-xs",
            activeModal === "report"
              ? "bg-primary text-primary-foreground shadow-xs"
              : "text-muted-foreground hover:bg-accent hover:text-foreground"
          )}
        >
          <ClipboardCheck className="h-3.5 w-3.5" />
          <span>{t(lang, "report")}</span>
          {visit && (
            <span
              className={cn(
                "rounded-full px-1.5 py-0 font-mono text-[10.5px] tabular-nums",
                activeModal === "report"
                  ? "bg-white/20 text-primary-foreground"
                  : readinessStatus === "ready"
                    ? "bg-success-bg text-success-fg"
                    : readinessStatus === "needs_review"
                      ? "bg-warning-bg text-warning-fg"
                      : "bg-secondary text-muted-foreground"
              )}
            >
              {readinessScore}%
            </span>
          )}
        </button>
      </nav>

      {/* Right: Quick Search (⌘K), Language, Torch, Flip, Overflow Menu */}
      <div className="kyc-top-right flex shrink-0 items-center gap-1.5 max-sm:gap-1">
        {/* Command Palette Trigger (shows cleanly when stage >= 480px) */}
        <Tooltip>
          <TooltipTrigger asChild>
            <button
              type="button"
              id="btnCommand"
              onClick={onOpenCommand}
              aria-label={t(lang, "quickJump")}
              className="hidden h-9 items-center gap-1.5 rounded-full border border-white/75 bg-background/95 px-2.5 text-xs font-medium text-muted-foreground shadow-md backdrop-blur-md transition-colors hover:bg-background hover:text-foreground @[480px]:inline-flex"
            >
              <Search className="h-3.5 w-3.5" />
              <Kbd className="bg-secondary px-1.5 text-[10px]">⌘K</Kbd>
            </button>
          </TooltipTrigger>
          <TooltipContent>{t(lang, "searchCommand")}</TooltipContent>
        </Tooltip>

        {/* Language Picker (crisp icon spacing on both desktop and mobile!) */}
        <div
          id="langPicker"
          title="Voice & UI language"
          className={cn(
            "relative inline-flex h-9 items-center rounded-full border border-white/75 bg-background/95 shadow-md backdrop-blur-md transition-colors hover:bg-background max-sm:h-[32px]",
            langLoading && "opacity-65"
          )}
        >
          <Globe className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-muted-foreground max-sm:left-2 max-sm:h-3 max-sm:w-3" />
          <select
            id="langSelect"
            aria-label="Language"
            value={lang}
            onChange={(e) => onChangeLang(e.target.value as LangCode)}
            className="h-full cursor-pointer appearance-none bg-transparent pl-8 pr-6 text-[12.5px] font-medium text-foreground outline-none max-sm:pl-6 max-sm:pr-4.5 max-sm:text-[11.5px]"
          >
            {SUPPORTED_LANGS.map((code) => (
              <option key={code} value={code}>
                {DEFAULT_LANG_META[code].native}
              </option>
            ))}
          </select>
          <ChevronDown className="pointer-events-none absolute right-2 h-3 w-3 text-muted-foreground max-sm:right-1.5" />
        </div>

        {/* Flashlight / Torch */}
        {torchSupported && (
          <Tooltip>
            <TooltipTrigger asChild>
              <button
                id="btnTorch"
                type="button"
                onClick={onToggleTorch}
                aria-label={torchOn ? t(lang, "torchOff") : t(lang, "torchOn")}
                aria-pressed={torchOn}
                className={cn(
                  "inline-flex h-9 w-9 items-center justify-center rounded-full border border-white/75 bg-background/95 text-foreground shadow-md backdrop-blur-md transition-all hover:bg-background max-sm:h-8 max-sm:w-8",
                  torchOn && "border-warning-border bg-warning-bg text-warning-fg",
                  torchHint &&
                    !torchOn &&
                    "border-warning shadow-[0_0_0_3px_rgba(217,119,6,0.35)] animate-torch-hint"
                )}
              >
                <Flashlight className="h-4 w-4 max-sm:h-3.5 max-sm:w-3.5" />
              </button>
            </TooltipTrigger>
            <TooltipContent>
              {torchOn ? t(lang, "torchOff") : t(lang, "torchOn")}
            </TooltipContent>
          </Tooltip>
        )}

        {/* Flip Camera */}
        {canFlipCam && (
          <Tooltip>
            <TooltipTrigger asChild>
              <button
                id="btnFlipCam"
                type="button"
                onClick={onFlipCam}
                aria-label={t(lang, "switchCamera")}
                className="inline-flex h-9 w-9 items-center justify-center rounded-full border border-white/75 bg-background/95 text-foreground shadow-md backdrop-blur-md transition-colors hover:bg-background max-sm:h-8 max-sm:w-8"
              >
                <SwitchCamera className="h-4 w-4 max-sm:h-3.5 max-sm:w-3.5" />
              </button>
            </TooltipTrigger>
            <TooltipContent>{t(lang, "switchCamera")}</TooltipContent>
          </Tooltip>
        )}

        {/* Overflow Actions Dropdown (Radix portal above everything) */}
        <DropdownMenu open={menuOpen} onOpenChange={onMenuOpenChange}>
          <DropdownMenuTrigger asChild>
            <Button
              id="btnMenu"
              type="button"
              variant="outline"
              size="icon"
              aria-label={t(lang, "moreOptions")}
              className="h-9 w-9 rounded-full border-white/75 bg-background/95 text-foreground shadow-md backdrop-blur-md hover:bg-background max-sm:h-8 max-sm:w-8"
            >
              <MoreHorizontal className="h-4 w-4" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent
            id="menuPop"
            align="end"
            sideOffset={8}
            className={cn(
              "w-64 rounded-xl border-border bg-popover/98 p-1.5 shadow-lg backdrop-blur-md",
              menuOpen && "open"
            )}
          >
            <DropdownMenuItem
              id="btnReport"
              disabled={!visit}
              onSelect={() => onOpenModal("report")}
              className="gap-2.5 rounded-lg py-2 text-[13px] font-medium"
            >
              <ClipboardCheck className="h-4 w-4 text-muted-foreground" />
              <span>{t(lang, "report")}</span>
              {visit && (
                <Badge variant="secondary" className="ml-auto px-1.5 py-0 font-mono text-[10.5px]">
                  {readinessScore}%
                </Badge>
              )}
            </DropdownMenuItem>

            <DropdownMenuItem
              id="mVisits"
              onSelect={() => onOpenModal("visits")}
              className="gap-2.5 rounded-lg py-2 text-[13px] font-medium"
            >
              <FolderOpen className="h-4 w-4 text-muted-foreground" />
              <span>{t(lang, "visits")}</span>
            </DropdownMenuItem>

            <DropdownMenuItem
              id="mPhotos"
              onSelect={() => onOpenModal("photos")}
              className="gap-2.5 rounded-lg py-2 text-[13px] font-medium"
            >
              <ImageIcon className="h-4 w-4 text-muted-foreground" />
              <span>{t(lang, "tabPhotos")}</span>
              <Badge
                id="photoTabCount"
                variant="secondary"
                className="ml-auto px-1.5 py-0 font-mono text-[10.5px] tabular-nums"
              >
                {photoCount}
              </Badge>
            </DropdownMenuItem>

            <DropdownMenuItem
              id="mTranscript"
              onSelect={() => onOpenModal("transcript")}
              className="gap-2.5 rounded-lg py-2 text-[13px] font-medium"
            >
              <MessageSquareText className="h-4 w-4 text-muted-foreground" />
              <span>{t(lang, "tabConversation")}</span>
              <Badge
                id="segTabCount"
                variant="secondary"
                className="ml-auto px-1.5 py-0 font-mono text-[10.5px] tabular-nums"
              >
                {segCount}
              </Badge>
            </DropdownMenuItem>

            <DropdownMenuItem
              id="mScope"
              onSelect={() => onOpenModal("scope")}
              className="gap-2.5 rounded-lg py-2 text-[13px] font-medium"
            >
              <SlidersHorizontal className="h-4 w-4 text-muted-foreground" />
              <span>{t(lang, "projectScope")}</span>
            </DropdownMenuItem>

            <DropdownMenuSeparator />

            <DropdownMenuItem
              id="btnNew"
              onSelect={() => onOpenModal("new")}
              className="gap-2.5 rounded-lg py-2 text-[13px] font-medium"
            >
              <Upload className="h-4 w-4 text-muted-foreground" />
              <span>{t(lang, "newVisit")}</span>
            </DropdownMenuItem>

            <DropdownMenuItem
              id="btnSample"
              onSelect={onLoadSample}
              className="gap-2.5 rounded-lg py-2 text-[13px] font-medium"
            >
              <Sparkles className="h-4 w-4 text-muted-foreground" />
              <span>{t(lang, "loadSample")}</span>
            </DropdownMenuItem>

            <DropdownMenuItem
              id="btnExport"
              disabled={!visit}
              onSelect={onExportJson}
              className="gap-2.5 rounded-lg py-2 text-[13px] font-medium"
            >
              <Download className="h-4 w-4 text-muted-foreground" />
              <span>{t(lang, "exportJson")}</span>
            </DropdownMenuItem>

            <DropdownMenuSeparator />

            <div
              className="flex items-center justify-between gap-2 px-2.5 py-2"
              onClick={(e) => e.stopPropagation()}
            >
              <label
                htmlFor="watch"
                className="cursor-pointer text-[12.5px] font-medium text-foreground select-none"
              >
                {t(lang, "autoCheck")}
              </label>
              <Switch
                id="watch"
                checked={watchEnabled}
                onCheckedChange={onToggleWatch}
              />
            </div>

            {health && (
              <div
                id="health"
                aria-label="Service status"
                className="flex flex-wrap items-center gap-1.5 px-2 pb-1 pt-1"
              >
                {(
                  [
                    ["Gemini", health.gemini],
                    ["Gradium", health.gradium],
                    ["Tavily", health.tavily],
                  ] as const
                ).map(([name, ok]) => (
                  <span
                    key={name}
                    className={cn(
                      "inline-flex h-[22px] items-center gap-1.5 rounded-full border border-border bg-background px-2 text-[11px] font-medium",
                      ok ? "text-foreground" : "text-muted-foreground"
                    )}
                  >
                    <span
                      className={cn(
                        "h-1.5 w-1.5 rounded-full",
                        ok ? "bg-success" : "bg-neutral-300"
                      )}
                    />
                    {name}
                    {!ok && ` · ${t(lang, "noKey")}`}
                  </span>
                ))}
              </div>
            )}
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
    </header>
  );
}
