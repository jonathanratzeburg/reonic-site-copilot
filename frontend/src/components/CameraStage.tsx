import type { RefObject } from "react";
import { Camera } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { cleanLabel, t } from "@/lib/i18n";
import type { CoachState, LangCode, OrderedItem, PhotoSpec, ReticleState } from "@/lib/types";
import { cn } from "@/lib/utils";

interface CameraBackdropProps {
  videoRef: RefObject<HTMLVideoElement | null>;
  modalOpen: boolean;
  shutterKey: number;
}

export function CameraBackdrop({
  videoRef,
  modalOpen,
  shutterKey,
}: CameraBackdropProps) {
  return (
    <div
      className="cam-backdrop no-print fixed inset-0 z-0 overflow-hidden"
      style={{
        background:
          "radial-gradient(circle at 38% 45%, #262626 0%, #141414 58%, #0a0a0a 100%)",
      }}
    >
      <video
        id="video"
        ref={videoRef}
        playsInline
        muted
        autoPlay
        className={cn(
          "block h-full w-full object-cover transition-all duration-300 ease-out",
          modalOpen && "scale-[1.02] blur-[10px] brightness-75"
        )}
      />
      <div
        className="pointer-events-none absolute inset-0"
        style={{
          background:
            "linear-gradient(180deg, rgba(10,10,10,0.34) 0%, rgba(10,10,10,0.04) 22%, rgba(10,10,10,0.04) 64%, rgba(10,10,10,0.56) 100%)",
        }}
      />
      {shutterKey > 0 && (
        <div
          key={shutterKey}
          id="shutterFlash"
          className="pointer-events-none absolute inset-0 z-[3] bg-white animate-shutter-flash"
        />
      )}
    </div>
  );
}

interface CameraOverlayProps {
  lang: LangCode;
  camOn: boolean;
  camError: string | null;
  onStartCamera: () => void;
  callLive: boolean;
  reticleState: ReticleState;
  mobileReticleTop: number;
  coach: CoachState;
  liveSpecs: PhotoSpec[];
  activeStep: OrderedItem | null;
  activeStepIndex: number;
  totalSteps: number;
  mobileRailOpen: boolean;
}

