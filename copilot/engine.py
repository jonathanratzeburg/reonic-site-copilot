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
import logging
import re
import time
import unicodedata
import uuid
from dataclasses import dataclass, field

from . import gemini
from .schema import ANSWERABLE, FlatItem, flatten, match_option, visible

log = logging.getLogger("copilot.engine")

FILLED_MIN_CONF = 0.55
SLOT_MIN_FIT = 0.5
WEAK_VALUES = {"not sure", "not visible", "unknown", "other"}

# ── prompts ───────────────────────────────────────────────────────────────

PHOTO_SYSTEM = """You are an expert solar / heat-pump installer reviewing ONE photo taken during a home site visit in Germany.
Return JSON only:
{
 "caption": "one sentence: what the photo shows",
 "quality": {"usable": true|false, "issues": ["blurry"|"too dark"|"reflection"|"finger in frame"|"partial view"|"too far away"|"wrong subject"]},
 "slots": [{"item_id": "<image slot id>", "fit": 0.0-1.0}],
 "observations": [{"item_id": "<answerable item id>", "value": <option string | list of option strings | short text>, "confidence": 0.0-1.0, "detail": "what in the photo shows this"}],
 "risks": [{"level": "high"|"medium"|"low", "text": "short installer-facing warning"}]
}
Rules:
- Only use item ids from the lists you are given. For radio/checkbox items use the exact option strings.
- Only report what is VISIBLE. Do not guess hidden things (e.g. a fuse rating behind a closed cover -> no observation, or "not visible" if that option exists).
- "usable" is false if the photo could not serve as documentation for its slot.
- Flag easily overlooked risks: possible asbestos (old corrugated fibre cement), old meter cabinets (wooden board, screw-in fuses, no free meter space), missing hot-water tank, tight access, noise distance, roof damage, existing PV/solar thermal/wallbox.
- slots: list at most 2, only with fit >= 0.3."""

TRANSCRIPT_SYSTEM = """You extract checklist answers from a site-visit conversation between an installer/consultant and a homeowner.
The transcript is split into numbered segments like "[12] Homeowner: ...".
Return JSON only:
{
 "answers": [{"item_id": "<id>", "value": <option string | list of option strings | short text>, "segment": <int>, "quote": "<exact words copied from that segment>", "confidence": 0.0-1.0}],
 "risks": [{"level": "high"|"medium"|"low", "text": "short installer-facing warning", "segment": <int>}]
}
Rules:
- Only use the item ids you are given; for radio/checkbox use the exact option strings.
- "quote" MUST be copied verbatim from the segment (5-25 words). No quote, no answer.
- Homeowners are often vague or wrong ("I think it's 10 years old"): lower the confidence accordingly.
- If the homeowner corrects themselves, use the later statement.
- Customer wishes, budget, timing go into free-text items when such items exist."""

FRAME_SYSTEM = PHOTO_SYSTEM + """
This frame comes from a LIVE camera during the visit. The installer is currently trying to capture: {focus}.
Also return "coach": one short spoken sentence for the installer (max 18 words): either confirm what you captured,
or say exactly how to fix the shot (closer, more light, open the cover, avoid reflection...)."""


# ── state ─────────────────────────────────────────────────────────────────

@dataclass
class Visit:
    schema: dict
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    created: float = field(default_factory=time.time)
    photos: dict = field(default_factory=dict)        # name -> {"bytes", "source", "analysis"}
    segments: list = field(default_factory=list)      # [{"idx","speaker","text","source"}]
    transcript_answers: list = field(default_factory=list)
    live_answers: list = field(default_factory=list)  # from the voice agent (record_answer)
    transcript_risks: list = field(default_factory=list)
    overrides: dict = field(default_factory=dict)     # item_id -> {"value","ts","note"}
    result: dict = field(default_factory=lambda: {"items": {}, "flags": []})
    progress: dict = field(default_factory=lambda: {"stage": "idle", "done": 0, "total": 0})
    events: list = field(default_factory=list)        # activity feed for the UI
    version: int = 0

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


def find_quote(quote: str, segments: list, hint_idx=None) -> int | None:
    """Return the index of the segment that really contains `quote` (fuzzy), or None."""
    q = _norm(quote)
    if len(q) < 3:
        return None
    ordered = sorted(segments, key=lambda s: 0 if s["idx"] == hint_idx else 1)
    for seg in ordered:
        if q in _norm(seg["text"]):
            return seg["idx"]
    for seg in ordered:  # tolerate small STT / paraphrase differences
        t = _norm(seg["text"])
        if len(t) >= len(q) * 0.6:
            sm = difflib.SequenceMatcher(None, q, t)
            m = sm.find_longest_match(0, len(q), 0, len(t))
            if m.size >= max(12, int(len(q) * 0.75)):
                return seg["idx"]
    return None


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
    """Split a transcript into numbered segments. Accepts 'Speaker: text' lines,
    timestamps, or plain paragraphs."""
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


def _items_for_prompt(items: list[FlatItem]) -> tuple[list, list]:
    answerable = [i.brief() for i in items if i.type in ANSWERABLE]
    slots = [i.brief() for i in items if i.type == "image"]
    return answerable, slots


