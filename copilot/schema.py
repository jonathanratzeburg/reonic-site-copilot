"""Checklist schema: load, normalize and flatten.

Internal shape (Reonic's Checklist > Block > Segment > Item):

    {"id", "title", "blocks": [
        {"id", "title", "visible_if"?, "segments": [
            {"id", "title", "visible_if"?, "items": [
                {"id", "type", "label", "options"?, "hint"?, "visible_if"?}]}]}]}

Item types: title, description, radio, checkbox, freetext, image, signature.

`normalize()` is tolerant on purpose: Reonic's real checklist/schema.json was not
public at build time, so it accepts common key spellings (blocks/segments/items/
children/fields, label/title/name/question, options/choices/values) and
case-insensitive type names ("Radio", "Checkbox", ...).
"""

from __future__ import annotations

import json
import os
import pathlib
import re
from dataclasses import dataclass, field

ROOT = pathlib.Path(__file__).resolve().parent.parent
SAMPLE_SCHEMA = ROOT / "data" / "schema.sample.json"

ANSWERABLE = {"radio", "checkbox", "freetext"}
TYPES = {"title", "description", "radio", "checkbox", "freetext", "image", "signature"}
_TYPE_ALIASES = {
    "text": "freetext", "free_text": "freetext", "textarea": "freetext", "string": "freetext",
    "select": "radio", "single_choice": "radio", "choice": "radio", "enum": "radio",
    "multi_select": "checkbox", "multiple_choice": "checkbox", "multiselect": "checkbox",
    "photo": "image", "picture": "image", "file": "image", "upload": "image",
    "heading": "title", "header": "title", "info": "description", "paragraph": "description",
    # Reonic's display-only items (installation checklists): nothing to fill out
    "plannedlayout": "description", "datasheets": "description", "componentlist": "description",
    "circuitplan": "description",
}


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")[:60] or "item"


def _first(d: dict, *keys, default=None):
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return default


def _norm_type(t) -> str:
    t = str(t or "").strip().lower().replace("-", "_").replace(" ", "_")
    t = _TYPE_ALIASES.get(t, t)
    return t if t in TYPES else "freetext"


def _norm_options(raw) -> list[str]:
    out = []
    for o in raw or []:
        if isinstance(o, dict):
            o = _first(o, "label", "value", "title", "name", "id")
        if o is not None:
            out.append(str(o))
    return out


def _unique(iid: str, seen: set) -> str:
    base, n = iid, 2
    while iid in seen:
        iid, n = f"{base}_{n}", n + 1
    seen.add(iid)
    return iid


def _reonic_condition(ca: dict, part_text: dict):
    """Reonic's conditionalAction ({action: show|hide, condition: {type: partFilled, itemId, partId,
    filled}}) as a visible_if. Reonic hides a 'show' element until its condition holds, so an
    unanswered trigger counts as not met there (strict)."""
    c = ca.get("condition") or {}
    if c.get("type") != "partFilled" or not c.get("itemId"):
        return None
    text = part_text.get(c.get("partId"), c.get("partId"))
    shown_when_ticked = (ca.get("action", "show") == "show") == bool(c.get("filled", True))
    cond = {"item": c["itemId"], ("includes_any" if shown_when_ticked else "not_in"): [text]}
    if ca.get("action", "show") == "show":
        cond["when_unanswered"] = False
    return cond