export function CameraOverlay({
  lang,
  camOn,
  camError,
  onStartCamera,
  callLive,
  reticleState,
  mobileReticleTop,
  coach,
  liveSpecs,
  activeStep,
  activeStepIndex,
  totalSteps,
  mobileRailOpen,
}: CameraOverlayProps) {
  const cornerColor =
    reticleState === "captured"
      ? "border-[#4ade80] scale-105"
      : reticleState === "warn"
        ? "border-[#fbbf24]"
        : reticleState === "scanning"
          ? "border-white"
          : "border-white/75";

  return (
    <>
      {/* Optical KYC viewfinder reticle */}
      <div
        id="reticle"
        style={
          {
            "--mobile-reticle-top": `${mobileReticleTop}px`,
          } as React.CSSProperties
        }
        className={cn(
          "kyc-reticle pointer-events-none absolute z-[2] transition-opacity duration-300",
          "inset-x-11 top-[84px] bottom-[168px]",
          "max-[859px]:inset-x-6 max-[859px]:top-[var(--mobile-reticle-top,252px)] max-[859px]:bottom-[184px]",
          callLive ? "opacity-90" : "opacity-60",
          reticleState
        )}
      >
        <i
          className={cn(
            "absolute top-0 left-0 h-6 w-6 rounded-tl-[10px] border-t-[2.25px] border-l-[2.25px] transition-all duration-200",
            cornerColor
          )}
        />
        <i
          className={cn(
            "absolute top-0 right-0 h-6 w-6 rounded-tr-[10px] border-t-[2.25px] border-r-[2.25px] transition-all duration-200",
            cornerColor
          )}
        />
        <i
          className={cn(
            "absolute bottom-0 left-0 h-6 w-6 rounded-bl-[10px] border-b-[2.25px] border-l-[2.25px] transition-all duration-200",
            cornerColor
          )}
        />
        <i
          className={cn(
            "absolute bottom-0 right-0 h-6 w-6 rounded-br-[10px] border-b-[2.25px] border-r-[2.25px] transition-all duration-200",
            cornerColor
          )}
        />
        {reticleState === "scanning" && (
          <div
            className="absolute left-1.5 right-1.5 h-0.5 animate-scan-line"
            style={{
              background:
                "linear-gradient(90deg, transparent, rgba(255,255,255,0.92), transparent)",
              boxShadow: "0 0 14px rgba(255,255,255,0.55)",
            }}
          />
        )}
      </div>

      {/* Top-center Live Focus / Vision Coach HUD */}
      <div
        style={
          {
            "--mobile-reticle-top": `${mobileReticleTop}px`,
          } as React.CSSProperties
        }
        className={cn(
          "pointer-events-none absolute top-[68px] left-1/2 z-[8] flex w-full max-w-[min(460px,88%)] -translate-x-1/2 flex-col items-center gap-2 transition-opacity",
          "max-[859px]:top-[var(--mobile-reticle-top,252px)] max-[859px]:max-w-[calc(100%-24px)]",
          mobileRailOpen && "max-[859px]:opacity-0"
        )}
      >
        {/* Active live-call focus banner pill */}
        {callLive && activeStep && !coach.visible && (
          <div className="hidden items-center gap-2 rounded-full border border-white/70 bg-background/94 px-3.5 py-1.5 text-xs shadow-md backdrop-blur-md md:inline-flex">
            <Badge
              variant="secondary"
              className="rounded-full px-2 py-0 font-mono text-[10.5px] tabular-nums"
            >
              {activeStepIndex + 1}/{totalSteps}
            </Badge>
            <span className="max-w-[280px] truncate font-medium text-foreground">
              {cleanLabel(activeStep.it.label)}
            </span>
            {activeStep.it.type === "image" && (
              <span className="text-[11px] text-muted-foreground">
                · {t(lang, "showMe")}
              </span>
            )}
          </div>
        )}

        {/* Vision Coach / Warning Toast Pill */}
        <div
          id="coach"
          className={cn(
            "kyc-coach-pill items-center gap-2 rounded-full border px-3.5 py-2 text-[13px] font-medium shadow-md backdrop-blur-md transition-all",
            coach.visible ? "show inline-flex" : "hidden",
            coach.tone === "good" && "good border-success-border bg-success-bg text-success-fg",
            coach.tone === "bad" && "bad border-warning-border bg-warning-bg text-warning-fg",
            coach.tone === "neutral" && "border-border bg-background/95 text-foreground"
          )}
        >
          <span
            className={cn(
              "h-[7px] w-[7px] shrink-0 rounded-full",
              coach.tone === "good"
                ? "bg-success"
                : coach.tone === "bad"
                  ? "bg-warning"
                  : "bg-primary"
            )}
          />
          <span id="coachText">{coach.text}</span>
        </div>

        {/* Live OCR specs extracted from camera frame */}
        {liveSpecs.length > 0 && coach.visible && (
          <div className="flex flex-wrap justify-center gap-1.5">
            {liveSpecs.slice(0, 4).map((sp, i) => (
              <span
                key={`${sp.label}-${i}`}
                className="inline-flex items-center gap-1 rounded-full border border-white/25 bg-neutral-950/80 px-2.5 py-0.5 font-mono text-[11px] text-neutral-100 shadow-sm backdrop-blur-md"
              >
                <span className="text-neutral-400">{sp.label}:</span> {sp.value}
              </span>
            ))}
          </div>
        )}
      </div>

      {/* Camera permission fallback Card (hides automatically once live) */}
      <div
        id="camPrompt"
        className={cn(
          "kyc-cam-prompt absolute top-1/2 left-1/2 z-[4] w-[min(330px,88%)] -translate-x-1/2 -translate-y-1/2 transition-opacity duration-200 max-[859px]:top-[60%]",
          camOn ? "hidden pointer-events-none opacity-0" : "pointer-events-auto"
        )}
      >
        <Card className="border-border bg-background/96 py-0 shadow-lg backdrop-blur-md">
          <CardContent className="flex flex-col items-center gap-3 p-5 text-center">
            <div className="grid h-11 w-11 place-items-center rounded-xl border border-border bg-canvas text-foreground shadow-xs">
              <Camera className="h-5 w-5" />
            </div>
            <Button id="btnCam" type="button" onClick={onStartCamera} className="gap-2">
              <Camera className="h-4 w-4" />
              <span id="btnCamLabel">{camOn ? t(lang, "camOn") : t(lang, "startCam")}</span>
            </Button>
            <p id="camHintText" className="m-0 text-[12.5px] leading-relaxed text-muted-foreground">
              {camError || t(lang, "camHint")}
            </p>
          </CardContent>
        </Card>
      </div>
    </>
  );
}
