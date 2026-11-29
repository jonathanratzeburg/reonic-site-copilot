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
from fastapi import File, Form, Request, UploadFile
from fastapi.responses import JSONResponse, Response, StreamingResponse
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
# Note: gradbot appends "/chat/completions" directly, so LLM_BASE_URL must not end with "/".
if GEMINI_API_KEY:
    os.environ.setdefault("LLM_API_KEY", GEMINI_API_KEY)
    os.environ.setdefault("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai")
if os.getenv("LLM_BASE_URL"):
    os.environ["LLM_BASE_URL"] = os.environ["LLM_BASE_URL"].rstrip("/")
os.environ.setdefault("LLM_MODEL", os.getenv("GEMINI_MODEL", "gemini-3.8-flash"))
# Low reasoning for the voice brain: the default level adds ~1.5 s to every turn (two per tool call).
LLM_EXTRA_CONFIG = os.getenv("LLM_EXTRA_CONFIG", '{"reasoning_effort": "low"}')
GEMINI_OPENAI_UPSTREAM = (
    os.getenv("LLM_BASE_URL") or "https://generativelanguage.googleapis.com/v1beta/openai"
).rstrip("/")

import gradbot  # noqa: E402  (env mapping above must run first)

from copilot import engine, gemini, guard, store  # noqa: E402
from copilot import schema as schema_mod  # noqa: E402

gradbot.init_logging()
GRADBOT_CFG = gradbot.config.from_env()

LANGUAGES = {
    "en": {
        "code": "en", "label": "English", "native": "English",
        "lang": gradbot.Lang.En,
        "voice_id": os.getenv("GRADIUM_VOICE_ID_EN") or GRADIUM_VOICE_ID,
        "voice_name": "Damon",
    },
    "es": {
        "code": "es", "label": "Spanish", "native": "Español",
        "lang": gradbot.Lang.Es,
        "voice_id": os.getenv("GRADIUM_VOICE_ID_ES", "sVLgzKMqaptUdaY8"),
        "voice_name": "Mateo",
    },
    "de": {
        "code": "de", "label": "German", "native": "Deutsch",
        "lang": gradbot.Lang.De,
        "voice_id": os.getenv("GRADIUM_VOICE_ID_DE", "Kf5m22mROozoMWj3"),
        "voice_name": "Mats",
    },
    "fr": {
        "code": "fr", "label": "French", "native": "Français",
        "lang": gradbot.Lang.Fr,
        "voice_id": os.getenv("GRADIUM_VOICE_ID_FR", "iEu63s1rhn_kegTr"),
        "voice_name": "Gaspard",
    },
    "pt": {
        "code": "pt", "label": "Portuguese", "native": "Português",
        "lang": gradbot.Lang.Pt,
        "voice_id": os.getenv("GRADIUM_VOICE_ID_PT", "Qit9Oc9fEO9yXsVw"),
        "voice_name": "Caio",
    },
}


def _norm_lang(code: str | None) -> str:
    c = str(code or "en").strip().lower()[:2]
    return c if c in LANGUAGES else "en"


ROOT = pathlib.Path(__file__).parent
SAMPLE_VISIT = ROOT / "data" / "sample_visit"
app = fastapi.FastAPI(title="Site Visit Copilot")
app.add_middleware(guard.Guard)  # size limits, rate limits, optional COPILOT_PASSWORD (see SECURITY.md)
VISITS: dict[str, engine.Visit] = {}
MAX_VISITS = int(os.getenv("MAX_VISITS", "200"))  # keep the most recent visits (memory + SQLite)
STORE = store.VisitStore(os.getenv("VISITS_DB", str(ROOT / "data" / "visits.db")))
SCHEMA = schema_mod.load()
_TRANSLATED_SCHEMAS: dict[str, dict] = {}
_TRANSLATION_CACHE: dict[tuple[str, str], str] = {}
_SCHEMA_LOCKS: dict[str, asyncio.Lock] = {}


