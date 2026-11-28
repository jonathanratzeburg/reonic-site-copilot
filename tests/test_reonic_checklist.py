"""Reonic's own example checklist (checklist.example.en.json) and transcript format.
The files come from Reonic's hackathon data (data/reonic-challenge, not in git):
these tests skip when it isn't unpacked."""

import json

import pytest

from copilot import engine, schema

DATA = schema.ROOT / "data" / "reonic-challenge" / "data_reonic_big_hack"
pytestmark = pytest.mark.skipif(not schema.REONIC_EXAMPLE.exists(), reason="Reonic data not unpacked")


@pytest.fixture()
def reonic():
    s = schema.load(schema.REONIC_EXAMPLE)
    v = engine.Visit(schema=s)
    v.blocks_off = engine.default_blocks_off(s)
    engine.fuse(v)
    return s, v


def _item(v, *words):
    return next(i for i in v.items if all(w in i.label.lower() for w in words))


def test_items_keep_reonic_codes_options_and_slots(reonic):
    s, v = reonic
    tile = _item(v, "tile type")
    assert tile.type == "radio" and tile.code == tile.id and len(tile.code) == 36  # Reonic's uuid
    assert "Frankfurt pan tile" in tile.options and tile.part_ids["Frankfurt pan tile"]
    assert tile.required
    roof = [i for i in v.items if i.label.startswith("Photos of the roof surfaces")]
    assert len(roof) == 2 and {i.code for i in roof} == {roof[0].code} and roof[0].part != roof[1].part


def test_project_scope_skips_grid_registration(reonic):
    s, v = reonic
    blocks = {i.block for i in v.items if i.id in v.result["items"]}
    assert blocks == {"PV", "Heat pump"}
    assert engine.next_item(v)["label"] == "Desired system size in kWp"  # no "which products" question


def test_export_is_keyed_by_reonic_ids_with_part_ids(reonic):
    s, v = reonic
    tile = _item(v, "tile type")
    v.segments = engine.parse_transcript("Consultant: The roof has Frankfurt pan tiles everywhere.")
    v.live_answers.append({"item_id": tile.id, "value": "Frankfurt pan tile",
                           "quote": "The roof has Frankfurt pan tiles", "confidence": 0.9})
    engine.fuse(v)
    out = engine.export(v)
    assert out["items"][tile.code]["partIds"] == [tile.part_ids["Frankfurt pan tile"]]
    roof = next(i for i in v.items if i.label.startswith("Photos of the roof surfaces"))
    assert roof.part in out["items"][roof.code]["parts"]  # photo slots grouped under their Image item


def test_flags_find_questions_by_wording(reonic):
    s, v = reonic
    repl, listed = _item(v, "meter cabinet replacement"), _item(v, "listed")
    v.overrides[repl.id] = {"value": "Yes"}
    v.overrides[listed.id] = {"value": "Yes"}
    texts = " | ".join(f["text"] for f in engine.fuse(v)["flags"])
    assert "Meter cabinet replacement needed" in texts and "Listed building" in texts


def test_not_sure_is_not_no(reonic):
    s, v = reonic
    v.overrides[_item(v, "meter cabinet replacement").id] = {"value": "Not sure"}
    assert not any("replacement needed" in f["text"] for f in engine.fuse(v)["flags"])


def test_reonic_transcript_json():
    raw = (DATA / "transcript-1.json").read_text()
    segs = engine.parse_transcript(raw)
    assert len(segs) == len(json.loads(raw)["segments"]) and segs[0]["speaker"] == "Speaker 1"
    assert segs[0]["t"] == 3.2 and segs[5]["idx"] == 5
