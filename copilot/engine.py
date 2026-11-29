"""Site-visit pipeline: photos + conversation -> filled checklist with evidence.

Steps (each grounded and checked in code, never "one giant prompt"):

1. analyze_photo   one Gemini vision call per photo: quality issues, which image
                   slots it fits, observations for answerable items, risks.
2. extract_answers one Gemini call over the numbered transcript: answers with
                   the segment number and the exact quote that supports them.
3. ground          deterministic: every transcript quote must really appear in
                   the transcript (else the evidence is dropped); every value is
                   snapped onto the item's allowed options (else dropped).
4. fuse            deterministic: per item, combine photo + conversation
                   candidates -> value / status / evidence / confidence / note.
                   Photo vs conversation disagreement -> status "conflict".
5. flags           rule-based risk checks (asbestos, old meter cabinet, main fuse,
                   no hot-water tank, ...) + model-reported risks + gaps.

Human corrections are stored as overrides and win over everything; the whole
fusion re-runs instantly (no model call) so the checklist updates live.
"""

from __future__ import annotations

import asyncio
import difflib
import io
import logging
import os
import re
import secrets
import time
import unicodedata
from dataclasses import dataclass, field

from PIL import Image

from . import gemini
from .schema import ANSWERABLE, FlatItem, flatten, match_option, visible

log = logging.getLogger("copilot.engine")

FILLED_MIN_CONF = 0.55
SLOT_MIN_FIT = 0.5
WEAK_VALUES = {"not sure", "not visible", "unknown", "other"}
FLAG_LEVELS = ("high", "medium", "low")  # anything else (e.g. from a model) becomes "medium"
QUOTE_FUZZY_MIN = 0.85  # share of a quote that must appear verbatim in one segment (STT noise tolerance)
MAX_PHOTOS_PER_VISIT = int(os.getenv("MAX_PHOTOS_PER_VISIT", "150"))
MAX_SIGNATURE_BYTES = int(os.getenv("MAX_SIGNATURE_BYTES", str(2 * 1024 * 1024)))

# ── prompts ───────────────────────────────────────────────────────────────

PHOTO_SYSTEM = """You are an expert solar / heat-pump installer reviewing ONE photo taken during a home site visit in Germany.
Return JSON only:
{
 "caption": "one sentence: what the photo shows",
 "quality": {"usable": true|false, "issues": ["blurry"|"too dark"|"reflection"|"finger in frame"|"partial view"|"too far away"|"wrong subject"]},
 "slots": [{"item_id": "<image slot id>", "fit": 0.0-1.0}],
 "observations": [{"item_id": "<answerable item id>", "value": <option string | list of option strings | short text>, "confidence": 0.0-1.0, "detail": "what in the photo shows this", "box_2d": [ymin, xmin, ymax, xmax]}],
 "risks": [{"level": "high"|"medium"|"low", "text": "short installer-facing warning", "box_2d": [ymin, xmin, ymax, xmax]}],
 "specs": [{"label": "Brand / Model / Year / Power / Fuse / Meter ID", "value": "exact value read from plate or sticker"}]
}
Rules:
- Only use item ids from the lists you are given. For radio/checkbox items use the exact option strings.
- Only report what is VISIBLE. Do not guess hidden things (e.g. a fuse rating behind a closed cover -> no observation, or "not visible" if that option exists).
- "usable" is false if the photo could not serve as documentation for its slot.
- Flag easily overlooked risks: possible asbestos (old corrugated fibre cement), old meter cabinets (wooden board, screw-in fuses, no free meter space), missing hot-water tank, tight access, noise distance, roof damage, existing PV/solar thermal/wallbox.
- slots: list at most 2, only with fit >= 0.3.
- Hot water: a hot water storage tank is a large cylinder (roughly 80-300 litres, standing on the floor or next
  to the boiler). A small flat unit under a sink or washbasin, often with a temperature dial, is an
  instantaneous water heater, not a storage tank.
- Type-plate & meter OCR: when a heating type plate, inverter sticker, electricity meter, or main fuse (SLS) is legible, read the manufacturer, model, manufacturing year, rated kW, fuse amperage (A), and meter number into "specs" AND fill any matching checklist observations (such as heating type, age from manufacturing year, or main fuse rating).
- Visual callouts ("box_2d"): for any specific visible risk (screw-in fuses, wooden board, corrugated fibre cement, roof obstacle) or key observed component, optionally include "box_2d" as 4 integers [ymin, xmin, ymax, xmax] normalized 0-1000. Omit "box_2d" if the finding applies to the whole scene.
- Write caption, details and risks in English."""

TRANSCRIPT_SYSTEM = """You extract checklist answers from a site-visit conversation between an installer/consultant and a homeowner.
The transcript is split into numbered segments like "[12] Homeowner: ...".
Return JSON only:
{
 "answers": [{"item_id": "<id>", "value": <option string | list of option strings | short text>, "segment": <int>, "quote": "<exact words copied from that segment>", "translation": "<English translation of the quote, only if it is not English>", "confidence": 0.0-1.0}],
 "risks": [{"level": "high"|"medium"|"low", "text": "short installer-facing warning", "segment": <int>}]
}
Rules:
- Only use the item ids you are given; for radio/checkbox use the exact option strings.
- "quote" MUST be copied verbatim from the segment (5-25 words), in the language it was spoken. No quote, no answer.
- The conversation may be in any language; values, free text and risks are always written in English.
- Homeowners are often vague or wrong ("I think it's 10 years old"): lower the confidence accordingly.
- If the homeowner corrects themselves, use the later statement.
- Customer wishes, budget, timing go into free-text items when such items exist."""

FRAME_SYSTEM = PHOTO_SYSTEM + """
This frame comes from a LIVE camera during the visit. The installer is currently trying to capture: {focus}.
Also return "coach": one short spoken sentence for the installer (max 18 words): either confirm what you captured,
or say exactly how to fix the shot (closer, more light, open the cover, avoid reflection...)."""

_BOX_SCHEMA = {"type": "array", "items": {"type": "integer"}}
_VAL_SCHEMA = {"anyOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}]}

PHOTO_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "caption": {"type": "string"},
        "quality": {
            "type": "object",
            "properties": {
                "usable": {"type": "boolean"},
                "issues": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["usable", "issues"],
        },
        "slots": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"item_id": {"type": "string"}, "fit": {"type": "number"}},
                "required": ["item_id", "fit"],
            },
        },
        "observations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "item_id": {"type": "string"},
                    "value": _VAL_SCHEMA,
                    "confidence": {"type": "number"},
                    "detail": {"type": "string"},
                    "box_2d": _BOX_SCHEMA,
                },
                "required": ["item_id", "value", "confidence", "detail"],
            },
        },
        "risks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "level": {"type": "string", "enum": ["high", "medium", "low"]},
                    "text": {"type": "string"},
                    "box_2d": _BOX_SCHEMA,
                },
                "required": ["level", "text"],
            },
        },
        "specs": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"label": {"type": "string"}, "value": {"type": "string"}},
                "required": ["label", "value"],
            },
        },
    },
    "required": ["caption", "quality", "slots", "observations", "risks"],
}

FRAME_JSON_SCHEMA = {
    **PHOTO_JSON_SCHEMA,
    "properties": {**PHOTO_JSON_SCHEMA["properties"], "coach": {"type": "string"}},
    "required": [*PHOTO_JSON_SCHEMA["required"], "coach"],
}

TRANSCRIPT_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "answers": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "item_id": {"type": "string"},
                    "value": _VAL_SCHEMA,
                    "segment": {"type": "integer"},
                    "quote": {"type": "string"},
                    "translation": {"type": "string"},
                    "confidence": {"type": "number"},
                },
                "required": ["item_id", "value", "segment", "quote"],
            },
        },
        "risks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "level": {"type": "string", "enum": ["high", "medium", "low"]},
                    "text": {"type": "string"},
                    "segment": {"type": "integer"},
                },
                "required": ["level", "text"],
            },
        },
    },
    "required": ["answers", "risks"],
}


# ── state ─────────────────────────────────────────────────────────────────

