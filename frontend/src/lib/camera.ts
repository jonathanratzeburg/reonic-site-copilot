export interface FrameStats {
  lum: number;
  sharpness: number;
  diff: number;
  luma: Float32Array;
}

let probeCanvas: HTMLCanvasElement | null = null;

export function analyzeVideoFrame(
  v: HTMLVideoElement | null,
  lastLuma: Float32Array | null
): FrameStats | null {
  if (!v || !v.videoWidth || !v.videoHeight) return null;
  if (!probeCanvas) {
    probeCanvas = document.createElement("canvas");
    probeCanvas.width = 64;
    probeCanvas.height = 64;
  }
  const ctx = probeCanvas.getContext("2d", { willReadFrequently: true });
  if (!ctx) return null;
  ctx.drawImage(v, 0, 0, 64, 64);
  const d = ctx.getImageData(0, 0, 64, 64).data;
  const luma = new Float32Array(64 * 64);
  let sumLum = 0;
  for (let i = 0, j = 0; i < d.length; i += 4, j++) {
    const y = 0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2];
    luma[j] = y;
    sumLum += y;
  }
  const lum = sumLum / (64 * 64);
  let lapSum = 0;
  for (let r = 1; r < 63; r++) {
    for (let c = 1; c < 63; c++) {
      const idx = r * 64 + c;
      const lap =
        4 * luma[idx] -
        luma[idx - 1] -
        luma[idx + 1] -
        luma[idx - 64] -
        luma[idx + 64];
      lapSum += lap * lap;
    }
  }
  const sharpness = Math.sqrt(lapSum / (62 * 62));
  let diff = 255;
  if (lastLuma) {
    let acc = 0;
    for (let i = 0; i < luma.length; i++) acc += Math.abs(luma[i] - lastLuma[i]);
    diff = acc / luma.length;
  }
  return { lum, sharpness, diff, luma };
}

export function grabFrame(v: HTMLVideoElement | null, maxEdge = 1280): string | null {
  if (!v || !v.videoWidth || !v.videoHeight) return null;
  const s = Math.min(1, maxEdge / Math.max(v.videoWidth, v.videoHeight));
  const c = document.createElement("canvas");
  c.width = Math.round(v.videoWidth * s);
  c.height = Math.round(v.videoHeight * s);
  const ctx = c.getContext("2d");
  if (!ctx) return null;
  ctx.drawImage(v, 0, 0, c.width, c.height);
  return c.toDataURL("image/jpeg", 0.85);
}

export async function grabSharpestFrame(
  v: HTMLVideoElement | null,
  maxEdge = 1280,
  burst = 3,
  onStats?: (stats: FrameStats | null) => void
): Promise<string | null> {
  if (!v || !v.videoWidth) return null;
  let bestImg = grabFrame(v, maxEdge);
  const s0 = analyzeVideoFrame(v, null);
  onStats?.(s0);
  let bestScore = s0 ? s0.sharpness : 0;
  let prevLuma = s0?.luma || null;

  for (let i = 1; i < burst; i++) {
    await new Promise((ok) => setTimeout(ok, 85));
    if (!v.videoWidth) break;
    const st = analyzeVideoFrame(v, prevLuma);
    if (!st) break;
    if (st.diff < 0.8) break;
    prevLuma = st.luma;
    if (st.sharpness > bestScore) {
      bestScore = st.sharpness;
      bestImg = grabFrame(v, maxEdge);
    }
  }
  return bestImg;
}
