import { useEffect, useRef, useState } from "react";
import { Eraser, PenTool, X } from "lucide-react";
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
import { cleanLabel, t } from "@/lib/i18n";
import type { LangCode } from "@/lib/types";
import { cn } from "@/lib/utils";

interface SignatureDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  lang: LangCode;
  itemId: string | null;
  itemLabel: string;
  initialSigner: string;
  onSave: (itemId: string, dataUrl: string, signer: string) => Promise<void>;
}

export function SignatureDialog({
  open,
  onOpenChange,
  lang,
  itemId,
  itemLabel,
  initialSigner,
  onSave,
}: SignatureDialogProps) {
  const [signer, setSigner] = useState("");
  const [hasInk, setHasInk] = useState(false);
  const [drawing, setDrawing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const lastPtRef = useRef<{ x: number; y: number } | null>(null);
  const drawingRef = useRef(false);
  const cssSizeRef = useRef<{ w: number; h: number }>({ w: 0, h: 0 });

  const initCanvas = () => {
    const canvas = canvasRef.current;
    const wrap = wrapRef.current;
    if (!canvas || !wrap) return false;
    // Use clientWidth/clientHeight (unaffected by Radix zoom-in-95 scale animation)
    const cssW = wrap.clientWidth;
    const cssH = wrap.clientHeight;
    if (cssW < 10 || cssH < 10) return false;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.max(1, Math.round(cssW * dpr));
    canvas.height = Math.max(1, Math.round(cssH * dpr));
    cssSizeRef.current = { w: cssW, h: cssH };
    const ctx = canvas.getContext("2d");
    if (!ctx) return false;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.strokeStyle = "#171717";
    ctx.lineWidth = 2.4;
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    setHasInk(false);
    setDrawing(false);
    drawingRef.current = false;
    lastPtRef.current = null;
    return true;
  };

  useEffect(() => {
    if (open) {
      setSigner(initialSigner || "");
      setError(null);
      setHasInk(false);
      let cancelled = false;
      let rafId = 0;
      const attempt = (tries = 0) => {
        if (cancelled) return;
        if (!initCanvas() && tries < 6) {
          rafId = requestAnimationFrame(() => attempt(tries + 1));
        }
      };
      rafId = requestAnimationFrame(() => attempt(0));
      return () => {
        cancelled = true;
        cancelAnimationFrame(rafId);
      };
    }
  }, [open, initialSigner, itemId]);

  const clearCanvas = () => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.save();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.restore();
    setHasInk(false);
    setDrawing(false);
    drawingRef.current = false;
    lastPtRef.current = null;
    setError(null);
  };

  const getPt = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const r = canvasRef.current!.getBoundingClientRect();
    const { w, h } = cssSizeRef.current;
    const scaleX = r.width > 0 && w > 0 ? w / r.width : 1;
    const scaleY = r.height > 0 && h > 0 ? h / r.height : 1;
    return { x: (e.clientX - r.left) * scaleX, y: (e.clientY - r.top) * scaleY };
  };

  const handlePointerDown = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (e.button && e.button !== 0) return;
    e.preventDefault();
    canvasRef.current?.setPointerCapture?.(e.pointerId);
    const pt = getPt(e);
    drawingRef.current = true;
    lastPtRef.current = pt;
    setDrawing(true);
    setHasInk(true);
    setError(null);
    const ctx = canvasRef.current?.getContext("2d");
    if (ctx) {
      ctx.beginPath();
      ctx.arc(pt.x, pt.y, 1.2, 0, Math.PI * 2);
      ctx.fillStyle = "#171717";
      ctx.fill();
    }
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (!drawingRef.current || !lastPtRef.current) return;
    e.preventDefault();
    const cur = getPt(e);
    const ctx = canvasRef.current?.getContext("2d");
    if (ctx) {
      ctx.beginPath();
      ctx.moveTo(lastPtRef.current.x, lastPtRef.current.y);
      ctx.lineTo(cur.x, cur.y);
      ctx.stroke();
    }
    lastPtRef.current = cur;
  };

  const handlePointerUp = () => {
    drawingRef.current = false;
    lastPtRef.current = null;
    setDrawing(false);
  };

  const handleSave = async () => {
    if (!itemId || !canvasRef.current) return;
    if (!hasInk) {
      setError(t(lang, "sigBlankError"));
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const dataUrl = canvasRef.current.toDataURL("image/png");
      await onSave(itemId, dataUrl, signer.trim());
      onOpenChange(false);
    } catch (e) {
      setError(e instanceof Error ? e.message : t(lang, "sendFailed"));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        id="signatureModal"
        showCloseButton={false}
        className={cn(
          "flex max-h-[90dvh] w-[min(580px,calc(100vw-24px))] max-w-[580px] sm:max-w-[580px] flex-col gap-0 overflow-hidden rounded-xl border-border bg-card p-0 shadow-lg",
          open && "open"
        )}
      >
        <DialogHeader className="flex-row items-start justify-between gap-3 border-b border-border px-6 py-4 text-left">
          <div>
            <DialogTitle id="sigModalTitle" className="text-[16px] font-semibold tracking-[-0.02em]">
              {itemLabel ? cleanLabel(itemLabel) : t(lang, "sigTitle")}
            </DialogTitle>
            <DialogDescription className="mt-1 text-[13px] text-muted-foreground">
              {t(lang, "sigDesc")}
            </DialogDescription>
          </div>
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            data-close="signatureModal"
            aria-label={t(lang, "close")}
            onClick={() => onOpenChange(false)}
          >
            <X className="h-4 w-4" />
          </Button>
        </DialogHeader>

        <div className="flex flex-col gap-4 px-6 py-5">
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="sigSignerInput" className="text-[13px] font-medium">
              {t(lang, "signerName")}
            </Label>
            <Input
              id="sigSignerInput"
              type="text"
              maxLength={120}
              value={signer}
              onChange={(e) => setSigner(e.target.value)}
              placeholder={t(lang, "signerPlaceholder")}
              className="h-9 text-[13px]"
            />
          </div>

          <div className="flex flex-col gap-2">
            <div
              ref={wrapRef}
              id="sigPadWrap"
              className={cn(
                "relative h-[210px] w-full touch-none overflow-hidden rounded-xl border-[1.5px] border-dashed bg-white transition-colors",
                drawing ? "border-primary" : "border-neutral-300 hover:border-primary/60",
                hasInk && "has-ink"
              )}
            >
              <canvas
                ref={canvasRef}
                id="sigCanvas"
                onPointerDown={handlePointerDown}
                onPointerMove={handlePointerMove}
                onPointerUp={handlePointerUp}
                onPointerCancel={handlePointerUp}
                className="block h-full w-full cursor-crosshair touch-none"
              />
              <div
                id="sigGuide"
                className={cn(
                  "pointer-events-none absolute inset-0 flex flex-col items-center justify-end px-6 pb-7 text-[12.5px] text-muted-foreground transition-opacity",
                  hasInk && "opacity-0"
                )}
              >
                <div className="mb-2 w-full border-b border-border" />
                <span className="inline-flex items-center gap-1.5">
                  <PenTool className="h-3.5 w-3.5" />
                  {t(lang, "signHere")}
                </span>
              </div>
            </div>

            {error && (
              <div
                id="sigError"
                className="rounded-lg border border-warning-border bg-warning-bg px-3 py-2 text-[12.5px] font-medium text-warning-fg"
              >
                {error}
              </div>
            )}
          </div>
        </div>

        <div className="flex items-center justify-between gap-2 border-t border-border bg-canvas px-6 py-3.5">
          <Button
            id="btnSigClear"
            type="button"
            variant="ghost"
            size="sm"
            onClick={clearCanvas}
            className="gap-1.5"
          >
            <Eraser className="h-3.5 w-3.5" />
            {t(lang, "clear")}
          </Button>
          <div className="flex items-center gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              data-close="signatureModal"
              onClick={() => onOpenChange(false)}
            >
              {t(lang, "cancel")}
            </Button>
            <Button
              id="btnSigSave"
              type="button"
              size="sm"
              disabled={!hasInk || saving}
              onClick={handleSave}
            >
              {t(lang, "saveSignature")}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