@dataclass
class Visit:
    schema: dict
    id: str = field(default_factory=lambda: secrets.token_urlsafe(16))  # 128-bit, unguessable
    title: str = ""                                   # optional customer / address label
    created: float = field(default_factory=time.time)
    updated: float = field(default_factory=time.time)
    photos: dict = field(default_factory=dict)        # name -> {"bytes", "source", "analysis"}
    segments: list = field(default_factory=list)      # [{"idx","speaker","text","source"}]
    transcript_answers: list = field(default_factory=list)
    live_answers: list = field(default_factory=list)  # from the voice agent (record_answer)
    transcript_risks: list = field(default_factory=list)
    overrides: dict = field(default_factory=dict)     # item_id -> {"value","ts","note"}
    skips: dict = field(default_factory=dict)         # item_id -> {"reason","quote","translation","segment"} | {"reason","source":"human"}
    signatures: dict = field(default_factory=dict)    # item_id -> {"bytes","signer","ts"}
    photo_slots: dict = field(default_factory=dict)   # photo_name -> pinned image slot item_id
    blocks_off: set = field(default_factory=set)      # checklist blocks this project doesn't need (by block id)
    language: str = "en"                              # language of the live call
    result: dict = field(default_factory=lambda: {"items": {}, "flags": []})
    progress: dict = field(default_factory=lambda: {"stage": "idle", "done": 0, "total": 0})
    events: list = field(default_factory=list)        # activity feed for the UI
    version: int = 0
    live_extracted_up_to: int = -1                    # highest live segment idx extracted in background
    _persist: object = field(default=None, repr=False, compare=False)
    deleted: bool = field(default=False, repr=False, compare=False)
    _active_photo_jobs: int = field(default=0, repr=False, compare=False)

    @property
    def items(self) -> list[FlatItem]:
        return flatten(self.schema)

    def log(self, text: str, kind: str = "info") -> None:
        self.events.append({"t": time.time(), "kind": kind, "text": text})
        self.events = self.events[-200:]


# ── helpers ───────────────────────────────────────────────────────────────

def _norm(s: str) -> str:
    folded = "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", folded.lower())).strip()


def ground_quote(quote: str, segments: list, hint_idx=None) -> tuple[int, str] | None:
    """Find the segment that really contains `quote`: (segment idx, quote to store as evidence), or None.

    An exact (normalised) match keeps the quote. A near match (STT noise) is only accepted when
    QUOTE_FUZZY_MIN of the quote appears verbatim in one segment, and then the segment's OWN
    words are stored, so evidence is always what was really said, never a model's rewording."""
    q = _norm(quote)
    if len(q) < 3:
        return None
    ordered = sorted(segments, key=lambda s: 0 if s["idx"] == hint_idx else 1)
    for seg in ordered:
        if q in _norm(seg["text"]):
            return seg["idx"], quote
    for seg in ordered:  # tolerate small STT differences
        t = _norm(seg["text"])
        if len(t) >= len(q) * 0.6:
            sm = difflib.SequenceMatcher(None, q, t)
            m = sm.find_longest_match(0, len(q), 0, len(t))
            if m.size >= max(12, int(len(q) * QUOTE_FUZZY_MIN)):
                return seg["idx"], seg["text"].strip()[:300]
    return None


def find_quote(quote: str, segments: list, hint_idx=None) -> int | None:
    """Return the index of the segment that really contains `quote` (see ground_quote), or None."""
    hit = ground_quote(quote, segments, hint_idx)
    return hit[0] if hit else None


def coerce_value(item: FlatItem, value):
    """Snap a raw model value onto what the item allows; None if impossible."""
    if value in (None, "", []):
        return None
    if item.type == "radio":
        if isinstance(value, list):
            value = value[0] if value else None
        return match_option(value, item.options) if item.options else str(value)
    if item.type == "checkbox":
        vals = value if isinstance(value, list) else [value]
        out = []
        for v in vals:
            m = match_option(v, item.options) if item.options else str(v)
            if m and m not in out:
                out.append(m)
        return out or None
    if item.type == "freetext":
        return ", ".join(map(str, value)) if isinstance(value, list) else str(value).strip()
    return None


def parse_transcript(text: str, source: str = "upload", start: int = 0) -> list[dict]:
    """Split a transcript into numbered segments. Accepts Reonic's JSON format
    ({"segments": [{"timeSeconds", "speaker", "text"}]}), 'Speaker: text' lines,
    timestamps, or plain paragraphs."""
    stripped = (text or "").lstrip()
    if stripped[:1] in "{[":
        try:
            import json as _json
            data = _json.loads(stripped)
            rows = data.get("segments") if isinstance(data, dict) else data
            if isinstance(rows, list):
                return [{"idx": start + n, "speaker": str(r.get("speaker") or ""), "text": str(r.get("text") or "").strip(),
                         "source": source, "t": r.get("timeSeconds")}
                        for n, r in enumerate(x for x in rows if isinstance(x, dict) and x.get("text"))]
        except ValueError:
            pass
    segs, idx = [], start
    for raw in re.split(r"\n+", text or ""):
        line = raw.strip()
        if not line:
            continue
        line = re.sub(r"^\[?\(?\d{1,2}:\d{2}(:\d{2})?\)?\]?\s*[-–]?\s*", "", line)
        m = re.match(r"^([A-Za-zÄÖÜäöüß .\-]{2,30}):\s*(.+)$", line)
        speaker, body = (m.group(1).strip(), m.group(2).strip()) if m else ("", line)
        segs.append({"idx": idx, "speaker": speaker, "text": body, "source": source})
        idx += 1
    return segs


def _clean_box(raw) -> list[int] | None:
    """Validate normalized [ymin, xmin, ymax, xmax] bounding box in 0..1000."""
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        return None
    try:
        vals = [int(round(float(v))) for v in raw]
    except (TypeError, ValueError):
        return None
    y1, x1, y2, x2 = [max(0, min(1000, v)) for v in vals]
    if y2 - y1 < 15 or x2 - x1 < 15:
        return None
    return [y1, x1, y2, x2]


def photo_boxes(analysis: dict | None) -> list[dict]:
    """Return validated visual callout boxes from a photo's risks and observations."""
    if not isinstance(analysis, dict):
        return []
    boxes: list[dict] = []
    seen: set[tuple] = set()
    for r in analysis.get("risks") or []:
        if not isinstance(r, dict):
            continue
        box = _clean_box(r.get("box_2d"))
        text = str(r.get("text") or "").strip()[:140]
        if not box or not text:
            continue
        level = r.get("level") if r.get("level") in FLAG_LEVELS else "medium"
        key = (tuple(box), _norm(text)[:40])
        if key not in seen:
            seen.add(key)
            boxes.append({"box": box, "label": text, "level": level})
    for o in analysis.get("observations") or []:
        if not isinstance(o, dict):
            continue
        box = _clean_box(o.get("box_2d"))
        detail = str(o.get("detail") or _fmt(o.get("value")) or "").strip()[:140]
        if not box or not detail:
            continue
        key = (tuple(box), _norm(detail)[:40])
        if key not in seen:
            seen.add(key)
            boxes.append({"box": box, "label": detail, "level": "info", "item_id": str(o.get("item_id") or "")})
    return boxes[:6]


def photo_specs(analysis: dict | None) -> list[dict]:
    """Return sanitized OCR specs read from type plates, inverters, or meters."""
    if not isinstance(analysis, dict):
        return []
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for sp in analysis.get("specs") or []:
        if not isinstance(sp, dict):
            continue
        label = str(sp.get("label") or "").strip()[:48]
        val = str(sp.get("value") or "").strip()[:120]
        if not label or not val:
            continue
        key = (label.lower(), val.lower())
        if key not in seen:
            seen.add(key)
            out.append({"label": label, "value": val})
    return out[:8]


def _items_for_prompt(items: list[FlatItem], blocks_off: set = frozenset(),
                      open_slot_ids: set[str] | None = None) -> tuple[list, list]:
    items = [i for i in items if i.block_id not in blocks_off]  # only what this project's visit covers
    answerable = [i.brief() for i in items if i.type in ANSWERABLE]
    all_slots = [i for i in items if i.type == "image"]
    if open_slot_ids:
        filtered = [i.brief() for i in all_slots if i.id in open_slot_ids]
        slots = filtered or [i.brief() for i in all_slots]
    else:
        slots = [i.brief() for i in all_slots]
    return answerable, slots


