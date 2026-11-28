"""Offline tests for the pipeline: a fake Gemini backend returns scripted JSON,
so grounding, fusion, conflicts, flags, visibility and corrections are checked
deterministically."""

import asyncio
import io
import json

import pytest
from PIL import Image

from copilot import engine, gemini, schema

TRANSCRIPT = """Consultant: Good morning! What are you interested in?
Homeowner: We want solar panels on the roof and a heat pump, and maybe a battery later.
Consultant: How do you get hot water today?
Homeowner: We have a hot water tank in the basement, next to the gas boiler.
Consultant: How old is the boiler?
Homeowner: I think the gas boiler is about 22 years old.
Consultant: And the meter cabinet?
Homeowner: The meter cabinet is fine, it was renewed, no replacement needed."""

PHOTOS = {
    "IMG_01.jpg": {"caption": "Roof with corrugated sheets", "quality": {"usable": True, "issues": []},
                   "slots": [{"item_id": "photo_roof_overview", "fit": 0.9}],
                   "observations": [{"item_id": "roof_tile_type", "value": "Corrugated fibre cement", "confidence": 0.85,
                                     "detail": "grey corrugated sheets"}],
                   "risks": []},
    "IMG_02.jpg": {"caption": "Old meter cabinet with screw fuses", "quality": {"usable": True, "issues": []},
                   "slots": [{"item_id": "photo_meter_cabinet_open", "fit": 0.95}],
                   "observations": [{"item_id": "meter_cabinet_condition", "value": "old (wooden board / screw-in fuses)",
                                     "confidence": 0.9, "detail": "wooden board"},
                                    {"item_id": "meter_cabinet_replacement", "value": "yes", "confidence": 0.8,
                                     "detail": "no free meter space"}],
                   "risks": [{"level": "high", "text": "Screw-in fuses visible"}]},
    "IMG_03.jpg": {"caption": "Blurry basement", "quality": {"usable": False, "issues": ["blurry", "too dark"]},
                   "slots": [{"item_id": "photo_heating_system", "fit": 0.7}], "observations": [], "risks": []},
}

ANSWERS = {"answers": [
    {"item_id": "interested_products", "value": ["PV", "heat pump", "battery"], "segment": 1,
     "quote": "We want solar panels on the roof and a heat pump"},
    {"item_id": "hot_water_supply", "value": ["hot water tank"], "segment": 3,
     "quote": "We have a hot water tank in the basement"},
    {"item_id": "current_heating", "value": "gas boiler", "segment": 3, "quote": "next to the gas boiler"},
    {"item_id": "heating_age", "value": "about 22 years", "segment": 5, "quote": "the gas boiler is about 22 years old",
     "confidence": 0.6},
    {"item_id": "meter_cabinet_replacement", "value": "no", "segment": 7, "quote": "no replacement needed"},
    # hallucinated quote: never said -> must be dropped
    {"item_id": "roof_condition", "value": "good", "segment": 2, "quote": "the roof was redone last year"},
], "risks": []}


def _jpeg():
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), (120, 120, 120)).save(buf, "JPEG")
    return buf.getvalue()


async def fake_backend(model, system, parts):
    names = [p for p in parts if isinstance(p, str) and p.startswith("Photo file name:")]
    if names:
        return json.dumps(PHOTOS[names[0].split(":", 1)[1].strip()])
    return json.dumps(ANSWERS)


@pytest.fixture()
def visit():
    gemini.set_backend(fake_backend)
    v = engine.Visit(schema=schema.load())
    for n in PHOTOS:
        engine.add_photo(v, n, _jpeg())
    v.segments = engine.parse_transcript(TRANSCRIPT)
    asyncio.run(engine.run_batch(v))
    yield v
    gemini.set_backend(None)


def test_transcript_parsing():
    segs = engine.parse_transcript(TRANSCRIPT)
    assert len(segs) == 8 and segs[1]["speaker"] == "Homeowner"


def test_photo_slots_and_quality(visit):
    items = visit.result["items"]
    assert items["photo_roof_overview"]["status"] == "filled"
    assert items["photo_roof_overview"]["value"] == ["IMG_01.jpg"]
    assert items["photo_heating_system"]["status"] == "needs human"  # blurry -> retake
    assert "retake" in items["photo_heating_system"]["note"]
    assert items["photo_outdoor_unit_location"]["status"] == "missing"


def test_grounding_drops_invented_quote(visit):
    assert visit.result["items"]["roof_condition"]["status"] == "missing"


def test_evidence_and_agreement(visit):
    hw = visit.result["items"]["hot_water_supply"]
    assert hw["status"] == "filled" and hw["value"] == ["hot water tank"]
    assert hw["evidence"][0] == {"type": "transcript", "segment": 3, "quote": "We have a hot water tank in the basement"}


def test_conflict_photo_vs_conversation(visit):
    r = visit.result["items"]["meter_cabinet_replacement"]
    assert r["status"] == "conflict"
    assert r["value"] == "yes"  # clear photo wins, human must confirm
    assert "segment 7" in r["note"]


