# Site Visit Copilot

**Big Berlin Hack 2026 · Reonic track: "Site Visit Copilot: from photos to a filled-out checklist"**

An installer walks through a customer's home on a **live voice call with their phone camera**.
The copilot knows the Reonic checklist, tells them what is still missing, checks every shot
with Gemini vision ("too dark, open the cover"), saves good frames as photo evidence, records
what the homeowner says **with the exact quote**, and flags risks before anyone leaves the house:
asbestos roof, old meter cabinet, main fuse, no hot-water tank.

It also does the batch job Reonic asked for: **unsorted photos + transcript in → filled checklist
out**, with evidence for every answer and flags for anything missing, conflicting or easy to miss.

```
 phone/laptop camera ──frames──▶ Gemini vision (quality · slot · observations · risks)
 microphone ──▶ Gradium STT ─▶ Gemini (OpenAI-compatible) ─▶ Gradium TTS ──▶ speaker
                                  │ tools: get_open_items · focus_item · check_camera
                                  │        record_answer · lookup (Tavily) · summary
                                  ▼
               grounding + fusion engine (deterministic, tested)
                                  ▼
       checklist: value · status · evidence · confidence · note   +   flags
```

## Why it's not "one giant prompt"

| Step | What happens | Model? |
|---|---|---|
| 1. Photo analysis | One Gemini vision call per photo: quality issues, which image slot it fits, observations for answerable items, risks | Gemini |
| 2. Conversation extraction | Answers with **segment number + verbatim quote** | Gemini |
| 3. Grounding | Every quote must really appear in the transcript (fuzzy match tolerant to STT noise), or the answer is **dropped**. Every value is snapped onto the item's allowed options, or dropped | code |
| 4. Fusion | Per item: photo + conversation candidates → `filled` / `missing` / `conflict` / `needs human`. Disagreement → `conflict` with a note citing photo and segment. A clear photo usually wins | code |
| 5. Flags | Reonic's rules of thumb as code (asbestos, old meter cabinet, free meter space, main fuse + wallbox, hot-water tank, noise distance, access) + model-reported risks + gaps and retakes | code + Gemini |
| 6. Corrections | User edits are overrides; the checklist re-fuses instantly (no model call), conflicts and flags update | code |
| 7. Conditional visibility | Blocks/segments/items with `visible_if` (e.g. heat-pump block only if the customer wants one) | code |

Output follows Reonic's suggested format (`GET /api/visits/{id}/export`):
`items.{id} = {value, status, evidence:[{type:"photo",file} | {type:"transcript",segment,quote}], confidence, note}` and `flags:[{level,text}]`.

## Partner technologies

| Partner | Used for |
|---|---|
| **Gradium** | Real-time voice (STT + TTS, turn-taking, barge-in) via [gradbot](https://github.com/gradium-ai/gradbot) |
| **Google Gemini** | Photo + live-frame vision, transcript extraction, and the voice agent's brain (OpenAI-compatible endpoint) |
| **Tavily** | `lookup` tool on the call (type-plate model, heat-pump noise level, regulations) |
| **Aikido** | Security scan of this repo |

## Run it

Needs Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
cp .env.example .env        # add GEMINI_API_KEY, GRADIUM_API_KEY, (TAVILY_API_KEY)
uv sync
uv run uvicorn main:app --reload --port 8420
# open http://localhost:8420   (localhost = secure context, so camera + mic work)
```

- **Batch:** "New visit" → drop photos + paste the transcript → *Analyze visit*.
- **Live:** *Start camera* → *Start call*. Keep *Auto-check camera* on: every ~3.5 s a frame is
  checked silently and shots that fill a missing photo slot are saved automatically; the agent
  reports them when you pause.
- **Phone camera:** serve over HTTPS (e.g. `cloudflared tunnel --url http://localhost:8420`) and open the URL on the phone.
- **Reonic's checklist:** set `CHECKLIST_SCHEMA=path/to/checklist/schema.json`. The adapter in
  `copilot/schema.py` maps Block → Segment → Item and the Radio/Checkbox/Freetext/Image/Signature types.
  Until then `data/schema.sample.json` (built from Reonic's CONTEXT.md) is used.
- **Sample visit:** put photos + a `.txt` transcript in `data/sample_visit/` and click *Load sample*.

## Tests and evaluation

```bash
uv run --group dev pytest -q        # offline pipeline tests (fake Gemini backend)
uv run python eval.py cases/         # accuracy on test cases with known answers
```

The tests cover grounding (an invented quote is dropped), photo-vs-conversation conflicts,
unusable photos → retake, rule flags (asbestos, old meter cabinet), corrections, conditional
visibility, the export format and the schema adapter.

## Project layout

```
main.py                 FastAPI app: REST API, live call (gradbot websocket), camera frames, tools
copilot/engine.py       pipeline: photo analysis, transcript extraction, grounding, fusion, flags
copilot/schema.py       checklist loader / normalizer / visibility
copilot/gemini.py       Gemini wrapper (JSON output, retries, image downscaling)
static/index.html       single-page UI (camera, call, live checklist, evidence, corrections)
data/schema.sample.json sample PV + battery + heat-pump checklist
eval.py                 accuracy harness
tests/                  offline tests
```

## Credits

The live voice loop is adapted from gradbot's `demos/lego_voice_assist` (MIT/Apache-2.0):
the pattern of a voice agent that calls tools, which pull a fresh camera frame from the browser
and run a vision model, then hand back a sentence to speak. Everything checklist-specific
(schema, grounding, fusion, flags, UI) was written at the hackathon.
