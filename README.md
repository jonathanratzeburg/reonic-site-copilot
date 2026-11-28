# Site Visit Copilot

**Big Berlin Hack 2026 · Reonic track: "Site Visit Copilot: from photos to a filled-out checklist"**

The installer's consultant or technician stands in the customer's home, on a **live call with our
voice agent and the phone camera on**. The agent walks them through **Reonic's own checklist**, one
question at a time, in **English, Spanish, German, French or Portuguese**:

- asks each question and follows up when an answer is vague or doesn't fit the options;
- looks through the camera, says when a shot is too dark or the cover is closed, and files good
  shots into the right photo slot;
- when something can't be done, asks **why** and records the reason;
- before they leave, names what's still missing and insists once on what the offer can't be planned
  without (meter cabinet, roof photos…);
- flags what the planner must know: old meter cabinet, asbestos roof, listed building, no hot-water tank…

Every answer keeps its **evidence** (the exact words, with an English translation, or the photo) and
is stored under **Reonic's own question id**, so it can be written straight back to Reonic.

The batch job Reonic asked for works too: **unsorted photos + transcript in → filled checklist out**,
with evidence and flags.

```
 phone camera ──frames──▶ Gemini vision: quality · which photo slot · what it shows · risks
 microphone ──▶ Gradium STT ─▶ Gemini (voice agent) ─▶ Gradium TTS ──▶ speaker   (English / Spanish)
                                  │ tools: get_next_item · focus_item · check_camera · record_answer
                                  │        mark_not_possible · finish_check · lookup (Tavily)
                                  ▼
               grounding + fusion engine (deterministic, tested)
                                  ▼
   Reonic checklist: value · status · evidence · confidence · note, keyed by Reonic item/part ids
                                  ▼
             report for the planner  ·  export JSON  ·  "Send to Reonic"
```

## The 5-minute demo

1. **A visit happens.** Either *Start call* (camera + voice, full screen) or *Load sample*, which
   runs Reonic's example transcript and photos through the pipeline.
2. **The checklist fills itself.** On the call, the question card shows "Question 7 of 32", the
   conversation runs as bubbles, and every saved answer appears as a ✓ line. In batch, answers come
   with the quote or photo they're based on, and photos land in their slots.
3. **Gaps and conflicts.** Missing photos, unanswered questions, photo vs. conversation
   disagreements and Reonic's rules of thumb show as flags. Correct any field, or add a photo, and the
   checklist and flags update instantly.
4. **The report.** When the call ends, a report opens: summary, warnings for the planner, every
   answer with its code and evidence, and *Send to Reonic*.

## Why it's not "one giant prompt"

| Step | What happens | Model? |
|---|---|---|
| 1. Photo analysis | One Gemini vision call per photo: quality issues, which photo slot it fits, observations, risks | Gemini |
| 2. Conversation extraction | Answers with **segment number + verbatim quote** (and an English translation if not English) | Gemini |
| 3. Grounding | Every quote must really appear in the transcript (fuzzy, tolerant to STT noise), or the answer is **dropped**. Every value is snapped onto the question's allowed options, or dropped | code |
| 4. Fusion | Per question: photo + conversation candidates → `filled` / `missing` / `conflict` / `needs human` / `not possible`. Disagreement → `conflict` with a note citing the photo and segment | code |
| 5. Flags | Reonic's rules of thumb as code (meter cabinet, asbestos, listed building, ownership, scaffolding, hot-water tank, noise distance, existing systems…), found by the questions' wording, plus the worst model-reported risk per photo, deduplicated against the rules | code + Gemini |
| 6. Corrections | User edits are overrides; the checklist re-fuses instantly (no model call) | code |
| 7. The live call | A fixed script: the next open question in checklist order; follow-ups on vague answers; a reason for anything not possible; a final check that insists once on the questions Reonic marks *required* | Gemini + code |

## Reonic's checklist, and writing answers back

The app loads Reonic's `checklist.example.en.json` (format: `checklist.types.ts`). The adapter in
`copilot/schema.py`:

- keeps every **item id** as the question's code (shown as `#6c27d96c` on each question; tap to copy);
- turns Radio/Checkbox **parts** into options and remembers each option's **part id**;
- splits Image items into one photo slot per part ("Roof surfaces to cover", "Roof surfaces not to cover");
- converts `conditionalAction` (`partFilled`) into visibility rules, and keeps `required`;
- treats display-only items (Title, Description, PlannedLayout, Datasheets…) as non-questions.

**Project scope:** the project, not the call, decides which blocks apply (chips above the checklist).
PV and Heat pump are on; the grid operator registration blocks (date of birth, power of attorney…) are
office paperwork and off by default. Nobody is asked "which products do you want".

**Export** (`GET /api/visits/{id}/export`) follows Reonic's suggested format, keyed by their ids:

```json
{
  "checklist": "h360Offer",
  "items": {
    "6c27d96c-a094-4a04-a792-66b929c22029": {
      "type": "radio", "title": "Desired system size in kWp",
      "value": "10-15 kWp", "partIds": ["9004bed8-4ef4-4be8-923c-41f18601075c"],
      "status": "filled", "confidence": 1.0,
      "evidence": [{"type": "transcript", "segment": 225,
                    "quote": "I don't need the whole roof covered. Ten, eleven is plenty for us."}]
    },
    "1aa2942f-cf3c-…": {"type": "image", "title": "Photos of the roof surfaces",
                        "parts": {"<partId>": {"value": ["IMG_3.jpg"], "status": "filled", "…": "…"}}}
  },
  "flags": [{"level": "high", "text": "Meter cabinet replacement needed: include it in the offer…"}]
}
```

**Send to Reonic** (`POST /api/visits/{id}/push`) posts that payload to `REONIC_WEBHOOK_URL`. Without
it set, it runs in demo mode and returns the payload it would send.

## Languages

The language picker (English, Español, Deutsch, Français, Português) sets the agent's voice and speech
recognition (a native Gradium voice per language) and translates the screen, the checklist labels and the
warnings. If the installer starts speaking another of those languages, the agent switches mid-call.
Stored values stay in English, the way Reonic's checklist defines its options; each answer keeps the
installer's exact words **plus an English translation**, so the evidence stays checkable.

Voice calls go through a small relay in `main.py` (`/api/gemini-openai`) that fixes Gemini 3.x streaming
tool calls for gradbot (missing `index`, `thought_signature`). It only accepts the app's own per-process
token, so it can't be used from outside to spend the Gemini account (see SECURITY.md).

## Partner technologies