def _norm_items(raw: dict, seen: set, part_text: dict) -> list[dict]:
    """One checklist item. Reonic Image items hold several upload slots ("parts"): each
    slot becomes its own item, since each is a task of its own (id "<item>.<part>")."""
    label = str(_first(raw, "label", "title", "question", "name", "text", default="Item"))
    code = str(_first(raw, "id", "key", "slug", default=_slug(label)))
    typ = _norm_type(_first(raw, "type", "kind", "input_type"))
    hint = _first(raw, "hint", "help", "description", "tooltip")
    vis = _first(raw, "visible_if", "visibleIf", "condition", "conditions", "show_if")
    if not vis and isinstance(raw.get("conditionalAction"), dict):
        vis = _reonic_condition(raw["conditionalAction"], part_text)
    parts = raw.get("parts") if isinstance(raw.get("parts"), list) else []

    def make(iid, lbl, **extra) -> dict:
        item = {"id": _unique(iid, seen), "type": typ, "label": lbl, "code": code, **extra}
        if vis:
            item["visible_if"] = vis
        return item

    if typ == "image" and parts:
        out = []
        for p in parts:
            p_title = str(p.get("title") or label)
            lbl = label if len(parts) == 1 else f"{label}: {p_title}"
            item = make(f"{code}.{p.get('id')}", lbl, part=p.get("id"), required=bool(p.get("required")))
            h = p.get("description") or hint
            if h:
                item["hint"] = str(h)
            out.append(item)
        return out

    item = make(code, label)
    if parts:  # Reonic Radio/Checkbox: the parts are the options, each with its own id
        item["options"] = [str(p.get("text", "")) for p in parts]
        item["part_ids"] = {str(p.get("text", "")): p.get("id") for p in parts}
        req = raw.get("required")
        item["required"] = bool(req) if req is not None else any(p.get("required") for p in parts)
    else:
        opts = _norm_options(_first(raw, "options", "choices", "values", "answers"))
        if opts:
            item["options"] = opts
        item["required"] = bool(raw.get("required"))
    if hint and typ not in ("description",):
        item["hint"] = str(hint)
    return [item]


def _children(node: dict, *keys):
    for k in keys:
        v = node.get(k)
        if isinstance(v, list):
            return v
    return None


def normalize(raw: dict) -> dict:
    """Map an arbitrary Block>Segment>Item JSON onto the internal shape."""
    seen: set = set()
    # Reonic conditions reference option parts by id: collect their texts first
    part_text: dict = {}

    def collect(node):
        if isinstance(node, dict):
            for p in node.get("parts") or []:
                if isinstance(p, dict) and p.get("id"):
                    part_text[p["id"]] = str(p.get("text") or p.get("title") or p["id"])
            for v in node.values():
                if isinstance(v, (list, dict)):
                    collect(v)
        elif isinstance(node, list):
            for v in node:
                collect(v)
    collect(raw)

    def cond_of(node):
        c = _first(node, "visible_if", "visibleIf", "condition")
        if not c and isinstance(node.get("conditionalAction"), dict):
            c = _reonic_condition(node["conditionalAction"], part_text)
        return c

    blocks_raw = _children(raw, "blocks", "sections", "groups", "children") or []
    if not blocks_raw and _children(raw, "items", "fields"):
        blocks_raw = [{"id": "main", "title": raw.get("title", "Checklist"),
                       "segments": [{"id": "main", "title": raw.get("title", "Checklist"),
                                     "items": _children(raw, "items", "fields")}]}]
    blocks = []
    for bi, b in enumerate(blocks_raw):
        b_title = str(_first(b, "title", "label", "name", default="Block"))
        segs_raw = _children(b, "segments", "sections", "groups", "children")
        if segs_raw is None:  # block holds items directly
            segs_raw = [{"id": _first(b, "id", default=_slug(b_title)), "title": b_title,
                         "items": _children(b, "items", "fields") or []}]
        segments = []
        for s in segs_raw:
            s_title = str(_first(s, "title", "label", "name", default=b_title))
            items = [it for i in (_children(s, "items", "fields", "children") or []) if isinstance(i, dict)
                     for it in _norm_items(i, seen, part_text)]
            seg = {"id": str(_first(s, "id", default=_slug(s_title))), "title": s_title, "items": items}
            if cond_of(s):
                seg["visible_if"] = cond_of(s)
            segments.append(seg)
        # block names can repeat in Reonic (e.g. two "Step 1 - Grid operator registration"): ids must not
        blk = {"id": str(_first(b, "id", default=f"b{bi + 1}_{_slug(b_title)}")), "title": b_title,
               "segments": segments}
        if cond_of(b):
            blk["visible_if"] = cond_of(b)
        blocks.append(blk)
    name = _first(raw, "title", "name", default="Site visit checklist")
    return {"id": str(raw.get("id") or raw.get("type") or "checklist"), "title": str(name),
            "type": raw.get("type"), "blocks": blocks}


REONIC_EXAMPLE = ROOT / "data" / "reonic-challenge" / "data_reonic_big_hack" / "checklist.example.en.json"


