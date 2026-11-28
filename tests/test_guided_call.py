"""The guided live call: script order, follow-ups, "not possible" with a reason,
Spanish quotes with English translations. Offline: no model calls."""

import asyncio

import pytest

from copilot import engine, schema


def _visit(*lines: str) -> engine.Visit:
    v = engine.Visit(schema=schema.load())
    for text in lines:
        v.segments.append({"idx": len(v.segments), "speaker": "On site", "text": text, "source": "live", "lang": "es"})
    engine.fuse(v)
    return v


def test_next_item_follows_checklist_order_and_wraps():
    v = _visit()
    first = engine.next_item(v)
    assert first["item_id"] == "interested_products"
    assert first["options"] and first["progress"].endswith("done")
    # put the first item off for later: the next one comes, and it wraps back at the end
    second = engine.next_item(v, after_item_id="interested_products")
    assert second["item_id"] != "interested_products"
    last_id = engine.script_items(v)[-1][0].id
    assert engine.next_item(v, after_item_id=last_id)["item_id"] == "interested_products"


def test_spanish_answer_is_stored_in_english_with_translation():
    v = _visit("Queremos paneles solares y una bomba de calor")
    v.live_answers.append({"item_id": "interested_products", "value": ["PV", "heat pump"],
                           "quote": "Queremos paneles solares y una bomba de calor",
                           "translation": "We want solar panels and a heat pump", "confidence": 0.8})
    r = engine.fuse(v)["items"]["interested_products"]
    assert r["status"] == "filled" and r["value"] == ["PV", "heat pump"]
    assert r["evidence"][0]["translation"] == "We want solar panels and a heat pump"
    assert engine.export(v)["items"]["interested_products"]["evidence"][0]["translation"]
    # answering reveals the PV and heat-pump blocks, which the script now walks through
    assert "meter_cabinet_condition" in v.result["items"]


def test_not_possible_needs_a_grounded_reason():
    v = _visit("No pude ver el tejado, no hay acceso al ático")
    with pytest.raises(ValueError):
        engine.mark_not_possible(v, "access_issues", "No access", "esto nunca se dijo")
    with pytest.raises(ValueError):
        engine.mark_not_possible(v, "access_issues", "", "No pude ver el tejado")
    engine.mark_not_possible(v, "access_issues", "No access to the attic", "no hay acceso al ático",
                             "there is no access to the attic")
    r = v.result["items"]["access_issues"]
    assert r["status"] == "not possible"
    assert "No access to the attic" in r["note"]
    assert r["evidence"][0]["translation"] == "there is no access to the attic"
    assert engine.status_counts(v)["not possible"] == 1
    assert any("Not done on site" in f["text"] for f in v.result["flags"])
    # no longer open: the script and the final check skip it
    assert all(i["item_id"] != "access_issues" for i in engine.remaining(v))


def test_real_answer_replaces_not_possible():
    v = _visit("no hay acceso", "Ahora sí, el acceso es fácil, no hay problemas")
    engine.mark_not_possible(v, "access_issues", "No access yet", "no hay acceso")
    v.live_answers.append({"item_id": "access_issues", "value": "no", "quote": "el acceso es fácil, no hay problemas",
                           "translation": "access is easy, no problems", "confidence": 0.8})
    assert engine.fuse(v)["items"]["access_issues"]["status"] == "filled"


# ── the call tools, as the voice agent uses them ─────────────────────────────

class FakeHandle:
    def __init__(self, name, args):
        self.name, self.args, self.out = name, args, None

    async def send_json(self, data):
        self.out = data

    async def send_error(self, msg):
        self.out = {"error": msg}


@pytest.fixture()
def live():
    import main
    v = main._new_visit()
    lv = main.Live(sid="test", visit=v, lang="es")
    return main, lv


def _call(main, lv, name, **args):
    h = FakeHandle(name, args)
    asyncio.run(main._on_tool(lv, h))
    return h.out


def test_call_tools_guide_follow_up_and_skip(live):
    main, lv = live
    v = lv.visit
    out = _call(main, lv, "get_next_item")
    assert out["next"]["item_id"] == "interested_products" and lv.focus == "interested_products"

    # vague answer the model tries to record with an invented quote -> rejected, ask a follow-up
    v.segments.append({"idx": 0, "speaker": "On site", "text": "pues más o menos, no sé", "source": "live"})
    out = _call(main, lv, "record_answer", item_id="interested_products", value="PV", quote="quieren solar")
    assert out["recorded"] is False and "options" in out and "follow-up" in out["ask"]

    # clear Spanish answer -> recorded in English, and the tool hands over the next item
    v.segments.append({"idx": 1, "speaker": "On site", "text": "El cliente quiere solo paneles solares", "source": "live"})
    out = _call(main, lv, "record_answer", item_id="interested_products", value="PV",
                quote="quiere solo paneles solares", translation="wants only solar panels")
    assert out["recorded"] is True and out["value"] == ["PV"]
    assert out["next"]["item_id"] != "interested_products"

    # an item that can't be done: the reason is kept, the script moves on
    v.segments.append({"idx": 2, "speaker": "On site", "text": "No puedo ver el contador, el armario está cerrado con llave",
                       "source": "live"})
    out = _call(main, lv, "mark_not_possible", item_id="meter_cabinet_condition",
                reason="Meter cabinet is locked", quote="el armario está cerrado con llave",
                translation="the cabinet is locked")
    assert out["recorded"] is True
    assert v.result["items"]["meter_cabinet_condition"]["status"] == "not possible"

    # wrapping up: finish_check lists everything still open, and not the skipped item
    out = _call(main, lv, "finish_check")
    ids = [i["item_id"] for i in out["open_items"]]
    assert ids and "meter_cabinet_condition" not in ids and "interested_products" not in ids
    assert out["all_done"] is False
    assert any(i.get("key") for i in out["open_items"])  # the agent insists on these once

    # "my colleague does the rest tomorrow": everything left in one call, same reason
    v.segments.append({"idx": 3, "speaker": "On site", "text": "el resto lo revisa mi compañero mañana", "source": "live"})
    out = _call(main, lv, "mark_not_possible", item_ids=ids, reason="Colleague checks tomorrow",
                quote="el resto lo revisa mi compañero mañana")
    assert out["recorded"] is True and len(out["marked"]) == len(ids)
    assert _call(main, lv, "finish_check")["all_done"] is True


def test_focus_tells_the_screen_which_question_it_is(live):
    main, lv = live

    class WS:
        sent: list = []

        async def send_json(self, data):
            self.sent.append(data)

    lv.websocket = WS()
    _call(main, lv, "get_next_item")
    focus = [m for m in WS.sent if m.get("type") == "focus"][-1]
    assert focus["item_id"] == "interested_products" and focus["n"] == 1
    assert focus["total"] > 1 and focus["done"] == 0


def test_spanish_call_uses_spanish_voice(live):
    main, lv = live
    cfg = main._session_config(lv)
    assert cfg.language == main.gradbot.Lang.Es
    assert cfg.voice_id == main.LANGUAGES["es"]["voice_id"]
    assert "Speak ONLY in Spanish" in main._prompt(lv)
    assert "get_next_item" in main._prompt(lv) and "finish_check" in main._prompt(lv)