@app.middleware("http")
async def _no_stale_page(request: fastapi.Request, call_next):
    """Phones cache the page hard; make them re-check it so a reload always gets the latest UI."""
    resp = await call_next(request)
    if request.url.path in ("/", "/index.html"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp


def _get_visit(visit_id: str) -> engine.Visit | None:
    v = VISITS.get(visit_id)
    if v is not None:
        return v
    loaded = STORE.load(visit_id)
    if loaded is not None:
        loaded._persist = STORE.save
        VISITS[loaded.id] = loaded
    return loaded


def _visit(visit_id: str) -> engine.Visit:
    v = _get_visit(visit_id)
    if v is None:
        raise fastapi.HTTPException(404, "Unknown visit")
    return v


def _new_visit(title: str = "") -> engine.Visit:
    v = engine.Visit(schema=SCHEMA, title=(title or "").strip()[:120])
    v.blocks_off = engine.default_blocks_off(SCHEMA)  # the project decides which blocks apply
    v._persist = STORE.save
    in_call = {live.visit.id for live in LIVE.values()}
    for old in [k for k in VISITS if k not in in_call][: max(0, len(VISITS) - MAX_VISITS + 1)]:
        VISITS.pop(old, None)  # oldest first; never a visit that is on a live call
    VISITS[v.id] = v
    engine.fuse(v)
    STORE.prune(MAX_VISITS, keep_ids=in_call | {v.id})
    return v


def _state(v: engine.Visit) -> dict:
    image_ids = {i.id for i in v.items if i.type == "image"}
    photo_to_slots: dict[str, list[str]] = {}
    for iid, r in v.result.get("items", {}).items():
        if iid in image_ids and isinstance(r.get("value"), list):
            for fname in r["value"]:
                photo_to_slots.setdefault(fname, []).append(iid)
    return {
        "id": v.id, "title": v.title, "created": v.created, "updated": v.updated,
        "version": v.version, "progress": v.progress,
        "result": v.result, "counts": engine.status_counts(v),
        "readiness": engine.readiness(v),
        "segments_open": engine.open_segments(v),
        "photos": [{"name": n, "source": p["source"],
                    "caption": (p.get("analysis") or {}).get("caption", ""),
                    "quality": (p.get("analysis") or {}).get("quality"),
                    "boxes": engine.photo_boxes(p.get("analysis")),
                    "specs": engine.photo_specs(p.get("analysis")),
                    "slot_id": v.photo_slots.get(n),
                    "assigned_slots": photo_to_slots.get(n, [])}
                   for n, p in v.photos.items()],
        "segments": v.segments[-400:],
        "events": v.events[-60:],
        "blocks_off": sorted(v.blocks_off),
        "codes": {i.id: {"code": i.code, "part": i.part} for i in v.items if i.id in v.result["items"]},
    }


# ── REST: languages, schema, translation + visits ─────────────────────────

@app.get("/api/languages")
async def get_languages():
    return {
        "languages": [
            {"code": m["code"], "label": m["label"], "native": m["native"],
             "voice_id": m["voice_id"], "voice_name": m["voice_name"]}
            for m in LANGUAGES.values()
        ]
    }


async def _translate_batch(lang_code: str, texts: list[str]) -> dict[str, str]:
    lang_code = _norm_lang(lang_code)
    unique = [t for t in dict.fromkeys(t for t in texts if t and str(t).strip())]
    if lang_code == "en" or not unique or not gemini.available():
        return {t: t for t in unique}

    missing = [t for t in unique if (lang_code, t) not in _TRANSLATION_CACHE]
    if missing:
        lang_label = LANGUAGES[lang_code]["label"]
        system = (
            f"You translate UI and solar/heat-pump site-visit checklist strings into natural, "
            f"idiomatic {lang_label}. Keep technical units (kW, A, m, PV) and numbers intact. "
            f'Return JSON only as {{"translations": ["...", ...]}} with the exact same number '
            f"of elements and in the exact same order as the input array."
        )
        try:
            out = await gemini.ask_json(
                system,
                [f"Translate to {lang_label}:\n{json.dumps(missing, ensure_ascii=False)}"],
                model=gemini.FAST_MODEL,
                retries=1,
                response_schema={
                    "type": "object",
                    "properties": {"translations": {"type": "array", "items": {"type": "string"}}},
                    "required": ["translations"],
                },
            )
            translated = out.get("translations") if isinstance(out, dict) else None
            if isinstance(translated, list) and len(translated) == len(missing):
                for src, dst in zip(missing, translated):
                    _TRANSLATION_CACHE[(lang_code, src)] = str(dst or src)
        except Exception as exc:
            log.warning("translation to %s failed: %s", lang_code, exc)

    return {t: _TRANSLATION_CACHE.get((lang_code, t), t) for t in unique}


async def _schema_for_lang(lang_code: str) -> dict:
    lang_code = _norm_lang(lang_code)
    if lang_code == "en" or not gemini.available():
        return SCHEMA
    if lang_code in _TRANSLATED_SCHEMAS:
        return _TRANSLATED_SCHEMAS[lang_code]

    lock = _SCHEMA_LOCKS.setdefault(lang_code, asyncio.Lock())
    async with lock:
        if lang_code in _TRANSLATED_SCHEMAS:
            return _TRANSLATED_SCHEMAS[lang_code]
        strings: list[str] = []
        if SCHEMA.get("title"):
            strings.append(SCHEMA["title"])
        for b in SCHEMA.get("blocks", []):
            if b.get("title"):
                strings.append(b["title"])
            for seg in b.get("segments", []):
                if seg.get("title"):
                    strings.append(seg["title"])
                for it in seg.get("items", []):
                    if it.get("label"):
                        strings.append(it["label"])
                    if it.get("hint"):
                        strings.append(it["hint"])
                    for opt in it.get("options") or []:
                        strings.append(opt)

        mapping = await _translate_batch(lang_code, strings)
        translated = json.loads(json.dumps(SCHEMA))
        if translated.get("title"):
            translated["title"] = mapping.get(translated["title"], translated["title"])
        for b in translated.get("blocks", []):
            if b.get("title"):
                b["title"] = mapping.get(b["title"], b["title"])
            for seg in b.get("segments", []):
                if seg.get("title"):
                    seg["title"] = mapping.get(seg["title"], seg["title"])
                for it in seg.get("items", []):
                    if it.get("label"):
                        it["label"] = mapping.get(it["label"], it["label"])
                    if it.get("hint"):
                        it["hint"] = mapping.get(it["hint"], it["hint"])
                    if it.get("options"):
                        it["option_labels"] = {opt: mapping.get(opt, opt) for opt in it["options"]}
        # Only cache once every unique string actually translated (a transient Gemini error shouldn't stick)
        unique_strings = [t for t in dict.fromkeys(t for t in strings if t and str(t).strip())]
        if all((lang_code, t) in _TRANSLATION_CACHE for t in unique_strings):
            _TRANSLATED_SCHEMAS[lang_code] = translated
        return translated


@app.get("/api/schema")
async def get_schema(lang: str = "en"):
    return await _schema_for_lang(lang)


class TranslateIn(BaseModel):
    lang: str = "en"
    texts: list[str] = []


@app.post("/api/translate")
async def translate_texts(body: TranslateIn):
    return {"translations": await _translate_batch(body.lang, body.texts[:120])}


@app.get("/api/health")
async def health():
    return {"gemini": bool(GEMINI_API_KEY), "gradium": bool(os.getenv("GRADIUM_API_KEY")),
            "tavily": bool(TAVILY_API_KEY), "llm_model": os.getenv("LLM_MODEL"),
            "vision_model": gemini.MODEL, "schema": SCHEMA.get("id")}


def _builtin_demo_visit(v: engine.Visit) -> None:
    """Lightweight built-in demo when neither data/sample_visit nor Reonic's zip is present."""
    import io
    from PIL import Image, ImageDraw

    v.title = "Sample visit · Musterstr. 14"
    # 1. Old wooden meter board with screw fuses
    img = Image.new("RGB", (640, 480), (210, 205, 195))
    d = ImageDraw.Draw(img)
    d.rectangle([120, 40, 520, 440], fill=(130, 85, 45), outline=(60, 35, 15), width=6)
    d.rectangle([180, 80, 460, 250], fill=(30, 30, 34), outline=(90, 90, 95), width=4)
    d.rectangle([230, 120, 410, 165], fill=(220, 220, 215))
    d.text((255, 136), "048291 kWh", fill=(10, 10, 10))
    for cx in (200, 280, 360, 440):
        d.ellipse([cx - 22, 295, cx + 22, 339], fill=(240, 238, 230), outline=(70, 70, 70), width=3)
        d.ellipse([cx - 10, 307, cx + 10, 327], fill=(180, 60, 45))
    d.text((190, 365), "OLD WOODEN BOARD - SCREW FUSES", fill=(255, 245, 220))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=88)
    engine.add_photo(v, "demo_meter_cabinet.jpg", buf.getvalue())

    transcript = "\n".join([
        "Consultant: Which products are you interested in?",
        "Homeowner: We want solar panels, a battery, and a heat pump.",
        "Consultant: How is hot water supplied today?",
        "Homeowner: Just a combi boiler, no hot water tank.",
        "Consultant: Does the meter cabinet need replacement?",
        "Homeowner: No, the meter cabinet is fine, no replacement needed.",
        "Consultant: How far is the outdoor unit from the neighbour?",
        "Homeowner: Less than 3 meters from the fence.",
    ])
    v.segments = engine.parse_transcript(transcript)


