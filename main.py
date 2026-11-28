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

from copilot import engine, gemini  # noqa: E402
from copilot import schema as schema_mod  # noqa: E402

gradbot.init_logging()
GRADBOT_CFG = gradbot.config.from_env()

ROOT = pathlib.Path(__file__).parent
SAMPLE_VISIT = ROOT / "data" / "sample_visit"
app = fastapi.FastAPI(title="Site Visit Copilot")
VISITS: dict[str, engine.Visit] = {}
SCHEMA = schema_mod.load()


def _visit(visit_id: str) -> engine.Visit:
    v = VISITS.get(visit_id)
    if v is None:
        raise fastapi.HTTPException(404, "Unknown visit")
    return v


def _new_visit() -> engine.Visit:
    v = engine.Visit(schema=SCHEMA)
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
    """Load data/sample_visit/ (drop Reonic's photos + a transcript there)."""
    v = _new_visit()
    if SAMPLE_VISIT.exists():
        for p in sorted(SAMPLE_VISIT.iterdir()):
            if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
                engine.add_photo(v, p.name, p.read_bytes())
            elif p.suffix.lower() in (".txt", ".md"):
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
    names = [engine.add_photo(v, f.filename or "photo.jpg", await f.read()) for f in photos]

    async def run():
        await asyncio.gather(*(engine.analyze_photo(v, n) for n in names))
        engine.fuse(v)
        v.log(f"Added {len(names)} photo(s), checklist updated")
    asyncio.create_task(run())
    return {"added": names}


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


@app.get("/api/visits/{visit_id}/export")
async def export_visit(visit_id: str):
    v = _visit(visit_id)
    return JSONResponse(engine.export(v), headers={
        "Content-Disposition": f'attachment; filename="checklist-{v.id}.json"'})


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
                             "text": data["text"].strip(), "source": "live"})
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
    live.frame = base64.b64decode(raw)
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


def _tool_defs() -> list:
    obj = lambda props, req=(): json.dumps({"type": "object", "properties": props, "required": list(req)})  # noqa: E731
    return [
        gradbot.ToolDef("get_open_items",
                        "Get what is still open on the checklist (conflicts, photos to retake, missing photos, "
                        "unanswered questions), plus any new camera findings. Call at the start, whenever the "
                        "installer asks what's next, and when you re-engage after a silence.", obj({})),
        gradbot.ToolDef("focus_item",
                        "Tell the camera which checklist item the installer is about to photograph, e.g. the "
                        "meter cabinet. Call before asking them to point the camera at something.",
                        obj({"item_id": {"type": "string"}}, ["item_id"])),
        gradbot.ToolDef("check_camera",
                        "Look through the camera NOW and check the shot against the focused item: is it usable, "
                        "what does it show, what's wrong. Good shots are saved as photo evidence and fill the "
                        "checklist. Call when the installer says 'check this', 'is this ok', 'got it?', or right "
                        "after they point the camera at the focused item.",
                        obj({"item_id": {"type": "string", "description": "optional: item being photographed"}})),
        gradbot.ToolDef("record_answer",
                        "Record an answer the homeowner or installer just SAID. Quote their exact words from the "
                        "conversation (it is checked against the transcript). For radio/checkbox items use the "
                        "exact option strings from get_open_items.",
                        obj({"item_id": {"type": "string"},
                             "value": {"type": "string", "description": "option string, or comma-separated options for checkbox, or short text"},
                             "quote": {"type": "string", "description": "the speaker's exact words"}},
                            ["item_id", "value", "quote"])),
        gradbot.ToolDef("lookup",
                        "Search the web for a fact needed on site, e.g. a heating unit's model on its type "
                        "plate, a heat pump's noise level, a regulation. Keep the query short.",
                        obj({"query": {"type": "string"}}, ["query"])),
        gradbot.ToolDef("summary", "Summarize progress: how much is filled, conflicts, top risks.", obj({})),
    ]