def test_flags(visit):
    texts = " | ".join(f["text"] for f in visit.result["flags"])
    assert "asbestos" in texts
    assert "Old meter cabinet" in texts
    assert "Missing photos" in texts
    assert visit.result["flags"][0]["level"] == "high"


def test_correction_updates_checklist(visit):
    engine.correct(visit, "meter_cabinet_replacement", "yes")
    r = visit.result["items"]["meter_cabinet_replacement"]
    assert r["status"] == "filled" and r["confidence"] == 1.0
    assert not any("Conflict on" in f["text"] and f.get("item_id") == "meter_cabinet_replacement"
                   for f in visit.result["flags"])
    with pytest.raises(ValueError):
        engine.correct(visit, "roof_tile_type", "glass")


def test_visibility_hides_heat_pump_block():
    gemini.set_backend(fake_backend)
    v = engine.Visit(schema=schema.load())
    v.segments = engine.parse_transcript("Homeowner: We only want solar panels, nothing else.")
    v.overrides["interested_products"] = {"value": ["PV"]}
    engine.fuse(v)
    assert "current_heating" not in v.result["items"]
    assert "current_heating" in v.result["hidden"]
    gemini.set_backend(None)


def test_export_format(visit):
    out = engine.export(visit)
    item = out["items"]["hot_water_supply"]
    assert set(item) >= {"value", "status", "evidence", "confidence"}
    assert all("level" in f and "text" in f for f in out["flags"])


def test_reonic_conditions_and_parts():
    """Reonic's format: options are parts with ids, an Image item has one slot per part, and
    conditionalAction (partFilled) hides an element until the condition holds."""
    raw = {"type": "h360Offer", "blocks": [{"name": "HP", "segments": [{"name": "HP: Basics", "items": [
        {"id": "st", "type": "Radio", "title": "Is there a solar thermal system?", "required": True,
         "parts": [{"id": "st-yes", "text": "Yes"}, {"id": "st-no", "text": "No"}]},
        {"id": "st-photos", "type": "Image", "title": "Photos of the solar thermal system",
         "conditionalAction": {"action": "show", "condition": {"type": "partFilled", "itemId": "st",
                                                                "partId": "st-yes", "filled": True}},
         "parts": [{"id": "out", "title": "Outside", "required": True}, {"id": "in", "title": "Storage", "required": False}]},
        {"id": "plan", "type": "PlannedLayout", "title": "Planned layout"}]}]}]}
    flat = schema.flatten(schema.normalize(raw))
    radio, out, inside, plan = flat
    assert radio.part_ids == {"Yes": "st-yes", "No": "st-no"} and radio.required
    assert (out.code, out.part, out.required) == ("st-photos", "out", True) and inside.part == "in"
    assert plan.type == "description"  # display-only, not a question
    assert not schema.visible(out, {})                 # hidden until answered
    assert schema.visible(out, {"st": "Yes"})
    assert not schema.visible(out, {"st": "No"})


def _mini_visit():
    raw = {"blocks": [{"name": "HP", "segments": [{"name": "HP: Basics", "items": [
        {"id": "listed", "type": "Radio", "title": "Is the building listed (heritage protection)?",
         "parts": [{"id": "l-y", "text": "Yes"}, {"id": "l-n", "text": "No"}]},
        {"id": "st", "type": "Radio", "title": "Is there a solar thermal system?",
         "parts": [{"id": "y", "text": "Yes"}, {"id": "n", "text": "No"}]},
        {"id": "st-photos", "type": "Image", "title": "Photos of the solar thermal system",
         "parts": [{"id": "p", "title": "Solar thermal system", "required": True}]}]}]}]}
    return engine.Visit(schema=schema.normalize(raw))


def test_no_photos_asked_of_something_that_isnt_there():
    v = _mini_visit()
    assert "st-photos.p" in engine.fuse(v)["items"]          # unanswered: the slot is open
    v.overrides["st"] = {"value": "No"}
    assert "st-photos.p" not in engine.fuse(v)["items"]      # "no solar thermal system": no photos of it
    v.overrides["st"] = {"value": "Yes"}
    assert "st-photos.p" in engine.fuse(v)["items"]


def test_one_flag_per_topic():
    """The rule says "Listed building", the photo "monument protection": the planner sees it once."""
    v = _mini_visit()
    engine.add_photo(v, "house.jpg", _jpeg())
    v.photos["house.jpg"]["analysis"] = {"risks": [
        {"level": "high", "text": "Historic timber frame: likely under monument protection."}]}
    v.overrides["listed"] = {"value": "Yes"}
    texts = [f["text"] for f in engine.fuse(v)["flags"]]
    assert sum("listed" in t.lower() or "monument" in t.lower() for t in texts) == 1


def test_schema_adapter_handles_reonic_like_json():
    raw = {"title": "Reonic", "blocks": [{"title": "PV", "segments": [{"title": "PV: Meter cabinet", "items": [
        {"title": "Meter cabinet replacement needed?", "type": "Radio", "options": [{"label": "yes"}, {"label": "no"}]},
        {"title": "Photo of the house connection box", "type": "Image"}]}]}]}
    s = schema.normalize(raw)
    flat = schema.flatten(s)
    assert [f.type for f in flat] == ["radio", "image"]
    assert flat[0].options == ["yes", "no"]