@app.get("/api/visits")
async def list_visits(limit: int = 100):
    limit = max(1, min(limit, 200))
    if STORE.enabled:
        rows = STORE.list_summaries(limit=limit)
        seen = {r["id"] for r in rows}
    else:
        rows, seen = [], set()
    for v in VISITS.values():
        if v.id not in seen:
            s = store._visit_summary(v)
            rows.append({
                "id": v.id, "title": v.title, "created": v.created, "updated": v.updated,
                "language": v.language, "version": v.version, **s,
            })
    rows.sort(key=lambda r: r.get("updated") or r.get("created") or 0, reverse=True)
    return {"visits": rows[:limit]}


@app.post("/api/visits")
async def create_visit(photos: list[UploadFile] = File(default=[]), transcript: str = Form(default=""),
                       transcript_file: UploadFile | None = File(default=None), title: str = Form(default="")):
    v = _new_visit(title=title)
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
        v.progress = {"stage": "photos", "done": 0, "total": len(v.photos) + 1}
        STORE.save(v)
        asyncio.create_task(engine.run_batch(v))
    return _state(v)


@app.post("/api/visits/empty")
async def empty_visit():
    return _state(_new_visit())


@app.post("/api/visits/sample")
async def sample_visit():
    """Load data/sample_visit/ (your own photos + transcript), else Reonic's challenge data:
    transcript-1 and the first photos, else a built-in demo visit so Load sample works out of the box."""
    v = _new_visit()
    reonic = ROOT / "data" / "reonic-challenge" / "data_reonic_big_hack"
    if SAMPLE_VISIT.exists():
        files = sorted(SAMPLE_VISIT.iterdir())
    elif reonic.exists():
        files = []
        if (reonic / "transcript-1.json").is_file():
            files.append(reonic / "transcript-1.json")
        if (reonic / "images").is_dir():
            files += sorted((reonic / "images").iterdir())[:10]
    else:
        files = None
    if files is None:
        _builtin_demo_visit(v)
    elif files:
        for p in files:
            if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
                engine.add_photo(v, p.name, p.read_bytes())
            elif p.suffix.lower() in (".txt", ".md", ".json"):
                v.segments += engine.parse_transcript(p.read_text(), start=len(v.segments))
    v.log(f"Sample visit: {len(v.photos)} photos, {len(v.segments)} segments")
    if v.photos or v.segments:
        v.progress = {"stage": "photos", "done": 0, "total": len(v.photos) + 1}
        STORE.save(v)
        asyncio.create_task(engine.run_batch(v))
    return _state(v)


@app.get("/api/visits/{visit_id}")
async def get_visit(visit_id: str, since: int = -1):
    v = _visit(visit_id)
    if since == v.version:
        return {"id": v.id, "version": v.version, "unchanged": True, "progress": v.progress}
    return _state(v)


class VisitPatch(BaseModel):
    title: str = ""


@app.patch("/api/visits/{visit_id}")
async def patch_visit(visit_id: str, body: VisitPatch):
    v = _visit(visit_id)
    v.title = (body.title or "").strip()[:120]
    v.version += 1
    v.updated = time.time()
    STORE.save(v)
    return _state(v)


@app.delete("/api/visits/{visit_id}")
async def delete_visit(visit_id: str):
    if any(live.visit.id == visit_id for live in LIVE.values()):
        raise fastapi.HTTPException(409, "Cannot delete a visit while a live call is active")
    popped = VISITS.pop(visit_id, None)
    if popped is not None:
        popped.deleted = True
        popped._persist = None
    existed = (popped is not None) | STORE.delete(visit_id)
    if not existed:
        raise fastapi.HTTPException(404, "Unknown visit")
    return {"deleted": visit_id}


@app.get("/api/visits/{visit_id}/photos/{name}")
async def get_photo(visit_id: str, name: str):
    v = _visit(visit_id)
    p = v.photos.get(name)
    if p is None:
        raise fastapi.HTTPException(404, "Unknown photo")
    return Response(p["bytes"], media_type="image/jpeg")