def load(path: str | os.PathLike | None = None) -> dict:
    """CHECKLIST_SCHEMA, else Reonic's example checklist when its data is unpacked, else our sample."""
    path = path or os.getenv("CHECKLIST_SCHEMA") or (REONIC_EXAMPLE if REONIC_EXAMPLE.exists() else SAMPLE_SCHEMA)
    p = pathlib.Path(path)
    if not p.is_absolute():
        p = ROOT / p
    if not p.exists():
        p = SAMPLE_SCHEMA
    return normalize(json.loads(p.read_text()))


@dataclass
class FlatItem:
    id: str
    type: str
    label: str
    block: str
    segment: str
    options: list[str] = field(default_factory=list)
    hint: str | None = None
    conditions: list = field(default_factory=list)  # visible_if of block, segment, item
    code: str = ""                 # the id in Reonic's checklist: what an answer is written back to
    part: str | None = None        # Image slot: the Reonic part id within `code`
    part_ids: dict = field(default_factory=dict)   # option text -> Reonic part id (Radio/Checkbox)
    required: bool = False         # Reonic: needed before the segment can be completed
    block_id: str = ""

    def brief(self) -> dict:
        d = {"id": self.id, "type": self.type, "label": self.label, "segment": self.segment}
        if self.options:
            d["options"] = self.options
        if self.hint:
            d["hint"] = self.hint[:300]
        if self.required:
            d["required"] = True
        return d


def flatten(schema: dict) -> list[FlatItem]:
    out = []
    for b in schema["blocks"]:
        for s in b["segments"]:
            for i in s["items"]:
                conds = [c for c in (b.get("visible_if"), s.get("visible_if"), i.get("visible_if")) if c]
                out.append(FlatItem(id=i["id"], type=i["type"], label=i["label"], block=b["title"],
                                    segment=s["title"], options=i.get("options", []),
                                    hint=i.get("hint"), conditions=conds, code=i.get("code", i["id"]),
                                    part=i.get("part"), part_ids=i.get("part_ids", {}),
                                    required=bool(i.get("required")), block_id=b.get("id", b["title"])))
    return out


def _as_list(v) -> list[str]:
    if v is None:
        return []
    if isinstance(v, list):
        return [str(x).lower() for x in v]
    return [str(v).lower()]


def condition_met(cond, values: dict) -> bool:
    """visible_if: {"item": id, "equals"|"in"|"includes_any"|"not_in": ...}.
    Unknown condition shapes, and conditions on unanswered items, count as met:
    better to show a field than to silently hide it."""
    if not isinstance(cond, dict):
        return True
    if "all" in cond:
        return all(condition_met(c, values) for c in cond["all"])
    if "any" in cond:
        return any(condition_met(c, values) for c in cond["any"])
    ref = cond.get("item") or cond.get("field") or cond.get("id")
    if not ref:
        return True
    if ref not in values or values[ref] in (None, "", []):
        return bool(cond.get("when_unanswered", True))
    have = _as_list(values[ref])
    if "equals" in cond:
        return str(cond["equals"]).lower() in have
    if "in" in cond or "includes_any" in cond:
        want = _as_list(cond.get("in", cond.get("includes_any")))
        return any(w in have for w in want)
    if "not_in" in cond:
        return not any(w in have for w in _as_list(cond["not_in"]))
    return True


def visible(item: FlatItem, values: dict) -> bool:
    return all(condition_met(c, values) for c in item.conditions)


def _word_in(needle: str, haystack: str) -> bool:
    if not needle:
        return False
    pre = r"(?<!\w)" if needle[0].isalnum() else ""
    post = r"(?!\w)" if needle[-1].isalnum() else ""
    return bool(re.search(pre + re.escape(needle) + post, haystack))


def match_option(value, options: list[str]) -> str | None:
    """Snap a model answer onto one of the allowed options (case/spacing tolerant)."""
    if value is None:
        return None
    v = str(value).strip().lower()
    if not v:
        return None
    norm = {o.lower(): o for o in options}
    if v in norm:
        return norm[v]
    # Prefer longest option match on word boundaries so "no" never matches "not sure" or "mono-pitch".
    by_len = sorted(norm.items(), key=lambda kv: -len(kv[0]))
    for low, orig in by_len:
        if _word_in(low, v):
            return orig
    if len(v) >= 2:
        for low, orig in by_len:
            if _word_in(v, low):
                return orig
    return None