# ── model steps ───────────────────────────────────────────────────────────

async def analyze_photo(visit: Visit, name: str, focus: FlatItem | None = None,
                        fast: bool = False, language: str = "English", live_frame: bool = False) -> dict:
    import json as _json
    photo = visit.photos[name]
    open_slots = None
    if fast and visit.result.get("items"):
        open_slots = {
            iid for iid, r in visit.result["items"].items()
            if r.get("status") in OPEN_STATUSES
        }
        if focus is not None and focus.type == "image":
            open_slots.add(focus.id)
    answerable, slots = _items_for_prompt(visit.items, visit.blocks_off, open_slot_ids=open_slots)
    is_frame = bool(fast or live_frame or (focus is not None and focus.type == "image"))
    system = PHOTO_SYSTEM
    if focus is not None and focus.type == "image":
        system = FRAME_SYSTEM.replace("{focus}", f'"{focus.label}" (item {focus.id})')
    elif fast or live_frame:
        system = FRAME_SYSTEM.replace("{focus}", "any open checklist photo slot")
    if language and language != "English":
        system += (
            f'\nWrite "caption", "coach", and risk "text" naturally in {language}. '
            f'Keep observation "value" as the exact allowed option string from the schema.'
        )
    parts = [
        f"Image slots:\n{_json.dumps(slots, ensure_ascii=False)}",
        f"Answerable items:\n{_json.dumps(answerable, ensure_ascii=False)}",
        f"Photo file name: {name}",
        ("image", photo["bytes"]),
    ]
    analysis = await gemini.ask_json(
        system,
        parts,
        model=gemini.FAST_MODEL if fast else None,
        response_schema=FRAME_JSON_SCHEMA if is_frame else PHOTO_JSON_SCHEMA,
    )
    if not isinstance(analysis, dict):
        analysis = {}
    photo["analysis"] = analysis
    return analysis


async def extract_answers(visit: Visit, segments: list, fast: bool = False) -> dict:
    import json as _json
    if not segments:
        return {"answers": [], "risks": []}
    answerable, _ = _items_for_prompt(visit.items, visit.blocks_off)
    numbered = "\n".join(f"[{s['idx']}] {s['speaker'] + ': ' if s['speaker'] else ''}{s['text']}" for s in segments)
    out = await gemini.ask_json(
        TRANSCRIPT_SYSTEM,
        [
            f"Checklist items:\n{_json.dumps(answerable, ensure_ascii=False)}",
            f"Transcript:\n{numbered}",
        ],
        model=gemini.FAST_MODEL if fast else None,
        response_schema=TRANSCRIPT_JSON_SCHEMA,
    )
    return out if isinstance(out, dict) else {"answers": [], "risks": []}


async def extract_live_transcript(visit: Visit, fast: bool = False) -> int:
    """Extract checklist answers & risks from live call STT segments that the voice agent
    didn't explicitly pass to record_answer (e.g. when a homeowner answers 3 items in one breath)."""
    live_segs = [s for s in visit.segments if s.get("source") == "live" and s.get("text")]
    if not live_segs:
        return 0
    max_idx = max(int(s["idx"]) for s in live_segs)
    if max_idx <= visit.live_extracted_up_to:
        return 0

    out = await extract_answers(visit, live_segs, fast=fast)
    by_id = {i.id: i for i in visit.items}

    existing_keys = set()
    live_explicit_ids = set()
    for a in visit.transcript_answers + visit.live_answers:
        iid = str(a.get("item_id") or "")
        it = by_id.get(iid)
        val = coerce_value(it, a.get("value")) if it else None
        if val is not None:
            existing_keys.add((iid, _fmt(val).lower()))
    for a in visit.live_answers:
        iid = str(a.get("item_id") or "")
        if iid:
            live_explicit_ids.add(iid)

    added = 0
    for a in out.get("answers") or []:
        if not isinstance(a, dict):
            continue
        iid = str(a.get("item_id") or "")
        it = by_id.get(iid)
        if not it or it.type not in ANSWERABLE:
            continue
        # Never clobber items already explicitly marked not possible or answered via record_answer
        if iid in visit.skips or (it.type != "checkbox" and iid in live_explicit_ids):
            continue
        val = coerce_value(it, a.get("value"))
        if val is None:
            continue
        hit = ground_quote(a.get("quote", ""), visit.segments, a.get("segment"))
        if hit is None:
            continue
        key = (iid, _fmt(val).lower())
        if key in existing_keys:
            continue
        seg, quote = hit
        conf = round(min(0.75, max(0.3, float(a.get("confidence") or 0.7))), 2)
        entry = {
            "item_id": iid,
            "value": val,
            "segment": seg,
            "quote": quote,
            "confidence": conf,
        }
        if a.get("translation"):
            entry["translation"] = str(a["translation"])
        visit.transcript_answers.append(entry)
        existing_keys.add(key)
        added += 1

    seen_risks = {_norm(r.get("text", ""))[:60] for r in visit.transcript_risks if isinstance(r, dict)}
    risks_added = 0
    for r in out.get("risks") or []:
        if not isinstance(r, dict) or not r.get("text"):
            continue
        rk = _norm(str(r["text"]))[:60]
        if rk and rk not in seen_risks:
            seen_risks.add(rk)
            visit.transcript_risks.append({
                "level": r.get("level") if r.get("level") in FLAG_LEVELS else "medium",
                "text": str(r["text"]).strip(),
                "segment": r.get("segment"),
            })
            risks_added += 1

    visit.live_extracted_up_to = max_idx
    if added or risks_added:
        visit.log(f"Live conversation pass: +{added} answer(s) captured")
        fuse(visit)
    elif not visit.deleted and callable(visit._persist):
        try:
            visit._persist(visit)
        except Exception as exc:
            log.warning("visit %s persist failed: %s", visit.id, exc)
    return added


# ── grounding + fusion ────────────────────────────────────────────────────

def _photo_candidates(visit: Visit, by_id: dict) -> tuple[dict, dict]:
    """-> (answer candidates per item, slot candidates per image item)."""
    answers: dict = {}
    slots: dict = {}
    for name, p in visit.photos.items():
        a = p.get("analysis") or {}
        q = a.get("quality") or {}
        usable = bool(q.get("usable", True))
        issues = q.get("issues") or []
        pinned = visit.photo_slots.get(name)
        if pinned:
            item = by_id.get(pinned)
            if item and item.type == "image":
                slots.setdefault(item.id, []).append({"file": name, "fit": 1.0, "usable": usable,
                                                      "issues": issues, "pinned": True})
        else:
            for s in a.get("slots") or []:
                item = by_id.get(str(s.get("item_id")))
                fit = float(s.get("fit") or 0)
                if item and item.type == "image" and fit >= SLOT_MIN_FIT:
                    slots.setdefault(item.id, []).append({"file": name, "fit": fit, "usable": usable,
                                                          "issues": issues})
        for o in a.get("observations") or []:
            item = by_id.get(str(o.get("item_id")))
            if not item or item.type not in ANSWERABLE:
                continue
            val = coerce_value(item, o.get("value"))
            if val is None:
                continue
            conf = float(o.get("confidence") or 0.5) * (1.0 if usable else 0.6)
            ev = {"type": "photo", "file": name, "detail": o.get("detail", "")}
            box = _clean_box(o.get("box_2d"))
            if box:
                ev["box_2d"] = box
            answers.setdefault(item.id, []).append({
                "source": "photo", "value": val, "confidence": round(conf, 2),
                "evidence": ev})
    return answers, slots