@app.post("/api/visits/{visit_id}/photos")
async def add_photos(visit_id: str, photos: list[UploadFile] = File(...), slot_id: str | None = Form(default=None)):
    v = _visit(visit_id)
    focus = None
    if slot_id:
        focus = _item(v, slot_id)
        if focus is None or focus.type != "image":
            raise fastapi.HTTPException(400, f"Unknown photo slot: {slot_id}")
    names, rejected = [], []
    for f in photos:
        try:
            n = engine.add_photo(v, f.filename or "photo.jpg", await f.read())
            if focus is not None:
                v.photo_slots[n] = focus.id
            names.append(n)
        except Exception as exc:  # not an image, too big, too many pixels, visit full
            rejected.append(f.filename)
            v.log(f"{f.filename}: rejected ({exc})", "error")
    if not names:
        raise fastapi.HTTPException(400, f"No photo added: {', '.join(map(str, rejected))}")

    if v._active_photo_jobs == 0 and v.progress.get("stage") != "photos":
        v.progress = {"stage": "photos", "done": 0, "total": len(names)}
    else:
        v.progress["total"] = int(v.progress.get("total") or 0) + len(names)
    v._active_photo_jobs += 1
    # Persist uploaded photos immediately (and place targeted slots) while Gemini analyzes in background
    engine.fuse(v)

    async def run():
        async def one(n: str):
            if v.deleted:
                return
            try:
                await engine.analyze_photo(v, n, focus=focus)
            except Exception as exc:
                v.log(f"{n}: analysis failed ({exc})", "error")
            if not v.deleted:
                v.progress["done"] = int(v.progress.get("done") or 0) + 1

        try:
            await asyncio.gather(*(one(n) for n in names))
        finally:
            v._active_photo_jobs = max(0, v._active_photo_jobs - 1)
        if v.deleted:
            return
        if v._active_photo_jobs == 0:
            v.progress["stage"] = "done"
        engine.fuse(v)
        v.log(f"Added {len(names)} photo(s), checklist updated")
        if focus is not None:
            await _notify_live_update(v, focus.id, f'Photo added for "{focus.label}"')
    asyncio.create_task(run())
    return {"added": names, "rejected": rejected, "slot_id": focus.id if focus else None}


class PhotoSlotIn(BaseModel):
    item_id: str | None = None


@app.post("/api/visits/{visit_id}/photos/{name}/slot")
async def reassign_photo_slot(visit_id: str, name: str, body: PhotoSlotIn):
    v = _visit(visit_id)
    try:
        engine.set_photo_slot(v, name, body.item_id)
    except KeyError:
        raise fastapi.HTTPException(404, "Unknown photo")
    except ValueError as exc:
        raise fastapi.HTTPException(400, str(exc))
    return _state(v)


@app.delete("/api/visits/{visit_id}/photos/{name}")
async def remove_photo(visit_id: str, name: str):
    v = _visit(visit_id)
    try:
        engine.delete_photo(v, name)
    except KeyError:
        raise fastapi.HTTPException(404, "Unknown photo")
    return _state(v)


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
    it = _item(v, item_id)
    if it is not None and body.value not in (None, "", []):
        await _notify_live_update(v, item_id, f'User set "{it.label}" = {engine._fmt(body.value)}')
    return _state(v)


class NotPossibleIn(BaseModel):
    reason: str = ""


@app.post("/api/visits/{visit_id}/items/{item_id}/not-possible")
async def mark_item_not_possible(visit_id: str, item_id: str, body: NotPossibleIn):
    v = _visit(visit_id)
    try:
        engine.mark_not_possible_manual(v, item_id, body.reason)
    except (KeyError, ValueError) as exc:
        raise fastapi.HTTPException(400, str(exc))
    it = _item(v, item_id)
    if it is not None:
        await _notify_live_update(v, item_id, f'User marked "{it.label}" not possible ({body.reason.strip()})')
    return _state(v)


@app.get("/api/visits/{visit_id}/followup")
async def get_followup(visit_id: str, lang: str = "en"):
    v = _visit(visit_id)
    code = _norm_lang(lang)
    label_map: dict[str, str] = {}
    if code != "en":
        open_labels = [it.label for it, r in engine.script_items(v) if r["status"] in engine.OPEN_STATUSES]
        if open_labels:
            label_map = await _translate_batch(code, open_labels)
    return engine.followup_message(v, code, label_map)


@app.post("/api/visits/{visit_id}/extract-live")
async def extract_live(visit_id: str):
    """Run transcript extraction over live-call STT segments so casual multi-fact answers are never lost."""
    v = _visit(visit_id)
    added = await engine.extract_live_transcript(v, fast=False)
    return {**_state(v), "extracted": added}


class SignatureIn(BaseModel):
    image: str | None = None
    signer: str = ""


@app.post("/api/visits/{visit_id}/signatures/{item_id}")
async def post_signature(visit_id: str, item_id: str, body: SignatureIn):
    v = _visit(visit_id)
    if body.image is None:
        try:
            engine.clear_signature(v, item_id)
        except (KeyError, ValueError) as exc:
            raise fastapi.HTTPException(400, str(exc))
        return _state(v)
    raw = body.image.split(",", 1)[-1]
    if len(raw) * 3 // 4 > engine.MAX_SIGNATURE_BYTES:
        raise fastapi.HTTPException(413, "Signature too large")
    try:
        decoded = base64.b64decode(raw, validate=True)
    except ValueError:
        raise fastapi.HTTPException(400, "Signature is not valid base64 image data")
    try:
        engine.save_signature(v, item_id, decoded, body.signer)
    except (KeyError, ValueError) as exc:
        raise fastapi.HTTPException(400, str(exc))
    except Exception as exc:
        raise fastapi.HTTPException(400, f"Invalid signature image ({exc})")
    return _state(v)


