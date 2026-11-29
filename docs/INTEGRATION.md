# Reonic Integration Guide & API Reference

This document explains:
1. **How Reonic integrates with Site Visit Copilot** (what works today + 3 integration patterns).
2. **What API Reonic needs to expose** for full two-way production integration.
3. **Complete REST & WebSocket API Reference** for Site Visit Copilot (`main.py`).
4. **Complete Environment Variables Reference**.

---

## 1. How Reonic Integrates with Site Visit Copilot

Site Visit Copilot is designed as a **stateless-friendly, schema-driven microservice** that speaks Reonic's native `checklist.types.ts` schema in and Reonic-keyed answer payloads out.

```
                     ┌──────────────────────────────────────┐
                     │          Reonic Platform             │
                     │  • Project & Offer Management        │
                     │  • Checklist Templates (h360Offer…)  │
                     │  • Planner Workspace & Media Store   │
                     └──────┬────────────────────────▲──────┘
                            │                        │
        1. Checklist JSON   │                        │  3. Webhook Push / Answers JSON
           (or project link)│                        │     + Photos (JPEG) + Signatures (PNG)
                            ▼                        │
                     ┌───────────────────────────────┴──────┐
                     │         Site Visit Copilot           │
                     │  • React/shadcn Mobile & Web UI      │
                     │  • Live Voice + Camera (Gradium+Gem) │
                     │  • Batch Vision + Transcript Engine  │
                     │  • Grounding, Fusion, Flags, Export  │
                     └──────────────────────────────────────┘
```

### Three Ready-to-Use Integration Patterns

#### Pattern A — Webhook Push (Works Out of the Box Today)
1. Configure `REONIC_WEBHOOK_URL=https://api.reonic.example/webhooks/site-visit-copilot` in `.env`.
2. Installer completes a live call or batch upload in Site Visit Copilot, resolves any conflicts, and clicks **Send to Reonic** (`POST /api/visits/{id}/push`).
3. Copilot immediately `POST`s the structured Reonic-keyed JSON payload (`visitId`, `checklist`, `items`, `flags`, `readiness`, `specs`) to `REONIC_WEBHOOK_URL`.
4. Reonic maps `items[itemId]` straight into the project's checklist using Reonic's own item UUIDs and option `partIds`, and pulls any referenced photos via `GET /api/visits/{id}/photos/{name}` and signatures via `GET /api/visits/{id}/signatures/{item_id}`.

#### Pattern B — Headless Batch Pipeline (Server-to-Server)
Use Site Visit Copilot purely as an extraction & QA backend behind Reonic's existing upload UI:

```bash
# 1. Submit unsorted site photos + transcript (.txt or Reonic .json)
VISIT_ID=$(curl -s -X POST http://localhost:8420/api/visits \
  -F "title=Musterstr. 14 - Müller" \
  -F "photos=@roof_overview.jpg" \
  -F "photos=@meter_cabinet.jpg" \
  -F "transcript_file=@transcript-1.json" | jq -r '.id')

# 2. Poll until analysis finishes (pass ?since=<version> for lightweight delta polling)
curl -s "http://localhost:8420/api/visits/${VISIT_ID}" | jq '.progress, .readiness'

# 3. Export the Reonic-keyed checklist JSON
curl -s "http://localhost:8420/api/visits/${VISIT_ID}/export" > filled_checklist.json

# 4. Generate a homeowner follow-up message for remaining gaps (EN / DE / ES / FR / PT)
curl -s "http://localhost:8420/api/visits/${VISIT_ID}/followup?lang=de" | jq -r '.text'
```

#### Pattern C — Deep-Linked / Embedded Field Copilot (Mobile & Tablet)
1. From a Reonic project page (e.g., *"Start AI Site Visit"*), Reonic opens Site Visit Copilot in a mobile browser tab or embedded WebView (served over HTTPS so camera + mic permissions work).
2. The installer runs the guided voice + camera inspection on site.
3. When finished, the installer taps **Send to Reonic** — pushing structured answers, evidence, flags, OCR type-plate specs, photos, and the homeowner's signature straight back to the Reonic project.

---

## 2. What API Reonic Needs on Their Side (Production Two-Way Contract)

During the hackathon, Reonic's live write API was not exposed, so Copilot reads checklist templates from disk (`CHECKLIST_SCHEMA`) and pushes to a configurable `REONIC_WEBHOOK_URL`.