def _transcript_candidates(visit: Visit, by_id: dict) -> dict:
    out: dict = {}
    for a in visit.transcript_answers + visit.live_answers:
        item = by_id.get(str(a.get("item_id")))
        if not item or item.type not in ANSWERABLE:
            continue
        val = coerce_value(item, a.get("value"))
        if val is None:
            continue
        hit = ground_quote(a.get("quote", ""), visit.segments, a.get("segment"))
        if hit is None:  # ungrounded: the quote is not in the conversation
            log.info("dropped ungrounded answer for %s: %r", item.id, a.get("quote"))
            continue
        seg, quote = hit
        ev = {"type": "transcript", "segment": seg, "quote": quote}
        if a.get("translation"):
            ev["translation"] = a["translation"]
        out.setdefault(item.id, []).append({
            "source": "conversation", "value": val,
            "confidence": round(float(a.get("confidence") or 0.6), 2), "evidence": ev})
    return out


def _is_weak(v) -> bool:
    vals = v if isinstance(v, list) else [v]
    return all(str(x).lower() in WEAK_VALUES for x in vals)


def _same(a, b) -> bool:
    if isinstance(a, list) or isinstance(b, list):
        sa = set(a if isinstance(a, list) else [a])
        sb = set(b if isinstance(b, list) else [b])
        return bool(sa & sb) or sa <= sb or sb <= sa
    return str(a).lower() == str(b).lower()


def _fuse_answer(item: FlatItem, cands: list) -> dict:
    if not cands:
        return {"value": None, "status": "missing", "evidence": [], "confidence": 0.0}
    strong = [c for c in cands if not _is_weak(c["value"])] or cands
    # On equal confidence, prefer the later segment/candidate (e.g. a live self-correction).
    def _rank_key(pair):
        idx, c = pair
        seg = c.get("evidence", {}).get("segment")
        return (c["confidence"], int(seg) if isinstance(seg, int) else -1, idx)

    best = lambda cs: max(enumerate(cs), key=_rank_key)[1]  # noqa: E731

    if item.type == "freetext":
        texts, ev, conf = [], [], 0.0
        for c in sorted(cands, key=lambda c: -c["confidence"]):
            if c["value"] not in texts:
                texts.append(c["value"])
            ev.append(c["evidence"])
            conf = max(conf, c["confidence"])
        status = "filled" if conf >= FILLED_MIN_CONF else "needs human"
        return {"value": "; ".join(texts[:3]), "status": status, "evidence": ev, "confidence": round(conf, 2)}

    photo = [c for c in strong if c["source"] == "photo"]
    talk = [c for c in strong if c["source"] == "conversation"]
    evidence = [c["evidence"] for c in strong]

    if photo and talk:
        p, t = best(photo), best(talk)
        if _same(p["value"], t["value"]):
            value = p["value"]
            if item.type == "checkbox":
                value = sorted(set(p["value"]) | set(t["value"]))
            conf = 1 - (1 - p["confidence"]) * (1 - t["confidence"])
            return {"value": value, "status": "filled", "evidence": evidence, "confidence": round(conf, 2)}
        # disagreement: a clear photo usually wins, but a human must confirm
        winner = p if p["confidence"] >= 0.5 else t
        seg = t["evidence"].get("segment")
        note = (f'Photo {p["evidence"]["file"]} suggests "{_fmt(p["value"])}", '
                f'but the conversation (segment {seg}) says "{_fmt(t["value"])}".')
        return {"value": winner["value"], "status": "conflict", "evidence": evidence,
                "confidence": 0.4, "note": note, "conflict_choices": [
                    {"source": "photo", "value": p["value"], "file": p["evidence"]["file"]},
                    {"source": "conversation", "value": t["value"], "segment": seg},
                ]}

    # Photo-vs-photo disagreement on a radio question: surface conflict instead of silently dropping one
    if photo and not talk and item.type == "radio":
        p_sorted = [c for _, c in sorted(enumerate(photo), key=_rank_key, reverse=True)]
        top = p_sorted[0]
        disagree = [c for c in p_sorted[1:] if c["confidence"] >= FILLED_MIN_CONF and not _same(c["value"], top["value"])]
        if top["confidence"] >= FILLED_MIN_CONF and disagree:
            other = disagree[0]
            note = (f'Photo {top["evidence"]["file"]} suggests "{_fmt(top["value"])}", '
                    f'but photo {other["evidence"]["file"]} suggests "{_fmt(other["value"])}".')
            return {"value": top["value"], "status": "conflict", "evidence": evidence,
                    "confidence": 0.4, "note": note, "conflict_choices": [
                        {"source": "photo", "value": top["value"], "file": top["evidence"]["file"]},
                        {"source": "photo", "value": other["value"], "file": other["evidence"]["file"]},
                    ]}

    c = best(strong)
    agree = [x for x in strong if _same(x["value"], c["value"])]
    conf = c["confidence"]
    for x in agree[1:]:
        conf = 1 - (1 - conf) * (1 - x["confidence"] * 0.5)
    status = "filled" if conf >= FILLED_MIN_CONF and not _is_weak(c["value"]) else "needs human"
    out = {"value": c["value"], "status": status, "evidence": [x["evidence"] for x in agree],
           "confidence": round(conf, 2)}
    if status == "needs human":
        out["note"] = "Low confidence or only an unsure answer, please confirm."
    return out


def _fuse_slot(item: FlatItem, cands: list) -> dict:
    if not cands:
        return {"value": [], "status": "missing", "evidence": [], "confidence": 0.0}
    cands = sorted(cands, key=lambda c: (-int(c["usable"]), -c["fit"]))
    good = [c for c in cands if c["usable"]]
    files = [c["file"] for c in (good or cands)][:4]
    ev = [{"type": "photo", "file": f} for f in files]
    if good:
        return {"value": files, "status": "filled", "evidence": ev,
                "confidence": round(max(c["fit"] for c in good), 2)}
    issues = sorted({i for c in cands for i in c["issues"]})
    return {"value": files, "status": "needs human", "evidence": ev, "confidence": 0.3,
            "note": f"Photo exists but is not usable ({', '.join(issues) or 'quality'}): retake."}


def _fmt(v) -> str:
    return ", ".join(v) if isinstance(v, list) else str(v)


def _absent_things(items: list[FlatItem], values: dict) -> dict:
    """Implied conditions: when "Is there a solar thermal system?" (or German "Gibt es eine …?") is
    answered "No" / "Nein", the photo slots of that segment about that thing don't apply."""
    out: dict = {}
    for it in items:
        if it.type != "radio":
            continue
        val = str(values.get(it.id) or "").strip().lower()
        lbl = it.label.strip().lower()
        m = re.match(r"^is there an? (.+?)\??$", lbl)
        if m and val in ("no", "nein"):
            out.setdefault(it.segment, []).append(m.group(1))
            continue
        m_de = re.match(r"^(?:gibt es|ist) ein(?:e|en)? (.+?)(?: vorhanden)?\??$", lbl)
        if m_de and val in ("nein", "no"):
            out.setdefault(it.segment, []).append(m_de.group(1))
    return out