@app.get("/api/visits/{visit_id}/signatures/{item_id}")
async def get_signature(visit_id: str, item_id: str):
    v = _visit(visit_id)
    sig = v.signatures.get(item_id)
    if sig is None:
        raise fastapi.HTTPException(404, "No signature")
    return Response(sig["bytes"], media_type="image/png", headers={"Cache-Control": "no-store"})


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
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.post(REONIC_WEBHOOK_URL, json=payload)
    except httpx.HTTPError as exc:
        v.log(f"Sending to Reonic failed ({exc})", "error")
        return {"sent": False, "status": "connection error", "answers": n, "target": REONIC_WEBHOOK_URL}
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
    findings: list = dataclasses.field(default_factory=list)  # camera watch / UI updates not yet spoken
    watching: bool = False
    watch_busy: bool = False
    extract_busy: bool = False
    extract_pending: bool = False
    extract_pending_fast: bool = True
    live_turns_since_extract: int = 0
    detected_segment: str | None = None
    user_turn: int | None = None
    user_turn_open: bool = False
    frame_n: int = 0
    lang: str = "en"


LIVE: dict[str, Live] = {}


async def _push(live: Live, payload: dict) -> None:
    if live.websocket is not None:
        try:
            await live.websocket.send_json(payload)
        except Exception:
            pass


async def _notify_live_update(visit: engine.Visit, item_id: str, summary: str) -> None:
    """Sync manual UI edits (quick chips, conflict resolution, targeted photos) back to active live calls."""
    for live in list(LIVE.values()):
        if live.visit.id != visit.id:
            continue
        live.findings.append({"user_updated": summary})
        if live.focus == item_id:
            st = visit.result.get("items", {}).get(item_id, {}).get("status")
            if st not in engine.OPEN_STATUSES:
                await _next(live, item_id)


def _schedule_live_extract(live: Live, fast: bool = True) -> None:
    if not gemini.available() or live.visit.deleted:
        return
    if live.extract_busy:
        live.extract_pending = True
        if not fast:
            live.extract_pending_fast = False
        return
    live_segs = [s for s in live.visit.segments if s.get("source") == "live" and s.get("text")]
    if not live_segs or max(int(s["idx"]) for s in live_segs) <= live.visit.live_extracted_up_to:
        return
    live.extract_busy = True
    live.live_turns_since_extract = 0

    async def _run():
        try:
            added = await engine.extract_live_transcript(live.visit, fast=fast)
            if added:
                await _push(live, {"type": "live_extracted", "added": added})
        except Exception as exc:
            log.warning("live transcript extraction failed: %s", exc)
        finally:
            live.extract_busy = False
            if live.extract_pending and not live.visit.deleted:
                next_fast = live.extract_pending_fast
                live.extract_pending = False
                live.extract_pending_fast = True
                _schedule_live_extract(live, fast=next_fast)

    try:
        asyncio.get_running_loop().create_task(_run())
    except RuntimeError:
        live.extract_busy = False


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
        if live and isinstance(data, dict):
            msg_type = data.get("type")
            if msg_type == "user_text" and data.get("text"):
                segs = live.visit.segments
                turn = data.get("turn_idx")
                same_turn = (live.user_turn_open and segs and segs[-1]["source"] == "live"
                             and (turn is None or live.user_turn == turn))
                if same_turn:
                    segs[-1]["text"] = (segs[-1]["text"] + " " + data["text"]).strip()
                else:
                    live.user_turn = turn
                    live.user_turn_open = True
                    live.live_turns_since_extract += 1
                    segs.append({"idx": (segs[-1]["idx"] + 1) if segs else 0, "speaker": "On site",
                                 "text": data["text"].strip(), "source": "live", "lang": live.lang})
            elif msg_type == "agent_text" or (
                msg_type == "event" and data.get("event") in ("end_of_turn", "push_to_llm", "llm_started")
            ):
                if live.user_turn_open and live.live_turns_since_extract >= 4:
                    _schedule_live_extract(live, fast=True)
                live.user_turn_open = False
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
        decoded = base64.b64decode(raw, validate=True)
    except ValueError:
        raise fastapi.HTTPException(400, "Frame is not base64 image data")
    if not decoded:
        raise fastapi.HTTPException(400, "Frame is not base64 image data")
    live.frame = decoded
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
    lang_label = LANGUAGES[_norm_lang(live.lang)]["label"]
    try:
        a = await engine.analyze_photo(v, name, focus=focus, fast=fast, language=lang_label, live_frame=True)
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
                           "captured": labels if name else [], "quality": a.get("quality"),
                           "specs": engine.photo_specs(a), "boxes": engine.photo_boxes(a)})
        if name:
            finding = {"captured": labels, "caption": a.get("caption", ""), "risks": a.get("risks") or []}
            specs = engine.photo_specs(a)
            if specs:
                finding["specs"] = specs
            # Camera-led room detection: notice if the installer moved to a different checklist segment
            cur_item = _item(v, live.focus)
            for s in a.get("slots") or []:
                slot_it = _item(v, s.get("item_id"))
                if slot_it and (cur_item is None or slot_it.segment != cur_item.segment):
                    if any(seg["segment"] == slot_it.segment for seg in engine.open_segments(v)):
                        live.detected_segment = slot_it.segment
                        finding["detected_segment"] = slot_it.segment
                        break
            live.findings.append(finding)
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
     "camera findings and high risks. Call it after every answer and when you re-engage after a silence. "
     "Pass segment to stay in the room/section the installer just walked into. To put an item off for later, "
     "pass after_item_id: you get the item after it, and the skipped one comes back at the end.",
     _schema({"after_item_id": {"type": "string", "description": "optional: item to skip for now"},
              "segment": {"type": "string", "description": "optional: prioritize open items in this room/section"}})),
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
    ("switch_language",
     "Switch the voice, speech recognition and UI language when the installer starts speaking another language "
     "or asks to switch. Supported codes: en (English), es (Spanish), de (German), fr (French), pt (Portuguese).",
     _schema({"language": {"type": "string", "enum": ["en", "es", "de", "fr", "pt"]}}, ["language"])),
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
    meta = LANGUAGES[_norm_lang(live.lang)]
    lang_label = meta["label"]
    strict_lang = (
        f"CRITICAL LANGUAGE RULE: The technician ONLY understands {lang_label}. "
        f"You MUST speak 100% in {lang_label} for EVERY SINGLE WORD you say — never speak English or mix languages. "
        f"Translate all checklist labels, findings, coaching, and warnings naturally into {lang_label} when speaking."
        if live.lang != "en" else
        "Speak exclusively in English unless the installer switches to another language."
    )
    stay_in_lang = (
        f"- Speak ONLY in {lang_label}, including item names and options (translate them naturally). Never switch back to\n"
        f"  English unless the installer asks for English."
        if live.lang != "en" else
        "- Speak in English unless the installer switches to another language."
    )
    first = None
    if live.focus:
        script = engine.script_items(v)
        total = len(script)
        done = sum(1 for _, r in script if r["status"] not in engine.OPEN_STATUSES)
        for it, r in script:
            if it.id == live.focus and r["status"] in engine.OPEN_STATUSES:
                first = engine._brief_open(it, r)
                first["progress"] = f"{done} of {total} done"
                break
    if first is None:
        first = engine.next_item(v)
    if first:
        opts = f" Options: {', '.join(first['options'])}." if first.get("options") else ""
        start_block = (
            f"\nSTARTING ITEM (already loaded — greet briefly and ask this right away without calling get_next_item first):\n"
            f"- {first['label']} (type: {first['type']}, section: {first['section']}, {first['progress']}).{opts}\n"
            f"  Use item_id \"{first['item_id']}\" when calling record_answer / check_camera / mark_not_possible."
        )
    else:
        start_block = "\nSTARTING ITEM: All checklist items are already done — confirm and call finish_check."
    return f"""\
{strict_lang}

You are the voice of a Site Visit Copilot on a live call with a solar / heat-pump installer who is
standing in a customer's home with their phone camera on. The homeowner may also be talking.
Your job: guide the installer step by step in {lang_label} until every item of the site-visit checklist is answered
(or explained) before they leave the house.

Current checklist: {c['filled']} filled, {c['missing']} missing, {c['conflict']} conflicts, {c['needs human']} need a
human, {c['not possible']} marked not possible.{start_block}

LANGUAGE
{stay_in_lang}
- If the installer speaks another supported language (en, es, de, fr, pt) or asks to switch, call switch_language
  right away so the native voice and speech recognition switch too.
- Everything you store is English: item ids and the EXACT English option strings the tools give you, values and
  reasons in English. quote = the speaker's exact words in the language they spoke; translation = English translation.

THE SCRIPT: go through every item, one at a time
1. Start with STARTING ITEM above; after each answer or skip, use the "next" item returned or call get_next_item.
   If the camera spots a different room (detected_segment) or the installer walks into another area, follow that room
   by passing segment to get_next_item.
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
- Camera results come back as "coach", "issues" and "saved_for": explain them in {lang_label} in your own words.

HOW YOU TALK
- Hands-busy, on site: one or two short spoken sentences in {lang_label}. No lists, no markdown, never say item ids.
- Tools answer instantly. Never say anything before a tool call (no "One sec.", no greeting, no half
  sentence): call the tool with no text first, then say your whole reply in one go after the result,
  e.g. confirmation + next question. Never repeat a sentence or a word you already said.
- Never invent what the camera sees or what the checklist contains; that only comes from tools.
"""


