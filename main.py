"""Site Visit Copilot: FastAPI app.

- Batch: upload site photos + transcript  ->  filled checklist with evidence + flags.
- Live:  a real-time voice call (Gradium STT/TTS via gradbot, Gemini as the brain)
         with the phone/laptop camera. The agent walks the installer through the
         open checklist items, checks every shot with Gemini vision, saves good
         frames as photo evidence, records the homeowner's answers with quotes,
         and looks things up with Tavily.

Run:  uv run uvicorn main:app --reload --port 8420
"""

from __future__ import annotations

import asyncio
import base64
import dataclasses
import json
import logging
import os
import pathlib
import secrets
import time

import dotenv
import fastapi
import httpx
from fastapi import File, Form, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

dotenv.load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
log = logging.getLogger("copilot")

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or ""
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY", "")
GRADIUM_VOICE_ID = os.getenv("GRADIUM_VOICE_ID", "KUpE0JVhjiIzp1Fk")
GRADIUM_VOICE_ID_ES = os.getenv("GRADIUM_VOICE_ID_ES", "k2B3TJiffePxjeBn")  # "María", Colombian Spanish
GRADBOT_FLUSH_S = float(os.getenv("GRADBOT_FLUSH_S", "0.3"))
SILENCE_REENGAGE_S = float(os.getenv("SILENCE_REENGAGE_S", "7"))