def fuse(visit: Visit) -> dict:
    items = visit.items
    by_id = {i.id: i for i in items}
    photo_ans, slot_cands = _photo_candidates(visit, by_id)
    talk_ans = _transcript_candidates(visit, by_id)

    raw: dict = {}
    for it in items:
        if it.type in ("title", "description"):
            continue
        if it.type == "signature":
            sig = visit.signatures.get(it.id)
            if sig:
                signer = sig.get("signer", "")
                raw[it.id] = {
                    "value": f"Signed by {signer}" if signer else "Signed",
                    "status": "filled",
                    "evidence": [{"type": "signature", "item_id": it.id, "signer": signer, "ts": sig["ts"]}],
                    "confidence": 1.0,
                    "signed": True,
                }
            else:
                raw[it.id] = {"value": None, "status": "needs human", "evidence": [], "confidence": 0.0,
                              "note": "Left for the customer to sign."}
        elif it.type == "image":
            raw[it.id] = _fuse_slot(it, slot_cands.get(it.id, []))
        else:
            raw[it.id] = _fuse_answer(it, photo_ans.get(it.id, []) + talk_ans.get(it.id, []))
        skip = visit.skips.get(it.id)
        if skip and (skip.get("source") == "human" or raw[it.id]["status"] in ("missing", "needs human")):
            if skip.get("source") == "human":
                ev = {"type": "human", "note": f"Not possible: {skip['reason']}"}
            else:
                ev = {"type": "transcript", "segment": skip["segment"], "quote": skip["quote"]}
                if skip.get("translation"):
                    ev["translation"] = skip["translation"]
            raw[it.id] = {"value": raw[it.id]["value"], "status": "not possible",
                          "evidence": [ev] + [e for e in raw[it.id]["evidence"] if e.get("type") == "photo"],
                          "confidence": 0.0, "note": f"Not possible on site: {skip['reason']}"}
        if it.id in visit.overrides:
            o = visit.overrides[it.id]
            raw[it.id] = {"value": o["value"], "status": "filled",
                          "evidence": [{"type": "human", "note": o.get("note", "Corrected by user")}]
                          + [e for e in raw[it.id]["evidence"] if e.get("type") == "photo"],
                          "confidence": 1.0, "corrected": True}

    values = {k: v["value"] for k, v in raw.items()}
    out_items, hidden = {}, []
    not_there = _absent_things(items, values)
    for it in items:
        if it.id not in raw:
            continue
        if (it.block_id in visit.blocks_off or not visible(it, values)
                or (it.type == "image" and any(p in it.label.lower() for p in not_there.get(it.segment, ())))):
            hidden.append(it.id)
            continue
        out_items[it.id] = raw[it.id]

    flags = compute_flags(visit, items, out_items)
    visit.version += 1
    visit.updated = time.time()
    visit.result = {"items": out_items, "flags": flags, "hidden": hidden, "version": visit.version}
    if not visit.deleted and callable(visit._persist):
        try:
            visit._persist(visit)
        except Exception as exc:
            log.warning("visit %s persist failed: %s", visit.id, exc)
    return visit.result


# ── flags ─────────────────────────────────────────────────────────────────

def _val(items_out: dict, *ids):
    for i in ids:
        if i in items_out and items_out[i]["value"] not in (None, [], ""):
            return items_out[i]["value"]
    return None


def _has(v, *needles) -> bool:
    vals = [str(x).lower() for x in (v if isinstance(v, list) else [v])] if v is not None else []
    return any(n.lower() in x for x in vals for n in needles)


def _is(v, *options) -> bool:
    """Exact option match (so "no" doesn't match "not sure")."""
    vals = [str(x).strip().lower() for x in (v if isinstance(v, list) else [v])] if v is not None else []
    return any(o.lower() in vals for o in options)


def compute_flags(visit: Visit, items: list[FlatItem], out: dict) -> list[dict]:
    flags: list[dict] = []

    def add(level, text, item=None, source="rule"):
        level = level if level in FLAG_LEVELS else "medium"  # model output never reaches the UI raw
        key = _norm(text)[:60]
        if any(_norm(f["text"])[:60] == key for f in flags):
            return
        f = {"level": level, "text": text, "source": source}
        if item:
            f["item_id"] = item
        flags.append(f)

    # domain rules (Reonic's rules of thumb). Questions are found by English or German wording,
    # so the rules work for Reonic's EN/DE checklists (uuid ids) as well as our sample checklist.
    by_label = {i.id: i.label.lower() for i in items}

    def find_any(*patterns):
        for words in patterns:
            for iid, r in out.items():
                if all(w in by_label.get(iid, "") for w in words) and r["value"] not in (None, [], ""):
                    return iid, r["value"]
        return None, None

    iid, tiles = find_any(("tile type",), ("dacheindeckung",), ("ziegel",), ("dachbelag",))
    if _has(tiles, "fibre cement", "fiber cement", "eternit", "asbestos", "faserzement", "wellasbest", "asbest"):
        add("high", "Corrugated fibre cement roof: possible asbestos. Check before planning PV.", iid)
    iid, cab = find_any(("meter cabinet condition",), ("zählerschrank", "zustand"), ("zählerplatz", "zustand"))
    rid, repl = find_any(("meter cabinet replacement",), ("zählerschrank", "austausch"), ("zählerschrank", "erneuer"))
    if _has(cab, "old", "alt", "holz", "schraubsicherung"):
        add("high", "Old meter cabinet (wooden board / screw-in fuses): replacement likely needed before PV or heat pump.", iid)
        if _is(repl, "no", "nein"):
            add("high", "Meter cabinet looks old but replacement is marked 'no'. Confirm.", rid)
    elif _is(repl, "yes", "ja"):
        add("high", "Meter cabinet replacement needed: include it in the offer (one of the most expensive surprises).", rid)
    iid, space = find_any(("free meter space",), ("freier zählerplatz",), ("zählerplatz", "frei"))
    if _is(space, "no", "nein"):
        add("high", "No free meter space: an extra meter (PV / heat-pump tariff) will not fit.", iid)
    _, products = find_any(("products", "interested"), ("produkte", "interess"), ("gewünschte", "produkt"))
    wants_hp = products is None or _has(products, "heat pump", "wärmepumpe")  # Reonic: the project decides, the block is in scope
    if wants_hp:
        iid, hw = find_any(("hot water", "suppl"), ("warmwasser",))
        if hw is not None and not _has(hw, "tank", "speicher"):
            add("medium", "No hot-water tank: the heat pump will need a new tank (space + cost).", iid)
        _, car = find_any(("electric car",), ("elektroauto",), ("e-auto",))
        ev = _has(products, "wallbox") or _has(car, "yes", "planned", "ja", "geplant")
        fid, fuse_v = find_any(("main fuse",), ("hauptsicherung",), ("sls",))
        if ev and (fuse_v is None or _has(fuse_v, "35", "not visible", "nicht sichtbar")):
            add("medium", "Heat pump + wallbox/EV: verify main fuse capacity (often behind a closed cover).", fid)
        for iid, r in out.items():
            lbl = by_label.get(iid, "")
            if ("neighbour" in lbl or "neighbor" in lbl or "nachbar" in lbl) and _has(r["value"], "< 3", "< 5", "unter 3", "unter 5"):
                add("medium", f"Heat pump outdoor unit {_fmt(r['value'])} from the neighbours: check noise limits.", iid)
                break
    iid, existing = find_any(("existing systems",), ("bestandsanlage",), ("vorhandene anlage",))
    if _has(existing, "existing pv", "solar thermal", "wallbox", "battery", "pv", "solarthermie", "speicher"):
        if not _is(existing, "none", "keine"):
            add("medium", f"Existing system on site ({_fmt(existing)}): plan must integrate or remove it.", iid)
    for patterns, what in (
        ((("solar thermal system",), ("solarthermie",)), "solar thermal system"),
        ((("existing pv",), ("bestehende pv",), ("vorhandene pv",)), "PV system"),
    ):
        iid, v = find_any(*patterns)
        if _is(v, "yes", "ja"):
            add("medium", f"Existing {what} on site: the plan must integrate or remove it.", iid)
    iid, acc = find_any(("access problems",), ("zugangsproblem",), ("einbringung",))
    if _is(acc, "yes", "ja"):
        add("medium", "Access problems reported: check the indoor unit and battery fit through doors/stairs.", iid)
    iid, obstacles = find_any(("roof obstacles",), ("störflächen",), ("dachhindernis",))
    if obstacles and not _has(obstacles, "none", "keine"):
        add("low", f"Roof obstacles ({_fmt(obstacles)}) reduce usable area and cause shading.", iid)
    iid, v = find_any(("scaffolding", "put up"), ("gerüst",))
    if _is(v, "no", "nein"):
        add("medium", "Scaffolding can't be put up: roof access needs another solution (cost, safety).", iid)
    iid, v = find_any(("listed",), ("denkmalschutz",))
    if _is(v, "yes", "ja"):
        add("high", "Listed building (heritage protection): a permit is needed before PV can be planned.", iid)
    iid, v = find_any(("ownership",), ("eigentümer",))
    if _has(v, "not the owner", "nicht eigentümer", "mieter"):
        add("medium", "Customer is not the owner: the owner's consent is needed.", iid)
    iid, v = find_any(("competing offer",), ("vergleichsangebot",), ("gegenangebot",))
    if _is(v, "yes", "ja"):
        add("low", "Competing offer received: tell sales to follow up quickly.", iid)

    # model-reported risks (photo + conversation). A planner needs the few that matter, not one per
    # photo: skip low ones, keep the worst per photo, and skip a topic a rule above already raised.
    rank = {"high": 0, "medium": 1, "low": 2}
    # one topic = words that mean the same thing for the planner (a rule may say "listed", the photo
    # "monument protection", the conversation "heritage-listed")
    topics = (("meter cabinet", "meter enclosure", "wooden board", "screw-in fuse", "screw fuse", "zählerschrank"),
              ("asbestos", "fibre cement", "fiber cement", "faserzement", "wellasbest"), ("solar thermal", "solarthermie"),
              ("hot water tank", "hot-water tank", "storage cylinder", "warmwasserspeicher"), ("main fuse", "3x35", "3 x 35", "hauptsicherung"),
              ("scaffold", "gerüst"), ("listed", "heritage", "monument", "denkmal"), ("owner", "tenant", "landlord", "eigentümer"),
              ("neighbour", "neighbor", "noise", "ta lärm", "nachbar"))

    def covered(text: str) -> bool:
        t = text.lower()
        return any(any(w in t for w in group) and any(any(w in f["text"].lower() for w in group) for f in flags)
                   for group in topics)

    model_risks = []
    for name, p in visit.photos.items():
        rs = [r for r in (p.get("analysis") or {}).get("risks") or [] if r.get("text") and r.get("level") != "low"]
        if rs:
            r = min(rs, key=lambda r: rank.get(r.get("level"), 1))
            model_risks.append((r.get("level", "medium"), f'{r["text"]} (photo {name})', "photo"))
    for r in visit.transcript_risks:
        if r.get("text") and r.get("level") != "low":
            seg = r.get("segment")
            model_risks.append((r.get("level", "medium"),
                                r["text"] + (f" (conversation, segment {seg})" if seg is not None else ""), "conversation"))
    for level, text, source in sorted(model_risks, key=lambda x: rank.get(x[0], 1)):
        if not covered(text):
            add(level, text, source=source)

    # conflicts, gaps, retakes
    by_id = {i.id: i for i in items}
    for iid, r in out.items():
        if r["status"] == "conflict":
            add("high", f'Conflict on "{by_id[iid].label}": {r.get("note", "")}', iid, source="fusion")
    missing_photos = [by_id[i].label.replace("Photo: ", "") for i, r in out.items()
                      if by_id[i].type == "image" and r["status"] == "missing"]
    if missing_photos:
        add("medium", "Missing photos: " + "; ".join(missing_photos), source="gaps")
    retakes = [by_id[i].label.replace("Photo: ", "") for i, r in out.items()
               if by_id[i].type == "image" and r["status"] == "needs human"]
    if retakes:
        add("medium", "Photos to retake (quality): " + "; ".join(retakes), source="gaps")
    for i, r in out.items():
        if r["status"] == "not possible":
            add("medium", f'Not done on site: "{by_id[i].label}". {visit.skips[i]["reason"]}', i, source="gaps")
    missing = [by_id[i].label for i, r in out.items()
               if by_id[i].type in ANSWERABLE and r["status"] == "missing"]
    if missing:
        add("low", f"{len(missing)} questions not covered yet: " + "; ".join(missing[:6])
            + ("…" if len(missing) > 6 else ""), source="gaps")
    order = {"high": 0, "medium": 1, "low": 2}
    flags.sort(key=lambda f: order.get(f["level"], 3))
    return flags


