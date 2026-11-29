import {
  Camera,
  CheckCircle2,
  Circle,
  ClipboardCheck,
  Download,
  FolderOpen,
  Image as ImageIcon,
  Layers,
  MessageSquareText,
  Phone,
  SlidersHorizontal,
  Sparkles,
  Upload,
  AlertCircle,
} from "lucide-react";
import {
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
  CommandSeparator,
} from "@/components/ui/command";
import { cleanLabel, t } from "@/lib/i18n";
import type { ActiveModal, LangCode, OrderedItem, VisitState } from "@/lib/types";

interface CommandPaletteProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  lang: LangCode;
  visit: VisitState | null;
  ordered: OrderedItem[];
  callLive: boolean;
  onJumpToItem: (id: string) => void;
  onSelectRoom: (segment: string, firstOpenId: string) => void;
  onOpenModal: (m: ActiveModal) => void;
  onLoadSample: () => void;
  onExportJson: () => void;
  onToggleCall: () => void;
}

export function CommandPalette({
  open,
  onOpenChange,
  lang,
  visit,
  ordered,
  callLive,
  onJumpToItem,
  onSelectRoom,
  onOpenModal,
  onLoadSample,
  onExportJson,
  onToggleCall,
}: CommandPaletteProps) {
  const openSegs = visit?.segments_open || [];
  const segByItemId = new Map(ordered.map((o) => [o.it.id, o.seg.title]));

  const run = (fn: () => void) => {
    onOpenChange(false);
    fn();
  };

  return (
    <CommandDialog
      open={open}
      onOpenChange={onOpenChange}
      title={t(lang, "quickJump")}
      description={t(lang, "searchCommand")}
    >
      <CommandInput placeholder={t(lang, "searchCommand")} />
      <CommandList>
        <CommandEmpty>{t(lang, "noMatches")}</CommandEmpty>

        <CommandGroup heading={t(lang, "actions")}>
          <CommandItem onSelect={() => run(onToggleCall)}>
            <Phone className="h-4 w-4" />
            <span>{callLive ? t(lang, "endCall") : t(lang, "startCall")}</span>
          </CommandItem>
          <CommandItem onSelect={() => run(() => onOpenModal("report"))}>
            <ClipboardCheck className="h-4 w-4" />
            <span>{t(lang, "report")}</span>
          </CommandItem>
          <CommandItem onSelect={() => run(() => onOpenModal("photos"))}>
            <ImageIcon className="h-4 w-4" />
            <span>{t(lang, "tabPhotos")}</span>
          </CommandItem>
          <CommandItem onSelect={() => run(() => onOpenModal("transcript"))}>
            <MessageSquareText className="h-4 w-4" />
            <span>{t(lang, "tabConversation")}</span>
          </CommandItem>
          <CommandItem onSelect={() => run(() => onOpenModal("visits"))}>
            <FolderOpen className="h-4 w-4" />
            <span>{t(lang, "visitsTitle")}</span>
          </CommandItem>
          <CommandItem onSelect={() => run(() => onOpenModal("scope"))}>
            <SlidersHorizontal className="h-4 w-4" />
            <span>{t(lang, "projectScope")}</span>
          </CommandItem>
          <CommandItem onSelect={() => run(() => onOpenModal("new"))}>
            <Upload className="h-4 w-4" />
            <span>{t(lang, "newVisit")}</span>
          </CommandItem>
          <CommandItem onSelect={() => run(onLoadSample)}>
            <Sparkles className="h-4 w-4" />
            <span>{t(lang, "loadSample")}</span>
          </CommandItem>
          {visit && (
            <CommandItem onSelect={() => run(onExportJson)}>
              <Download className="h-4 w-4" />
              <span>{t(lang, "exportJson")}</span>
            </CommandItem>
          )}
        </CommandGroup>

        {openSegs.length > 0 && (
          <>
            <CommandSeparator />
            <CommandGroup heading={t(lang, "rooms")}>
              {openSegs.map((sg) => {
                const displayTitle =
                  (sg.first_open_id ? segByItemId.get(sg.first_open_id) : null) || sg.segment;
                return (
                  <CommandItem
                    key={sg.segment}
                    value={`${displayTitle} ${sg.segment}`}
                    onSelect={() => run(() => onSelectRoom(sg.segment, sg.first_open_id))}
                  >
                    <Layers className="h-4 w-4 text-muted-foreground" />
                    <span>{displayTitle}</span>
                    <span className="ml-auto font-mono text-xs text-muted-foreground">
                      {sg.open}
                    </span>
                  </CommandItem>
                );
              })}
            </CommandGroup>
          </>
        )}

        {ordered.length > 0 && (
          <>
            <CommandSeparator />
            <CommandGroup heading={t(lang, "checklistItems")}>
              {ordered.map(({ it, seg, r }) => (
                <CommandItem
                  key={it.id}
                  value={`${it.label} ${seg.title} ${r.status}`}
                  onSelect={() => run(() => onJumpToItem(it.id))}
                >
                  {r.status === "filled" ? (
                    <CheckCircle2 className="h-4 w-4 text-success" />
                  ) : r.status === "conflict" ? (
                    <AlertCircle className="h-4 w-4 text-destructive" />
                  ) : it.type === "image" ? (
                    <Camera className="h-4 w-4 text-muted-foreground" />
                  ) : (
                    <Circle className="h-4 w-4 text-muted-foreground" />
                  )}
                  <span className="truncate">{cleanLabel(it.label)}</span>
                  <span className="ml-auto shrink-0 text-[11px] text-muted-foreground">
                    {seg.title.includes(": ") ? seg.title.split(": ").slice(1).join(": ") : seg.title}
                  </span>
                </CommandItem>
              ))}
            </CommandGroup>
          </>
        )}
      </CommandList>
    </CommandDialog>
  );
}
