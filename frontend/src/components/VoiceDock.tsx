import { Camera, Mic, MicOff, Phone, PhoneOff } from "lucide-react";
import { BarVisualizer } from "@/components/BarVisualizer";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { t } from "@/lib/i18n";
import type { ConfirmState, LangCode, OrbMode } from "@/lib/types";
import { cn } from "@/lib/utils";

interface VoiceDockProps {
  lang: LangCode;
  voiceName: string;
  orbMode: OrbMode;
  analyser?: AnalyserNode | null;
  callLive: boolean;
  callBusy: boolean;
  reconnecting: boolean;
  micMuted: boolean;
  camOn: boolean;
  snapBusy: boolean;
  agentLine: string;
  userLine: string;
  confirm: ConfirmState;
  mobileRailOpen: boolean;
  onToggleCall: () => void;
  onToggleMute: () => void;
  onSnap: () => void;
}

export function VoiceDock({
  lang,
  voiceName,
  orbMode,
  analyser,
  callLive,
  callBusy,
  reconnecting,
  micMuted,
  camOn,
  snapBusy,
  agentLine,
  userLine,
  confirm,
  mobileRailOpen,
  onToggleCall,
  onToggleMute,
  onSnap,
}: VoiceDockProps) {
  const isActiveCall = callLive || reconnecting;

  return (
    <div className="kyc-agent-zone no-print relative z-[6] mx-auto flex w-full max-w-[560px] flex-col items-center gap-2.5">
      {/* Live voice captions + visual check-off pill */}
      <div
        className={cn(
          "kyc-captions pointer-events-none flex w-full flex-col items-center gap-1.5 transition-opacity",
          mobileRailOpen && "max-[859px]:opacity-0"
        )}
      >
        <div
          id="captionConfirm"
          className={cn(
            "items-center gap-1.5 rounded-full border px-3 py-1 text-[12.5px] font-medium shadow-sm",
            confirm.visible ? "show inline-flex" : "hidden",
            confirm.np
              ? "border-info-border bg-info-bg text-info-fg"
              : "border-success-border bg-success-bg text-success-fg"
          )}
        >
          {confirm.text}
        </div>

        {agentLine && (
          <div
            id="agentLine"
            className="max-w-[520px] rounded-2xl border border-white/75 bg-background/95 px-4 py-2 text-center text-[14.5px] font-medium leading-[1.38] text-foreground shadow-md backdrop-blur-md max-sm:px-3.5 max-sm:text-[13.5px]"
          >
            {agentLine}
          </div>
        )}

        {userLine && (
          <div
            id="userLine"
            className="max-w-[440px] truncate rounded-full bg-primary/90 px-3 py-1 text-[12.5px] text-primary-foreground shadow-sm"
          >
            {userLine}
          </div>
        )}
      </div>

      {/* ElevenLabs-inspired White Neutral Floating Voice Control Dock */}
      <div className="kyc-voice-dock inline-flex items-center gap-2 rounded-full border border-white/80 bg-background/96 p-1.5 shadow-lg backdrop-blur-xl">
        <BarVisualizer mode={orbMode} analyser={analyser} />

        <span
          id="voiceBadge"
          className="hidden whitespace-nowrap pl-0.5 pr-1 text-[12px] font-medium text-muted-foreground sm:inline"
        >
          {voiceName} · {lang.toUpperCase()}
        </span>

        {/* Mute Button (shown during active call) */}
        {callLive && (
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                id="btnMute"
                type="button"
                variant="outline"
                size="icon"
                onClick={onToggleMute}
                aria-label={micMuted ? t(lang, "unmuteMic") : t(lang, "muteMic")}
                aria-pressed={micMuted}
                className={cn(
                  "h-10 w-10 rounded-full",
                  micMuted &&
                    "muted border-danger-border bg-danger-bg text-danger-fg hover:bg-[#fee2e2] hover:text-danger-fg"
                )}
              >
                {micMuted ? <MicOff className="h-4 w-4" /> : <Mic className="h-4 w-4" />}
              </Button>
            </TooltipTrigger>
            <TooltipContent>
              {micMuted ? t(lang, "unmuteMic") : t(lang, "muteMic")}
            </TooltipContent>
          </Tooltip>
        )}

        {/* Primary Call / End Call Pill */}
        <Button
          id="btnCall"
          type="button"
          disabled={callBusy}
          variant={isActiveCall ? "destructive" : "default"}
          onClick={onToggleCall}
          className={cn(
            "h-10 rounded-full px-5 text-[13.5px] font-semibold tracking-[-0.01em] shadow-xs",
            isActiveCall && "live"
          )}
        >
          {isActiveCall ? (
            <PhoneOff className="h-4 w-4" />
          ) : (
            <Phone className="h-4 w-4" />
          )}
          <span id="btnCallLabel">
            {isActiveCall ? t(lang, "endCall") : t(lang, "startCall")}
          </span>
        </Button>

        {/* Shutter / Snap Photo Button */}
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              id="btnSnap"
              type="button"
              variant="outline"
              size="icon"
              disabled={!camOn || snapBusy}
              onClick={onSnap}
              aria-label={t(lang, "snapPhoto")}
              className="h-10 w-10 rounded-full border-border bg-background hover:bg-accent"
            >
              <Camera className="h-[17px] w-[17px]" />
            </Button>
          </TooltipTrigger>
          <TooltipContent>{t(lang, "snapPhoto")}</TooltipContent>
        </Tooltip>
      </div>
    </div>
  );
}
