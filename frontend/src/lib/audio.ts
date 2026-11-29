// Patch gradbot's AudioProcessor to cache ONLY real Ogg Opus header pages
// (OpusHead / OpusTags) so the opening greeting audio is never replayed at the start of later turns.

export interface GradbotAudioProcessor {
  mediaStream?: MediaStream;
  outputAnalyser?: AnalyserNode;
  inputAnalyser?: AnalyserNode;
  playOpusData: (opusData: ArrayBuffer, ...rest: unknown[]) => unknown;
  _hdrFix?: { tags: boolean };
  _oggHeadersCaptured?: boolean;
  _oggHeaderPages?: Uint8Array[];
}

export interface GradbotSyncedAudioPlayer {
  audioProcessor?: GradbotAudioProcessor;
  start: () => Promise<void>;
  stop: () => void;
  handleMessage: (data: unknown) => void;
  scheduleEndOfTurn?: () => void;
}

declare global {
  interface Window {
    AudioProcessor?: { prototype: GradbotAudioProcessor };
    SyncedAudioPlayer?: new (opts: {
      basePath: string;
      sampleRate: number;
      pcmOutput: boolean;
      echoCancellation: boolean;
      onEncodedAudio: (opus: unknown) => void;
      onText: (m: { text: string; turnIdx?: number | null; isUser: boolean }) => void;
      onEvent: (_t: unknown, m: Record<string, unknown>) => void;
      onError: (err: Error) => void;
    }) => GradbotSyncedAudioPlayer;
  }
}

let patched = false;

export function installGradbotOggHeaderPatch(): void {
  if (patched) return;
  const AP = window.AudioProcessor;
  if (!AP?.prototype?.playOpusData) return;
  patched = true;

  const P = AP.prototype;
  const origPlay = P.playOpusData;

  function headerPages(u8: Uint8Array): Array<{ magic: string; page: Uint8Array }> {
    const keep: Array<{ magic: string; page: Uint8Array }> = [];
    let o = 0;
    while (
      o + 27 <= u8.length &&
      u8[o] === 0x4f &&
      u8[o + 1] === 0x67 &&
      u8[o + 2] === 0x67 &&
      u8[o + 3] === 0x53
    ) {
      const nseg = u8[o + 26];
      let body = 0;
      for (let i = 0; i < nseg; i++) body += u8[o + 27 + i];
      const start = o + 27 + nseg;
      const end = start + body;
      if (end > u8.length) break;
      const magic = String.fromCharCode(...u8.subarray(start, start + 8));
      if (magic === "OpusHead" || magic === "OpusTags") {
        keep.push({ magic, page: u8.slice(o, end) });
      }
      o = end;
    }
    return keep;
  }

  P.playOpusData = function (this: GradbotAudioProcessor, opusData: ArrayBuffer, ...rest: unknown[]) {
    if (!this._hdrFix) {
      this._hdrFix = { tags: false };
      this._oggHeadersCaptured = true;
      this._oggHeaderPages = [];
    }
    if (!this._hdrFix.tags) {
      for (const h of headerPages(new Uint8Array(opusData))) {
        this._oggHeaderPages!.push(h.page);
        if (h.magic === "OpusTags") this._hdrFix.tags = true;
      }
    }
    return origPlay.call(this, opusData, ...rest);
  };
}

export const ECHO_GATE_RMS = 0.004;
export const ECHO_GATE_HOLD_MS = 700;