# ── public operations ─────────────────────────────────────────────────────

async def run_batch(visit: Visit) -> dict:
    names = list(visit.photos)
    visit.progress = {"stage": "photos", "done": 0, "total": len(names) + 1}
    visit._active_photo_jobs += 1
    visit.log(f"Analyzing {len(names)} photos and the conversation…")
    labels = {i.id: i.label for i in visit.items}

    async def one(name):
        if visit.deleted:
            return
        try:
            a = await analyze_photo(visit, name)
            q = (a.get("quality") or {})
            slot = ", ".join(labels.get(s.get("item_id"), str(s.get("item_id", "?")))
                             for s in a.get("slots") or []) or "no slot"
            visit.log(f"{name}: {a.get('caption', '')} → {slot}" + ("" if q.get("usable", True)
                      else f" (unusable: {', '.join(q.get('issues') or [])})"))
        except Exception as exc:
            visit.log(f"{name}: analysis failed ({exc})", "error")
        if visit.deleted:
            return
        visit.progress["done"] += 1
        fuse(visit)

    async def talk():
        if visit.deleted:
            return
        try:
            t = await extract_answers(visit, [s for s in visit.segments if s["source"] == "upload"])
            visit.transcript_answers = t.get("answers") or []
            visit.transcript_risks = t.get("risks") or []
            visit.log(f"Conversation: {len(visit.transcript_answers)} answers extracted")
        except Exception as exc:
            visit.log(f"Conversation analysis failed ({exc})", "error")
        if visit.deleted:
            return
        visit.progress["done"] += 1
        fuse(visit)

    try:
        await asyncio.gather(talk(), *(one(n) for n in names))
    finally:
        visit._active_photo_jobs = max(0, visit._active_photo_jobs - 1)
    if visit.deleted:
        return visit.result
    if visit._active_photo_jobs == 0:
        visit.progress["stage"] = "done"
    res = fuse(visit)
    s = status_counts(visit)
    visit.log(f"Checklist ready: {s['filled']} filled, {s['missing']} missing, "
              f"{s['conflict']} conflicts, {s['needs human']} need a human.", "done")
    return res


def add_photo(visit: Visit, name: str, data: bytes, source: str = "upload") -> str:
    if len(visit.photos) >= MAX_PHOTOS_PER_VISIT:
        raise ValueError(f"this visit already has {MAX_PHOTOS_PER_VISIT} photos")
    clean = os.path.basename((name or "photo.jpg").replace("\\", "/")).strip()
    name = clean if clean and clean not in (".", "..") else "photo.jpg"
    base, n = name, 2
    while name in visit.photos:
        stem, _, ext = base.rpartition(".")
        name = f"{stem or base}_{n}.{ext or 'jpg'}"
        n += 1
    visit.photos[name] = {"bytes": gemini.prepare_image(data), "source": source, "analysis": None}
    return name


def set_photo_slot(visit: Visit, name: str, item_id: str | None) -> dict:
    """Pin a photo to a specific image slot, or pass None to restore automatic AI placement."""
    if name not in visit.photos:
        raise KeyError(name)
    if item_id in (None, ""):
        visit.photo_slots.pop(name, None)
        visit.log(f'Reset photo "{name}" to automatic slot')
    else:
        item = next((i for i in visit.items if i.id == item_id), None)
        if item is None or item.type != "image":
            raise ValueError(f"{item_id} is not a photo slot")
        visit.photo_slots[name] = item.id
        visit.log(f'Assigned photo "{name}" → "{item.label}"')
    return fuse(visit)


def delete_photo(visit: Visit, name: str) -> dict:
    """Remove a photo from a visit and re-fuse the checklist."""
    if name not in visit.photos:
        raise KeyError(name)
    visit.photos.pop(name, None)
    visit.photo_slots.pop(name, None)
    visit.log(f'Deleted photo "{name}"')
    return fuse(visit)


def correct(visit: Visit, item_id: str, value, note: str = "Corrected by user") -> dict:
    item = next((i for i in visit.items if i.id == item_id), None)
    if item is None:
        raise KeyError(item_id)
    if value in (None, "", []):
        visit.overrides.pop(item_id, None)
        visit.skips.pop(item_id, None)
        visit.log(f'Cleared correction on "{item.label}"')
    else:
        if item.type not in ANSWERABLE:  # photo / signature items need real evidence, not a typed value
            raise ValueError(f"{item_id} is a {item.type} item: add a photo or signature instead of a value")
        v = coerce_value(item, value)
        if v is None:
            raise ValueError(f"{value!r} is not a valid answer for {item_id}")
        visit.skips.pop(item_id, None)
        visit.overrides[item_id] = {"value": v, "ts": time.time(), "note": note}
        visit.log(f'Corrected "{item.label}" → {_fmt(v)}')
    return fuse(visit)


