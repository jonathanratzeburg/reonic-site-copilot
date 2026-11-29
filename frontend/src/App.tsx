import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { CameraBackdrop, CameraOverlay } from "@/components/CameraStage";
import { ChecklistRail } from "@/components/ChecklistRail";
import { CommandPalette } from "@/components/CommandPalette";
import { LightboxDialog } from "@/components/LightboxDialog";
import { NewVisitDialog } from "@/components/NewVisitDialog";
import { PhotosDialog } from "@/components/PhotosDialog";
import { ReportDialog } from "@/components/ReportDialog";
import { ScopeDialog } from "@/components/ScopeDialog";
import { SignatureDialog } from "@/components/SignatureDialog";
import { TopBar } from "@/components/TopBar";
import { TranscriptDialog } from "@/components/TranscriptDialog";
import { VisitsDialog } from "@/components/VisitsDialog";
import { VoiceDock } from "@/components/VoiceDock";
import { Toaster } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import { api } from "@/lib/api";
import {
  ECHO_GATE_HOLD_MS,
  ECHO_GATE_RMS,
  installGradbotOggHeaderPatch,
  type GradbotSyncedAudioPlayer,
} from "@/lib/audio";
import {
  analyzeVideoFrame,
  grabFrame,
  grabSharpestFrame,
  type FrameStats,
} from "@/lib/camera";
import {
  cleanLabel,
  DEFAULT_LANG_META,
  fmtDisplayValue,
  normalizeLang,
  savedToText,
  t,
  tf,
} from "@/lib/i18n";
import type {
  ActiveModal,
  ChecklistSchema,
  CoachState,
  ConfirmState,
  ConflictChoice,
  HealthInfo,
  LangCode,
  LanguageMeta,
  OrbMode,
  OrderedItem,
  PhotoSpec,
  ReticleState,
  SchemaItem,
  VisitState,
} from "@/lib/types";

const NO_TURN = Symbol("no_turn");