To integrate Site Visit Copilot natively into Reonic in production, Reonic's backend only needs to expose **4 clean endpoints** (or accept the webhook payload below):

### 2.1 Fetch Project Checklist Template
- **Endpoint:** `GET /v1/projects/{projectId}/checklists/{checklistId}/template`
- **Purpose:** Lets Copilot load the exact checklist configured for that customer's project (matching Reonic's existing `Checklist` TypeScript definition in `checklist.types.ts`) plus which product blocks are active (`PV`, `Heat pump`, `Battery`, `Wallbox`).
- **Expected Response:** Reonic's native `Checklist` JSON (`type`, `name`, `blocks[] → segments[] → items[] → parts[]`, `conditionalAction`, `required`). Our `copilot/schema.py` already parses this exact structure without modification.

### 2.2 Upload Site Photos & Signatures (Media Endpoint)
- **Endpoint:** `POST /v1/projects/{projectId}/checklists/{checklistId}/attachments` (`multipart/form-data`)
- **Fields:**
  - `file`: JPEG photo (`image/jpeg`) or normalized customer signature (`image/png`)
  - `itemId`: Reonic `ImageItem.id` or `SignatureItem.id`
  - `partId`: Reonic `ImagePart.id` (for multi-slot image items)
  - `metadata` *(optional JSON)*: quality score, caption, OCR `specs`, visual `box_2d` callouts, `signer` name & timestamp
- **Expected Response:** `{ "attachmentId": "att_...", "url": "https://..." }`

### 2.3 Upsert Checklist Answers, Evidence & Flags (or Webhook Receiver)
- **Endpoint:** `PUT /v1/projects/{projectId}/checklists/{checklistId}/answers` *(or configured `REONIC_WEBHOOK_URL` receiving `POST`)*
- **Exact Payload Sent by Copilot Today (`POST /api/visits/{id}/push`):**

```ts
export interface CopilotReonicPushPayload {
  visitId: string;
  checklist: string; // e.g. "h360Offer"
  items: Record<string, CopilotAnswerItem | CopilotImageItem>;
  flags: Array<{
    level: "high" | "medium" | "low";
    text: string;
  }>;
  readiness: {
    status: "ready" | "needs_review" | "blocked";
    score: number; // 0..100
    key_done: number;
    key_total: number;
    optional_open: number;
    blocker_count: number;
    blockers: Array<{
      item_id: string;
      label: string;
      type: string;
      status: "missing" | "conflict" | "needs human";
      reason: string;
    }>;
    high_risks: Array<{ text: string; item_id?: string | null }>;
  };
  specs?: Record<string, Array<{ label: string; value: string }>>; // keyed by photo filename
}

export interface CopilotAnswerItem {
  type: "radio" | "checkbox" | "freetext" | "signature";
  title: string;
  value: string | string[] | null;
  partIds?: string[]; // Reonic RadioPart.id / CheckboxPart.id for selected option(s)
  status: "filled" | "missing" | "conflict" | "needs human" | "not possible";
  confidence: number; // 0.0..1.0
  note?: string;      // conflict explanation, low-confidence note, or "Not possible on site: <reason>"
  evidence: Array<
    | { type: "photo"; file: string; box_2d?: [number, number, number, number] }
    | { type: "transcript"; segment: number; quote: string; translation?: string }
    | { type: "human"; note: string }
    | { type: "signature"; item_id: string; signer: string; ts: number }
  >;
}

export interface CopilotImageItem {
  type: "image";
  title: string;
  parts: Record<
    string, // Reonic ImagePart.id
    {
      title: string;
      value: string[]; // photo filenames (retrievable from GET /api/visits/{visitId}/photos/{file})
      status: "filled" | "missing" | "needs human" | "not possible";
      confidence: number;
      note?: string;
      evidence: Array<{ type: "photo"; file: string } | { type: "human" | "transcript"; [k: string]: unknown }>;
    }
  >;
}
```