# ── model steps ───────────────────────────────────────────────────────────

async def analyze_photo(visit: Visit, name: str, focus: FlatItem | None = None,
                        fast: bool = False, language: str = "English") -> dict:
    import json as _json
    photo = visit.photos[name]
    answerable, slots = _items_for_prompt(visit.items)
    system = PHOTO_SYSTEM
    if focus is not None:
        system = FRAME_SYSTEM.replace("{focus}", f'"{focus.label}" (item {focus.id})')
    elif fast:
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
    analysis = await gemini.ask_json(system, parts, model=gemini.FAST_MODEL if fast else None)
    if not isinstance(analysis, dict):
        analysis = {}
    photo["analysis"] = analysis
    return analysis


async def extract_answers(visit: Visit, segments: list) -> dict:
    import json as _json
    if not segments:
        return {"answers": [], "risks": []}
    answerable, _ = _items_for_prompt(visit.items)
    numbered = "\n".join(f"[{s['idx']}] {s['speaker'] + ': ' if s['speaker'] else ''}{s['text']}" for s in segments)
    out = await gemini.ask_json(TRANSCRIPT_SYSTEM, [
        f"Checklist items:\n{_json.dumps(answerable, ensure_ascii=False)}",
        f"Transcript:\n{numbered}",
    ])
    return out if isinstance(out, dict) else {"answers": [], "risks": []}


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
            answers.setdefault(item.id, []).append({
                "source": "photo", "value": val, "confidence": round(conf, 2),
                "evidence": {"type": "photo", "file": name, "detail": o.get("detail", "")}})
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
        seg = find_quote(a.get("quote", ""), visit.segments, a.get("segment"))
        if seg is None:  # ungrounded: the quote is not in the conversation
            log.info("dropped ungrounded answer for %s: %r", item.id, a.get("quote"))
            continue
        out.setdefault(item.id, []).append({
            "source": "conversation", "value": val,
            "confidence": round(float(a.get("confidence") or 0.6), 2),
            "evidence": {"type": "transcript", "segment": seg, "quote": a.get("quote", "")}})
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
    best = lambda cs: max(cs, key=lambda c: c["confidence"])  # noqa: E731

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
                "confidence": 0.4, "note": note}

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
            raw[it.id] = {"value": None, "status": "needs human", "evidence": [], "confidence": 0.0,
                          "note": "Left for the customer to sign."}
        elif it.type == "image":
            raw[it.id] = _fuse_slot(it, slot_cands.get(it.id, []))
        else:
            raw[it.id] = _fuse_answer(it, photo_ans.get(it.id, []) + talk_ans.get(it.id, []))
        if it.id in visit.overrides:
            o = visit.overrides[it.id]
            raw[it.id] = {"value": o["value"], "status": "filled",
                          "evidence": [{"type": "human", "note": o.get("note", "Corrected by user")}]
                          + [e for e in raw[it.id]["evidence"] if e.get("type") == "photo"],
                          "confidence": 1.0, "corrected": True}

    values = {k: v["value"] for k, v in raw.items()}
    out_items, hidden = {}, []
    for it in items:
        if it.id not in raw:
            continue
        if not visible(it, values):
            hidden.append(it.id)
            continue
        out_items[it.id] = raw[it.id]

    flags = compute_flags(visit, items, out_items)
    visit.version += 1
    visit.result = {"items": out_items, "flags": flags, "hidden": hidden, "version": visit.version}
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