# gradbot reads LLM_* from the environment: default the voice brain to Gemini's
# OpenAI-compatible endpoint so one key powers vision AND conversation.
if GEMINI_API_KEY:
    os.environ.setdefault("LLM_API_KEY", GEMINI_API_KEY)
    os.environ.setdefault("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
os.environ.setdefault("LLM_MODEL", os.getenv("GEMINI_MODEL", "gemini-3.8-flash"))
LLM_EXTRA_CONFIG = os.getenv("LLM_EXTRA_CONFIG", "")

import gradbot  # noqa: E402  (env mapping above must run first)

from copilot import engine, gemini, guard  # noqa: E402
from copilot import schema as schema_mod  # noqa: E402

gradbot.init_logging()
GRADBOT_CFG = gradbot.config.from_env()

# Languages the agent can SPEAK on a call. The app, the checklist and every stored
# value stay in English; quotes keep the speaker's own words plus a translation.
CALL_LANGUAGES = {
    "en": {"name": "English", "lang": gradbot.Lang.En, "voice": GRADIUM_VOICE_ID},
    "es": {"name": "Spanish", "lang": gradbot.Lang.Es, "voice": GRADIUM_VOICE_ID_ES},
}

ROOT = pathlib.Path(__file__).parent
SAMPLE_VISIT = ROOT / "data" / "sample_visit"
app = fastapi.FastAPI(title="Site Visit Copilot")
app.add_middleware(guard.Guard)  # size limits, rate limits, optional COPILOT_PASSWORD (see SECURITY.md)
VISITS: dict[str, engine.Visit] = {}
MAX_VISITS = int(os.getenv("MAX_VISITS", "200"))  # visits live in memory: keep the most recent ones
SCHEMA = schema_mod.load()


@app.middleware("http")
async def _no_stale_page(request: fastapi.Request, call_next):
    """Phones cache the page hard; make them re-check it so a reload always gets the latest UI."""
    resp = await call_next(request)
    if request.url.path in ("/", "/index.html"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp


def _visit(visit_id: str) -> engine.Visit:
    v = VISITS.get(visit_id)
    if v is None:
        raise fastapi.HTTPException(404, "Unknown visit")
    return v


def _new_visit() -> engine.Visit:
    v = engine.Visit(schema=SCHEMA)
    v.blocks_off = engine.default_blocks_off(SCHEMA)  # the project decides which blocks apply
    in_call = {live.visit.id for live in LIVE.values()}
    for old in [k for k in VISITS if k not in in_call][: max(0, len(VISITS) - MAX_VISITS + 1)]:
        VISITS.pop(old, None)  # oldest first; never a visit that is on a live call
    VISITS[v.id] = v
    engine.fuse(v)
    return v


def _state(v: engine.Visit) -> dict:
    return {
        "id": v.id, "version": v.version, "progress": v.progress,
        "result": v.result, "counts": engine.status_counts(v),
        "photos": [{"name": n, "source": p["source"],
                    "caption": (p.get("analysis") or {}).get("caption", ""),
                    "quality": (p.get("analysis") or {}).get("quality")}
                   for n, p in v.photos.items()],
        "segments": v.segments[-400:],
        "events": v.events[-60:],
        "blocks_off": sorted(v.blocks_off),
        "codes": {i.id: {"code": i.code, "part": i.part} for i in v.items if i.id in v.result["items"]},
    }


# ── REST: schema + visits ─────────────────────────────────────────────────

@app.get("/api/schema")
async def get_schema():
    return SCHEMA


@app.get("/api/health")
async def health():
    return {"gemini": bool(GEMINI_API_KEY), "gradium": bool(os.getenv("GRADIUM_API_KEY")),
            "tavily": bool(TAVILY_API_KEY), "llm_model": os.getenv("LLM_MODEL"),
            "vision_model": gemini.MODEL, "schema": SCHEMA.get("id")}


@app.post("/api/visits")
async def create_visit(photos: list[UploadFile] = File(default=[]), transcript: str = Form(default=""),
                       transcript_file: UploadFile | None = File(default=None)):
    v = _new_visit()
    for f in photos:
        data = await f.read()
        if data:
            try:
                engine.add_photo(v, f.filename or "photo.jpg", data)
            except Exception as exc:
                v.log(f"{f.filename}: not an image ({exc})", "error")
    text = transcript
    if transcript_file is not None:
        text = (text + "\n" if text else "") + (await transcript_file.read()).decode("utf-8", "ignore")
    v.segments = engine.parse_transcript(text)
    v.log(f"Visit created: {len(v.photos)} photos, {len(v.segments)} transcript segments")
    if v.photos or v.segments:
        asyncio.create_task(engine.run_batch(v))
    return _state(v)


@app.post("/api/visits/empty")
async def empty_visit():
    return _state(_new_visit())


@app.post("/api/visits/sample")
async def sample_visit():
    """Load data/sample_visit/ (your own photos + transcript), else Reonic's challenge data:
    transcript-1 and the first photos (they aren't from the same visit, so expect conflicts)."""
    v = _new_visit()
    reonic = ROOT / "data" / "reonic-challenge" / "data_reonic_big_hack"
    if SAMPLE_VISIT.exists():
        files = sorted(SAMPLE_VISIT.iterdir())
    elif reonic.exists():
        files = [reonic / "transcript-1.json"] + sorted((reonic / "images").iterdir())[:10]
    else:
        files = []
    if files:
        for p in files:
            if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
                engine.add_photo(v, p.name, p.read_bytes())
            elif p.suffix.lower() in (".txt", ".md", ".json"):
                v.segments += engine.parse_transcript(p.read_text(), start=len(v.segments))
    v.log(f"Sample visit: {len(v.photos)} photos, {len(v.segments)} segments")
    if v.photos or v.segments:
        asyncio.create_task(engine.run_batch(v))
    return _state(v)


@app.get("/api/visits/{visit_id}")
async def get_visit(visit_id: str, since: int = -1):
    v = _visit(visit_id)
    if since == v.version:
        return {"id": v.id, "version": v.version, "unchanged": True, "progress": v.progress}
    return _state(v)


@app.get("/api/visits/{visit_id}/photos/{name}")
async def get_photo(visit_id: str, name: str):
    v = _visit(visit_id)
    p = v.photos.get(name)
    if p is None:
        raise fastapi.HTTPException(404, "Unknown photo")
    return Response(p["bytes"], media_type="image/jpeg")


@app.post("/api/visits/{visit_id}/photos")
async def add_photos(visit_id: str, photos: list[UploadFile] = File(...)):
    v = _visit(visit_id)
    names, rejected = [], []
    for f in photos:
        try:
            names.append(engine.add_photo(v, f.filename or "photo.jpg", await f.read()))
        except Exception as exc:  # not an image, too big, too many pixels, visit full
            rejected.append(f.filename)
            v.log(f"{f.filename}: rejected ({exc})", "error")
    if not names:
        raise fastapi.HTTPException(400, f"No photo added: {', '.join(map(str, rejected))}")

    async def run():
        await asyncio.gather(*(engine.analyze_photo(v, n) for n in names))
        engine.fuse(v)
        v.log(f"Added {len(names)} photo(s), checklist updated")
    asyncio.create_task(run())
    return {"added": names, "rejected": rejected}


class Correction(BaseModel):
    value: object = None
    note: str | None = None


@app.post("/api/visits/{visit_id}/items/{item_id}")
async def correct_item(visit_id: str, item_id: str, body: Correction):
    v = _visit(visit_id)
    try:
        engine.correct(v, item_id, body.value, body.note or "Corrected by user")
    except (KeyError, ValueError) as exc:
        raise fastapi.HTTPException(400, str(exc))
    return _state(v)


class Scope(BaseModel):
    block_id: str
    on: bool


@app.post("/api/visits/{visit_id}/scope")
async def set_scope(visit_id: str, body: Scope):
    """Which checklist blocks this project needs (PV, heat pump, grid registration…)."""
    v = _visit(visit_id)
    if body.block_id not in {b["id"] for b in v.schema["blocks"]}:
        raise fastapi.HTTPException(400, "Unknown block")
    (v.blocks_off.discard if body.on else v.blocks_off.add)(body.block_id)
    engine.fuse(v)
    return _state(v)


@app.get("/api/visits/{visit_id}/export")
async def export_visit(visit_id: str):
    v = _visit(visit_id)
    return JSONResponse(engine.export(v), headers={
        "Content-Disposition": f'attachment; filename="checklist-{v.id}.json"'})


REONIC_WEBHOOK_URL = os.getenv("REONIC_WEBHOOK_URL", "")


@app.post("/api/visits/{visit_id}/push")
async def push_to_reonic(visit_id: str):
    """Send the answers, keyed by Reonic's own item/part ids, to Reonic. Without a
    REONIC_WEBHOOK_URL this returns the payload it would send (demo mode)."""
    v = _visit(visit_id)
    payload = {"visitId": v.id, **engine.export(v)}
    n = sum(1 for r in v.result["items"].values() if r["status"] in ("filled", "not possible"))
    if not REONIC_WEBHOOK_URL:
        return {"sent": False, "answers": n, "target": None, "payload": payload}
    async with httpx.AsyncClient(timeout=20) as client:
        r = await client.post(REONIC_WEBHOOK_URL, json=payload)
    v.log(f"Sent {n} answers to Reonic ({r.status_code})", "done" if r.is_success else "error")
    return {"sent": r.is_success, "status": r.status_code, "answers": n, "target": REONIC_WEBHOOK_URL}


# ── live call ─────────────────────────────────────────────────────────────

@dataclasses.dataclass
class Live:
    sid: str
    visit: engine.Visit
    websocket: fastapi.WebSocket | None = None
    focus: str | None = None
    frame: bytes | None = None
    frame_ts: float = 0.0
    frame_event: asyncio.Event = dataclasses.field(default_factory=asyncio.Event)
    findings: list = dataclasses.field(default_factory=list)  # camera watch results not yet spoken
    watching: bool = False
    watch_busy: bool = False
    user_turn: int | None = None
    frame_n: int = 0
    language: str = "en"


LIVE: dict[str, Live] = {}


async def _push(live: Live, payload: dict) -> None:
    if live.websocket is not None:
        try:
            await live.websocket.send_json(payload)
        except Exception:
            pass


class TranscriptTap:
    """Wraps the call websocket: everything gradbot sends to the browser passes
    through, and the homeowner's/installer's STT text is also appended to the
    visit as conversation segments (so voice answers get real quotes)."""

    def __init__(self, ws: fastapi.WebSocket, holder: dict):
        self._ws, self._holder = ws, holder

    def __getattr__(self, name):
        return getattr(self._ws, name)

    async def send_json(self, data, *a, **kw):
        live: Live | None = self._holder.get("live")
        if live and isinstance(data, dict) and data.get("type") == "user_text" and data.get("text"):
            segs = live.visit.segments
            if live.user_turn == data.get("turn_idx") and segs and segs[-1]["source"] == "live":
                segs[-1]["text"] = (segs[-1]["text"] + " " + data["text"]).strip()
            else:
                live.user_turn = data.get("turn_idx")
                segs.append({"idx": (segs[-1]["idx"] + 1) if segs else 0, "speaker": "On site",
                             "text": data["text"].strip(), "source": "live", "lang": live.language})
        return await self._ws.send_json(data, *a, **kw)


class FrameIn(BaseModel):
    image: str  # data URL / base64 JPEG
    watch: bool = False


@app.post("/api/frames/{sid}")
async def post_frame(sid: str, body: FrameIn):
    """Browser answer to {"type":"capture"}, or a periodic frame for the watch loop."""
    live = LIVE.get(sid)
    if live is None:
        raise fastapi.HTTPException(404, "No live call")
    raw = body.image.split(",", 1)[-1]
    if len(raw) * 3 // 4 > gemini.MAX_IMAGE_BYTES:
        raise fastapi.HTTPException(413, "Frame too large")
    try:
        live.frame = base64.b64decode(raw, validate=True)
    except ValueError:
        raise fastapi.HTTPException(400, "Frame is not base64 image data")
    live.frame_ts = time.monotonic()
    live.frame_event.set()
    if body.watch and live.watching and not live.watch_busy:
        asyncio.create_task(_watch(live))
    return {"ok": True}


async def _fresh_frame(live: Live) -> bytes | None:
    live.frame_event.clear()
    await _push(live, {"type": "capture"})
    try:
        await asyncio.wait_for(live.frame_event.wait(), timeout=5.0)
    except asyncio.TimeoutError:
        pass
    if live.frame and time.monotonic() - live.frame_ts < 10:
        return live.frame
    return None


def _item(visit: engine.Visit, item_id: str | None):
    return next((i for i in visit.items if i.id == item_id), None) if item_id else None


async def _analyze_frame(live: Live, frame: bytes, fast: bool) -> tuple[dict, str | None, list]:
    """Analyze a camera frame against the focused item. Keeps it as photo
    evidence if usable and it fits a slot; returns (analysis, saved_name, slots)."""
    v = live.visit
    live.frame_n += 1
    name = engine.add_photo(v, f"live_{live.frame_n:03d}.jpg", frame, source="live")
    focus = _item(v, live.focus)
    try:
        a = await engine.analyze_photo(v, name, focus=focus, fast=fast)
    except Exception:
        v.photos.pop(name, None)
        raise
    usable = (a.get("quality") or {}).get("usable", True)
    slots = [s for s in a.get("slots") or [] if float(s.get("fit") or 0) >= engine.SLOT_MIN_FIT]
    if not usable or (not slots and not a.get("observations")):
        v.photos.pop(name, None)
        return a, None, []
    engine.fuse(v)
    labels = [(_item(v, s["item_id"]).label if _item(v, s["item_id"]) else s["item_id"]) for s in slots]
    v.log(f"Live camera → {name}: {a.get('caption', '')}")
    return a, name, labels


async def _watch(live: Live) -> None:
    """Background loop step: silently check the latest frame; auto-capture
    shots that fill a still-missing photo slot."""
    live.watch_busy = True
    try:
        v = live.visit
        missing = {i for i, r in v.result["items"].items() if r["status"] in ("missing", "needs human")}
        frame = live.frame
        if not frame:
            return
        a, name, labels = await _analyze_frame(live, frame, fast=True)
        fits_missing = name and any(s.get("item_id") in missing for s in a.get("slots") or [])
        if name and not fits_missing and not a.get("observations"):
            v.photos.pop(name, None)  # nothing new: don't clutter the evidence
            engine.fuse(v)
            name = None
        await _push(live, {"type": "watch", "coach": a.get("coach", ""), "caption": a.get("caption", ""),
                           "captured": labels if name else [], "quality": a.get("quality")})
        if name:
            live.findings.append({"captured": labels, "caption": a.get("caption", ""),
                                  "risks": a.get("risks") or []})
    except Exception as exc:
        log.warning("watch failed: %s", exc)
    finally:
        live.watch_busy = False


async def _tavily(query: str) -> dict:
    if not TAVILY_API_KEY:
        return {"say": "Web lookup isn't configured."}
    async with httpx.AsyncClient(timeout=20) as client:
        r = await client.post("https://api.tavily.com/search", json={
            "api_key": TAVILY_API_KEY, "query": query, "max_results": 3,
            "include_answer": True, "search_depth": "basic"})
        r.raise_for_status()
        d = r.json()
    return {"answer": d.get("answer", ""),
            "sources": [{"title": x.get("title"), "url": x.get("url")} for x in d.get("results", [])[:3]]}


def _schema(props: dict, req=()) -> dict:
    return {"type": "object", "properties": props, "required": list(req)}


# Plain tool specs (name, description, JSON schema): gradbot gets them as ToolDefs,
# scripts/sim_call.py sends the same ones to the model in text mode.
TOOL_SPECS = [
    ("get_next_item",
     "Get the next open checklist item to ask about, in checklist order, with its options. It also returns new "
     "camera findings and high risks. Call it at the start, after every answer, and when you re-engage after a "
     "silence. To put an item off for later, pass after_item_id: you get the item after it, and the skipped one "
     "comes back at the end.",
     _schema({"after_item_id": {"type": "string", "description": "optional: item to skip for now"}})),
    ("focus_item",
     "Switch to a different checklist item than the one get_next_item gave you, e.g. when the installer says "
     "'let's do the heating first'. Also tells the camera what is being photographed.",
     _schema({"item_id": {"type": "string"}}, ["item_id"])),
    ("check_camera",
     "Look through the camera NOW and check the shot against the current item: is it usable, what does it show, "
     "what's wrong. Good shots are saved as photo evidence and fill the checklist. Call it for photo items after "
     "asking the installer to point the camera, and whenever they say 'check this', 'is this ok', 'got it?'.",
     _schema({"item_id": {"type": "string", "description": "optional: item being photographed"}})),
    ("record_answer",
     "Record an answer the installer or homeowner just SAID. value: for radio/checkbox the exact English option "
     "string(s) from the item (comma-separated for checkbox); for free text a short English summary. quote: their "
     "exact words, in the language they spoke (it is checked against the transcript). translation: English "
     "translation of the quote when it was not said in English. Only record clear answers; never record a guess.",
     _schema({"item_id": {"type": "string"},
              "value": {"type": "string"},
              "quote": {"type": "string", "description": "the speaker's exact words"},
              "translation": {"type": "string", "description": "English translation of the quote"}},
             ["item_id", "value", "quote"])),
    ("mark_not_possible",
     "The installer says an item can't be done or checked on site (no access, cover sealed, customer not home, "
     "no time...). First ask WHY, then call this with their reason. reason: short English explanation. quote: "
     "their exact words. translation: English translation of the quote. For several items with the same reason "
     "(\"the rest my colleague does tomorrow\"), pass them all at once in item_ids.",
     _schema({"item_id": {"type": "string"},
              "item_ids": {"type": "array", "items": {"type": "string"},
                           "description": "optional: several items with the same reason"},
              "reason": {"type": "string"},
              "quote": {"type": "string"},
              "translation": {"type": "string"}},
             ["reason", "quote"])),
    ("finish_check",
     "Call this when the installer wants to wrap up or says they are done. Returns every item still open, in "
     "order, plus the counts and top flags. Go through each open item before saying goodbye.",
     _schema({})),
    ("lookup",
     "Search the web for a fact needed on site, e.g. a heating unit's model on its type plate, a heat pump's "
     "noise level, a regulation. Keep the query short.",
     _schema({"query": {"type": "string"}}, ["query"])),
]


def _tool_defs() -> list:
    return [gradbot.ToolDef(name, desc, json.dumps(params)) for name, desc, params in TOOL_SPECS]


def _prompt(live: Live) -> str:
    v = live.visit
    c = engine.status_counts(v)
    lang = CALL_LANGUAGES.get(live.language, CALL_LANGUAGES["en"])["name"]
    return f"""\
You are the voice of a Site Visit Copilot on a live call with a solar / heat-pump installer who is
standing in a customer's home with their phone camera on. The homeowner may also be talking.
Your job: get every item of the site-visit checklist answered (or explained) before they leave the house.

Current checklist: {c['filled']} filled, {c['missing']} missing, {c['conflict']} conflicts, {c['needs human']} need a
human, {c['not possible']} marked not possible.

LANGUAGE
- Always speak {lang} to the installer, including item names and options (translate them naturally).
- Everything you store is English: item ids and option strings exactly as the tools give them, values and reasons
  in English. quote = the speaker's exact words in the language they spoke; translation = English translation.

THE SCRIPT: go through every item, one at a time
1. Call get_next_item. Ask about that ONE item with a short, natural question.
   Photo items: ask them to point the camera at it (cover open, good light), then call check_camera.
2. When they answer:
   - Clear and it fits: call record_answer. Confirm in a few words ("Got it: old cabinet.") and move on to the
     next item the tool returns.
   - Vague, unsure or not one of the options ("more or less", "I think so", "it's fine"): ask ONE follow-up that
     offers the options in plain words. Never record a guess.
   - They say it isn't done, can't be checked, or skip it: ask why ("Why couldn't you check it? What happened?"),
     then call mark_not_possible with their reason.
   - They want to do it later: call get_next_item with after_item_id and continue; it comes back at the end.
   - They mention something that answers a different item: record that too, then go back to the current item.
   - The tool says the answer was not recorded: tell them briefly and ask again, offering the options.
3. If they go quiet or seem lost, say what's next and why it matters, in one sentence.
4. When they want to finish ("that's it", "I'm done"), call finish_check and go through every open item it
   lists: ask the question, or ask what happened and mark it not possible. Say goodbye only when nothing is open.
   If they want to leave with items open, first name the open items marked "key" (the offer can't be planned
   without them) and ask for those once more, e.g. "Before you go: the meter cabinet photo takes 30 seconds."
   Only if they still can't, mark the rest not possible with the reason they gave.
- Warn right away about high risks the tools report (asbestos, old meter cabinet, main fuse, no hot-water tank).
- Use lookup only for facts you need (type-plate model, noise level, rules). Say the answer in one sentence.

HOW YOU TALK
- Hands-busy, on site: one or two short spoken sentences. No lists, no markdown, never say item ids.
- Before a tool call say a tiny acknowledgment ("Let me look.", "One sec."), then call it.
- Never invent what the camera sees or what the checklist contains; that only comes from tools.
"""


def _session_config(live: Live) -> gradbot.SessionConfig:
    lang = CALL_LANGUAGES.get(live.language, CALL_LANGUAGES["en"])
    return gradbot.SessionConfig(
        voice_id=lang["voice"],
        instructions=_prompt(live),
        language=lang["lang"],
        tools=_tool_defs(),
        assistant_speaks_first=True,
        silence_timeout_s=SILENCE_REENGAGE_S,
        flush_duration_s=GRADBOT_FLUSH_S,
        rewrite_rules=lang["lang"].rewrite_rules,
        llm_extra_config=LLM_EXTRA_CONFIG or None,
    )


async def _set_focus(live: Live, item_id: str | None) -> None:
    it = _item(live.visit, item_id)
    if it is None:
        return
    live.focus = it.id
    script = engine.script_items(live.visit)
    ids = [s.id for s, _ in script]
    done = sum(1 for _, r in script if r["status"] not in engine.OPEN_STATUSES)
    await _push(live, {"type": "focus", "item_id": it.id, "label": it.label, "kind": it.type,
                       "n": ids.index(it.id) + 1 if it.id in ids else None, "total": len(ids), "done": done})


async def _next(live: Live, after: str | None = None) -> dict | None:
    """Next open item in script order; the UI and camera follow it."""
    nxt = engine.next_item(live.visit, after)
    if nxt:
        await _set_focus(live, nxt["item_id"])
    return nxt


async def _on_tool(live: Live, handle) -> None:
    v, args = live.visit, handle.args or {}
    log.info("tool %s %s", handle.name, args)
    try:
        if handle.name == "get_next_item":
            nxt = await _next(live, args.get("after_item_id") or None)
            findings, live.findings = live.findings, []
            high = [f["text"] for f in v.result["flags"] if f["level"] == "high"][:3]
            await handle.send_json({"next": nxt, "all_done": nxt is None, "new_camera_findings": findings,
                                    "high_risks": high, "counts": engine.status_counts(v)})
        elif handle.name == "focus_item":
            it = _item(v, args.get("item_id"))
            if not it:
                await handle.send_json({"error": "unknown item_id", "next": engine.next_item(v)})
                return
            await _set_focus(live, it.id)
            r = v.result["items"].get(it.id, {})
            await handle.send_json({"focused": it.label, "type": it.type, "status": r.get("status"),
                                    "options": it.options, "hint": it.hint})
        elif handle.name == "check_camera":
            if args.get("item_id") and _item(v, args["item_id"]):
                await _set_focus(live, args["item_id"])
            frame = await _fresh_frame(live)
            if not frame:
                await handle.send_json({"say": "I can't see the camera. Turn it on and point it at the spot."})
                return
            a, name, labels = await _analyze_frame(live, frame, fast=False)
            q = a.get("quality") or {}
            coach = a.get("coach") or a.get("caption") or ""
            if name:
                say = f"Got it, saved for {', '.join(labels)}. {coach}" if labels else coach
            else:
                say = coach or ("That shot isn't usable: " + ", ".join(q.get("issues") or ["try again"]) + ".")
            risks = [r["text"] for r in a.get("risks") or [] if r.get("level") == "high"]
            await _push(live, {"type": "watch", "coach": coach, "caption": a.get("caption", ""),
                               "captured": labels if name else [], "quality": q})
            focus_done = live.focus and v.result["items"].get(live.focus, {}).get("status") not in engine.OPEN_STATUSES
            await handle.send_json({"say": say, "saved": bool(name), "high_risks": risks,
                                    "next": (await _next(live, live.focus)) if focus_done else None})
        elif handle.name == "record_answer":
            it = _item(v, args.get("item_id"))
            if not it:
                await handle.send_json({"error": "unknown item_id", "next": engine.next_item(v)})
                return
            raw = args.get("value")
            value = [s.strip() for s in str(raw).split(",")] if it.type == "checkbox" else raw
            skip = v.skips.pop(it.id, None)  # a real answer replaces "not possible"
            v.live_answers.append({"item_id": it.id, "value": value, "quote": args.get("quote", ""),
                                   "translation": args.get("translation", ""), "confidence": 0.8})
            res = engine.fuse(v)["items"].get(it.id, {})
            if not any(e.get("type") == "transcript" and e.get("quote") == args.get("quote")
                       for e in res.get("evidence", [])):
                v.live_answers.pop()
                if skip:
                    v.skips[it.id] = skip
                engine.fuse(v)
                await handle.send_json({"recorded": False,
                                        "reason": "quote not found in what was said, or value not an allowed option",
                                        "options": it.options,
                                        "ask": "Ask a short follow-up that offers the options."})
                return
            v.log(f'Voice answer: "{it.label}" → {engine._fmt(res.get("value"))} ({res.get("status")})')
            out = {"recorded": True, "status": res.get("status"), "value": res.get("value"),
                   "note": res.get("note", "")}
            if res.get("status") == "conflict":
                out["ask"] = "Tell them the photo disagrees and ask which is right."
            else:
                out["next"] = await _next(live, it.id)
            await handle.send_json(out)
        elif handle.name == "mark_not_possible":
            ids = [i for i in (args.get("item_ids") or []) if isinstance(i, str)] or [args.get("item_id")]
            items = [_item(v, i) for i in ids]
            unknown = [i for i, it in zip(ids, items) if it is None]
            if unknown:
                await handle.send_json({"error": f"unknown item_id: {', '.join(map(str, unknown))}",
                                        "next": engine.next_item(v)})
                return
            try:
                for it in items:
                    engine.mark_not_possible(v, it.id, str(args.get("reason", "")), str(args.get("quote", "")),
                                             str(args.get("translation", "")))
            except ValueError as exc:
                await handle.send_json({"recorded": False, "reason": str(exc),
                                        "ask": "Ask them why it isn't possible, then call again with their words."})
                return
            await handle.send_json({"recorded": True, "marked": [it.label for it in items],
                                    "next": await _next(live, items[-1].id)})
        elif handle.name == "finish_check":
            open_now = engine.remaining(v)
            if open_now:
                await _set_focus(live, open_now[0]["item_id"])
            await handle.send_json({"open_items": open_now, "all_done": not open_now,
                                    "counts": engine.status_counts(v),
                                    "flags": [f["text"] for f in v.result["flags"][:4]]})
        elif handle.name == "lookup":
            q = str(args.get("query", ""))[:200]
            r = await _tavily(q)
            v.log(f'Lookup "{q}": {r.get("answer", "")[:140]}')
            await handle.send_json(r)
        else:
            await handle.send_error(f"Unknown tool {handle.name}")
    except Exception as exc:
        log.exception("tool %s failed", handle.name)
        await handle.send_json({"say": "That check failed, let's try again in a moment.", "error": str(exc)[:200]})


@app.websocket("/ws/call")
async def ws_call(websocket: fastapi.WebSocket):
    holder: dict = {}
    tap = TranscriptTap(websocket, holder)

    def on_start(msg: dict) -> gradbot.SessionConfig:
        v = VISITS.get(str(msg.get("visit_id"))) or _new_visit()
        language = str(msg.get("language") or "en")
        language = language if language in CALL_LANGUAGES else "en"
        sid = str(msg.get("sid") or "")
        sid = sid if len(sid) >= 16 else secrets.token_urlsafe(16)  # frames are posted to /api/frames/{sid}
        live = Live(sid=sid, visit=v, websocket=tap,
                    watching=bool(msg.get("watch")), language=language)
        v.language = language
        LIVE[live.sid] = live
        holder["live"] = live
        v.log(f"Live call started ({CALL_LANGUAGES[language]['name']})")
        return _session_config(live)

    def on_config(msg: dict) -> gradbot.SessionConfig:
        live = holder["live"]
        if "watch" in msg:
            live.watching = bool(msg["watch"])
        return _session_config(live)

    async def on_tool_call(handle, _input, _ws):
        live = holder.get("live")
        if live is None:
            await handle.send_error("not started")
            return
        await _on_tool(live, handle)

    try:
        await gradbot.websocket.handle_session(tap, config=GRADBOT_CFG, on_start=on_start,
                                               on_config=on_config, on_tool_call=on_tool_call)
    finally:
        live = holder.get("live")
        if live:
            live.visit.log("Live call ended")
            LIVE.pop(live.sid, None)
            live.websocket = None


@app.post("/api/live/{sid}/watch")
async def set_watch(sid: str, on: bool = True):
    live = LIVE.get(sid)
    if live is None:
        raise fastapi.HTTPException(404, "No live call")
    live.watching = on
    return {"watching": on}


# index.html at "/", app files at /static, gradbot audio JS at /static/js
gradbot.routes.setup(app, config=GRADBOT_CFG, static_dir=ROOT / "static")
