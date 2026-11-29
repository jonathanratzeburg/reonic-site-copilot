# Site Visit Copilot

**Big Berlin Hack 2026 · Reonic Track — *"Site Visit Copilot: from photos to a filled-out checklist"***

An AI copilot that turns a solar / battery / heat-pump home visit into a **completed, evidence-backed Reonic checklist** — either **live on site** (real-time voice + phone camera call) or **in batch** (unsorted site photos + conversation transcript).

Every answer is grounded in verifiable evidence (photo file + visual callout box, or exact transcript segment + verbatim quote), keyed by **Reonic's own item and option `partId`s**, and checked against deterministic domain rules so costly surprises (old wooden meter cabinets, corrugated fibre-cement asbestos roofs, missing hot-water tanks, tight noise distances, heritage protection) never slip through to installation day.

---

### Contents

1. [What We Built & Requirement Coverage](#1-what-we-built--requirement-coverage)
2. [The 5-Minute Demo Flow](#2-the-5-minute-demo-flow)
3. [Architecture & Multi-Stage Pipeline](#3-architecture--multi-stage-pipeline)
4. [Tech Stack, Partner Tech & Projects Used](#4-tech-stack-partner-tech--projects-used)
5. [Installation & API Keys](#5-installation--api-keys)
6. [Where & How to Run It](#6-where--how-to-run-it)
7. [Reonic Integration & API Contract](#7-reonic-integration--api-contract)
8. [Languages & On-Site Field UX](#8-languages--on-site-field-ux)
9. [Proof It Works: Evaluation & 81 Automated Tests](#9-proof-it-works-evaluation--81-automated-tests)
10. [Security & Known Limitations](#10-security--known-limitations)
11. [Project Layout & Credits](#11-project-layout--credits)

---

## 1. What We Built & Requirement Coverage

Installers fill out long site-visit checklists (roof tiles, meter cabinet, house connection, heating system, heat-pump placement, customer wishes) by hand. Doing it manually is slow and error-prone — a single missed detail like an old screw-fuse cabinet or a blurry nameplate photo triggers a second site visit or delays installation day.

**Site Visit Copilot** solves this in two modes on a single engine:

- **Live Guided Copilot (Voice + Camera):** The installer opens the app on their phone, taps **Start call**, and walks through the house. A real-time multilingual voice agent (English, Spanish, German, French, or Portuguese) guides them through Reonic's checklist one item at a time while watching through the camera, coaching bad shots ("too dark — turn on torch", "cover is closed"), auto-capturing sharp frames into the right photo slots, reading heating type plates via OCR, and flagging high risks immediately.
- **Batch Visit Ingestion (Photos + Transcript):** Upload any set of unsorted site photos plus a transcript (`.txt` or Reonic's `.json` format) — or click **Load sample** — to run the full multi-stage vision + transcript extraction, quote grounding, conflict fusion, and domain risk check automatically.

### Mapping to Reonic's Hackathon Requirements

| Requirement | Status | How It's Implemented |
|---|---|---|
| **Fill Reonic checklist from photos + transcript with evidence** | Done | Loads Reonic's `checklist.example.en.json` (`Block → Segment → Item`, `conditionalAction`, Radio/Checkbox/Freetext/Image/Signature, display-only items skipped). Returns `value`, `status`, `evidence` (photo file or segment + verbatim quote + translation), `confidence`, and Reonic `partIds`. |
| **Flag missing info, conflicts & overlooked issues** | Done | Deterministic fusion detects photo-vs-conversation and photo-vs-photo conflicts; 12+ coded domain rules (EN + DE) + deduplicated model risks + missing/retake photo flags + Offer-Readiness Gate (`ready` / `needs_review` / `blocked`). |
| **User corrects fields or adds photos → live update** | Done | 1-tap quick option chips, 1-tap conflict resolution (`photo` vs `conversation`), inline edit, manual "not possible" with reason, photo upload/slot pinning/deletion, and manual customer signature pad — all re-fuse deterministically with zero extra LLM calls. |
| **Stretch: Photo quality check** | Done | Two layers: (1) client-side 3-frame Laplacian sharpness + luminance check with automatic low-light torch hint; (2) Gemini Vision flags `blurry`, `too dark`, `reflection`, `finger in frame`, `partial view`, `too far away`, `wrong subject` and marks unusable slots for retake. |
| **Stretch: On-site voice + speech-to-text** | Done | Full duplex live voice call (Gradium streaming STT/TTS via `gradbot` + Gemini brain), live transcript capture into numbered segments, and background multi-fact transcript extraction (`extract-live`) so nothing said in passing is lost. |
| **Stretch: Ask homeowner for what's missing** | Done | One-click homeowner follow-up generator (`GET /api/visits/{id}/followup?lang=...`) producing a ready-to-send WhatsApp/email message in EN, DE, ES, FR, or PT listing only missing/retake photos and open confirmations. |
| **Domain risks caught** | Done | Old meter cabinet (wooden board / screw fuses), no free meter space, corrugated fibre-cement roof (possible asbestos), main fuse rating (heat pump + EV/wallbox), roof obstacles, existing PV / solar thermal / wallbox, outdoor unit distance to neighbours, missing hot-water tank, narrow indoor-unit access, listed/heritage building, non-owner/tenant consent, scaffolding impossible, competing offer. |

---

## 2. The 5-Minute Demo Flow

1. **A visit goes in.** Either tap **Start call** (full-screen KYC camera viewfinder + live voice agent in any of 5 languages) or click **Load sample** / **New visit** to run unsorted photos and a transcript through the batch pipeline.
2. **The checklist fills itself with evidence.**
   - *Live call:* The checklist rail tracks progress ("Question 7 of 32"), shows live captions and ✓ confirmation pills, auto-captures sharp shots into the right photo slots every few seconds, reads type-plate specs via OCR, and follows the installer room-by-room (`segments_open`).
   - *Batch:* Photos land in their slots with severity-colored visual bounding boxes (`box_2d`) and OCR specs; answers cite exact transcript segments and quotes.
3. **Gaps, conflicts & risks are surfaced — and fixed live.** High-severity flags (old meter cabinet, asbestos roof, photo-vs-homeowner conflicts, unusable blurry shots) appear immediately. Resolve a conflict with one tap, edit an answer, upload/reassign a photo, or capture the homeowner's signature on the signature pad — the checklist, flags, and **Offer Readiness** score recalculate instantly.
4. **Planner report, homeowner follow-up & export.** Open **Report** to inspect the offer-readiness gate, planner warnings, evidence table (with clickable Reonic item codes like `#6c27d96c`), generate a homeowner follow-up message for remaining gaps, download the Reonic-keyed JSON, or click **Send to Reonic**.
5. **Proof it works.** Show the 4 self-built adversarial test visits (`eval.py cases/` — 46/46 values, 55/55 statuses, 12/12 required flags, 43/43 quotes grounded) and the 81 automated tests (including real Chromium desktop & mobile Playwright E2E).

---

## 3. Architecture & Multi-Stage Pipeline

Judges explicitly look for a **thought-through engineering pipeline rather than one giant prompt**. In Site Visit Copilot, the LLM handles perception and extraction while **deterministic Python code** enforces schemas, grounds quotes, resolves visibility, fuses multi-source evidence, computes risks, and gates offer readiness.

```
┌──────────────────────────────────────────────────────────────────────────────────┐
│  React 19 + TypeScript + shadcn/ui SPA (Desktop + Mobile Camera-First KYC UI)    │
│  • Client camera analyzer: 3-frame sharpest burst + luminance torch hint         │
│  • Live audio: gradbot WebSocket + Ogg Opus header patch + RMS echo gate         │
│  • Controls: 1-tap chips, conflict picker, OCR/box lightbox, signature pad, ⌘K   │
└───────────────┬─────────────────────────────────────────┬────────────────────────┘
                │ HTTP REST (multipart / JSON)            │ WebSocket (/ws/call) + /api/frames/{sid}
                ▼                                         ▼
┌──────────────────────────────────────────────────────────────────────────────────┐
│  FastAPI Backend (main.py) + Guard Middleware (copilot/guard.py)                 │
│  • Size limits (60 MB req / 20 MB & 60 MP image), per-IP rate limits             │
│  • Secure-by-default remote guard (COPILOT_PASSWORD Basic -> HttpOnly cookie)    │
│  • Internal Gemini OpenAI-compat relay (/api/gemini-openai, per-process token)   │
└───────────────┬─────────────────────────────────────────┬────────────────────────┘
                │                                         │
                │ Batch / Photo / Transcript              │ Live Voice Loop (gradbot)
                ▼                                         ▼
┌───────────────────────────────────┐    ┌─────────────────────────────────────────┐
│  Step 1: Per-Photo Vision         │    │  Gradium Streaming STT ──▶ Gemini Agent │
│  Gemini (structured JSON schema)  │    │  ◀── Gradium Native TTS (5 languages)   │
│  • quality (usable + issues)      │    │  8 Tools:                               │
│  • slot fit (<=2 slots)           │    │  get_next_item · focus_item             │
│  • observations + box_2d          │    │  check_camera · record_answer           │
│  • risks + box_2d · OCR specs     │    │  mark_not_possible · finish_check       │
├───────────────────────────────────┤    │  switch_language · lookup (Tavily)      │
│  Step 2: Transcript Extraction    │    │  + Background live-turn extractor       │
│  Gemini over numbered segments    │    └────────────────────┬────────────────────┘
│  • item_id, value, segment,       │                         │
│    verbatim quote, translation    │                         │
└───────────────┬───────────────────┘                         │
                └───────────────────────┬─────────────────────┘
                                        ▼
┌──────────────────────────────────────────────────────────────────────────────────┐
│  Deterministic Core Engine (copilot/engine.py + copilot/schema.py)               │
│  Step 3: Grounding & Validation   — 85% fuzzy quote verification (stores exact   │
│                                     speaker words); snaps values onto schema     │
│                                     options or drops ungrounded hallucinations.  │
│  Step 4: Multi-Source Fusion      — Combines photo + transcript + live answers:  │
│                                     filled | missing | conflict | needs human |  │
│                                     not possible. Flags photo↔talk & photo↔photo │
│                                     disagreements with selectable choices.       │
│  Step 5: Visibility & Risk Rules  — Evaluates Reonic conditionalAction + scope + │
│                                     implied photo-slot rules; runs EN/DE domain  │
│                                     risk rules + deduped photo/talk risks;       │
│                                     computes Offer-Readiness Gate (0–100 score). │
│  Step 6: Instant Human Overrides  — Edits, conflict picks, slot pins & signature │
│                                     re-fuse immediately with zero model calls.   │
└───────────────────────────────────────┬──────────────────────────────────────────┘
                                        ▼
┌──────────────────────────────────────────────────────────────────────────────────┐
│  SQLite WAL Store (copilot/store.py -> data/visits.db)                           │
│  & Reonic Export / Webhook Push (GET /export · POST /push · GET /followup)       │
└──────────────────────────────────────────────────────────────────────────────────┘
```

### Pipeline Stages: What Is AI vs. Deterministic Code

| Stage | What Happens | Engine |
|---|---|---|
| **0. Client pre-filter** | Burst-captures 3 frames, computes Laplacian sharpness & luminance on a 64×64 canvas, picks the sharpest frame, and hints to enable phone flashlight in dark rooms. | TypeScript (`camera.ts`) |
| **1. Photo analysis** | One structured Gemini Vision call per photo (`PHOTO_JSON_SCHEMA` / `FRAME_JSON_SCHEMA`): quality check (`usable`, `issues`), slot placement (`fit`), item observations, normalized `box_2d` callouts, type-plate/meter OCR `specs`, and scene risks. | Gemini (`3.8-flash` / `3.5-flash-lite`) |
| **2. Transcript extraction** | Structured Gemini call over numbered segments (`[12] Homeowner: ...`) returning `item_id`, `value`, `segment`, verbatim `quote`, optional English `translation`, `confidence`, and conversation risks. Also runs periodically in the background during live calls (`extract-live`) so multi-fact answers spoken in one breath are never missed. | Gemini |
| **3. Grounding & option snapping** | Every quote must appear in the transcript (exact normalized match, or ≥85% verbatim match for STT noise — storing the **speaker's actual transcript text**, never model rewording) or the candidate is **dropped**. Every choice is snapped onto allowed schema options via word-boundary matching, or dropped. | Deterministic Python |
| **4. Multi-source fusion** | Combines photo + transcript + live answers per item. Agreement boosts confidence (`1 - (1-p)(1-t)`); photo vs. conversation (or conflicting photos on a radio item) becomes `conflict` with explicit `conflict_choices`; low confidence or weak answers (`not sure`) become `needs human`; unusable photos trigger retake prompts. | Deterministic Python |
| **5. Visibility, domain flags & readiness** | Applies Reonic `conditionalAction` (`partFilled`), project block scope, and implied photo-slot hiding (e.g., no solar-thermal photos if "Is there a solar thermal system?" = "No"). Runs 12+ EN/DE domain risk rules, deduplicates model risks by topic, and computes the **Offer-Readiness Gate** (`ready` / `needs_review` / `blocked` + 0–100 score + blocker list). | Deterministic Python + Gemini risks |
| **6. Human edits & persistence** | User corrections, conflict selections, "not possible" reasons, photo slot pins, and PNG signatures win over AI outputs and re-fuse instantly in milliseconds, persisted write-through to SQLite WAL (`data/visits.db`). | Deterministic Python + SQLite |
| **7. Guided live call script** | Drives checklist order (with camera-led room switching via `detected_segment`), enforces follow-ups on vague answers, requires a grounded reason for `mark_not_possible`, and insists once on required/key items during `finish_check` before wrapping up. | Gemini + Deterministic Python |

### The 8 Live Voice Agent Tools

| Tool | Purpose |
|---|---|
| `get_next_item` | Fetches the next open checklist item in script order (optionally prioritizing the room/segment the installer walked into or deferring an item with `after_item_id`) plus pending camera findings & high risks. |
| `focus_item` | Jumps camera + UI focus to a specific checklist item when the installer changes order ("let's do heating first"). |
| `check_camera` | Requests a fresh frame from the browser via WebSocket `{"type":"capture"}`, runs Gemini Vision against the focused slot, saves usable shots, and returns spoken coaching + OCR specs + high risks. |
| `record_answer` | Records a spoken answer after verifying both option validity and verbatim quote grounding against live STT segments. Rejects guesses and triggers a follow-up. |
| `mark_not_possible` | Marks one or more items `not possible` (supporting batch `item_ids`) only after recording a grounded reason in the speaker's words. |
| `finish_check` | Lists every still-open item, counts, and top flags so the agent insists once on required/key offer blockers before saying goodbye. |
| `switch_language` | Switches Gradium STT/TTS native voice, system prompt, and UI language live mid-call (`en`, `es`, `de`, `fr`, `pt`). |
| `lookup` | Queries **Tavily** on site for heating type-plate models, heat-pump noise specs, or local installation rules. |

---

## 4. Tech Stack, Partner Tech & Projects Used

### Hackathon Partner Technologies (4 Integrated)

| Partner | How We Use It |
|---|---|
| **Google Gemini** | `google-genai` SDK (`gemini-3.8-flash` for high-accuracy vision, OCR, `box_2d`, transcript extraction & voice brain; `gemini-3.5-flash-lite` for the ~3.5 s live camera watch loop & dynamic UI/schema translations). Also powers the live voice agent via Gemini's OpenAI-compatible endpoint through our internal normalization relay. |
| **Gradium** | Real-time streaming speech-to-text (STT), low-latency text-to-speech (TTS), turn-taking, and barge-in via **[gradbot](https://github.com/gradium-ai/gradbot)** with 5 native voices (`Damon` EN, `Mateo` ES, `Mats` DE, `Gaspard` FR, `Caio` PT). |
| **Tavily** | Powers the live `lookup` agent tool for on-site technical lookups (boiler nameplate specs, heat-pump acoustic limits, building regulations). |
| **Aikido Security** | Automated GitHub security scanning (SCA, SAST, secrets, licenses, and AI attack-path code analysis). Initial scan found 9 issues across 8 groups — **all 9 fixed and verified Solved (0 open issues)** with 18 dedicated regression tests. See [`SECURITY.md`](SECURITY.md). |

### Open-Source Projects & Libraries Used

**Backend (Python 3.12+, managed with `uv`)**
- **[FastAPI](https://fastapi.tiangolo.com/) & [Uvicorn](https://www.uvicorn.org/)** — async REST API, WebSocket server, ASGI security middleware (`copilot/guard.py`).
- **[gradbot](https://github.com/gradium-ai/gradbot)** (`>=0.2.0`) — real-time voice WebSocket session orchestration, Opus audio streaming, and browser audio player. *(Our live voice+camera tool loop pattern is adapted from gradbot's `demos/lego_voice_assist`; see [Credits](#11-project-layout--credits).)*
- **[google-genai](https://github.com/googleapis/python-genai)** (`>=1.0`) — async Gemini API calls with native JSON schema output (`response_json_schema`).
- **[Pillow](https://python-pillow.org/)** (`>=10.0`) — decompression-bomb-safe header inspection, JPEG downscaling/EXIF stripping, signature PNG validation & normalization.
- **[HTTPX](https://www.python-httpx.org/)** (`>=0.27`) — async HTTP client for Tavily lookups, Reonic webhook push, and streaming SSE in the Gemini OpenAI-compat relay.
- **SQLite3 (Python stdlib, WAL mode)** — zero-dependency write-through persistence (`copilot/store.py`) for visits, photo BLOBs, and customer signatures with retryable `BEGIN IMMEDIATE` transactions.
- **python-dotenv**, **python-multipart**.

**Frontend (Compiled React SPA in `frontend/` → built into `static/`)**
- **[React 19](https://react.dev/) + [TypeScript 5.8](https://www.typescriptlang.org/) + [Vite 6](https://vite.dev/)** — fast modular SPA compiled directly into `static/` so the Python server serves everything with zero extra runtime dependencies.
- **[Tailwind CSS v4](https://tailwindcss.com/) + Official [shadcn/ui](https://ui.shadcn.com/) (`radix-ui`)** — 30 accessible UI primitives (dialogs, sheets, tabs, tables, command palette, tooltips, dropdowns, switches).
- **[lucide-react](https://lucide.dev/)** (icons), **[cmdk](https://cmdk.paco.me/)** (`⌘K` command palette), **[vaul](https://vaul.emilkowal.ski/)** (mobile bottom drawer), **[sonner](https://sonner.emilkowal.ski/)** (toast notifications).

**Testing & Quality Assurance**
- **[pytest](https://pytest.org/)** — 78 fast offline unit, security, Reonic-schema, guided-call, and full API E2E tests using a fake Gemini backend.
- **[Playwright](https://playwright.dev/python/)** — 3 real Chromium browser E2E suites covering both desktop (`1440×900`) and mobile (`390×844`) viewports.

---

## 5. Installation & API Keys

### Prerequisites

- **Python 3.12+**
- **[uv](https://docs.astral.sh/uv/)** (fast Python package & virtualenv manager):
  ```bash
  curl -LsSf https://astral.sh/uv/install.sh | sh
  ```
- **Node.js 20+** *(optional — only needed if you want to edit the React UI in `frontend/`. The pre-built production bundle is already checked into `static/`, so Python alone runs the entire app!)*

### Step 1: Clone & Install Dependencies

```bash
git clone https://github.com/jonathanratzeburg/reonic-site-copilot.git
cd reonic-site-copilot
cp .env.example .env
uv sync
```

*(To also install the test & browser E2E dependencies: `uv sync --group dev --group browser && uv run playwright install chromium`.)*

### Step 2: Configure API Keys in `.env`

| Variable | Required? | Where to Get It | What It Unlocks |
|---|---|---|---|
| `GEMINI_API_KEY` *(or `GOOGLE_API_KEY`)* | **Required for AI** | [Google AI Studio](https://aistudio.google.com/apikey) | Photo vision, OCR, `box_2d`, transcript extraction, UI/schema translation, and the live voice agent's LLM brain. |
| `GRADIUM_API_KEY` | **Required for Live Voice** | [gradium.ai](https://gradium.ai) | Real-time streaming STT & TTS voice call (`/ws/call`). Batch photo+transcript mode works without it. |
| `TAVILY_API_KEY` | Optional | [tavily.com](https://tavily.com) | Enables the voice agent's on-site `lookup` tool (heating models, noise specs, regulations). |
| `REONIC_WEBHOOK_URL` | Optional | Your Reonic backend / webhook receiver | Target URL for **Send to Reonic** (`POST /api/visits/{id}/push`). When unset, runs in demo mode and returns the exact payload it would send. |
| `COPILOT_PASSWORD` | Required for remote/phone access | Choose any secret string | Protects every page, API call, and `/ws/call` when accessed outside `localhost` (e.g. phone over tunnel). |

> **Zero-key mode:** Offline tests (`pytest`) and UI browsing work with **no API keys at all**. Clicking **Load sample** even generates a built-in synthetic demo visit (old wooden meter board + conflict transcript) if Reonic's private dataset isn't unpacked.

### Step 3 (Optional): Unpack Reonic's Private Challenge Data

Reonic's hackathon dataset (`data_reonic_big_hack.zip`) is **not committed to this repository** (it is gitignored for hackathon/licensing hygiene). To use Reonic's real `h360Offer` checklist (4 blocks, 9 segments, 78 flattened items, 39 active in default PV + Heat pump scope) and sample images/transcripts:

1. Unpack `data_reonic_big_hack.zip` into `data/reonic-challenge/` so that:
   - Checklist: `data/reonic-challenge/data_reonic_big_hack/checklist.example.en.json`
   - Transcripts: `data/reonic-challenge/data_reonic_big_hack/transcript-1.json` (etc.)
2. Unzip `Hackathon Images (1).zip` into:
   - Images: `data/reonic-challenge/data_reonic_big_hack/images/`

**Schema resolution order:**
1. `CHECKLIST_SCHEMA` env var (point to any checklist JSON in Reonic's `checklist.types.ts` format or our simplified format)
2. `data/reonic-challenge/data_reonic_big_hack/checklist.example.en.json` (auto-detected if unpacked)
3. `data/schema.sample.json` (built-in 34-item PV + Battery + Heat Pump fallback checklist)

---

## 6. Where & How to Run It

### A. Local Laptop (Fastest Demo Setup)

```bash
uv run uvicorn main:app --reload --port 8420
```

Open **`http://localhost:8420`** in Chrome, Safari, or Edge.
- `localhost` is a browser **secure context**, so camera and microphone permissions work immediately without HTTPS certificates.
- No password is required on direct loopback (`127.0.0.1` / `localhost`).
- **Live call:** Click **Start call** (turns camera on). Keep **Auto-check camera** on to silently analyze frames every ~3.5 s and auto-save sharp shots into open photo slots.
- **Batch mode:** Click **New visit** → drag-and-drop photos + paste or upload a transcript (`.txt` or Reonic `.json`) → **Analyze visit**. Or click **Load sample**.

### B. On a Real Smartphone (Walk Around the House)

Mobile browsers require **HTTPS** to access the camera and microphone on non-localhost origins.

1. Allow remote/tunnel access in `.env` (our `Guard` middleware is secure-by-default and refuses remote traffic unless you opt in):
   - **Recommended (password-protected):**
     ```bash
     echo "COPILOT_PASSWORD=choose-a-strong-password" >> .env
     ```
   - **Open demo mode (no login prompt, e.g. for live hackathon judging):**
     ```bash
     echo "COPILOT_ALLOW_REMOTE=1" >> .env
     ```
2. Start the app locally:
   ```bash
   uv run uvicorn main:app --port 8420
   ```
3. Expose it over HTTPS with [Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/) (no account required):
   ```bash
   cloudflared tunnel --url http://localhost:8420
   ```
4. Open the printed `https://*.trycloudflare.com` URL on your phone. If `COPILOT_PASSWORD` is set, sign in once (any username + your password) to receive a 12-hour `HttpOnly; SameSite=Strict; Secure` session cookie.

### C. Frontend Development Mode (Editing the React SPA)

If you modify TypeScript/React components in `frontend/`:

```bash
# Terminal 1 — FastAPI backend on :8420
uv run uvicorn main:app --reload --port 8420

# Terminal 2 — Vite HMR dev server on :5173 (proxies /api and /ws to :8420)
cd frontend
npm install
npm run dev
```

To rebuild the production bundle served by FastAPI (`static/index.html`, `static/styles.css`, `static/assets/*`):

```bash
cd frontend
npm run typecheck
npm run build
```

### D. Conductor.app (Multi-Workspace Dev)

Pre-configured in [`.conductor/settings.toml`](.conductor/settings.toml): automatically symlinks your root `.env`, runs `uv sync --group dev`, binds Uvicorn to `$CONDUCTOR_PORT` (`http://127.0.0.1:$CONDUCTOR_PORT`), and exposes one-click **Dev** and **Test** actions.

### E. Deploying to a Server / Cloud (VM, Railway, Fly.io, Render, Docker)

Site Visit Copilot is a single self-contained Python ASGI process with embedded static assets and SQLite WAL storage:

```bash
uv run uvicorn main:app --host 0.0.0.0 --port ${PORT:-8420}
```

For any public deployment:
1. Terminate TLS at your reverse proxy / platform load balancer (required for browser camera/mic and `Secure` cookies).
2. Set `COPILOT_PASSWORD` (or place behind Reonic's SSO/OAuth proxy + set `COPILOT_ALLOW_REMOTE=1` only on a private network).
3. Mount a persistent disk volume and point `VISITS_DB=/data/visits.db` so visits, photos, and signatures survive container restarts.
4. Set `REONIC_WEBHOOK_URL` to your Reonic ingestion endpoint.

---

## 7. Reonic Integration & API Contract

> **Full Engineering Spec:** See **[`docs/INTEGRATION.md`](docs/INTEGRATION.md)** for the complete **29-endpoint REST & WebSocket API reference**, TypeScript payload interfaces, `curl` examples, environment variable catalog, and Reonic backend integration blueprint.

### How Reonic's Checklist Loads In (`copilot/schema.py`)

The adapter reads Reonic's native `checklist.types.ts` format directly:
- Preserves every Reonic **item UUID** (`code`, shown as `#6c27d96c` in the UI — tap to copy).
- Converts Radio/Checkbox `parts` into allowed options while retaining each option's **`partId`**.
- Splits multi-part Image items into individual upload tasks (`"<itemId>.<partId>"`) and re-groups them under their parent `itemId` by `partId` on export.
- Translates `conditionalAction` (`action: "show" | "hide"`, `type: "partFilled"`) into deterministic visibility rules and preserves `required` flags.
- Ignores display-only items (`Title`, `Description`, `PlannedLayout`, `Datasheets`, `ComponentList`, `CircuitPlan`).
- **Project scope:** Grid operator registration blocks (office paperwork like date of birth / power of attorney) are off by default (`blocks_off`) and toggleable per visit via `POST /api/visits/{id}/scope`.

### How Answers Flow Back to Reonic (Export & Push)

`GET /api/visits/{id}/export` and **Send to Reonic** (`POST /api/visits/{id}/push` → `POST $REONIC_WEBHOOK_URL`) emit Reonic's suggested output format keyed by Reonic's own item and part UUIDs (`POST /push` wraps the export with `visitId` at the top level):

```json
{
  "visitId": "aBcDeFgHiJkLmNoPqRsTuV",
  "checklist": "h360Offer",
  "items": {
    "6c27d96c-a094-4a04-a792-66b929c22029": {
      "type": "radio",
      "title": "Desired system size in kWp",
      "value": "10-15 kWp",
      "partIds": ["9004bed8-4ef4-4be8-923c-41f18601075c"],
      "status": "filled",
      "confidence": 1.0,
      "evidence": [
        {
          "type": "transcript",
          "segment": 225,
          "quote": "I don't need the whole roof covered. Ten, eleven is plenty for us."
        }
      ]
    },
    "1aa2942f-cf3c-4f2c-8a01-9e1234567890": {
      "type": "image",
      "title": "Photos of the roof surfaces",
      "parts": {
        "p-roof-cover": {
          "title": "Photos of the roof surfaces: Roof surfaces to cover",
          "value": ["IMG_3.jpg"],
          "status": "filled",
          "confidence": 0.92,
          "evidence": [{"type": "photo", "file": "IMG_3.jpg"}]
        }
      }
    }
  },
  "flags": [
    {"level": "high", "text": "Meter cabinet replacement needed: include it in the offer (one of the most expensive surprises)."}
  ],
  "readiness": {
    "status": "needs_review",
    "score": 88,
    "key_done": 14,
    "key_total": 15,
    "optional_open": 2,
    "blocker_count": 1,
    "blockers": [{"item_id": "...", "label": "Meter cabinet number", "type": "freetext", "status": "missing", "reason": "Required for offer planning"}],
    "high_risks": [{"text": "Meter cabinet replacement needed: ...", "item_id": "..."}]
  },
  "specs": {
    "live_004.jpg": [{"label": "Brand", "value": "Viessmann"}, {"label": "Model", "value": "Vitodens 200-W"}, {"label": "Year", "value": "2011"}]
  }
}
```

### What API Reonic Needs on Their Side for Production Two-Way Integration

Today, **Webhook Push** (`REONIC_WEBHOOK_URL`) and **Headless Batch REST API** (`POST /api/visits` → `GET /api/visits/{id}/export`) work out of the box. To make this a seamless native integration inside Reonic's platform, Reonic's backend only needs **4 lightweight endpoints** (detailed with full schemas in [`docs/INTEGRATION.md`](docs/INTEGRATION.md)):

| # | Reonic Endpoint Needed | Direction | Purpose |
|---|---|---|---|
| 1 | `GET /projects/{projectId}/checklists/{id}/template` | Reonic → Copilot | Supplies the project's live checklist JSON (`checklist.types.ts`) + active product blocks (PV / Heat pump / Battery) so Copilot always matches the installer's exact template. |
| 2 | `POST /projects/{projectId}/checklists/{id}/attachments` | Copilot → Reonic | Uploads accepted JPEG site photos and customer PNG signatures tagged with `(itemId, partId)` and returns Reonic attachment IDs. |
| 3 | `PUT /projects/{projectId}/checklists/{id}/answers` *(or Webhook)* | Copilot → Reonic | Writes filled answers keyed by `itemId` + `partIds`, maps `"not possible"` → Reonic `notApplicable` + reason note, attaches `evidence` / `confidence` / `flags` / `readiness` / OCR `specs`. |
| 4 | **Auth & Webhook Security** | Shared | OAuth2 / Bearer API token for Reonic API calls + HMAC-SHA256 signature header (`X-Copilot-Signature`) + idempotency key (`visitId` + `version`). |

*(Optional 5th integration: wire `GET /api/visits/{id}/followup?lang=...` to Reonic's customer email/SMS system or Vonage WhatsApp API to automatically request missing photos from the homeowner.)*

---

## 8. Languages & On-Site Field UX

### 5 Languages Out of the Box

| Code | Language | Native Gradium Voice | UI & Schema |
|---|---|---|---|
| `en` | English | Damon | Native |
| `es` | Español | Mateo | Translated + cached |
| `de` | Deutsch | Mats | Translated + cached |
| `fr` | Français | Gaspard | Translated + cached |
| `pt` | Português | Caio | Translated + cached |

- **Mid-call switching:** If the installer or homeowner switches language mid-sentence, the agent calls `switch_language` to switch Gradium STT, TTS voice, and UI language live.
- **Canonical storage:** Stored option values remain in English (matching Reonic's checklist options); every spoken answer retains the **original-language verbatim quote** plus an **English translation** so German/English planners can audit every answer.

### Field-Tested UX Details

- **Camera-first KYC interface:** Full-screen camera backdrop with viewfinder reticle, shutter flash animation, front/rear camera flip, torch/flashlight toggle (with automatic low-light hint), mic mute (`M` key), and real-time audio bar visualizer.
- **Audio reliability on mobile speakers:** Custom Ogg Opus header-page patch (`frontend/src/lib/audio.ts`) prevents replaying opening audio headers on subsequent turns, and a client-side RMS echo gate (`0.004` RMS / `700 ms` hold) prevents speaker output from triggering false barge-in.
- **Auto-reconnect on flaky basement/attic signal:** WebSocket call automatically reconnects and preserves visit state and focus.
- **Visual inspection:** Lightbox renders severity-colored `box_2d` callout overlays (toggleable) and extracted OCR type-plate specs directly over each photo.
- **Fast manual controls:** `⌘K` / `Ctrl+K` Command Palette (jump to any room, checklist item, or modal), room navigation chips (`segments_open`), checklist status filters (`All`, `Open`, `Conflicts`, `Photos`, `Filled`), 1-tap choice chips, photo slot reassignment/deletion, and a touch/mouse **Customer Signature Pad**.
- **Internal Gemini Voice Relay:** `/api/gemini-openai/chat/completions` normalizes Gemini 3.x streaming tool-call deltas (adding OpenAI-required `index` and preserving/injecting `thought_signature`) for `gradbot`. Locked to a random per-process Bearer token so it cannot be abused externally.

---

## 9. Proof It Works: Evaluation & 81 Automated Tests

### 4 Adversarial Self-Built Test Visits (`cases/`)

Following Reonic's recommendation (their provided photos and transcripts aren't paired into complete visits), we built **4 complete end-to-end visits** by picking Reonic's photos, inspecting them manually, writing realistic transcripts with deliberate traps, and locking `expected.json` **before** running the pipeline:

| Test Case | Domain Traps & Edge Cases Tested |
|---|---|
| `01-old-cabinet-hot-water-conflict` | Homeowner says the meter cabinet is fine, photo shows screw-in fuses & Ferraris meter → **conflict, photo wins**. "Heater under the sink" vs. boiler + storage tank photo → **conflict**. Timeline self-correction mid-sentence. Blurry photo with finger in frame. Missing nameplate & wall-penetration photos. |
| `02-asbestos-tenant-combi-boiler` | Corrugated fibre-cement annex roof → **asbestos flag**. Tenant → **not the owner**. Competing offer, no room for scaffolding, combi boiler with **no hot-water tank**, heat pump **3–4 m from neighbours** (noise check). |
| `03-listed-house-solar-thermal` | 1780 half-timbered **listed building**, beaver-tail tiles, existing **solar thermal** system (both spoken & photographed → agreement, not conflict), oil boiler, and one photo too dark to use. |
| `04-vague-homeowner-dont-guess` | **Anti-hallucination test:** Homeowners are unsure about system size, timeline, scaffolding, and listed status. Pipeline must **leave them open** (`missing` / `needs human`) instead of guessing, still trust the old meter-cabinet photo, and request a retake of the only (blurry) house photo. |

**Latest live evaluation run** (`uv run python eval.py cases/ -v`, `gemini-3.8-flash` on current `main`):

| Suite | Values | Statuses | Required Flags | Quotes Grounded in Transcript |
|---|---|---|---|---|
| **4 visits** | **44 / 46 (96%)** | **53 / 55 (96%)** | **12 / 12 (100%)** | **41 / 41 (100%)** |

*Honest caveats & real failure modes:*
- **The 2 misses on the latest run were conservative conflicts, not hallucinations:** in case 01 (outdoor distance to neighbours) and case 02 (scaffolding room), a wide garden photo made Gemini Vision infer a different option than the transcript, so fusion flagged both as `conflict` for human confirmation rather than guessing silently. Case 03 (`15/15`) and Case 04 (`3/3` values, `9/9` statuses — zero guessing on vague answers) both scored 100%.
- Four self-authored visits are a strong smoke test, not a statistical benchmark; cases 01–03 state facts clearly while case 04 specifically stress-tests vagueness.
- Earlier eval runs uncovered real bugs (an under-sink instantaneous heater misread as a storage tank, duplicate flags, photo requests for absent systems) which we fixed with general rules — so these 4 visits are no longer blind holdouts.
- Quote grounding is 100% by construction: ungrounded quotes are deterministically dropped before fusion.
- Model vision/risk output varies slightly run-to-run (earlier runs scored 46/46); rule-based flags and quote grounding stay 100%.

### 81 Automated Tests (All Passing)

```bash
# 78 fast offline tests (fake Gemini backend, SQLite :memory:, zero API calls, ~10 s)
uv run --group dev pytest -q -m "not browser"

# 3 real Chromium Playwright E2E suites (desktop + mobile full flow & regressions, ~38 s)
uv run --group dev --group browser pytest -q tests/test_browser_e2e.py

# Live Gemini evaluation on the 4 test visits (requires GEMINI_API_KEY + unpacked Reonic photos)
uv run python eval.py cases/ -v

# Text-mode live call rehearsal (real LLM + real prompt + real tools, no audio needed)
uv run python scripts/sim_call.py --lang es
uv run python scripts/sim_call.py --lang en
```

| Test File | Count | Coverage |
|---|---|---|
| `tests/test_engine.py` | 13 | Quote grounding, fuzzy STT tolerance, photo↔talk & photo↔photo conflicts, unusable photo retakes, domain flags, corrections, conditional visibility, Reonic export shape. |
| `tests/test_guided_call.py` | 7 | Checklist walk-through order, deferring items, follow-up on rejected options, grounded `mark_not_possible`, `finish_check`, Spanish voice config. |
| `tests/test_reonic_checklist.py` | 6 | Native Reonic `checklist.example.en.json` loading, item UUIDs & option `partIds`, multi-part image slots, project scope, Reonic-keyed export, JSON transcript parsing *(skips cleanly if Reonic data isn't unpacked)*. |
| `tests/test_security.py` | 18 | Regression suite for all 9 Aikido findings: XSS/flag level sanitization, decompression-bomb/size rejection, rate limiting, secure-by-default remote guard, login cookie for WebSockets, 128-bit IDs, correction bypass prevention, 85% verbatim grounding, eval symlink protection, internal relay token enforcement. |
| `tests/test_e2e.py` | 34 | Full FastAPI REST + WebSocket + SQLite WAL persistence + OCR/boxes + readiness gate + live transcript extraction + signature pad + follow-up generator + room focus + built-in sample fallback. |
| `tests/test_browser_e2e.py` | 3 | Real headless Chromium Playwright suites driving the compiled React SPA on desktop and mobile viewports (batch flow, dialogs, camera/photos, filters, conflict resolution, signatures, report/export). |

---

## 10. Security & Known Limitations

### Security (Aikido Scan: 0 Open Issues)

Scanned by **Aikido Security** (dependencies, secrets, SAST, licenses, and AI attack-path code analysis). All 9 findings were fixed and verified Solved with 18 regression tests — see **[`SECURITY.md`](SECURITY.md)** for the full table. Key highlights:
- **Secure by default:** `localhost` works without login; any remote/proxy request is refused (`403`) until `COPILOT_PASSWORD` is configured.
- **Upload & DoS protection:** Header-checked 20 MB / 60 MP image limits (decompression-bomb safe), 60 MB request cap (including chunked streams), 150 photos/visit cap, 200-visit retention window, and per-IP rate limits on every AI/mutation endpoint.
- **React JSX auto-escaping:** The frontend rebuild in React 19 + TypeScript removes raw `innerHTML` templating entirely.
- **Zero-disk option:** Visits persist locally in `data/visits.db` by default; set `VISITS_DB=:memory:` (or `off`) to keep customer photos and transcripts strictly in memory.

### Known Limitations

- **Small evaluation set:** 4 self-constructed test visits. Reonic's supplied sample photos and transcripts come from different fictional visits, so **Load sample** with Reonic's data intentionally produces some cross-visit conflicts.
- **Reonic write API is a webhook stub:** Reonic's live write API wasn't available during the hackathon, so **Send to Reonic** operates in demo mode (returning the exact Reonic-keyed payload) until `REONIC_WEBHOOK_URL` is configured.
- **Single-node SQLite persistence:** Great for hackathon demos, local use, and single-server deployments (`data/visits.db`, WAL mode, 200 most recent visits), but multi-instance horizontal scaling in Reonic's cloud would swap `copilot/store.py` for PostgreSQL + S3/object storage.
- **Implied photo-slot hiding is heuristic:** Explicit Reonic `conditionalAction` rules are executed faithfully; implied hiding of a photo slot when a segment's *"Is there a …?"* is answered *"No"* relies on matching English/German phrasing.
- **Domain risk rules match EN & DE wording:** Rules locate items by English/German question wording so they work across both Reonic's UUID-keyed checklists and our sample schema; checklists in other languages or heavily renamed wording need alias entries in `compute_flags()`.
- **Voice languages:** Gradium natively supports English, Spanish, German, French, and Portuguese. Additional languages (e.g., Polish or Turkish) would require an additional STT/TTS provider.
- **Free text & signatures:** Multiple free-text observations are joined (`; `) rather than LLM-synthesized; signatures are always captured manually by the homeowner on the signature pad (never inferred from AI).

---

## 11. Project Layout & Credits

```text
reonic-site-copilot/
├── main.py                      FastAPI app: 27 REST endpoints, /ws/call (gradbot), live tools, Gemini relay
├── copilot/
│   ├── engine.py                Multi-stage pipeline: vision, OCR/box_2d, transcript extract, grounding,
│   │                            fusion, domain flags, readiness gate, follow-up generator, call script, export
│   ├── schema.py                Reonic checklist.types.ts adapter, conditionalAction, option matching
│   ├── gemini.py                Async google-genai wrapper (JSON schemas, retries, safe image prep)
│   ├── guard.py                 ASGI security middleware (size caps, rate limits, remote password guard)
│   └── store.py                 SQLite WAL persistence for visits, photo BLOBs, and signature PNGs
├── frontend/                    React 19 + TypeScript + Vite 6 + Tailwind v4 + official shadcn/ui SPA
│   ├── src/App.tsx              Live call controller, WebSocket reconnect, echo gate, keyboard shortcuts
│   ├── src/components/          CameraStage, VoiceDock, ChecklistRail, ChecklistStep, ReportDialog,
│   │                            PhotosDialog, LightboxDialog, SignatureDialog, CommandPalette, etc.
│   ├── src/components/ui/       30 official shadcn/ui (Radix) primitives
│   └── src/lib/                 api.ts, audio.ts (Opus patch + echo gate), camera.ts (sharpness/luma), i18n.ts
├── static/                      Compiled production frontend served directly by FastAPI
├── docs/
│   └── INTEGRATION.md           Complete REST/WebSocket API reference & Reonic production integration spec
├── SECURITY.md                  Aikido security scan results (0 open issues) & security model
├── cases/                       4 complete self-built test visits (transcript, photo list, expected.json)
├── data/
│   └── schema.sample.json       Built-in PV + Battery + Heat Pump fallback checklist
├── eval.py                      Accuracy evaluation harness for cases/
├── scripts/sim_call.py          Text-mode live call rehearsal (real LLM & tools, no audio required)
├── tests/                       81 automated tests (78 offline pytest + 3 Playwright Chromium E2E suites)
├── .conductor/settings.toml     Conductor.app workspace configuration
├── .env.example                 Complete environment variable template
└── pyproject.toml               Python 3.12+ dependencies & pytest configuration
```

### Credits

- The live voice-agent + browser camera-frame tool loop is adapted from **[gradbot](https://github.com/gradium-ai/gradbot)**'s `demos/lego_voice_assist` (MIT/Apache-2.0).
- Everything checklist-specific — Reonic `checklist.types.ts` schema adapter, quote grounding, multi-source conflict fusion, EN/DE domain risk rules, OCR/bounding-box pipeline, offer-readiness gate, homeowner follow-up generator, SQLite WAL persistence, security guard, React/shadcn camera-first KYC frontend, test visits, and evaluation/E2E suites — was built at **Big Berlin Hack 2026**.