def _prompt(live: Live) -> str:
    v = live.visit
    c = engine.status_counts(v)
    return f"""\
You are the voice of a Site Visit Copilot on a live call with a solar / heat-pump installer who is
standing in a customer's home with their phone camera. The homeowner may also be talking.
Your job: get the installer's site-visit checklist complete and correct before they leave the house.

Current checklist: {c['filled']} filled, {c['missing']} missing, {c['conflict']} conflicts, {c['needs human']} need a human.

HOW YOU WORK
- Start by calling get_open_items, greet in one short line, and propose the most valuable next thing.
- Guide ONE thing at a time: call focus_item, ask them to show it ("Point the camera at the meter cabinet, cover open"),
  then call check_camera. Relay the tool's "say" text, then move on to the next open item.
- When someone states a fact that answers a checklist item (heating age, hot water, wishes, budget...),
  call record_answer with their exact words as the quote. If it conflicts with a photo, tell them briefly.
- Warn immediately about high risks the tools report (asbestos, old meter cabinet, main fuse, no hot-water tank).
- Use lookup only for facts you need (type-plate model, noise level, rules). Say the answer in one sentence.
- When you come back after a silence, call get_open_items first and report any new camera findings.

HOW YOU TALK
- Hands-busy, on site: one or two short spoken sentences. No lists, no markdown, no ids.
- Before a tool call say a tiny acknowledgment ("Let me look.", "One sec."), then call it.
- Never invent what the camera sees or what the checklist contains; that only comes from tools.
- Speak item labels naturally, never the item_id.
"""


def _session_config(live: Live) -> gradbot.SessionConfig:
    return gradbot.SessionConfig(
        voice_id=GRADIUM_VOICE_ID,
        instructions=_prompt(live),
        language=gradbot.Lang.En,
        tools=_tool_defs(),
        assistant_speaks_first=True,
        silence_timeout_s=SILENCE_REENGAGE_S,
        flush_duration_s=GRADBOT_FLUSH_S,
        rewrite_rules=gradbot.Lang.En.rewrite_rules,
        llm_extra_config=LLM_EXTRA_CONFIG or None,
    )


async def _on_tool(live: Live, handle) -> None:
    v, args = live.visit, handle.args or {}
    log.info("tool %s %s", handle.name, args)
    try:
        if handle.name == "get_open_items":
            todo = engine.open_items(v, 5)
            findings, live.findings = live.findings, []
            high = [f["text"] for f in v.result["flags"] if f["level"] == "high"][:3]
            await handle.send_json({"open_items": todo, "new_camera_findings": findings,
                                    "high_risks": high, "counts": engine.status_counts(v)})
        elif handle.name == "focus_item":
            it = _item(v, args.get("item_id"))
            if not it:
                await handle.send_json({"error": "unknown item_id", "open_items": engine.open_items(v, 5)})
                return
            live.focus = it.id
            await _push(live, {"type": "focus", "item_id": it.id, "label": it.label})
            await handle.send_json({"focused": it.label})
        elif handle.name == "check_camera":
            if args.get("item_id") and _item(v, args["item_id"]):
                live.focus = args["item_id"]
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
            await handle.send_json({"say": say, "saved": bool(name), "high_risks": risks,
                                    "next_open": engine.open_items(v, 2)})
        elif handle.name == "record_answer":
            it = _item(v, args.get("item_id"))
            if not it:
                await handle.send_json({"error": "unknown item_id", "open_items": engine.open_items(v, 5)})
                return
            raw = args.get("value")
            value = [s.strip() for s in str(raw).split(",")] if it.type == "checkbox" else raw
            v.live_answers.append({"item_id": it.id, "value": value, "quote": args.get("quote", ""),
                                   "confidence": 0.8})
            res = engine.fuse(v)["items"].get(it.id, {})
            if not any(e.get("type") == "transcript" and e.get("quote") == args.get("quote")
                       for e in res.get("evidence", [])):
                v.live_answers.pop()
                await handle.send_json({"recorded": False,
                                        "reason": "quote not found in what was said, or value not an allowed option",
                                        "options": it.options})
                return
            v.log(f'Voice answer: "{it.label}" → {res.get("value")} ({res.get("status")})')
            await handle.send_json({"recorded": True, "status": res.get("status"), "value": res.get("value"),
                                    "note": res.get("note", "")})
        elif handle.name == "lookup":
            q = str(args.get("query", ""))[:200]
            r = await _tavily(q)
            v.log(f'Lookup "{q}": {r.get("answer", "")[:140]}')
            await handle.send_json(r)
        elif handle.name == "summary":
            await handle.send_json({"counts": engine.status_counts(v),
                                    "flags": [f["text"] for f in v.result["flags"][:4]]})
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
        live = Live(sid=str(msg.get("sid") or os.urandom(6).hex()), visit=v, websocket=tap,
                    watching=bool(msg.get("watch")))
        LIVE[live.sid] = live
        holder["live"] = live
        v.log("Live call started")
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