**Recommended Mapping Rules on Reonic's Side:**
- `status === "filled"` → populate the Reonic field (select `partIds` for Radio/Checkbox, attach files for Image `parts`, store Markdown string for Freetext, lock segment for Signature).
- `status === "not possible"` → mark the Reonic task as **Not Applicable** and store `note` (which contains the installer's reason) + grounded quote evidence.
- `status === "conflict"` or `"needs human"` → leave the task open for planner review and display `note` + `evidence` inline.
- `flags` + `readiness` → display as a planner banner on the Reonic offer view before generating a quote.

### 2.4 Auth, Idempotency & Data Privacy (Production Checklist)
- **Authentication:** Issue a scoped OAuth2 / Bearer token for Copilot → Reonic calls, and validate an HMAC-SHA256 signature header (e.g. `X-Copilot-Signature`) on incoming webhooks.
- **Idempotency:** Key upserts by `(visitId, version)` so retrying a push never duplicates photos or overwrites newer human edits inside Reonic.
- **GDPR & Retention:** Site visit photos and transcripts are customer data. In production, either run Copilot in zero-disk mode (`VISITS_DB=:memory:`) or delete the Copilot visit (`DELETE /api/visits/{visitId}`) immediately once Reonic confirms persistence (`200 OK`).
- **Optional Homeowner Follow-up:** Feed `GET /api/visits/{id}/followup?lang=de` into Reonic's customer messaging service (email / SMS / Vonage WhatsApp) when `readiness.status !== "ready"`.

---

## 3. Site Visit Copilot API Reference

Base URL (local): `http://localhost:8420`

### Authentication & Rate Limits
- **Local (`127.0.0.1` / `localhost`, no proxy headers):** Open for local demos and tests.
- **Remote (via tunnel / reverse proxy / LAN IP):** Blocked (`403`) unless `COPILOT_PASSWORD` is set. When set, authenticate via HTTP Basic auth (any username, password = `COPILOT_PASSWORD`); the server returns an `HttpOnly; SameSite=Strict` cookie (`copilot_auth`, 12-hour TTL) that also authenticates `/ws/call`.
- **Payload Caps:** Max request body `60 MB` (`413`), max photo `20 MB` / `60 MP` (`400`), max signature `2 MB` (`413`), max `150` photos per visit.
- **Rate Limits:** Per client IP, returning `429 Too Many Requests` with `Retry-After`.

### 3.1 Health, Schema, Languages & Translation

| Method | Path | Rate Limit | Description |
|---|---|---|---|
| `GET` | `/api/health` | — | Returns provider readiness & config: `{gemini, gradium, tavily, llm_model, vision_model, schema}`. |
| `GET` | `/api/languages` | — | Lists the 5 supported languages (`en`, `es`, `de`, `fr`, `pt`) with native labels and Gradium `voice_id` / `voice_name`. |
| `GET` | `/api/schema?lang=en` | — | Returns the active normalized checklist schema (`blocks → segments → items`), translated & cached for `lang`. |
| `POST` | `/api/translate` | 30 / 60s | Body: `{"lang": "de", "texts": ["..."]}` (max 120 strings). Returns `{"translations": {"src": "dst"}}`. |
| `GET` | `/api/audio-config` | — | Provided by `gradbot`: returns WebSocket audio encoding config (`{pcm, ...}`) for the browser audio player. |

### 3.2 Visits & Batch Analysis

| Method | Path | Rate Limit | Description |
|---|---|---|---|
| `GET` | `/api/visits?limit=100` | — | Lists persisted visit summaries sorted by `updated DESC` (up to 200). |
| `POST` | `/api/visits` | 20 / 60s | `multipart/form-data`: `photos` (files), `transcript` (string), `transcript_file` (`.txt`/`.json`), `title` (string). Creates visit and starts async batch Gemini analysis (`run_batch`). Returns `VisitState`. |
| `POST` | `/api/visits/empty` | 20 / 60s | Creates an empty visit ready for a live voice+camera call. Returns `VisitState`. |
| `POST` | `/api/visits/sample` | 20 / 60s | Loads `data/sample_visit/` → else Reonic's `transcript-1.json` + first 10 photos → else a built-in synthetic demo visit, and runs batch analysis. Returns `VisitState`. |
| `GET` | `/api/visits/{visit_id}?since=-1` | — | Returns full `VisitState` (items, flags, readiness, `segments_open`, photos with `boxes`/`specs`, segments, events). If `since == visit.version`, returns compact `{id, version, unchanged: true, progress}`. |
| `PATCH` | `/api/visits/{visit_id}` | 60 / 60s | Body: `{"title": "Musterstr. 14"}`. Renames visit (max 120 chars). Returns `VisitState`. |
| `DELETE` | `/api/visits/{visit_id}` | 30 / 60s | Deletes visit from memory and SQLite (`409` if a live call is active on that visit). Returns `{"deleted": visit_id}`. |

### 3.3 Photos & Slot Management

| Method | Path | Rate Limit | Description |
|---|---|---|---|
| `GET` | `/api/visits/{visit_id}/photos/{name}` | — | Serves the stored JPEG photo (`image/jpeg`). |
| `POST` | `/api/visits/{visit_id}/photos` | 30 / 60s | `multipart/form-data`: `photos` (files), optional `slot_id` (pins upload to a specific Image slot). Saves immediately and analyzes with Gemini Vision in background; notifies active live call if `slot_id` is set. Returns `{added, rejected, slot_id}`. |
| `POST` | `/api/visits/{visit_id}/photos/{name}/slot` | 60 / 60s | Body: `{"item_id": "<image_slot_id>" \| null}`. Pins photo to a slot or passes `null` to restore automatic AI placement, then re-fuses immediately. Returns `VisitState`. |
| `DELETE` | `/api/visits/{visit_id}/photos/{name}` | 60 / 60s | Removes a photo and re-fuses the checklist immediately. Returns `VisitState`. |

### 3.4 Checklist Corrections, Skips, Scope & Signatures

| Method | Path | Rate Limit | Description |
|---|---|---|---|
| `POST` | `/api/visits/{visit_id}/items/{item_id}` | — | Body: `{"value": <string \| string[] \| null>, "note"?: "..."}`. Sets a human override (snapped/validated against schema options) or clears override/skip when `value` is `null`/`""`/`[]`. Rejects typed values on `image`/`signature` items (`400`). Syncs to any active live call and re-fuses instantly. |
| `POST` | `/api/visits/{visit_id}/items/{item_id}/not-possible` | 60 / 60s | Body: `{"reason": "Meter cabinet locked"}`. Marks item `not possible` with reason (not allowed for signatures) and syncs to active live call. Returns `VisitState`. |
| `POST` | `/api/visits/{visit_id}/signatures/{item_id}` | 30 / 60s | Body: `{"image": "<data-url/base64 PNG>" \| null, "signer": "Max Mustermann"}`. Validates non-blank PNG (`<= 2 MB`), stores signature, or clears if `image: null`. Returns `VisitState`. |
| `GET` | `/api/visits/{visit_id}/signatures/{item_id}` | — | Returns the stored customer signature (`image/png`, `Cache-Control: no-store`). |
| `POST` | `/api/visits/{visit_id}/scope` | — | Body: `{"block_id": "b3_...", "on": true \| false}`. Toggles a checklist block in/out of project scope and re-fuses. Returns `VisitState`. |

### 3.5 Live Call, Camera Frames & Background Extraction

| Method | Path | Rate Limit | Description |
|---|---|---|---|
| `WS` | `/ws/call` | 10 / 60s | Full-duplex voice session managed by `gradbot`. Start message: `{"type": "start", "visit_id": "...", "sid": "...", "language": "en", "watch": true, "focus_item_id"?: "..."}`. Streams Opus/PCM audio, live STT/TTS captions (`user_text`, `agent_text`), focus updates (`focus`), camera capture requests (`capture`), watch feedback (`watch` with `coach`, `captured`, `specs`, `boxes`), language switches (`language`), and background extraction notifications (`live_extracted`). |
| `POST` | `/api/frames/{sid}` | 120 / 60s | Body: `{"image": "<base64 JPEG>", "watch": true \| false}`. Delivers a browser camera frame for either an on-demand `check_camera` tool request or the periodic auto-watch loop (`~3.5 s`). |
| `POST` | `/api/live/{sid}/watch?on=true` | — | Toggles the background camera watch loop on/off for session `sid`. |
| `POST` | `/api/live/{sid}/focus` | 60 / 60s | Body: `{"item_id"?: "...", "segment"?: "..."}`. Steers the live agent's camera and checklist focus to a chosen item or room/segment. |
| `POST` | `/api/visits/{visit_id}/extract-live` | 20 / 60s | Triggers grounded transcript extraction over live STT turns (also runs automatically every 4 user turns and on call end). Returns `VisitState` + `{"extracted": <count>}`. |

### 3.6 Export, Homeowner Follow-up & Reonic Push

| Method | Path | Rate Limit | Description |
|---|---|---|---|
| `GET` | `/api/visits/{visit_id}/export` | — | Downloads Reonic-keyed checklist JSON (`Content-Disposition: attachment; filename="checklist-{id}.json"`). |
| `GET` | `/api/visits/{visit_id}/followup?lang=en` | 30 / 60s | Generates a ready-to-send homeowner message (`en`, `de`, `es`, `fr`, `pt`) requesting only missing/retake photos and open confirmations. Returns `{language, empty, missing_photos, missing_questions, text}`. |
| `POST` | `/api/visits/{visit_id}/push` | 10 / 60s | Pushes `{visitId, ...export}` to `REONIC_WEBHOOK_URL`. When unset, returns demo response `{sent: false, answers, target: null, payload}`. |

### 3.7 Internal Endpoint (Not for External Callers)

| Method | Path | Access | Description |
|---|---|---|---|
| `POST` | `/api/gemini-openai/chat/completions` | Internal per-process Bearer token (`_RELAY_TOKEN`) | Normalizes Gemini 3.x OpenAI-compat SSE tool-call deltas (adds `index`, preserves/injects `thought_signature`) for `gradbot` inside the same server process. Rejects all external requests (`403`), even with the real Gemini key. |

---

## 4. Environment Variables Reference

| Variable | Default | Purpose |
|---|---|---|
| `GEMINI_API_KEY` *(or `GOOGLE_API_KEY`)* | *(required for AI)* | Google Gemini API key for vision, transcript extraction, translations, and default voice brain. |
| `GRADIUM_API_KEY` | *(required for voice)* | Gradium API key for real-time STT and TTS via `gradbot`. |
| `TAVILY_API_KEY` | `""` | Enables the voice agent's on-site web `lookup` tool. |
| `GEMINI_MODEL` | `gemini-3.8-flash` | Primary vision + transcript extraction model (also default `LLM_MODEL`). |
| `GEMINI_FAST_MODEL` | `gemini-3.5-flash-lite` | Fast model for live background camera watch loop & batch translations. |
| `GEMINI_CONCURRENCY` | `8` | Max concurrent Gemini API calls (asyncio semaphore). |
| `LLM_BASE_URL` | `https://generativelanguage.googleapis.com/v1beta/openai` | OpenAI-compatible chat endpoint for the voice agent brain. |
| `LLM_MODEL` | `$GEMINI_MODEL` (`gemini-3.8-flash`) | Model name for the voice agent brain. |
| `LLM_API_KEY` | `$GEMINI_API_KEY` | API key for `LLM_BASE_URL` if using a separate LLM provider. |
| `LLM_EXTRA_CONFIG` | `{"reasoning_effort": "low"}` | Extra JSON config passed by `gradbot` to keep voice turn latency low. |
| `GRADIUM_VOICE_ID` | `KUpE0JVhjiIzp1Fk` | Default English Gradium voice (`Damon`). |
| `GRADIUM_VOICE_ID_EN` / `_ES` / `_DE` / `_FR` / `_PT` | Native voice per language | Optional per-language Gradium voice overrides. |
| `GRADBOT_FLUSH_S` | `0.3` | Gradium audio flush duration in seconds. |
| `SILENCE_REENGAGE_S` | `7` | Seconds of silence before the voice agent proactively re-engages (reporting camera findings / next item). |
| `CHECKLIST_SCHEMA` | Reonic example → `data/schema.sample.json` | Path to any checklist JSON in Reonic's format or simplified format. |
| `REONIC_WEBHOOK_URL` | `""` | Target URL for `POST /api/visits/{id}/push` (empty = demo mode). |
| `VISITS_DB` | `data/visits.db` | SQLite WAL database path; set to `:memory:` or `off` for zero-disk mode. |
| `MAX_VISITS` | `200` | Max retained visits (oldest pruned first; active live-call visits are never pruned). |
| `COPILOT_PASSWORD` | `""` | Enables HTTP Basic + HttpOnly session cookie auth and allows remote/tunnel access. |
| `COPILOT_ALLOW_REMOTE` | `""` | Set to `1` to allow unauthenticated remote access (not recommended outside a private network). |
| `MAX_REQUEST_BYTES` | `62914560` (60 MB) | Hard request body cap (Content-Length and chunked stream). |
| `IMAGE_MAX_BYTES` | `20971520` (20 MB) | Max raw uploaded photo size (checked before decoding). |
| `IMAGE_MAX_PIXELS` | `60000000` (60 MP) | Max photo pixel count (decompression-bomb guard). |
| `IMAGE_MAX_EDGE` | `1600` | Max width/height in pixels after JPEG downscaling. |
| `MAX_PHOTOS_PER_VISIT` | `150` | Max photos stored on a single visit. |
| `MAX_SIGNATURE_BYTES` | `2097152` (2 MB) | Max uploaded customer signature PNG size. |