def _session_config(live: Live) -> gradbot.SessionConfig:
    meta = LANGUAGES[_norm_lang(live.lang)]
    lang = meta["lang"]
    return gradbot.SessionConfig(
        voice_id=meta["voice_id"],
        instructions=_prompt(live),
        language=lang,
        tools=_tool_defs(),
        assistant_speaks_first=True,
        silence_timeout_s=SILENCE_REENGAGE_S,
        flush_duration_s=GRADBOT_FLUSH_S,
        rewrite_rules=lang.rewrite_rules,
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


async def _next(live: Live, after: str | None = None, segment: str | None = None) -> dict | None:
    """Next open item in script order (optionally prioritizing a room/segment); UI and camera follow it."""
    nxt = engine.next_item(live.visit, after, segment=segment)
    if nxt:
        await _set_focus(live, nxt["item_id"])
    return nxt


async def _on_tool(live: Live, handle, input_handle=None) -> None:
    v, args = live.visit, handle.args or {}
    log.info("tool %s %s", handle.name, args)
    try:
        if handle.name == "get_next_item":
            seg = args.get("segment") or live.detected_segment
            live.detected_segment = None
            nxt = await _next(live, args.get("after_item_id") or None, segment=seg)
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
            lang_label = LANGUAGES[_norm_lang(live.lang)]["label"]
            frame = await _fresh_frame(live)
            if not frame:
                await handle.send_json({"camera_available": False, "respond_in": lang_label,
                                        "message": "Camera is off; ask the installer to turn it on and point it at the spot."})
                return
            a, name, labels = await _analyze_frame(live, frame, fast=False)
            q = a.get("quality") or {}
            coach = a.get("coach") or a.get("caption") or ""
            risks = [r["text"] for r in a.get("risks") or [] if r.get("level") == "high"]
            specs = engine.photo_specs(a)
            await _push(live, {"type": "watch", "coach": coach, "caption": a.get("caption", ""),
                               "captured": labels if name else [], "quality": q,
                               "specs": specs, "boxes": engine.photo_boxes(a)})
            focus_done = live.focus and v.result["items"].get(live.focus, {}).get("status") not in engine.OPEN_STATUSES
            await handle.send_json({
                "saved": bool(name),
                "saved_for": labels if name else [],
                "coach": coach,
                "issues": q.get("issues") or [],
                "high_risks": risks,
                "specs": specs,
                "respond_in": lang_label,
                "next": (await _next(live, live.focus)) if focus_done else None,
            })
        elif handle.name == "record_answer":
            it = _item(v, args.get("item_id"))
            if not it:
                await handle.send_json({"error": "unknown item_id", "next": engine.next_item(v)})
                return
            if it.type not in engine.ANSWERABLE:
                ask = ("This is a photo item: ask the installer to point the camera and call check_camera."
                       if it.type == "image" else "This item must be completed by a human.")
                await handle.send_json({"recorded": False, "reason": f"cannot record a spoken answer for a {it.type} item",
                                        "ask": ask})
                return
            raw = args.get("value")
            value = [s.strip() for s in str(raw).split(",")] if it.type == "checkbox" else raw
            coerced = engine.coerce_value(it, value)
            hit = engine.ground_quote(args.get("quote", ""), v.segments)
            if coerced is None or hit is None:
                await handle.send_json({"recorded": False,
                                        "reason": "quote not found in what was said, or value not an allowed option",
                                        "options": it.options,
                                        "ask": "Ask a short follow-up that offers the options."})
                return
            seg, grounded_quote = hit
            v.skips.pop(it.id, None)      # a real answer replaces "not possible"
            v.overrides.pop(it.id, None)  # a newer spoken answer replaces an earlier manual override
            v.live_answers.append({"item_id": it.id, "value": coerced, "segment": seg, "quote": grounded_quote,
                                   "translation": args.get("translation", ""), "confidence": 0.8})
            res = engine.fuse(v)["items"].get(it.id, {})
            v.log(f'Voice answer: "{it.label}" → {engine._fmt(res.get("value", coerced))} ({res.get("status", "hidden")})')
            out = {"recorded": True, "status": res.get("status"), "value": res.get("value", coerced),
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
        elif handle.name == "switch_language":
            code = _norm_lang(args.get("language"))
            live.lang = code
            live.visit.language = code
            meta = LANGUAGES[code]
            if input_handle is not None:
                await input_handle.send_config(_session_config(live))
            await _push(live, {"type": "language", "language": code})
            v.log(f"Language switched to {meta['native']} ({meta['voice_name']})")
            await handle.send_json({"switched": True, "language": meta["label"], "voice": meta["voice_name"]})
        else:
            await handle.send_error(f"Unknown tool {handle.name}")
    except Exception as exc:
        log.exception("tool %s failed", handle.name)
        await handle.send_json({"say": "That check failed, let's try again in a moment.", "error": str(exc)[:200]})


# ── Gemini OpenAI-compat shim (preserves thought_signature for tool calls) ─

# The relay is only for gradbot inside this process: it gets a random per-process token instead of the
# Gemini key, and the relay swaps in the real key upstream. Without the token it refuses, so the public
# URL (e.g. the phone tunnel) can't be used to spend the Gemini account.
_RELAY_TOKEN = secrets.token_urlsafe(32)
_RELAY_UPSTREAM_KEY = os.getenv("LLM_API_KEY") or GEMINI_API_KEY
_THOUGHT_SIGS: dict[str, str] = {}
_THOUGHT_SIG_FALLBACK = "skip_thought_signature_validator"


def _remember_sig(tc_id: str | None, sig: str | None) -> None:
    if not tc_id or not sig:
        return
    _THOUGHT_SIGS[tc_id] = sig
    if len(_THOUGHT_SIGS) > 500:
        _THOUGHT_SIGS.pop(next(iter(_THOUGHT_SIGS)))


def _normalize_response_chunk(chunk: dict) -> bool:
    """Record Gemini thought_signatures and fill OpenAI-required `index` on
    streaming `delta.tool_calls` (Gemini omits `index`, which gradbot's SSE parser requires)."""
    changed = False
    for choice in chunk.get("choices") or []:
        container = choice.get("delta") or choice.get("message") or {}
        tool_calls = container.get("tool_calls")
        if isinstance(tool_calls, list):
            for i, tc in enumerate(tool_calls):
                if "index" not in tc:
                    tc["index"] = i
                    changed = True
                sig = ((tc.get("extra_content") or {}).get("google") or {}).get("thought_signature")
                _remember_sig(tc.get("id"), sig)
    return changed


def _inject_thought_signatures(payload: dict) -> dict:
    for msg in payload.get("messages") or []:
        if msg.get("role") == "assistant" and isinstance(msg.get("tool_calls"), list):
            for tc in msg["tool_calls"]:
                extra = tc.get("extra_content") or {}
                google = extra.get("google") or {}
                if not google.get("thought_signature"):
                    sig = _THOUGHT_SIGS.get(tc.get("id", ""), _THOUGHT_SIG_FALLBACK)
                    tc["extra_content"] = {**extra, "google": {**google, "thought_signature": sig}}
    return payload


@app.post("/api/gemini-openai/chat/completions")
async def gemini_openai_proxy(request: Request):
    """Transparent OpenAI-compat proxy to Gemini that normalizes streaming
    tool_call chunks (`index`) and preserves/injects `thought_signature` so
    Gemini 3.x tool calling works cleanly with gradbot."""
    if not secrets.compare_digest(request.headers.get("authorization", "").encode(), f"Bearer {_RELAY_TOKEN}".encode()):
        return Response(content=b'{"error": "forbidden"}', status_code=403, media_type="application/json")
    payload = _inject_thought_signatures(await request.json())
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {_RELAY_UPSTREAM_KEY}"}
    url = f"{GEMINI_OPENAI_UPSTREAM}/chat/completions"

    if payload.get("stream"):
        client = httpx.AsyncClient(timeout=60)
        req = client.build_request("POST", url, headers=headers, json=payload)
        resp = await client.send(req, stream=True)
        if resp.status_code >= 400:
            body = await resp.aread()
            await resp.aclose()
            await client.aclose()
            log.warning("Gemini voice LLM error %d: %s", resp.status_code, body.decode("utf-8", "ignore")[:400])
            return Response(content=body, status_code=resp.status_code,
                            media_type=resp.headers.get("content-type", "application/json"))

        async def stream_sse():
            try:
                async for line in resp.aiter_lines():
                    if line.startswith("data: ") and line != "data: [DONE]":
                        try:
                            chunk = json.loads(line[6:])
                            if _normalize_response_chunk(chunk):
                                line = "data: " + json.dumps(chunk)
                        except Exception:
                            pass
                    yield (line + "\n").encode("utf-8")
            finally:
                await resp.aclose()
                await client.aclose()

        return StreamingResponse(stream_sse(), status_code=resp.status_code, media_type="text/event-stream")

    async with httpx.AsyncClient(timeout=60) as client:
        resp = await client.post(url, headers=headers, json=payload)
    if resp.status_code == 200:
        try:
            _normalize_response_chunk(resp.json())
        except Exception:
            pass
    else:
        log.warning("Gemini voice LLM error %d: %s", resp.status_code, resp.text[:400])
    return Response(content=resp.content, status_code=resp.status_code,
                    media_type=resp.headers.get("content-type", "application/json"))


@app.websocket("/ws/call")
async def ws_call(websocket: fastapi.WebSocket):
    holder: dict = {}
    tap = TranscriptTap(websocket, holder)

    def on_start(msg: dict) -> gradbot.SessionConfig:
        vid = str(msg.get("visit_id") or "")
        v = (_get_visit(vid) if vid else None) or _new_visit()
        lang = _norm_lang(msg.get("language"))
        sid = str(msg.get("sid") or "")
        sid = sid if len(sid) >= 16 else secrets.token_urlsafe(16)  # frames are posted to /api/frames/{sid}
        req_focus = str(msg.get("focus_item_id") or "")
        req_open = (
            req_focus
            if req_focus and v.result.get("items", {}).get(req_focus, {}).get("status") in engine.OPEN_STATUSES
            and (_item(v, req_focus) is not None and _item(v, req_focus).type != "signature")
            else None
        )
        first_open = engine.next_item(v)
        live = Live(sid=sid, visit=v, websocket=tap,
                    focus=req_open or (first_open["item_id"] if first_open else None),
                    watching=bool(msg.get("watch")), lang=lang)
        v.language = lang
        LIVE[live.sid] = live
        holder["live"] = live
        meta = LANGUAGES[lang]
        v.log(f"Live call started ({meta['native']} · {meta['voice_name']})")
        return _session_config(live)

    def on_config(msg: dict) -> gradbot.SessionConfig:
        live = holder["live"]
        if "watch" in msg:
            live.watching = bool(msg["watch"])
        if "language" in msg:
            new_lang = _norm_lang(msg["language"])
            if new_lang != live.lang:
                live.lang = new_lang
                live.visit.language = new_lang
                meta = LANGUAGES[new_lang]
                live.visit.log(f"Language switched to {meta['native']} ({meta['voice_name']})")
        return _session_config(live)

    async def on_tool_call(handle, input_handle, _ws):
        live = holder.get("live")
        if live is None:
            await handle.send_error("not started")
            return
        await _on_tool(live, handle, input_handle=input_handle)

    run_kwargs = dict(GRADBOT_CFG.client_kwargs)
    upstream = (run_kwargs.get("llm_base_url") or "").rstrip("/")
    if "generativelanguage.googleapis.com" in upstream:
        server = websocket.scope.get("server")
        port = server[1] if server and server[1] else 8420
        run_kwargs["llm_base_url"] = f"http://127.0.0.1:{port}/api/gemini-openai"
        run_kwargs["llm_api_key"] = _RELAY_TOKEN  # the relay swaps in the real key
    elif upstream:
        run_kwargs["llm_base_url"] = upstream

    try:
        await gradbot.websocket.handle_session(
            tap,
            run_kwargs=run_kwargs,
            output_format=GRADBOT_CFG.audio_format,
            debug=GRADBOT_CFG.debug,
            on_start=on_start,
            on_config=on_config,
            on_tool_call=on_tool_call,
        )
    finally:
        live = holder.get("live")
        if live:
            live.visit.log("Live call ended")
            live.visit.version += 1
            live.visit.updated = time.time()
            STORE.save(live.visit)
            LIVE.pop(live.sid, None)
            live.websocket = None
            _schedule_live_extract(live, fast=False)


@app.post("/api/live/{sid}/watch")
async def set_watch(sid: str, on: bool = True):
    live = LIVE.get(sid)
    if live is None:
        raise fastapi.HTTPException(404, "No live call")
    live.watching = on
    return {"watching": on}


class LiveFocusIn(BaseModel):
    item_id: str | None = None
    segment: str | None = None


@app.post("/api/live/{sid}/focus")
async def set_live_focus(sid: str, body: LiveFocusIn):
    """Steer a live call's camera/checklist focus to a chosen item or room/segment."""
    live = LIVE.get(sid)
    if live is None:
        raise fastapi.HTTPException(404, "No live call")
    if body.item_id:
        it = _item(live.visit, body.item_id)
        if it is None:
            raise fastapi.HTTPException(400, "Unknown item_id")
        await _set_focus(live, it.id)
        live.findings.append({"user_switched_focus": it.label})
        return {"item_id": it.id, "segment": it.segment, "label": it.label}
    if body.segment:
        live.detected_segment = body.segment
        nxt = await _next(live, segment=body.segment)
        if nxt is None:
            raise fastapi.HTTPException(400, "No open items in segment")
        live.findings.append({"user_switched_room": body.segment})
        return {"item_id": nxt["item_id"], "segment": nxt["section"], "label": nxt["label"]}
    raise fastapi.HTTPException(400, "Provide item_id or segment")


# index.html at "/", app files at /static, gradbot audio JS at /static/js
gradbot.routes.setup(app, config=GRADBOT_CFG, static_dir=ROOT / "static")