function makeSid(): string {
  if (crypto.randomUUID) return crypto.randomUUID();
  return [...crypto.getRandomValues(new Uint8Array(16))]
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

export default function App() {
  const sidRef = useRef<string>(makeSid());

  // Core app state
  const [lang, setLang] = useState<LangCode>(() =>
    normalizeLang(localStorage.getItem("lang"))
  );
  const [langLoading, setLangLoading] = useState(false);
  const [langMeta, setLangMeta] = useState<Record<string, Partial<LanguageMeta>>>(
    () => ({ ...DEFAULT_LANG_META })
  );
  const [schema, setSchema] = useState<ChecklistSchema | null>(null);
  const [visit, setVisit] = useState<VisitState | null>(null);
  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [trRevision, setTrRevision] = useState(0);

  // UI & navigation state
  const [activeModal, setActiveModal] = useState<ActiveModal>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [commandOpen, setCommandOpen] = useState(false);
  const [mobileRailOpen, setMobileRailOpen] = useState(false);
  const [mobileReticleTop, setMobileReticleTop] = useState(252);
  const [photosNotice, setPhotosNotice] = useState<{
    text: string;
    warn: boolean;
    autoClearOnIdle?: boolean;
  } | null>(null);
  const photosNoticeTimerRef = useRef<number | null>(null);
  const [highlightSegIdx, setHighlightSegIdx] = useState<number | null>(null);
  const [sigItemId, setSigItemId] = useState<string | null>(null);
  const [lightbox, setLightbox] = useState<{ open: boolean; src: string; photoName: string }>({
    open: false,
    src: "",
    photoName: "",
  });

  // Checklist interaction state
  const [currentItem, setCurrentItem] = useState<string | null>(null);
  const [expandedItem, setExpandedItem] = useState<string | null>(null);
  const [editingItem, setEditingItem] = useState<string | null>(null);
  const [markingNpItem, setMarkingNpItem] = useState<string | null>(null);
  const [justDoneIds, setJustDoneIds] = useState<Set<string>>(new Set());
  const [filterResetNonce, setFilterResetNonce] = useState(0);

  // Camera state
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const camStreamRef = useRef<MediaStream | null>(null);
  const camDevicesRef = useRef<MediaDeviceInfo[]>([]);
  const camIdxRef = useRef(0);
  const [camOn, setCamOn] = useState(false);
  const [camError, setCamError] = useState<string | null>(null);
  const [torchSupported, setTorchSupported] = useState(false);
  const [torchOn, setTorchOn] = useState(false);
  const [torchHint, setTorchHint] = useState(false);
  const [canFlipCam, setCanFlipCam] = useState(false);
  const [shutterKey, setShutterKey] = useState(0);
  const [snapBusy, setSnapBusy] = useState(false);
  const [watchEnabled, setWatchEnabled] = useState(true);
  const [reticleState, setReticleState] = useState<ReticleState>("");
  const [liveSpecs, setLiveSpecs] = useState<PhotoSpec[]>([]);

  // Voice call state
  const [callLive, setCallLive] = useState(false);
  const [callBusy, setCallBusy] = useState(false);
  const [reconnecting, setReconnecting] = useState(false);
  const [micMuted, setMicMuted] = useState(false);
  const [callClock, setCallClock] = useState("00:00");
  const [orbMode, setOrbMode] = useState<OrbMode>("idle");
  const [analyserNode, setAnalyserNode] = useState<AnalyserNode | null>(null);
  const [agentLine, setAgentLine] = useState("");
  const [userLine, setUserLine] = useState("");
  const [coach, setCoach] = useState<CoachState>({
    text: "",
    tone: "neutral",
    visible: false,
  });
  const [confirm, setConfirm] = useState<ConfirmState>({
    text: "",
    np: false,
    visible: false,
  });

  // Mutable refs for async callbacks & WebSocket handlers
  const railRef = useRef<HTMLElement | null>(null);
  const checklistRef = useRef<HTMLDivElement | null>(null);
  const schemaCacheRef = useRef<Partial<Record<LangCode, ChecklistSchema>>>({});
  const trCacheRef = useRef<Record<LangCode, Record<string, string>>>({
    en: {},
    es: {},
    de: {},
    fr: {},
    pt: {},
  });
  const trFailedRef = useRef<Record<LangCode, Set<string>>>({
    en: new Set(),
    es: new Set(),
    de: new Set(),
    fr: new Set(),
    pt: new Set(),
  });
  const translatingRef = useRef(false);
  const trPendingRef = useRef(false);

  const langRef = useRef<LangCode>(lang);
  langRef.current = lang;
  const visitRef = useRef<VisitState | null>(visit);
  visitRef.current = visit;
  const schemaRef = useRef<ChecklistSchema | null>(schema);
  schemaRef.current = schema;
  const camOnRef = useRef(camOn);
  camOnRef.current = camOn;
  const torchOnRef = useRef(torchOn);
  torchOnRef.current = torchOn;
  const watchRef = useRef(watchEnabled);
  watchRef.current = watchEnabled;
  const callLiveRef = useRef(callLive);
  callLiveRef.current = callLive;
  const micMutedRef = useRef(micMuted);
  micMutedRef.current = micMuted;
  const currentItemRef = useRef(currentItem);
  currentItemRef.current = currentItem;
  const activeModalRef = useRef(activeModal);
  activeModalRef.current = activeModal;

  const wsRef = useRef<WebSocket | null>(null);
  const playerRef = useRef<GradbotSyncedAudioPlayer | null>(null);
  const isRecordingRef = useRef(false);
  const echoGatedRef = useRef(false);
  const echoGateIvRef = useRef<number | null>(null);
  const curARef = useRef<number | symbol>(NO_TURN);
  const curURef = useRef<number | symbol>(NO_TURN);
  const userTurnNewRef = useRef(true);
  const callStartMsRef = useRef(0);
  const callAnswersRef = useRef(0);
  const langSwitchingRef = useRef(false);
  const wsManualCloseRef = useRef(false);
  const wsReconnectingRef = useRef(false);
  const wsReconnectAttemptsRef = useRef(0);
  const wsReconnectTimerRef = useRef<number | null>(null);
  const wakeLockRef = useRef<{ release?: () => Promise<void> } | null>(null);
  const orbDecayTimerRef = useRef<number | null>(null);
  const coachTimerRef = useRef<number | null>(null);
  const confirmTimerRef = useRef<number | null>(null);
  const reticleTimerRef = useRef<number | null>(null);
  const lastWatchLumaRef = useRef<Float32Array | null>(null);
  const lastWatchSentMsRef = useRef(0);
  const lowLightNotifiedRef = useRef(false);

  // Dynamic translation helper
  const tr = useCallback(
    (text: string): string => {
      void trRevision;
      if (!text || lang === "en") return text;
      return trCacheRef.current[lang]?.[text] || text;
    },
    [lang, trRevision]
  );

  // Sync body classes for CSS + E2E state selectors
  useEffect(() => {
    document.documentElement.lang = lang;
  }, [lang]);

  useEffect(() => {
    document.body.classList.toggle("incall", callLive || reconnecting);
  }, [callLive, reconnecting]);

  useEffect(() => {
    document.body.classList.toggle("modal-open", activeModal !== null || lightbox.open);
  }, [activeModal, lightbox.open]);

  useEffect(() => {
    document.body.classList.toggle("mobile-rail-open", mobileRailOpen);
  }, [mobileRailOpen]);

  // Sync mobile viewfinder reticle top below compact checklist card
  const syncMobileReticle = useCallback(() => {
    const rail = railRef.current;
    if (!rail || window.innerWidth >= 860 || mobileRailOpen) return;
    const bottom = Math.round(rail.getBoundingClientRect().bottom);
    const nextTop = Math.min(Math.max(bottom + 14, 180), Math.max(180, window.innerHeight - 240));
    setMobileReticleTop(nextTop);
  }, [mobileRailOpen]);

  useEffect(() => {
    syncMobileReticle();
    const rail = railRef.current;
    const ro = rail ? new ResizeObserver(() => syncMobileReticle()) : null;
    if (rail && ro) ro.observe(rail);
    window.addEventListener("resize", syncMobileReticle);
    return () => {
      ro?.disconnect();
      window.removeEventListener("resize", syncMobileReticle);
    };
  }, [syncMobileReticle, visit?.version]);

  // Reticle & feedback helpers
  const fireShutter = useCallback(() => {
    setShutterKey((k) => k + 1);
  }, []);

  const flashReticle = useCallback((state: ReticleState) => {
    setReticleState(state);
    if (reticleTimerRef.current) clearTimeout(reticleTimerRef.current);
    if (state === "captured" || state === "warn") {
      reticleTimerRef.current = window.setTimeout(() => setReticleState(""), 2200);
    }
  }, []);

  const showCoach = useCallback(
    (msg: {
      coach?: string;
      caption?: string;
      captured?: string[];
      quality?: { usable?: boolean } | null;
      specs?: PhotoSpec[];
    }) => {
      const txt = msg.coach || msg.caption;
      if (!txt) return;
      const good = (msg.captured || []).length > 0;
      const bad = msg.quality && msg.quality.usable === false;
      const tone: CoachState["tone"] = good ? "good" : bad ? "bad" : "neutral";
      const displayText = good
        ? savedToText(langRef.current, msg.captured!.join(", "))
        : txt;
      setCoach({ text: displayText, tone, visible: true });
      setLiveSpecs(msg.specs || []);
      if (good) {
        fireShutter();
        flashReticle("captured");
      } else if (bad) {
        flashReticle("warn");
      } else {
        flashReticle("");
      }
      if (coachTimerRef.current) clearTimeout(coachTimerRef.current);
      coachTimerRef.current = window.setTimeout(() => {
        setCoach((prev) => ({ ...prev, visible: false }));
      }, 5200);
    },
    [fireShutter, flashReticle]
  );

  const showConfirm = useCallback((text: string, np: boolean) => {
    setConfirm({ text: (np ? "— " : "✓ ") + text, np, visible: true });
    if (confirmTimerRef.current) clearTimeout(confirmTimerRef.current);
    confirmTimerRef.current = window.setTimeout(() => {
      setConfirm((prev) => ({ ...prev, visible: false }));
    }, 3800);
  }, []);

  // Schema & dynamic translations
  const loadSchemaForLang = useCallback(async (code: LangCode) => {
    if (schemaCacheRef.current[code]) {
      if (langRef.current === code) setSchema(schemaCacheRef.current[code]!);
      return;
    }
    setLangLoading(true);
    try {
      const s = await api.getSchema(code);
      schemaCacheRef.current[code] = s;
      if (langRef.current === code) setSchema(s);
    } finally {
      setLangLoading(false);
    }
  }, []);

  const ensureDynamicTranslations = useCallback(async (s: VisitState | null) => {
    const code = langRef.current;
    if (!s || code === "en") return;
    if (translatingRef.current) {
      trPendingRef.current = true;
      return;
    }
    const cache = trCacheRef.current[code];
    const failed = trFailedRef.current[code];
    const needed = new Set<string>();
    for (const f of s.result?.flags || []) {
      if (f.text && !cache[f.text] && !failed.has(f.text)) needed.add(f.text);
    }
    for (const r of Object.values(s.result?.items || {})) {
      if (r.note && !cache[r.note] && !failed.has(r.note)) needed.add(r.note);
      for (const e of r.evidence || []) {
        if (e.note && !cache[e.note] && !failed.has(e.note)) needed.add(e.note);
      }
    }
    for (const p of s.photos || []) {
      if (p.caption && !cache[p.caption] && !failed.has(p.caption)) needed.add(p.caption);
      for (const iss of p.quality?.issues || []) {
        if (iss && !cache[iss] && !failed.has(iss)) needed.add(iss);
      }
      for (const bx of p.boxes || []) {
        if (bx.label && !cache[bx.label] && !failed.has(bx.label)) needed.add(bx.label);
      }
    }
    if (!needed.size) return;
    translatingRef.current = true;
    trPendingRef.current = false;
    let updated = false;
    try {
      const res = await api.translate(code, [...needed]);
      const map = res.translations || {};
      for (const key of needed) {
        if (map[key] && map[key] !== key) {
          cache[key] = map[key];
          updated = true;
        } else {
          failed.add(key);
        }
      }
    } catch {
      for (const key of needed) failed.add(key);
    } finally {
      translatingRef.current = false;
    }
    if (langRef.current === code && updated) {
      setTrRevision((n) => n + 1);
    }
    if (trPendingRef.current && visitRef.current && langRef.current !== "en") {
      trPendingRef.current = false;
      ensureDynamicTranslations(visitRef.current);
    }
  }, []);

  // Apply fresh visit state + trigger newly completed animations
  const applyVisitState = useCallback(
    (nextState: VisitState, resetEditors = false) => {
      const prevItems = visitRef.current?.result?.items || {};
      const nextItems = nextState.result?.items || {};
      const curSchema = schemaRef.current;

      if (!resetEditors && curSchema && visitRef.current?.id === nextState.id) {
        const newlyDoneIds: string[] = [];
        for (const b of curSchema.blocks) {
          for (const seg of b.segments) {
            for (const it of seg.items) {
              const before = prevItems[it.id];
              const after = nextItems[it.id];
              if (!before || !after) continue;
              if (
                before.status !== after.status ||
                JSON.stringify(before.value) !== JSON.stringify(after.value)
              ) {
                if (after.status === "filled" || after.status === "not possible") {
                  newlyDoneIds.push(it.id);
                  if (callLiveRef.current && before.status !== after.status) {
                    callAnswersRef.current += 1;
                    const lbl = cleanLabel(it.label);
                    if (after.status === "filled") {
                      showConfirm(
                        `${lbl}: ${
                          it.type === "image"
                            ? t(langRef.current, "photoSaved")
                            : fmtDisplayValue(it.option_labels, after.value)
                        }`,
                        false
                      );
                    } else {
                      showConfirm(`${lbl}: ${t(langRef.current, "notPossible")}`, true);
                    }
                  }
                }
              }
            }
          }
        }
        if (newlyDoneIds.length > 0) {
          setJustDoneIds((prev) => new Set([...prev, ...newlyDoneIds]));
          window.setTimeout(() => {
            setJustDoneIds((prev) => {
              const next = new Set(prev);
              newlyDoneIds.forEach((id) => next.delete(id));
              return next;
            });
          }, 950);
        }
      }

      localStorage.setItem("visitId", nextState.id);
      setVisit(nextState);
      if (nextState.progress?.stage !== "photos") {
        setPhotosNotice((prev) => (prev?.autoClearOnIdle ? null : prev));
      }
      if (resetEditors) {
        setEditingItem(null);
        setMarkingNpItem(null);
        setExpandedItem(null);
        setCurrentItem(null);
        setLiveSpecs([]);
      }
      if (langRef.current !== "en") ensureDynamicTranslations(nextState);
    },
    [ensureDynamicTranslations, showConfirm]
  );

  // Ordered checklist items derived from schema + current visit
  const ordered: OrderedItem[] = useMemo(() => {
    if (!schema || !visit) return [];
    const itemsMap = visit.result?.items || {};
    const blockerIds = new Set(
      (visit.readiness?.blockers || []).map((b) => b.item_id)
    );
    const out: OrderedItem[] = [];
    for (const block of schema.blocks) {
      for (const seg of block.segments) {
        for (const it of seg.items) {
          if (itemsMap[it.id]) {
            out.push({
              it,
              seg,
              block,
              r: itemsMap[it.id],
              isKey: Boolean(it.required || blockerIds.has(it.id)),
            });
          }
        }
      }
    }
    return out;
  }, [schema, visit]);

  const findItem = useCallback(
    (id: string | null): SchemaItem | null => {
      if (!id || !schemaRef.current) return null;
      for (const b of schemaRef.current.blocks) {
        for (const seg of b.segments) {
          for (const it of seg.items) {
            if (it.id === id) return it;
          }
        }
      }
      return null;
    },
    []
  );

  const firstOpenId = useMemo(
    () =>
      ordered.find(({ r }) =>
        ["conflict", "needs human", "missing"].includes(r.status)
      )?.it.id || null,
    [ordered]
  );

  const activeId =
    currentItem && visit?.result?.items?.[currentItem] ? currentItem : firstOpenId;
  const activeStepIndex = activeId
    ? ordered.findIndex((o) => o.it.id === activeId)
    : -1;
  const activeStep = activeStepIndex >= 0 ? ordered[activeStepIndex] : null;

  // Scroll helper
  const scrollToItem = useCallback((id: string) => {
    if (window.innerWidth < 860 && !railRef.current?.classList.contains("mobile-open")) {
      if (checklistRef.current) checklistRef.current.scrollTop = 0;
      return;
    }
    const el = document.querySelector(`.step[data-id="${CSS.escape(id)}"]`);
    if (el) el.scrollIntoView({ behavior: "smooth", block: "center" });
  }, []);

  // ── Camera lifecycle ───────────────────────────────────────────────────────
  const checkLowLightHint = useCallback(
    (stats: FrameStats | null) => {
      if (!stats) return;
      if (stats.lum < 48 && !torchOnRef.current) {
        setTorchHint(true);
        if (!lowLightNotifiedRef.current && callLiveRef.current) {
          lowLightNotifiedRef.current = true;
          showCoach({
            coach: t(langRef.current, "lowLightHint"),
            quality: { usable: true },
          });
        }
      } else if (torchOnRef.current || stats.lum >= 56) {
        setTorchHint(false);
      }
    },
    [showCoach]
  );

  const openCam = useCallback(async (deviceId?: string) => {
    const constraints: MediaStreamConstraints = deviceId
      ? {
          video: {
            width: { ideal: 1920 },
            height: { ideal: 1080 },
            deviceId: { exact: deviceId },
          },
        }
      : {
          video: {
            width: { ideal: 1920 },
            height: { ideal: 1080 },
            facingMode: "environment",
          },
        };
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia(constraints);
    } catch {
      stream = await navigator.mediaDevices.getUserMedia({ video: true });
    }
    camStreamRef.current?.getTracks().forEach((tr) => tr.stop());
    camStreamRef.current = stream;
    setTorchOn(false);
    setTorchHint(false);

    const v = videoRef.current;
    if (v) {
      v.srcObject = stream;
      if (v.readyState < 1) {
        await new Promise<void>((ok) => {
          v.onloadedmetadata = () => ok();
          setTimeout(ok, 1200);
        });
      }
      v.play?.().catch(() => {});
    }

    const track = stream.getVideoTracks()[0];
    const caps = (track?.getCapabilities?.() ?? {}) as MediaTrackCapabilities & {
      torch?: boolean;
    };
    setTorchSupported(Boolean(caps.torch));
  }, []);

  const startCamera = useCallback(
    async (silent = false) => {
      if (!navigator.mediaDevices?.getUserMedia) {
        if (!silent) setCamError(t(langRef.current, "camBlocked"));
        return;
      }
      try {
        const preferred = localStorage.getItem("cam") || undefined;
        await openCam(preferred).catch(() => openCam());
        setCamOn(true);
        setCamError(null);
        const devices = (await navigator.mediaDevices.enumerateDevices()).filter(
          (d) => d.kind === "videoinput"
        );
        camDevicesRef.current = devices;
        const activeDevId = camStreamRef.current?.getVideoTracks()[0]?.getSettings?.().deviceId;
        camIdxRef.current = Math.max(
          0,
          devices.findIndex((d) => d.deviceId === activeDevId)
        );
        setCanFlipCam(devices.length >= 2);
      } catch (e) {
        if (!silent) {
          console.error(e);
          setCamError(t(langRef.current, "camBlocked"));
        }
      }
    },
    [openCam]
  );

  const handleFlipCam = useCallback(async () => {
    const devs = camDevicesRef.current;
    if (devs.length < 2) return;
    camIdxRef.current = (camIdxRef.current + 1) % devs.length;
    const id = devs[camIdxRef.current].deviceId;
    try {
      await openCam(id);
      localStorage.setItem("cam", id);
    } catch (e) {
      showCoach({
        coach: e instanceof Error ? e.message : t(langRef.current, "camBlocked"),
        quality: { usable: false },
      });
    }
  }, [openCam, showCoach]);

  const handleToggleTorch = useCallback(async () => {
    const track = camStreamRef.current?.getVideoTracks?.()[0];
    if (!track?.applyConstraints) return;
    const next = !torchOnRef.current;
    try {
      await track.applyConstraints({
        advanced: [{ torch: next } as MediaTrackConstraintSet],
      });
      setTorchOn(next);
      if (next) setTorchHint(false);
    } catch {
      setTorchOn(false);
      showCoach({
        coach: t(langRef.current, "torchFailed"),
        quality: { usable: false },
      });
    }
  }, [showCoach]);

  // ── Boot & Polling ─────────────────────────────────────────────────────────
  useEffect(() => {
    installGradbotOggHeaderPatch();
    startCamera(true);

    (async () => {
      try {
        const langsRes = await api.getLanguages();
        const nextMeta: Record<string, Partial<LanguageMeta>> = { ...DEFAULT_LANG_META };
        for (const l of langsRes.languages || []) nextMeta[l.code] = l;
        setLangMeta(nextMeta);
      } catch {
        // fallback defaults
      }

      await loadSchemaForLang(langRef.current);

      try {
        setHealth(await api.getHealth());
      } catch {
        // ignore
      }

      const saved = localStorage.getItem("visitId");
      if (saved) {
        try {
          const loaded = await api.getVisit(saved);
          applyVisitState(loaded, true);
          return;
        } catch {
          // create empty below
        }
      }
      try {
        const empty = await api.createEmptyVisit();
        applyVisitState(empty, true);
      } catch (e) {
        console.error(e);
      }
    })();

    return () => {
      camStreamRef.current?.getTracks().forEach((tr) => tr.stop());
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const pollVisit = useCallback(async () => {
    const cur = visitRef.current;
    if (!cur?.id) return;
    try {
      const s = await api.getVisit(cur.id, cur.version);
      if (!s.unchanged) {
        applyVisitState(s, false);
      } else if (s.progress) {
        setVisit((prev) => (prev ? { ...prev, progress: s.progress } : prev));
        if (s.progress.stage !== "photos") {
          setPhotosNotice((prev) => (prev?.autoClearOnIdle ? null : prev));
        }
      }
    } catch {
      // transient poll error ignored
    }
  }, [applyVisitState]);

  useEffect(() => {
    const iv = window.setInterval(() => {
      pollVisit();
    }, 950);
    return () => clearInterval(iv);
  }, [pollVisit]);

  // ── Send camera frames & Snap photo ────────────────────────────────────────
  const sendFrame = useCallback(
    async (watch: boolean) => {
      if (!callLiveRef.current || !camOnRef.current) return;
      const v = videoRef.current;
      if (watch) {
        const stats = analyzeVideoFrame(v, lastWatchLumaRef.current);
        checkLowLightHint(stats);
        const now = Date.now();
        const stale = now - lastWatchSentMsRef.current > 12000;
        if (stats && !stale && (stats.diff < 4.5 || stats.sharpness < 10)) return;
        if (stats) lastWatchLumaRef.current = stats.luma;
        lastWatchSentMsRef.current = now;
      }
      const image = watch
        ? grabFrame(v, 1280)
        : await grabSharpestFrame(v, 1280, 3, checkLowLightHint);
      if (!image || !callLiveRef.current) return;
      try {
        await api.postFrame(sidRef.current, image, watch);
      } catch {
        // ignore transient frame errors
      }
    },
    [checkLowLightHint]
  );

  useEffect(() => {
    const iv = window.setInterval(() => {
      if (callLiveRef.current && camOnRef.current && watchRef.current) {
        sendFrame(true);
      }
    }, 3500);
    return () => clearInterval(iv);
  }, [sendFrame]);

  const waitForPhotoFeedback = useCallback(
    async (photoName: string, targetVisitId: string, timeoutMs = 15000) => {
      const startMs = Date.now();
      const deadline = startMs + timeoutMs;
      while (Date.now() < deadline && visitRef.current?.id === targetVisitId) {
        await new Promise((ok) => setTimeout(ok, 650));
        if (visitRef.current?.id !== targetVisitId) return;
        try {
          const st = await api.getVisit(targetVisitId);
          if (visitRef.current?.id !== targetVisitId) return;
          applyVisitState(st, false);
          const p = (st.photos || []).find((x) => x.name === photoName);
          if (p && (p.caption || p.quality)) {
            const bad = p.quality && p.quality.usable === false;
            if (bad) {
              const iss =
                (p.quality?.issues || [])
                  .map((x) => trCacheRef.current[langRef.current]?.[x] || x)
                  .join(", ") || "quality";
              showCoach({
                coach: tf(langRef.current, "photoRetake", { issues: iss }),
                quality: { usable: false },
              });
            } else {
              const slotNames = (p.assigned_slots || []).map((id) =>
                cleanLabel(findItem(id)?.label || id)
              );
              showCoach({
                coach: p.caption
                  ? trCacheRef.current[langRef.current]?.[p.caption] || p.caption
                  : t(langRef.current, "photoSaved"),
                captured: slotNames,
                quality: { usable: true },
                specs: p.specs,
              });
            }
            return;
          }
          if (p && st.progress?.stage === "done" && Date.now() - startMs > 1800) break;
        } catch {
          // continue
        }
      }
      if (visitRef.current?.id !== targetVisitId) return;
      showCoach({
        coach: t(langRef.current, "photoSaved"),
        quality: { usable: true },
      });
      flashReticle("captured");
    },
    [applyVisitState, findItem, flashReticle, showCoach]
  );

  const handleSnap = useCallback(async () => {
    const curVisit = visitRef.current;
    if (!curVisit?.id || !camOnRef.current) return;
    setSnapBusy(true);
    try {
      const image = await grabSharpestFrame(videoRef.current, 1600, 3, checkLowLightHint);
      if (!image) return;
      fireShutter();
      flashReticle("scanning");
      showCoach({
        coach: t(langRef.current, "checkingShot"),
        quality: { usable: true },
      });
      const blob = await (await fetch(image)).blob();
      const fd = new FormData();
      fd.append("photos", blob, `snap_${Date.now()}.jpg`);
      const focused = currentItemRef.current ? findItem(currentItemRef.current) : null;
      if (focused && focused.type === "image") fd.append("slot_id", focused.id);
      const data = await api.uploadPhotos(curVisit.id, fd);
      const addedName = data.added?.[0];
      if (addedName) {
        waitForPhotoFeedback(addedName, curVisit.id);
      } else {
        showCoach({
          coach: t(langRef.current, "photoSaved"),
          quality: { usable: true },
        });
        flashReticle("captured");
        pollVisit();
      }
    } catch (e) {
      showCoach({
        coach: e instanceof Error ? e.message : t(langRef.current, "sendFailed"),
        quality: { usable: false },
      });
    } finally {
      setSnapBusy(false);
    }
  }, [
    checkLowLightHint,
    findItem,
    fireShutter,
    flashReticle,
    pollVisit,
    showCoach,
    waitForPhotoFeedback,
  ]);

  // ── Voice call + Echo gate + Auto-reconnect ────────────────────────────────
  const syncMicEnabled = useCallback(() => {
    const enabled = !micMutedRef.current && !echoGatedRef.current;
    playerRef.current?.audioProcessor?.mediaStream
      ?.getAudioTracks?.()
      .forEach((track) => {
        if (track.enabled !== enabled) track.enabled = enabled;
      });
  }, []);

  const setMutedState = useCallback(
    (muted: boolean) => {
      micMutedRef.current = muted;
      setMicMuted(muted);
      syncMicEnabled();
      if (callLiveRef.current) {
        setOrbMode(muted ? "muted" : "listening");
      }
    },
    [syncMicEnabled]
  );

  const startEchoGate = useCallback(() => {
    if (echoGateIvRef.current) clearInterval(echoGateIvRef.current);
    echoGateIvRef.current = null;
    echoGatedRef.current = false;
    const ap = playerRef.current?.audioProcessor;
    const an = ap?.outputAnalyser;
    const tracks = ap?.mediaStream?.getAudioTracks?.();
    setAnalyserNode(an || null);
    if (!an || !tracks?.length) return;
    const buf = new Float32Array(an.fftSize);
    let lastOut = -Infinity;
    echoGateIvRef.current = window.setInterval(() => {
      an.getFloatTimeDomainData(buf);
      let sum = 0;
      for (let i = 0; i < buf.length; i++) sum += buf[i] * buf[i];
      const now = performance.now();
      if (Math.sqrt(sum / buf.length) > ECHO_GATE_RMS) lastOut = now;
      const agentAudible = now - lastOut < ECHO_GATE_HOLD_MS;
      if (echoGatedRef.current !== agentAudible) {
        echoGatedRef.current = agentAudible;
        syncMicEnabled();
      }
    }, 30);
  }, [syncMicEnabled]);

  // Live call clock updater
  useEffect(() => {
    if (!callLive) return;
    const update = () => {
      const s = Math.max(0, Math.floor((Date.now() - callStartMsRef.current) / 1000));
      setCallClock(
        `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`
      );
    };
    update();
    const iv = window.setInterval(update, 1000);
    return () => clearInterval(iv);
  }, [callLive]);

  const endCall = useCallback((suppressReport = false) => {
    wsManualCloseRef.current = !langSwitchingRef.current;
    wsReconnectingRef.current = false;
    setReconnecting(false);
    wsReconnectAttemptsRef.current = 0;
    if (wsReconnectTimerRef.current) clearTimeout(wsReconnectTimerRef.current);
    wsReconnectTimerRef.current = null;
    setTorchHint(false);

    const sock = wsRef.current;
    wsRef.current = null;
    if (sock) {
      sock.onclose = null;
      sock.onmessage = null;
      if (sock.readyState === WebSocket.OPEN) {
        sock.send(JSON.stringify({ type: "stop" }));
      }
      sock.close();
    }

    const wasLive = callLiveRef.current;
    isRecordingRef.current = false;
    callLiveRef.current = false;
    setCallLive(false);

    if (echoGateIvRef.current) clearInterval(echoGateIvRef.current);
    echoGateIvRef.current = null;
    echoGatedRef.current = false;
    setAnalyserNode(null);

    curARef.current = NO_TURN;
    curURef.current = NO_TURN;
    userTurnNewRef.current = true;
    setMutedState(false);

    playerRef.current?.stop();
    playerRef.current = null;
    if (orbDecayTimerRef.current) clearTimeout(orbDecayTimerRef.current);

    if (langSwitchingRef.current) return;

    setAgentLine("");
    setUserLine("");
    setOrbMode("idle");
    setReticleState("");
    setCurrentItem(null);
    wakeLockRef.current?.release?.().catch(() => {});
    wakeLockRef.current = null;

    if (!suppressReport && wasLive && callAnswersRef.current > 0) {
      setActiveModal("report");
    }
    callAnswersRef.current = 0;
  }, [setMutedState]);

  const startCallRef = useRef<(opts?: { isReconnect?: boolean }) => Promise<void>>(
    async () => {}
  );

  const scheduleReconnect = useCallback(() => {
    wsRef.current = null;
    callLiveRef.current = false;
    setCallLive(false);
    isRecordingRef.current = false;
    if (echoGateIvRef.current) clearInterval(echoGateIvRef.current);
    echoGateIvRef.current = null;
    echoGatedRef.current = false;
    setAnalyserNode(null);
    playerRef.current?.stop();
    playerRef.current = null;
    wsReconnectingRef.current = true;
    setReconnecting(true);
    wsReconnectAttemptsRef.current += 1;
    setOrbMode("connecting");
    showCoach({
      coach: t(langRef.current, "reconnecting"),
      quality: { usable: false },
    });
    const delay = 1000 * Math.pow(2, wsReconnectAttemptsRef.current - 1);
    wsReconnectTimerRef.current = window.setTimeout(() => {
      if (!wsManualCloseRef.current && wsReconnectingRef.current) {
        startCallRef.current({ isReconnect: true });
      }
    }, delay);
  }, [showCoach]);

  const handleSetLanguage = useCallback(
    async (nextCode: LangCode, { fromServer = false } = {}) => {
      const code = normalizeLang(nextCode);
      const changed = code !== langRef.current;
      langRef.current = code;
      setLang(code);
      localStorage.setItem("lang", code);

      if (changed && callLiveRef.current && !fromServer) {
        if (wsRef.current?.readyState === WebSocket.OPEN) {
          wsRef.current.send(JSON.stringify({ type: "config", language: code }));
        } else {
          langSwitchingRef.current = true;
          endCall();
          window.setTimeout(() => startCallRef.current(), 250);
        }
      }

      await loadSchemaForLang(code);
      if (visitRef.current) {
        await ensureDynamicTranslations(visitRef.current);
      }
    },
    [endCall, ensureDynamicTranslations, loadSchemaForLang]
  );

  const showLine = useCallback(
    ({ text, turnIdx, isUser }: { text: string; turnIdx?: number | null; isUser: boolean }) => {
      if (isUser) {
        if (userTurnNewRef.current || (turnIdx != null && curURef.current !== turnIdx)) {
          userTurnNewRef.current = false;
          curURef.current = turnIdx ?? NO_TURN;
          setUserLine(text.trim());
        } else {
          setUserLine((prev) => `${prev} ${text}`.trim());
        }
      } else {
        userTurnNewRef.current = true;
        const key = turnIdx ?? -1;
        if (curARef.current === NO_TURN || curARef.current !== key) {
          curARef.current = key;
          setAgentLine(text.trim());
        } else {
          setAgentLine((prev) => `${prev} ${text}`.trim());
        }
      }

      if (callLiveRef.current) {
        setOrbMode(isUser ? "user" : "speaking");
        if (orbDecayTimerRef.current) clearTimeout(orbDecayTimerRef.current);
        orbDecayTimerRef.current = window.setTimeout(() => {
          if (callLiveRef.current) {
            setOrbMode(micMutedRef.current ? "muted" : "listening");
          }
        }, 1800);
      }
    },
    []
  );

  const onCustom = useCallback(
    (m: Record<string, unknown>) => {
      const msgType = m.type;
      if (msgType === "event") {
        if (
          m.event === "end_of_turn" ||
          m.event === "push_to_llm" ||
          m.event === "llm_started"
        ) {
          userTurnNewRef.current = true;
        } else if (m.event === "end_tts_audio") {
          playerRef.current?.scheduleEndOfTurn?.();
        }
      } else if (msgType === "capture") {
        if (camOnRef.current) {
          flashReticle("scanning");
          sendFrame(false);
        }
      } else if (msgType === "focus" && typeof m.item_id === "string") {
        const changed = currentItemRef.current !== m.item_id;
        setCurrentItem(m.item_id);
        if (changed) window.setTimeout(() => scrollToItem(m.item_id as string), 60);
        pollVisit();
      } else if (msgType === "language" && typeof m.language === "string") {
        handleSetLanguage(m.language as LangCode, { fromServer: true });
      } else if (msgType === "watch") {
        showCoach(m as Parameters<typeof showCoach>[0]);
        pollVisit();
      } else if (msgType === "live_extracted") {
        pollVisit();
      } else if (msgType === "error") {
        console.error(m);
        showCoach({
          coach: (m.message as string) || t(langRef.current, "callFailed"),
          quality: { usable: false },
        });
      }
    },
    [flashReticle, handleSetLanguage, pollVisit, scrollToItem, sendFrame, showCoach]
  );

  const startCall = useCallback(
    async ({ isReconnect = false } = {}) => {
      setCallBusy(true);
      if (!isReconnect) {
        wsManualCloseRef.current = false;
        wsReconnectAttemptsRef.current = 0;
        wsReconnectingRef.current = false;
        setReconnecting(false);
        lowLightNotifiedRef.current = false;
        lastWatchLumaRef.current = null;
        if (wsReconnectTimerRef.current) clearTimeout(wsReconnectTimerRef.current);
        wsReconnectTimerRef.current = null;
      }

      curARef.current = NO_TURN;
      curURef.current = NO_TURN;
      userTurnNewRef.current = true;
      setMutedState(false);
      setOrbMode("connecting");
      setAgentLine(
        isReconnect ? t(langRef.current, "reconnecting") : t(langRef.current, "connecting")
      );
      setUserLine("");

      try {
        if (!camOnRef.current) await startCamera(false);
        const audioConfig = await api.getAudioConfig();
        const PlayerCtor = window.SyncedAudioPlayer;
        if (!PlayerCtor) {
          throw new Error("Audio engine unavailable");
        }
        const player = new PlayerCtor({
          basePath: "static/js",
          sampleRate: 24000,
          pcmOutput: Boolean(audioConfig.pcm),
          echoCancellation: true,
          onEncodedAudio: (opus) => {
            if (isRecordingRef.current && wsRef.current?.readyState === WebSocket.OPEN) {
              wsRef.current.send(opus as Blob | ArrayBuffer);
            }
          },
          onText: (m) => showLine(m),
          onEvent: (_t, m) => onCustom(m),
          onError: (err) => {
            console.error(err);
            showCoach({
              coach: err?.message || t(langRef.current, "sendFailed"),
              quality: { usable: false },
            });
          },
        });
        playerRef.current = player;
        await player.start();
        startEchoGate();

        const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
        const sock = new WebSocket(
          `${proto}//${window.location.host}${window.location.pathname.replace(/\/$/, "")}/ws/call`
        );
        wsRef.current = sock;
        let opened = false;

        sock.onopen = () => {
          opened = true;
          const wasRecon = wsReconnectingRef.current;
          wsReconnectingRef.current = false;
          setReconnecting(false);
          wsReconnectAttemptsRef.current = 0;
          if (wsReconnectTimerRef.current) clearTimeout(wsReconnectTimerRef.current);
          wsReconnectTimerRef.current = null;

          sock.send(
            JSON.stringify({
              type: "start",
              sid: sidRef.current,
              visit_id: visitRef.current?.id || "",
              watch: watchRef.current,
              language: langRef.current,
              focus_item_id: currentItemRef.current || undefined,
            })
          );

          isRecordingRef.current = true;
          callLiveRef.current = true;
          setCallLive(true);
          if (!langSwitchingRef.current && !wasRecon) {
            callAnswersRef.current = 0;
            callStartMsRef.current = Date.now();
          }
          langSwitchingRef.current = false;
          setAgentLine("");
          setMutedState(false);
          setOrbMode("listening");
          (
            navigator as Navigator & {
              wakeLock?: { request: (t: string) => Promise<{ release?: () => Promise<void> }> };
            }
          ).wakeLock
            ?.request("screen")
            .then((l) => {
              wakeLockRef.current = l;
            })
            .catch(() => {});
          if (wasRecon) {
            showCoach({
              coach: t(langRef.current, "reconnected"),
              quality: { usable: true },
            });
          }
        };

        sock.onmessage = (e) => playerRef.current?.handleMessage(e.data);

        sock.onclose = (ev) => {
          if (wsRef.current === sock) {
            const abnormal = Boolean(ev && ev.code !== 1000 && ev.code !== 1005);
            if (
              !wsManualCloseRef.current &&
              !langSwitchingRef.current &&
              (opened || isReconnect) &&
              abnormal &&
              wsReconnectAttemptsRef.current < 3
            ) {
              scheduleReconnect();
              return;
            }
            endCall();
            if (!opened || abnormal) {
              showCoach({
                coach:
                  opened || isReconnect
                    ? t(langRef.current, "callDropped")
                    : t(langRef.current, "callFailed"),
                quality: { usable: false },
              });
            }
          }
        };
      } catch (e) {
        console.error(e);
        const err = e as { name?: string; message?: string };
        const name = err?.name || "";
        const isPermErr =
          name === "NotAllowedError" ||
          name === "PermissionDeniedError" ||
          name === "NotFoundError";
        if (
          isReconnect &&
          !wsManualCloseRef.current &&
          !isPermErr &&
          wsReconnectAttemptsRef.current < 3
        ) {
          scheduleReconnect();
          return;
        }
        langSwitchingRef.current = false;
        endCall();
        const msg = isPermErr
          ? t(langRef.current, "micBlocked")
          : err?.message || t(langRef.current, "callFailed");
        showCoach({ coach: msg, quality: { usable: false } });
      } finally {
        setCallBusy(false);
      }
    },
    [endCall, onCustom, scheduleReconnect, setMutedState, showCoach, showLine, startCamera, startEchoGate]
  );

  startCallRef.current = startCall;

  const handleToggleCall = useCallback(() => {
    if (callLiveRef.current || wsReconnectingRef.current) endCall();
    else startCall();
  }, [endCall, startCall]);

  // ── Keyboard shortcuts (⌘K, Escape, M mute) ────────────────────────────────
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCommandOpen((o) => !o);
        return;
      }
      if (e.key === "Escape") {
        if (!activeModalRef.current && !lightbox.open) {
          setEditingItem(null);
          setMarkingNpItem(null);
        }
      }
      const target = e.target as HTMLElement | null;
      const typing =
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable);
      if (
        !typing &&
        !e.metaKey &&
        !e.ctrlKey &&
        !e.altKey &&
        e.key.toLowerCase() === "m" &&
        callLiveRef.current
      ) {
        setMutedState(!micMutedRef.current);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [lightbox.open, setMutedState]);

  // ── Checklist & Visit Actions ──────────────────────────────────────────────
  const handleToggleWatch = useCallback((checked: boolean) => {
    setWatchEnabled(checked);
    if (callLiveRef.current && wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: "config", watch: checked }));
    }
  }, []);

  const handleSelectRoom = useCallback(
    (segment: string, firstOpenId: string) => {
      setActiveModal(null);
      setLightbox((prev) => (prev.open ? { ...prev, open: false } : prev));
      setEditingItem(null);
      setMarkingNpItem(null);
      setFilterResetNonce((n) => n + 1);
      if (firstOpenId) {
        setCurrentItem(firstOpenId);
        window.setTimeout(() => scrollToItem(firstOpenId), 60);
      }
      if (callLiveRef.current && segment) {
        api.setLiveFocus(sidRef.current, { segment }).catch(() => {});
      }
    },
    [scrollToItem]
  );

  const handleJumpToItem = useCallback(
    (itemId: string) => {
      setActiveModal(null);
      setLightbox((prev) => (prev.open ? { ...prev, open: false } : prev));
      setEditingItem(null);
      setMarkingNpItem(null);
      setFilterResetNonce((n) => n + 1);
      if (window.innerWidth < 860) setMobileRailOpen(true);
      setExpandedItem(itemId);
      setCurrentItem(itemId);
      window.setTimeout(() => scrollToItem(itemId), 90);
    },
    [scrollToItem]
  );

  const handleQuickSelect = useCallback(
    async (id: string, opt: string) => {
      const curVisit = visitRef.current;
      const it = findItem(id);
      if (!curVisit || !it) return;
      const cur = curVisit.result?.items?.[id];
      let value: unknown = opt;
      if (it.type === "checkbox") {
        const prevVals = Array.isArray(cur?.value) ? [...cur.value] : [];
        const nextVals = prevVals.includes(opt)
          ? prevVals.filter((x) => x !== opt)
          : [...prevVals, opt];
        value = nextVals.length ? nextVals : null;
      }
      setEditingItem(null);
      setMarkingNpItem(null);
      try {
        const st = await api.correctItem(curVisit.id, id, value, "Selected by user");
        applyVisitState(st, false);
      } catch (e) {
        showCoach({
          coach: e instanceof Error ? e.message : t(langRef.current, "sendFailed"),
          quality: { usable: false },
        });
      }
    },
    [applyVisitState, findItem, showCoach]
  );

  const handleResolveConflict = useCallback(
    async (id: string, choice: ConflictChoice) => {
      const curVisit = visitRef.current;
      if (!curVisit) return;
      setEditingItem(null);
      setMarkingNpItem(null);
      const note =
        choice.source === "photo"
          ? `Confirmed from photo (${choice.file})`
          : `Confirmed from conversation (#${choice.segment})`;
      try {
        const st = await api.correctItem(curVisit.id, id, choice.value, note);
        applyVisitState(st, false);
      } catch (e) {
        showCoach({
          coach: e instanceof Error ? e.message : t(langRef.current, "sendFailed"),
          quality: { usable: false },
        });
      }
    },
    [applyVisitState, showCoach]
  );

  const handleSaveEdit = useCallback(
    async (id: string, value: unknown) => {
      const curVisit = visitRef.current;
      if (!curVisit) return;
      setEditingItem(null);
      try {
        const st = await api.correctItem(curVisit.id, id, value);
        applyVisitState(st, false);
      } catch (e) {
        showCoach({
          coach: e instanceof Error ? e.message : t(langRef.current, "sendFailed"),
          quality: { usable: false },
        });
      }
    },
    [applyVisitState, showCoach]
  );

  const handleResetAi = useCallback(
    async (id: string) => {
      const curVisit = visitRef.current;
      if (!curVisit) return;
      setEditingItem(null);
      try {
        const st = await api.correctItem(curVisit.id, id, null);
        applyVisitState(st, false);
      } catch (e) {
        showCoach({
          coach: e instanceof Error ? e.message : t(langRef.current, "sendFailed"),
          quality: { usable: false },
        });
      }
    },
    [applyVisitState, showCoach]
  );

  const handleSaveNp = useCallback(
    async (id: string, reason: string) => {
      const curVisit = visitRef.current;
      if (!curVisit) return;
      setMarkingNpItem(null);
      try {
        const st = await api.markNotPossible(curVisit.id, id, reason);
        applyVisitState(st, false);
      } catch (e) {
        showCoach({
          coach: e instanceof Error ? e.message : t(langRef.current, "sendFailed"),
          quality: { usable: false },
        });
      }
    },
    [applyVisitState, showCoach]
  );

  const handleReopenNp = useCallback(
    async (id: string) => {
      const curVisit = visitRef.current;
      if (!curVisit) return;
      setEditingItem(null);
      setMarkingNpItem(null);
      try {
        const st = await api.correctItem(curVisit.id, id, null);
        applyVisitState(st, false);
      } catch (e) {
        showCoach({
          coach: e instanceof Error ? e.message : t(langRef.current, "sendFailed"),
          quality: { usable: false },
        });
      }
    },
    [applyVisitState, showCoach]
  );

  const pickPhotos = useCallback(
    (slotId: string | null = null) => {
      const curVisit = visitRef.current;
      if (!curVisit) return;
      const inp = document.createElement("input");
      inp.type = "file";
      inp.accept = "image/*";
      inp.multiple = true;
      inp.onchange = async () => {
        if (!inp.files?.length) return;
        const fd = new FormData();
        [...inp.files].forEach((f) => fd.append("photos", f));
        if (slotId) fd.append("slot_id", slotId);
        const inPhotos = activeModalRef.current === "photos";
        try {
          const data = await api.uploadPhotos(curVisit.id, fd);
          const added = data.added || [];
          const rejected = data.rejected || [];
          if (rejected.length) {
            const msg = tf(langRef.current, "photoUploadRejected", {
              files: rejected.join(", "),
            });
            showCoach({ coach: msg, quality: { usable: false } });
            if (inPhotos) setPhotosNotice({ text: msg, warn: true });
          } else if (added.length) {
            const msg = tf(langRef.current, "analyzingPhotos", { n: added.length });
            showCoach({ coach: msg, quality: { usable: true } });
            if (inPhotos) {
              if (photosNoticeTimerRef.current) clearTimeout(photosNoticeTimerRef.current);
              setPhotosNotice({ text: msg, warn: false, autoClearOnIdle: true });
            }
          }
          pollVisit();
        } catch (e) {
          const msg = e instanceof Error ? e.message : t(langRef.current, "sendFailed");
          showCoach({ coach: msg, quality: { usable: false } });
          if (inPhotos) setPhotosNotice({ text: msg, warn: true });
        }
      };
      inp.click();
    },
    [pollVisit, showCoach]
  );

  const handleReassignPhotoSlot = useCallback(
    async (name: string, itemId: string | null) => {
      const curVisit = visitRef.current;
      if (!curVisit) return;
      try {
        const st = await api.reassignPhotoSlot(curVisit.id, name, itemId);
        applyVisitState(st, false);
      } catch (e) {
        setPhotosNotice({
          text: e instanceof Error ? e.message : t(langRef.current, "sendFailed"),
          warn: true,
        });
      }
    },
    [applyVisitState]
  );

  const handleDeletePhoto = useCallback(
    async (name: string) => {
      const curVisit = visitRef.current;
      if (!curVisit) return;
      try {
        const st = await api.deletePhoto(curVisit.id, name);
        applyVisitState(st, false);
        if (photosNoticeTimerRef.current) clearTimeout(photosNoticeTimerRef.current);
        setPhotosNotice({ text: t(langRef.current, "photoDeleted"), warn: false });
        photosNoticeTimerRef.current = window.setTimeout(() => {
          setPhotosNotice((prev) =>
            prev && !prev.warn && !prev.autoClearOnIdle ? null : prev
          );
        }, 4200);
      } catch (e) {
        setPhotosNotice({
          text: e instanceof Error ? e.message : t(langRef.current, "sendFailed"),
          warn: true,
        });
      }
    },
    [applyVisitState]
  );

  const handleSaveSignature = useCallback(
    async (itemId: string, dataUrl: string, signer: string) => {
      const curVisit = visitRef.current;
      if (!curVisit) return;
      const st = await api.saveSignature(curVisit.id, itemId, dataUrl, signer);
      applyVisitState(st, false);
      showCoach({
        coach: t(langRef.current, "sigSaved"),
        quality: { usable: true },
      });
    },
    [applyVisitState, showCoach]
  );

  const handleClearSignature = useCallback(
    async (itemId: string) => {
      const curVisit = visitRef.current;
      if (!curVisit) return;
      try {
        const st = await api.saveSignature(curVisit.id, itemId, null);
        applyVisitState(st, false);
      } catch (e) {
        showCoach({
          coach: e instanceof Error ? e.message : t(langRef.current, "sendFailed"),
          quality: { usable: false },
        });
      }
    },
    [applyVisitState, showCoach]
  );

  const handleToggleBlock = useCallback(
    async (blockId: string, on: boolean) => {
      const curVisit = visitRef.current;
      if (!curVisit) return;
      setEditingItem(null);
      setMarkingNpItem(null);
      try {
        const st = await api.setScope(curVisit.id, blockId, on);
        applyVisitState(st, false);
      } catch (e) {
        showCoach({
          coach: e instanceof Error ? e.message : t(langRef.current, "sendFailed"),
          quality: { usable: false },
        });
      }
    },
    [applyVisitState, showCoach]
  );

  const handleLoadSample = useCallback(async () => {
    if (callLiveRef.current || wsReconnectingRef.current) endCall(true);
    try {
      const st = await api.createSampleVisit();
      applyVisitState(st, true);
    } catch (e) {
      showCoach({
        coach: e instanceof Error ? e.message : t(langRef.current, "sendFailed"),
        quality: { usable: false },
      });
    }
  }, [applyVisitState, endCall, showCoach]);

  const handleCreateEmpty = useCallback(async () => {
    if (callLiveRef.current || wsReconnectingRef.current) endCall(true);
    try {
      const st = await api.createEmptyVisit();
      applyVisitState(st, true);
    } catch (e) {
      showCoach({
        coach: e instanceof Error ? e.message : t(langRef.current, "sendFailed"),
        quality: { usable: false },
      });
    }
  }, [applyVisitState, endCall, showCoach]);

  const handleAnalyzeBatch = useCallback(
    async (fd: FormData) => {
      if (callLiveRef.current || wsReconnectingRef.current) endCall(true);
      const st = await api.createBatchVisit(fd);
      applyVisitState(st, true);
    },
    [applyVisitState, endCall]
  );

  const handleRenameVisit = useCallback(
    async (title: string) => {
      const curVisit = visitRef.current;
      if (!curVisit) return;
      const st = await api.renameVisit(curVisit.id, title);
      applyVisitState(st, false);
      showCoach({
        coach: t(langRef.current, "visitSaved"),
        quality: { usable: true },
      });
    },
    [applyVisitState, showCoach]
  );

  const handleSwitchVisit = useCallback(
    async (visitId: string) => {
      if (callLiveRef.current || wsReconnectingRef.current) endCall(true);
      const st = await api.getVisit(visitId);
      applyVisitState(st, true);
    },
    [applyVisitState, endCall]
  );

  const handleDeleteVisit = useCallback(
    async (visitId: string) => {
      await api.deleteVisit(visitId);
      if (visitId === visitRef.current?.id) {
        const listRes = await api.listVisits().catch(() => ({ visits: [] }));
        const next = listRes.visits?.[0];
        if (next) {
          const loaded = await api.getVisit(next.id);
          applyVisitState(loaded, true);
        } else {
          const empty = await api.createEmptyVisit();
          applyVisitState(empty, true);
        }
      }
    },
    [applyVisitState]
  );

  const handleExportJson = useCallback(() => {
    if (visitRef.current?.id) {
      window.location.href = api.exportUrl(visitRef.current.id);
    }
  }, []);

  const statusText = reconnecting
    ? t(lang, "reconnecting")
    : callLive
      ? micMuted
        ? `${t(lang, "live")} · ${callClock} · ${t(lang, "muted")}`
        : `${t(lang, "live")} · ${callClock}`
      : t(lang, "standby");

  const voiceName = langMeta[lang]?.voice_name || DEFAULT_LANG_META[lang].voice_name;
  const sigItem = sigItemId ? findItem(sigItemId) : null;
  const sigInitialSigner =
    sigItemId && visit
      ? visit.result?.items?.[sigItemId]?.evidence?.find((e) => e.type === "signature")
          ?.signer || ""
      : "";

  return (
    <TooltipProvider delayDuration={300}>
      {/* 1. Full-bleed live camera (stays alive underneath every view & dialog) */}
      <CameraBackdrop
        videoRef={videoRef}
        modalOpen={activeModal !== null || lightbox.open}
        shutterKey={shutterKey}
      />

      {/* 2. Camera Stage + Floating Shadcn TopBar + Voice Control Dock */}
      <div className="kyc-stage @container no-print pointer-events-none fixed top-0 left-0 bottom-0 right-[436px] z-[2] flex flex-col justify-between px-5 pt-[max(16px,env(safe-area-inset-top))] pb-[max(20px,env(safe-area-inset-bottom))] max-[859px]:right-0 max-[859px]:w-full max-[859px]:px-3 max-[859px]:pt-[max(12px,env(safe-area-inset-top))] max-[859px]:pb-[max(16px,env(safe-area-inset-bottom))]">
        <div className="pointer-events-auto">
          <TopBar
            lang={lang}
            langLoading={langLoading}
            onChangeLang={(code) => handleSetLanguage(code)}
            visit={visit}
            callLive={callLive}
            camOn={camOn}
            statusText={statusText}
            torchSupported={torchSupported}
            torchOn={torchOn}
            torchHint={torchHint}
            onToggleTorch={handleToggleTorch}
            canFlipCam={canFlipCam}
            onFlipCam={handleFlipCam}
            activeModal={activeModal}
            onOpenModal={(m) => {
              if (m !== "photos") setPhotosNotice(null);
              setActiveModal(m);
            }}
            onOpenCommand={() => setCommandOpen(true)}
            onLoadSample={handleLoadSample}
            onExportJson={handleExportJson}
            watchEnabled={watchEnabled}
            onToggleWatch={handleToggleWatch}
            health={health}
            menuOpen={menuOpen}
            onMenuOpenChange={setMenuOpen}
          />
        </div>

        <CameraOverlay
          lang={lang}
          camOn={camOn}
          camError={camError}
          onStartCamera={() => startCamera(false)}
          callLive={callLive}
          reticleState={reticleState}
          mobileReticleTop={mobileReticleTop}
          coach={coach}
          liveSpecs={liveSpecs}
          activeStep={activeStep}
          activeStepIndex={activeStepIndex}
          totalSteps={ordered.length}
          mobileRailOpen={mobileRailOpen}
        />

        <div className="pointer-events-auto">
          <VoiceDock
            lang={lang}
            voiceName={voiceName}
            orbMode={orbMode}
            analyser={analyserNode}
            callLive={callLive}
            callBusy={callBusy}
            reconnecting={reconnecting}
            micMuted={micMuted}
            camOn={camOn}
            snapBusy={snapBusy}
            agentLine={agentLine}
            userLine={userLine}
            confirm={confirm}
            mobileRailOpen={mobileRailOpen}
            onToggleCall={handleToggleCall}
            onToggleMute={() => callLive && setMutedState(!micMuted)}
            onSnap={handleSnap}
          />
        </div>
      </div>

      {/* 3. Always-visible Live Shadcn Checklist Rail */}
      <ChecklistRail
        railRef={railRef}
        listRef={checklistRef}
        lang={lang}
        tr={tr}
        schema={schema}
        visit={visit}
        ordered={ordered}
        activeId={activeId}
        callLive={callLive}
        expandedItem={expandedItem}
        editingItem={editingItem}
        markingNpItem={markingNpItem}
        justDoneIds={justDoneIds}
        filterResetNonce={filterResetNonce}
        mobileOpen={mobileRailOpen}
        onToggleMobileOpen={() => {
          setMobileRailOpen((prev) => {
            const next = !prev;
            if (next && currentItemRef.current) {
              window.setTimeout(() => scrollToItem(currentItemRef.current!), 80);
            }
            if (!next && checklistRef.current) {
              checklistRef.current.scrollTop = 0;
            }
            return next;
          });
        }}
        onOpenVisits={() => setActiveModal("visits")}
        onSelectRoom={handleSelectRoom}
        onJumpToItem={handleJumpToItem}
        onOpenReport={() => setActiveModal("report")}
        onToggleExpand={(id) => {
          if (editingItem && editingItem !== id) setEditingItem(null);
          if (markingNpItem && markingNpItem !== id) setMarkingNpItem(null);
          setExpandedItem((prev) => (prev === id ? null : id));
        }}
        onStartEdit={(id) => {
          setMarkingNpItem(null);
          setExpandedItem(id);
          setEditingItem(id);
        }}
        onCancelEdit={() => setEditingItem(null)}
        onSaveEdit={handleSaveEdit}
        onResetAi={handleResetAi}
        onQuickSelect={handleQuickSelect}
        onResolveConflict={handleResolveConflict}
        onStartNp={(id) => {
          setEditingItem(null);
          setExpandedItem(id);
          setMarkingNpItem(id);
        }}
        onCancelNp={() => setMarkingNpItem(null)}
        onSaveNp={handleSaveNp}
        onReopenNp={handleReopenNp}
        onUploadPhoto={(slotId) => pickPhotos(slotId)}
        onOpenSignature={(id) => {
          setSigItemId(id);
          setActiveModal("signature");
        }}
        onClearSignature={handleClearSignature}
        onOpenLightbox={(src, photoName = "") =>
          setLightbox({ open: true, src, photoName })
        }
        onJumpToSegment={(segIdx) => {
          setHighlightSegIdx(segIdx);
          setActiveModal("transcript");
        }}
      />

      {/* 4. Shadcn Dialogs & Command Palette */}
      <ReportDialog
        open={activeModal === "report"}
        onOpenChange={(o) => setActiveModal(o ? "report" : null)}
        lang={lang}
        tr={tr}
        schema={schema}
        visit={visit}
        onJumpToItem={handleJumpToItem}
        onOpenLightbox={(src, photoName = "") =>
          setLightbox({ open: true, src, photoName })
        }
        onError={(msg) => showCoach({ coach: msg, quality: { usable: false } })}
      />

      <PhotosDialog
        open={activeModal === "photos"}
        onOpenChange={(o) => {
          if (!o) setPhotosNotice(null);
          setActiveModal(o ? "photos" : null);
        }}
        lang={lang}
        tr={tr}
        visit={visit}
        ordered={ordered}
        notice={photosNotice}
        onAddPhotos={() => pickPhotos(null)}
        onReassignSlot={handleReassignPhotoSlot}
        onDeletePhoto={handleDeletePhoto}
        onOpenLightbox={(src, photoName = "") =>
          setLightbox({ open: true, src, photoName })
        }
      />

      <TranscriptDialog
        open={activeModal === "transcript"}
        onOpenChange={(o) => {
          if (!o) setHighlightSegIdx(null);
          setActiveModal(o ? "transcript" : null);
        }}
        lang={lang}
        visit={visit}
        highlightSegIdx={highlightSegIdx}
      />

      <ScopeDialog
        open={activeModal === "scope"}
        onOpenChange={(o) => setActiveModal(o ? "scope" : null)}
        lang={lang}
        schema={schema}
        visit={visit}
        onToggleBlock={handleToggleBlock}
      />

      <NewVisitDialog
        open={activeModal === "new"}
        onOpenChange={(o) => setActiveModal(o ? "new" : null)}
        lang={lang}
        onCreateEmpty={handleCreateEmpty}
        onAnalyzeBatch={handleAnalyzeBatch}
      />

      <VisitsDialog
        open={activeModal === "visits"}
        onOpenChange={(o) => setActiveModal(o ? "visits" : null)}
        lang={lang}
        visit={visit}
        onRenameVisit={handleRenameVisit}
        onSwitchVisit={handleSwitchVisit}
        onDeleteVisit={handleDeleteVisit}
        onCreateEmpty={handleCreateEmpty}
      />

      <SignatureDialog
        open={activeModal === "signature"}
        onOpenChange={(o) => setActiveModal(o ? "signature" : null)}
        lang={lang}
        itemId={sigItemId}
        itemLabel={sigItem?.label || ""}
        initialSigner={sigInitialSigner}
        onSave={handleSaveSignature}
      />

      <LightboxDialog
        open={lightbox.open}
        src={lightbox.src}
        photoName={lightbox.photoName}
        visitId={visit?.id || ""}
        photos={visit?.photos || []}
        lang={lang}
        tr={tr}
        onClose={() => setLightbox((prev) => ({ ...prev, open: false }))}
        onSelectPhoto={(src, photoName) =>
          setLightbox({ open: true, src, photoName })
        }
      />

      <CommandPalette
        open={commandOpen}
        onOpenChange={setCommandOpen}
        lang={lang}
        visit={visit}
        ordered={ordered}
        callLive={callLive}
        onJumpToItem={handleJumpToItem}
        onSelectRoom={handleSelectRoom}
        onOpenModal={(m) => setActiveModal(m)}
        onLoadSample={handleLoadSample}
        onExportJson={handleExportJson}
        onToggleCall={handleToggleCall}
      />

      <Toaster position="top-center" />
    </TooltipProvider>
  );
}