def mark_not_possible_manual(visit: Visit, item_id: str, reason: str) -> dict:
    """Manual UI action: the installer marks an item not possible on site with a reason."""
    item = next((i for i in visit.items if i.id == item_id), None)
    if item is None:
        raise KeyError(item_id)
    if item.type == "signature":
        raise ValueError("signatures cannot be marked not possible")
    clean = (reason or "").strip()[:300]
    if not clean:
        raise ValueError("a reason is required")
    visit.overrides.pop(item_id, None)
    visit.skips[item_id] = {"reason": clean, "source": "human"}
    visit.log(f'Not possible: "{item.label}" ({clean})')
    return fuse(visit)


def _prepare_signature(data: bytes) -> bytes:
    """Validate and re-encode a customer signature PNG (rejects blank, corrupt, or oversized inputs)."""
    if not data or len(data) > MAX_SIGNATURE_BYTES:
        raise ValueError(f"signature larger than {MAX_SIGNATURE_BYTES // (1024 * 1024)} MB")
    try:
        img = Image.open(io.BytesIO(data))
    except Image.DecompressionBombError as exc:
        raise ValueError("signature has too many pixels") from exc
    w, h = img.size
    if w < 10 or h < 10 or w * h > gemini.MAX_IMAGE_PIXELS:
        raise ValueError("invalid signature dimensions")
    rgba = img.convert("RGBA")
    bg = Image.new("RGB", rgba.size, (255, 255, 255))
    bg.paste(rgba, mask=rgba.split()[3])
    lo, hi = bg.convert("L").getextrema()
    if lo == hi:
        raise ValueError("signature is blank")
    bg.thumbnail((1000, 400))
    buf = io.BytesIO()
    bg.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def save_signature(visit: Visit, item_id: str, data: bytes, signer: str = "") -> dict:
    item = next((i for i in visit.items if i.id == item_id), None)
    if item is None:
        raise KeyError(item_id)
    if item.type != "signature":
        raise ValueError(f"{item_id} is not a signature item")
    png = _prepare_signature(data)
    clean_signer = (signer or "").strip()[:120]
    visit.signatures[item_id] = {"bytes": png, "signer": clean_signer, "ts": time.time()}
    visit.log(f'Signed "{item.label}"' + (f" ({clean_signer})" if clean_signer else ""))
    return fuse(visit)


def clear_signature(visit: Visit, item_id: str) -> dict:
    item = next((i for i in visit.items if i.id == item_id), None)
    if item is None:
        raise KeyError(item_id)
    if item.type != "signature":
        raise ValueError(f"{item_id} is not a signature item")
    visit.signatures.pop(item_id, None)
    visit.log(f'Cleared signature on "{item.label}"')
    return fuse(visit)


def status_counts(visit: Visit) -> dict:
    c = {"filled": 0, "missing": 0, "conflict": 0, "needs human": 0, "not possible": 0}
    for r in visit.result["items"].values():
        c[r["status"]] = c.get(r["status"], 0) + 1
    return c


OPEN_STATUSES = ("conflict", "needs human", "missing")

# Items an offer can't be planned without (Reonic's rules of thumb, sample-schema ids):
# before leaving, the agent insists on these once before accepting "not possible".
KEY_ITEMS = {"interested_products", "roof_tile_type", "photo_roof_overview", "meter_cabinet_condition",
             "free_meter_space", "photo_meter_cabinet_open", "main_fuse_rating", "current_heating",
             "hot_water_supply", "photo_heating_type_plate", "distance_to_neighbour"}


def _brief_open(it: FlatItem, r: dict) -> dict:
    d = {"item_id": it.id, "label": it.label, "type": it.type, "status": r["status"],
         "section": it.segment}
    if it.options:
        d["options"] = it.options
    if it.hint:
        d["hint"] = it.hint
    if r.get("note"):
        d["note"] = r["note"]
    if it.required or it.id in KEY_ITEMS:  # Reonic marks what a segment can't be completed without
        d["key"] = True
    return d


def default_blocks_off(schema: dict) -> set:
    """Blocks a site-visit call skips unless the project turns them on: the grid operator
    registration is office paperwork (date of birth, power of attorney), not something to walk."""
    return {b["id"] for b in schema["blocks"] if "registration" in b["title"].lower()}


def script_items(visit: Visit) -> list[tuple[FlatItem, dict]]:
    """The checklist in walk-through order (schema order), visible items only, no signature."""
    res = visit.result["items"]
    return [(it, res[it.id]) for it in visit.items if it.id in res and it.type != "signature"]


def open_segments(visit: Visit) -> list[dict]:
    """Segments with open checklist items, in schema order (for camera-led room switching & UI chips)."""
    segs: dict[str, dict] = {}
    for it, r in script_items(visit):
        entry = segs.setdefault(it.segment, {"segment": it.segment, "open": 0, "total": 0, "first_open_id": None})
        entry["total"] += 1
        if r["status"] in OPEN_STATUSES:
            entry["open"] += 1
            if entry["first_open_id"] is None:
                entry["first_open_id"] = it.id
    return [s for s in segs.values() if s["open"] > 0]


def next_item(visit: Visit, after_item_id: str | None = None, segment: str | None = None) -> dict | None:
    """The next open checklist item in script order. With `segment`, prioritize open items in that
    room/section first. With `after_item_id`, start after that item and wrap around."""
    script = script_items(visit)
    start = 0
    if after_item_id:
        ids = [it.id for it, _ in script]
        if after_item_id in ids:
            start = ids.index(after_item_id) + 1
    ordered = script[start:] + script[:start]
    total = len(script)
    done = sum(1 for _, r in script if r["status"] not in OPEN_STATUSES)
    if segment:
        seg_low = segment.strip().lower()
        for it, r in ordered:
            if r["status"] in OPEN_STATUSES and it.id != after_item_id and seg_low in it.segment.lower():
                d = _brief_open(it, r)
                d["progress"] = f"{done} of {total} done"
                return d
    for it, r in ordered:
        if r["status"] in OPEN_STATUSES and it.id != after_item_id:
            d = _brief_open(it, r)
            d["progress"] = f"{done} of {total} done"
            return d
    return None


def remaining(visit: Visit) -> list[dict]:
    """Every item still open, in script order (for the check before leaving)."""
    return [_brief_open(it, r) for it, r in script_items(visit) if r["status"] in OPEN_STATUSES]


def readiness(visit: Visit) -> dict:
    """Offer-readiness gate for the planner: separates hard offer blockers (missing required/key items,
    unresolved conflicts, unusable photos) from optional remaining gaps."""
    script = script_items(visit)
    blockers: list[dict] = []
    key_total = key_done = optional_open = 0
    for it, r in script:
        is_key = bool(it.required or it.id in KEY_ITEMS)
        st = r["status"]
        if is_key:
            key_total += 1
            if st not in OPEN_STATUSES:
                key_done += 1
        if st == "conflict":
            blockers.append({"item_id": it.id, "label": it.label, "type": it.type,
                             "status": st, "reason": r.get("note") or "Conflicting evidence"})
        elif st == "needs human" and (it.type == "image" or is_key):
            blockers.append({"item_id": it.id, "label": it.label, "type": it.type,
                             "status": st, "reason": r.get("note") or "Needs confirmation"})
        elif st == "missing" and is_key:
            blockers.append({"item_id": it.id, "label": it.label, "type": it.type,
                             "status": st, "reason": "Required for offer planning"})
        elif st in OPEN_STATUSES:
            optional_open += 1

    high_risks = [
        {"text": f["text"], "item_id": f.get("item_id")}
        for f in visit.result.get("flags") or []
        if f.get("level") == "high" and f.get("source") != "fusion"
    ]
    total = len(script)
    done = sum(1 for _, r in script if r["status"] not in OPEN_STATUSES)
    if key_total:
        raw_score = (0.7 * (key_done / key_total) + 0.3 * (done / max(1, total))) * 100
    else:
        raw_score = (done / max(1, total)) * 100 if total else 0
    conflicts_n = sum(1 for b in blockers if b["status"] == "conflict")
    score = max(0, min(100, round(raw_score - conflicts_n * 10)))

    if not blockers:
        status = "needs_review" if high_risks else "ready"
    elif all(b["status"] != "missing" for b in blockers):
        status = "needs_review"
    else:
        status = "blocked"

    return {
        "status": status,
        "score": score,
        "key_done": key_done,
        "key_total": key_total,
        "optional_open": optional_open,
        "blockers": blockers[:15],
        "blocker_count": len(blockers),
        "high_risks": high_risks[:6],
    }


