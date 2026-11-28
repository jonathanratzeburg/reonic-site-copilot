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


def _norm_item(raw: dict, seen: set) -> dict:
    label = str(_first(raw, "label", "title", "question", "name", "text", default="Item"))
    iid = str(_first(raw, "id", "key", "slug", default=_slug(label)))
    base, n = iid, 2
    while iid in seen:
        iid, n = f"{base}_{n}", n + 1
    seen.add(iid)
    item = {"id": iid, "type": _norm_type(_first(raw, "type", "kind", "input_type")), "label": label}
    opts = _norm_options(_first(raw, "options", "choices", "values", "answers"))
    if opts:
        item["options"] = opts
    hint = _first(raw, "hint", "help", "description", "tooltip")
    if hint and item["type"] not in ("description",):
        item["hint"] = str(hint)
    vis = _first(raw, "visible_if", "visibleIf", "condition", "conditions", "show_if")
    if vis:
        item["visible_if"] = vis
    return item


def _children(node: dict, *keys):
    for k in keys:
        v = node.get(k)
        if isinstance(v, list):
            return v
    return None


def normalize(raw: dict) -> dict:
    """Map an arbitrary Block>Segment>Item JSON onto the internal shape."""
    seen: set = set()
    blocks_raw = _children(raw, "blocks", "sections", "groups", "children") or []
    if not blocks_raw and _children(raw, "items", "fields"):
        blocks_raw = [{"id": "main", "title": raw.get("title", "Checklist"),
                       "segments": [{"id": "main", "title": raw.get("title", "Checklist"),
                                     "items": _children(raw, "items", "fields")}]}]
    blocks = []
    for b in blocks_raw:
        b_title = str(_first(b, "title", "label", "name", default="Block"))
        segs_raw = _children(b, "segments", "sections", "groups", "children")
        if segs_raw is None:  # block holds items directly
            segs_raw = [{"id": _first(b, "id", default=_slug(b_title)), "title": b_title,
                         "items": _children(b, "items", "fields") or []}]
        segments = []
        for s in segs_raw:
            s_title = str(_first(s, "title", "label", "name", default=b_title))
            items = [_norm_item(i, seen) for i in (_children(s, "items", "fields", "children") or [])
                     if isinstance(i, dict)]
            seg = {"id": str(_first(s, "id", default=_slug(s_title))), "title": s_title, "items": items}
            if _first(s, "visible_if", "visibleIf", "condition"):
                seg["visible_if"] = _first(s, "visible_if", "visibleIf", "condition")
            segments.append(seg)
        blk = {"id": str(_first(b, "id", default=_slug(b_title))), "title": b_title, "segments": segments}
        if _first(b, "visible_if", "visibleIf", "condition"):
            blk["visible_if"] = _first(b, "visible_if", "visibleIf", "condition")
        blocks.append(blk)
    return {"id": str(raw.get("id", "checklist")), "title": str(raw.get("title", "Site visit checklist")),
            "blocks": blocks}


def load(path: str | os.PathLike | None = None) -> dict:
    path = path or os.getenv("CHECKLIST_SCHEMA") or SAMPLE_SCHEMA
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

    def brief(self) -> dict:
        d = {"id": self.id, "type": self.type, "label": self.label, "segment": self.segment}
        if self.options:
            d["options"] = self.options
        if self.hint:
            d["hint"] = self.hint
        return d


def flatten(schema: dict) -> list[FlatItem]:
    out = []
    for b in schema["blocks"]:
        for s in b["segments"]:
            for i in s["items"]:
                conds = [c for c in (b.get("visible_if"), s.get("visible_if"), i.get("visible_if")) if c]
                out.append(FlatItem(id=i["id"], type=i["type"], label=i["label"], block=b["title"],
                                    segment=s["title"], options=i.get("options", []),
                                    hint=i.get("hint"), conditions=conds))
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
    if not ref or ref not in values or values[ref] in (None, "", []):
        return True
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


def match_option(value, options: list[str]) -> str | None:
    """Snap a model answer onto one of the allowed options (case/spacing tolerant)."""
    if value is None:
        return None
    v = str(value).strip().lower()
    norm = {o.lower(): o for o in options}
    if v in norm:
        return norm[v]
    for low, orig in norm.items():
        if v and (v in low or low in v):
            return orig
    return None
