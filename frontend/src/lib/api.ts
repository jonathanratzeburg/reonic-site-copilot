import type {
  ChecklistSchema,
  HealthInfo,
  LangCode,
  LanguageMeta,
  VisitState,
  VisitSummary,
} from "./types";

export async function readApiError(r: Response): Promise<string> {
  const txt = await r.text().catch(() => "");
  try {
    const j = JSON.parse(txt);
    return j.detail || j.error || txt || `HTTP ${r.status}`;
  } catch {
    return txt || `HTTP ${r.status}`;
  }
}

async function jsonOrThrow<T>(r: Response): Promise<T> {
  if (!r.ok) throw new Error(await readApiError(r));
  return r.json() as Promise<T>;
}

export const api = {
  getLanguages: () =>
    fetch("api/languages").then((r) => jsonOrThrow<{ languages: LanguageMeta[] }>(r)),

  getSchema: (lang: LangCode) =>
    fetch(`api/schema?lang=${encodeURIComponent(lang)}`).then((r) =>
      jsonOrThrow<ChecklistSchema>(r)
    ),

  getHealth: () => fetch("api/health").then((r) => jsonOrThrow<HealthInfo>(r)),

  getAudioConfig: () =>
    fetch("api/audio-config").then((r) => jsonOrThrow<{ pcm?: boolean }>(r)),

  translate: (lang: LangCode, texts: string[]) =>
    fetch("api/translate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ lang, texts }),
    }).then((r) => jsonOrThrow<{ translations: Record<string, string> }>(r)),

  listVisits: () =>
    fetch("api/visits").then((r) => jsonOrThrow<{ visits: VisitSummary[] }>(r)),

  getVisit: (visitId: string, since?: number) =>
    fetch(
      `api/visits/${encodeURIComponent(visitId)}${since != null ? `?since=${since}` : ""}`
    ).then((r) => jsonOrThrow<VisitState>(r)),

  createEmptyVisit: () =>
    fetch("api/visits/empty", { method: "POST" }).then((r) => jsonOrThrow<VisitState>(r)),

  createSampleVisit: () =>
    fetch("api/visits/sample", { method: "POST" }).then((r) => jsonOrThrow<VisitState>(r)),

  createBatchVisit: (fd: FormData) =>
    fetch("api/visits", { method: "POST", body: fd }).then((r) =>
      jsonOrThrow<VisitState>(r)
    ),

  renameVisit: (visitId: string, title: string) =>
    fetch(`api/visits/${encodeURIComponent(visitId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title }),
    }).then((r) => jsonOrThrow<VisitState>(r)),

  deleteVisit: (visitId: string) =>
    fetch(`api/visits/${encodeURIComponent(visitId)}`, { method: "DELETE" }).then((r) =>
      jsonOrThrow<{ deleted: string }>(r)
    ),

  correctItem: (visitId: string, itemId: string, value: unknown, note?: string) =>
    fetch(`api/visits/${encodeURIComponent(visitId)}/items/${encodeURIComponent(itemId)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(note ? { value, note } : { value }),
    }).then((r) => jsonOrThrow<VisitState>(r)),

  markNotPossible: (visitId: string, itemId: string, reason: string) =>
    fetch(
      `api/visits/${encodeURIComponent(visitId)}/items/${encodeURIComponent(itemId)}/not-possible`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reason }),
      }
    ).then((r) => jsonOrThrow<VisitState>(r)),

  uploadPhotos: (visitId: string, fd: FormData) =>
    fetch(`api/visits/${encodeURIComponent(visitId)}/photos`, {
      method: "POST",
      body: fd,
    }).then((r) =>
      jsonOrThrow<{ added: string[]; rejected: string[]; slot_id: string | null }>(r)
    ),

  reassignPhotoSlot: (visitId: string, name: string, itemId: string | null) =>
    fetch(
      `api/visits/${encodeURIComponent(visitId)}/photos/${encodeURIComponent(name)}/slot`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ item_id: itemId }),
      }
    ).then((r) => jsonOrThrow<VisitState>(r)),

  deletePhoto: (visitId: string, name: string) =>
    fetch(`api/visits/${encodeURIComponent(visitId)}/photos/${encodeURIComponent(name)}`, {
      method: "DELETE",
    }).then((r) => jsonOrThrow<VisitState>(r)),

  saveSignature: (visitId: string, itemId: string, image: string | null, signer = "") =>
    fetch(
      `api/visits/${encodeURIComponent(visitId)}/signatures/${encodeURIComponent(itemId)}`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(image === null ? { image: null } : { image, signer }),
      }
    ).then((r) => jsonOrThrow<VisitState>(r)),

  setScope: (visitId: string, blockId: string, on: boolean) =>
    fetch(`api/visits/${encodeURIComponent(visitId)}/scope`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ block_id: blockId, on }),
    }).then((r) => jsonOrThrow<VisitState>(r)),

  getFollowup: (visitId: string, lang: LangCode) =>
    fetch(
      `api/visits/${encodeURIComponent(visitId)}/followup?lang=${encodeURIComponent(lang)}`
    ).then((r) => jsonOrThrow<{ text: string }>(r)),

  pushToReonic: (visitId: string) =>
    fetch(`api/visits/${encodeURIComponent(visitId)}/push`, { method: "POST" }).then((r) =>
      jsonOrThrow<{
        sent: boolean;
        answers: number;
        status?: number | string;
        target: string | null;
        payload?: unknown;
      }>(r)
    ),

  postFrame: (sid: string, image: string, watch: boolean) =>
    fetch(`api/frames/${encodeURIComponent(sid)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ image, watch }),
    }),

  setLiveFocus: (sid: string, payload: { item_id?: string; segment?: string }) =>
    fetch(`api/live/${encodeURIComponent(sid)}/focus`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  photoUrl: (visitId: string, name: string) =>
    `api/visits/${encodeURIComponent(visitId)}/photos/${encodeURIComponent(name)}`,

  signatureUrl: (visitId: string, itemId: string, version: number) =>
    `api/visits/${encodeURIComponent(visitId)}/signatures/${encodeURIComponent(itemId)}?v=${version}`,

  exportUrl: (visitId: string) => `api/visits/${encodeURIComponent(visitId)}/export`,
};