def compute_flags(visit: Visit, items: list[FlatItem], out: dict) -> list[dict]:
    flags: list[dict] = []

    def add(level, text, item=None, source="rule"):
        key = _norm(text)[:60]
        if any(_norm(f["text"])[:60] == key for f in flags):
            return
        f = {"level": level, "text": text, "source": source}
        if item:
            f["item_id"] = item
        flags.append(f)

    # domain rules (Reonic's rules of thumb), keyed on the sample schema ids
    tiles = _val(out, "roof_tile_type")
    if _has(tiles, "fibre cement", "eternit", "asbestos"):
        add("high", "Corrugated fibre cement roof: possible asbestos. Check before planning PV.", "roof_tile_type")
    cab = _val(out, "meter_cabinet_condition")
    if _has(cab, "old"):
        add("high", "Old meter cabinet (wooden board / screw-in fuses): replacement likely needed before PV or heat pump.",
            "meter_cabinet_condition")
        if _has(_val(out, "meter_cabinet_replacement"), "no"):
            add("high", "Meter cabinet looks old but replacement is marked 'no'. Confirm.", "meter_cabinet_replacement")
    if _has(_val(out, "free_meter_space"), "no"):
        add("high", "No free meter space: an extra meter (PV / heat-pump tariff) will not fit.", "free_meter_space")
    products = _val(out, "interested_products")
    wants_hp = _has(products, "heat pump")
    if wants_hp:
        hw = _val(out, "hot_water_supply")
        if hw is not None and not _has(hw, "tank"):
            add("medium", "No hot-water tank: the heat pump will need a new tank (space + cost).", "hot_water_supply")
        ev = _has(products, "wallbox") or _has(_val(out, "electric_car"), "yes", "planned")
        fuse_v = _val(out, "main_fuse_rating")
        if ev and (fuse_v is None or _has(fuse_v, "35", "not visible")):
            add("medium", "Heat pump + wallbox/EV: verify main fuse capacity (often behind a closed cover).",
                "main_fuse_rating")
        if _has(_val(out, "distance_to_neighbour"), "< 3"):
            add("medium", "Outdoor unit < 3 m from the neighbour: check noise limits.", "distance_to_neighbour")
    existing = _val(out, "existing_systems")
    if _has(existing, "existing pv", "solar thermal", "wallbox", "battery"):
        add("medium", f"Existing system on site ({_fmt(existing)}): plan must integrate or remove it.", "existing_systems")
    if _has(_val(out, "access_issues"), "yes"):
        add("medium", "Access problems reported: check the indoor unit and battery fit through doors/stairs.", "access_issues")
    obstacles = _val(out, "roof_obstacles")
    if obstacles and not _has(obstacles, "none"):
        add("low", f"Roof obstacles ({_fmt(obstacles)}) reduce usable area and cause shading.", "roof_obstacles")

    # model-reported risks (photo + conversation), deduped
    for name, p in visit.photos.items():
        for r in (p.get("analysis") or {}).get("risks") or []:
            if r.get("text"):
                add(r.get("level", "medium"), f'{r["text"]} (photo {name})', source="photo")
    for r in visit.transcript_risks:
        if r.get("text"):
            seg = r.get("segment")
            add(r.get("level", "medium"), r["text"] + (f" (conversation, segment {seg})" if seg is not None else ""),
                source="conversation")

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
    visit.log(f"Analyzing {len(names)} photos and the conversation…")

    async def one(name):
        try:
            a = await analyze_photo(visit, name)
            q = (a.get("quality") or {})
            slot = ", ".join(s.get("item_id", "?") for s in a.get("slots") or []) or "no slot"
            visit.log(f"{name}: {a.get('caption', '')} → {slot}" + ("" if q.get("usable", True)
                      else f" (unusable: {', '.join(q.get('issues') or [])})"))
        except Exception as exc:
            visit.log(f"{name}: analysis failed ({exc})", "error")
        visit.progress["done"] += 1
        fuse(visit)

    async def talk():
        try:
            t = await extract_answers(visit, [s for s in visit.segments if s["source"] == "upload"])
            visit.transcript_answers = t.get("answers") or []
            visit.transcript_risks = t.get("risks") or []
            visit.log(f"Conversation: {len(visit.transcript_answers)} answers extracted")
        except Exception as exc:
            visit.log(f"Conversation analysis failed ({exc})", "error")
        visit.progress["done"] += 1
        fuse(visit)

    await asyncio.gather(talk(), *(one(n) for n in names))
    visit.progress["stage"] = "done"
    res = fuse(visit)
    s = status_counts(visit)
    visit.log(f"Checklist ready: {s['filled']} filled, {s['missing']} missing, "
              f"{s['conflict']} conflicts, {s['needs human']} need a human.", "done")
    return res


def add_photo(visit: Visit, name: str, data: bytes, source: str = "upload") -> str:
    base, n = name, 2
    while name in visit.photos:
        stem, _, ext = base.rpartition(".")
        name = f"{stem or base}_{n}.{ext or 'jpg'}"
        n += 1
    visit.photos[name] = {"bytes": gemini.prepare_image(data), "source": source, "analysis": None}
    return name


def correct(visit: Visit, item_id: str, value, note: str = "Corrected by user") -> dict:
    item = next((i for i in visit.items if i.id == item_id), None)
    if item is None:
        raise KeyError(item_id)
    if value in (None, "", []):
        visit.overrides.pop(item_id, None)
        visit.log(f'Cleared correction on "{item.label}"')
    else:
        v = coerce_value(item, value) if item.type in ANSWERABLE else value
        if v is None:
            raise ValueError(f"{value!r} is not a valid answer for {item_id}")
        visit.overrides[item_id] = {"value": v, "ts": time.time(), "note": note}
        visit.log(f'Corrected "{item.label}" → {_fmt(v)}')
    return fuse(visit)


def status_counts(visit: Visit) -> dict:
    c = {"filled": 0, "missing": 0, "conflict": 0, "needs human": 0}
    for r in visit.result["items"].values():
        c[r["status"]] = c.get(r["status"], 0) + 1
    return c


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
    """Reonic's suggested output format."""
    items = {}
    for iid, r in visit.result["items"].items():
        d = {"value": r["value"], "status": r["status"], "evidence": [
            {k: v for k, v in e.items() if k in ("type", "file", "segment", "quote", "note")}
            for e in r["evidence"]], "confidence": r["confidence"]}
        if r.get("note"):
            d["note"] = r["note"]
        items[iid] = d
    return {"checklist": visit.schema.get("id"), "items": items,
            "flags": [{"level": f["level"], "text": f["text"]} for f in visit.result["flags"]]}