| Partner | Used for |
|---|---|
| **Gradium** | Real-time voice (STT + TTS, turn-taking, barge-in) via [gradbot](https://github.com/gradium-ai/gradbot) |
| **Google Gemini** | Photo and live-frame vision, transcript extraction, translations, and the voice agent's brain (OpenAI-compatible endpoint) |
| **Tavily** | `lookup` tool on the call (type-plate model, heat-pump noise level, regulations) |
| **Aikido** | Security scan of this repo (dependencies, secrets, code, AI code analysis): 9 findings in 8 groups, all fixed with regression tests. See [SECURITY.md](SECURITY.md) |

## Run it

Needs Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
cp .env.example .env        # add GEMINI_API_KEY, GRADIUM_API_KEY, (TAVILY_API_KEY)
uv sync
uv run uvicorn main:app --reload --port 8420
# open http://localhost:8420   (localhost = secure context, so camera + mic work)
```

- **Reonic's data:** unpack Reonic's `data_reonic_big_hack.zip` into `data/reonic-challenge/`
  (so the checklist is at `data/reonic-challenge/data_reonic_big_hack/checklist.example.en.json`) and
  unzip the images into `…/data_reonic_big_hack/images/`. It is **not in this repo**: Reonic's data is
  for the hackathon only. Without it the app falls back to `data/schema.sample.json`; any other
  checklist works via `CHECKLIST_SCHEMA=path/to/checklist.json`.
- **Live call:** *Start call* (it turns the camera on). Keep *Auto-check camera* on: every ~3.5 s a
  frame is checked silently and shots that fill a missing photo slot are saved.
- **On a phone:** the camera needs HTTPS, e.g. `cloudflared tunnel --url http://localhost:8420`, then
  open the printed URL on the phone. Set `COPILOT_PASSWORD=<any password>` in `.env` first: the app
  refuses access from outside this computer without one, and the phone asks for it once.
- **Batch:** *New visit* → drop photos + paste or attach a transcript (`.txt` or Reonic's `.json`) →
  *Analyze visit*. *Load sample* uses `data/sample_visit/` if present, else Reonic's transcript-1 and
  the first 10 photos.

## How we know it works

Four test visits in `cases/`, built the way Reonic suggests: we picked Reonic's photos for each visit,
labelled them by looking at them, wrote the conversation, and decided the right checklist answers
**before** running the pipeline (`expected.json`, by question name). Each visit hides traps:

| Visit | What it tests |
|---|---|
| `01-old-cabinet-hot-water-conflict` | Homeowner says the meter cabinet is fine, the photo shows screw fuses and a Ferraris meter → **conflict, photo wins**. "Heater under the sink" vs. a boiler with a storage tank → **conflict**. A timeline corrected mid-sentence. A blurry photo with a finger. Missing nameplate and wall-penetration photos. |
| `02-asbestos-tenant-combi-boiler` | Corrugated fibre cement roof → **asbestos**. Tenant → **owner's consent**. Competing offer, no room for scaffolding, combi boiler with **no hot water tank**, heat pump **3–4 m from the neighbours**. |
| `03-listed-house-solar-thermal` | Half-timbered **listed** house, beaver tail tiles, an existing **solar thermal** system (said and photographed: agreement, not conflict), oil boiler, a photo too dark to use. |
| `04-vague-homeowner-dont-guess` | The hard one: the homeowners are unsure about size, timeline and listed status. The right answer is to **leave them open**, still trust the meter cabinet photo, and ask for a retake of the only (blurry) house photo. |

Result of the last run (`uv run python eval.py cases/`, Gemini 3.8 Flash):

| | Values | Statuses | Required flags | Quotes in the transcript |
|---|---|---|---|---|
| 4 visits | 46/46 | 55/55 | 12/12 | 43/43 |

Read these numbers with care:
- **Four visits we wrote ourselves** is a smoke test, not a benchmark. The transcripts state most facts
  clearly; visit 04 is the only deliberately vague one.
- **The cases changed the pipeline.** Earlier runs failed on visit 04 (a small under-sink water heater
  read as a storage tank) and showed duplicate flags and photo requests for things that don't exist.
  We fixed those with general rules (how to tell a storage tank from an instantaneous heater, one flag per
  topic, no photos of a system answered "No"), so these four are no longer blind tests.
- **Quotes are always grounded** by design: an answer whose quote isn't in the transcript is dropped
  before it reaches the checklist.
- **Model output varies run to run**; the extra risk flags differ between runs, the scored answers didn't.

## Tests and evaluation

```bash
uv run --group dev pytest -q                 # 26 offline tests (fake Gemini backend, no API calls)
uv run python eval.py cases/ -v              # the four test visits above (real Gemini; -v prints the flags)
uv run python scripts/sim_call.py --lang es  # rehearse a Spanish call in text mode (real LLM, no audio)
```

`eval.py` needs Reonic's photos unpacked (see *Run it*): the cases list them by file name in
`photos.txt` instead of copying them into this repo.

- **Pipeline tests:** grounding (an invented quote is dropped), photo vs. conversation conflicts,
  unusable photos → retake, rule flags, corrections, conditional visibility, the export format.
- **Guided call tests:** checklist order and "later" items, rejected answers → follow-up, "not
  possible" needs a reason in the speaker's own words, the final check, the Spanish voice.
- **Reonic checklist tests** (skip when the data isn't unpacked): ids, options with part ids, photo
  slots, project scope, export keyed by Reonic ids, flags by wording, Reonic's JSON transcripts.
- **Call rehearsal:** `sim_call.py` drives the real prompt and tools with a scripted installer
  (vague answers, a refused photo, "I'm done" too early) and prints the conversation and the checklist.

## Known limitations

- **Small test set:** four self-made visits (see *How we know it works*). Reonic's own photos and
  transcripts are not from the same visit, so *Load sample* shows some conflicts a real visit wouldn't.
- **Implied conditions are a heuristic:** a photo slot is dropped when its segment's "Is there a …?" is
  answered "No" and the slot names the same thing. Reonic's real conditions (`conditionalAction`) are
  used as-is.
- **Send to Reonic** is a demo unless `REONIC_WEBHOOK_URL` is set; Reonic's API for writing checklist
  answers wasn't available, so the payload follows their suggested output format plus part ids.
- **Local SQLite storage:** visits, photos and customer signatures persist across server restarts in
  `data/visits.db` (the most recent 200 are kept; no multi-user cloud sync yet). On your own computer
  there is no login; from outside (tunnel, other machine) the app needs `COPILOT_PASSWORD`. Uploads are
  size- and rate-limited either way (see [SECURITY.md](SECURITY.md)).
- **Languages:** the voice stack (Gradium) speaks English, French, German, Spanish and Portuguese, and
  the app offers all five. Polish or Russian would need another speech provider.
- **Rules by wording:** domain flags match English and German checklist wording, so a checklist in
  another language or with very different wording needs the rule aliases adjusted.
- **Free text** from several sources is joined, not merged.
- **Signatures** are always captured manually by the homeowner on the signature pad.

## Project layout

```
main.py                 FastAPI app: REST API, live call (gradbot websocket), camera frames, call tools, push
copilot/engine.py       pipeline: photo analysis, transcript extraction, grounding, fusion, flags, call script, export
copilot/schema.py       checklist loader: Reonic's format → questions, options with part ids, photo slots, visibility
copilot/gemini.py       Gemini wrapper (JSON output, retries, image downscaling and size limits)
copilot/guard.py        request guard: size and rate limits; remote access only with COPILOT_PASSWORD
SECURITY.md             Aikido scan results and how each finding was fixed
static/index.html       single-page UI (shadcn/ui style, 5 languages): full-screen call, checklist, report
static/styles.css       design system
scripts/sim_call.py     text-mode call rehearsal
data/schema.sample.json our sample PV + heat-pump checklist (used without Reonic's data)
eval.py                 accuracy harness for cases/
cases/                  four test visits: transcript, photo list, expected answers
tests/                  offline tests
```

## Credits

The live voice loop is adapted from gradbot's `demos/lego_voice_assist` (MIT/Apache-2.0):
the pattern of a voice agent that calls tools, which pull a fresh camera frame from the browser
and run a vision model, then hand back a sentence to speak. Everything checklist-specific
(schema adapter, grounding, fusion, flags, call script, UI, report) was written at the hackathon.