_FOLLOWUP_TPL = {
    "en": {
        "hi": "Hello,",
        "intro": "thank you for the site visit{title}. Before we finalize your offer, could you please send or confirm the following open points?",
        "photos_h": "Photos needed:",
        "questions_h": "Quick confirmations:",
        "retake": "retake needed",
        "confirm": "please confirm",
        "closing": "A quick reply or WhatsApp photo is completely fine. Thank you!",
        "complete": "All site-visit items are complete—no follow-up with the homeowner is needed.",
    },
    "de": {
        "hi": "Guten Tag,",
        "intro": "vielen Dank für den Vor-Ort-Termin{title}. Bevor wir Ihr Angebot fertigstellen, könnten Sie uns bitte noch kurz folgende offenen Punkte schicken oder bestätigen?",
        "photos_h": "Benötigte Fotos:",
        "questions_h": "Kurze Rückfragen:",
        "retake": "bitte neu aufnehmen",
        "confirm": "bitte kurz bestätigen",
        "closing": "Eine kurze Antwort oder Fotos direkt per WhatsApp/E-Mail reichen völlig aus. Vielen Dank!",
        "complete": "Alle Punkte des Vor-Ort-Termins sind vollständig – keine Rückfrage beim Kunden nötig.",
    },
    "es": {
        "hi": "Hola,",
        "intro": "gracias por la visita técnica{title}. Antes de preparar su presupuesto, ¿podría enviarnos o confirmar los siguientes puntos pendientes?",
        "photos_h": "Fotos necesarias:",
        "questions_h": "Confirmaciones rápidas:",
        "retake": "repetir foto",
        "confirm": "por favor confirmar",
        "closing": "Puede responder por aquí o por WhatsApp. ¡Muchas gracias!",
        "complete": "Todos los puntos de la visita están completos; no hace falta seguimiento con el cliente.",
    },
    "fr": {
        "hi": "Bonjour,",
        "intro": "merci pour la visite technique{title}. Avant de finaliser votre devis, pourriez-vous nous envoyer ou confirmer ces derniers points ?",
        "photos_h": "Photos demandées :",
        "questions_h": "Confirmations rapides :",
        "retake": "à reprendre",
        "confirm": "merci de confirmer",
        "closing": "Une simple réponse ou des photos par message suffisent. Merci beaucoup !",
        "complete": "Tous les éléments de la visite sont complets : aucun suivi client nécessaire.",
    },
    "pt": {
        "hi": "Olá,",
        "intro": "obrigado pela visita técnica{title}. Antes de finalizar o seu orçamento, poderia enviar ou confirmar os seguintes pontos em aberto?",
        "photos_h": "Fotos necessárias:",
        "questions_h": "Confirmações rápidas:",
        "retake": "repetir foto",
        "confirm": "por favor confirmar",
        "closing": "Basta responder por mensagem ou WhatsApp. Muito obrigado!",
        "complete": "Todos os pontos da visita estão completos — não é necessário contacto adicional.",
    },
}


def followup_message(visit: Visit, lang: str = "en", label_map: dict[str, str] | None = None) -> dict:
    """Generate a ready-to-send homeowner follow-up message asking only for open photos/questions."""
    code = lang if lang in _FOLLOWUP_TPL else "en"
    tpl = _FOLLOWUP_TPL[code]
    tmap = label_map or {}
    photos: list[str] = []
    questions: list[str] = []
    for it, r in script_items(visit):
        st = r["status"]
        if st not in OPEN_STATUSES:
            continue
        lbl = tmap.get(it.label, it.label)
        clean = re.sub(r"^(Photo|Foto)\s*:\s*", "", lbl, flags=re.I)
        if it.type == "image":
            suffix = f" ({tpl['retake']})" if st == "needs human" else ""
            photos.append(f"{clean}{suffix}")
        else:
            suffix = f" ({tpl['confirm']})" if st in ("conflict", "needs human") else ""
            questions.append(f"{clean}{suffix}")

    if not photos and not questions:
        return {"language": code, "empty": True, "missing_photos": [], "missing_questions": [], "text": tpl["complete"]}

    title_part = f" ({visit.title})" if visit.title else ""
    lines = [tpl["hi"], "", tpl["intro"].format(title=title_part)]
    if photos:
        lines += ["", tpl["photos_h"]] + [f"- {p}" for p in photos[:10]]
    if questions:
        lines += ["", tpl["questions_h"]] + [f"- {q}" for q in questions[:10]]
    lines += ["", tpl["closing"]]
    return {
        "language": code,
        "empty": False,
        "missing_photos": photos,
        "missing_questions": questions,
        "text": "\n".join(lines),
    }


def mark_not_possible(visit: Visit, item_id: str, reason: str, quote: str, translation: str = "") -> dict:
    """The installer says an item can't be done on site; keep why, with their words as evidence."""
    item = next((i for i in visit.items if i.id == item_id), None)
    if item is None:
        raise KeyError(item_id)
    if item.type == "signature":
        raise ValueError("signatures cannot be marked not possible")
    if not (reason or "").strip():
        raise ValueError("a reason is required")
    hit = ground_quote(quote, visit.segments)
    if hit is None:
        raise ValueError("quote not found in what was said")
    seg, quote = hit
    visit.overrides.pop(item_id, None)
    visit.skips[item_id] = {"reason": reason.strip(), "quote": quote, "translation": translation, "segment": seg}
    visit.log(f'Not possible: "{item.label}" ({reason.strip()})')
    return fuse(visit)


def open_items(visit: Visit, limit: int = 5) -> list[dict]:
    """What still needs doing, most valuable first: conflicts, retakes, missing photos, questions."""
    by_id = {i.id: i for i in visit.items}
    rank = {"conflict": 0, "needs human": 1, "missing": 2}
    todo = []
    for iid, r in visit.result["items"].items():
        it = by_id[iid]
        if r["status"] in rank and it.type != "signature":
            todo.append((rank[r["status"]], 0 if it.type == "image" else 1, it, r))
    todo.sort(key=lambda x: (x[0], x[1]))
    return [{"item_id": it.id, "label": it.label, "type": it.type, "status": r["status"],
             "options": it.options, "note": r.get("note", "")} for _, _, it, r in todo[:limit]]


def export(visit: Visit) -> dict:
    """Reonic's suggested output format, keyed by the checklist's own item ids ("codes"), so
    every answer can be written back to Reonic. Choices also carry the ids of the selected
    parts; photo slots of one Image item are grouped under that item, by part id."""
    by_id = {i.id: i for i in visit.items}
    items: dict = {}
    for iid, r in visit.result["items"].items():
        it = by_id[iid]
        d = {"value": r["value"], "status": r["status"], "evidence": [
            {k: v for k, v in e.items() if k in ("type", "file", "segment", "quote", "translation", "note", "signer", "ts", "box_2d")}
            for e in r["evidence"]], "confidence": r["confidence"]}
        if r.get("note"):
            d["note"] = r["note"]
        if it.part_ids and r["value"] not in (None, "", []):
            vals = r["value"] if isinstance(r["value"], list) else [r["value"]]
            d["partIds"] = [it.part_ids[v] for v in vals if v in it.part_ids]
        if it.part:  # one upload slot of a Reonic Image item
            slot = items.setdefault(it.code, {"type": "image", "title": it.label.split(": ")[0], "parts": {}})
            slot["parts"][it.part] = {"title": it.label, **d}
            continue
        items[it.code or iid] = {"type": it.type, "title": it.label, **d}
    specs = {
        name: photo_specs(p.get("analysis"))
        for name, p in visit.photos.items()
        if photo_specs(p.get("analysis"))
    }
    out = {
        "checklist": visit.schema.get("id"),
        "items": items,
        "flags": [{"level": f["level"], "text": f["text"]} for f in visit.result["flags"]],
        "readiness": readiness(visit),
    }
    if specs:
        out["specs"] = specs
    return out
