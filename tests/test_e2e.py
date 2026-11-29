"""End-to-end tests covering the full HTTP API, batch pipeline, translation,
Gemini voice relay, live call tools, camera watch/capture loop, WebSocket session
lifecycle, eviction safety, and edge cases. Runs offline with a fake Gemini backend."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import time
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

import main
from copilot import engine, gemini, guard, schema


def _jpeg(w=64, h=48, color=(120, 120, 120)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "JPEG")
    return buf.getvalue()


def _data_url(data: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")


PHOTO_RESPONSES = {
    "roof.jpg": {
        "caption": "Corrugated fibre cement roof sheets",
        "quality": {"usable": True, "issues": []},
        "slots": [{"item_id": "photo_roof_overview", "fit": 0.92}],
        "observations": [
            {"item_id": "roof_tile_type", "value": "corrugated fibre cement", "confidence": 0.9, "detail": "corrugated"}
        ],
        "risks": [],
    },
    "meter.jpg": {
        "caption": "Old meter cabinet with screw fuses",
        "quality": {"usable": True, "issues": []},
        "slots": [{"item_id": "photo_meter_cabinet_open", "fit": 0.95}],
        "observations": [
            {"item_id": "meter_cabinet_condition", "value": "old (wooden board / screw-in fuses)", "confidence": 0.9, "detail": "wooden board"},
            {"item_id": "meter_cabinet_replacement", "value": "yes", "confidence": 0.85, "detail": "screw fuses"},
        ],
        "risks": [{"level": "high", "text": "Old wooden board with screw fuses"}],
    },
    "blurry.jpg": {
        "caption": "Blurry dark basement",
        "quality": {"usable": False, "issues": ["blurry", "too dark"]},
        "slots": [{"item_id": "photo_heating_system", "fit": 0.75}],
        "observations": [],
        "risks": [],
    },
    "access.jpg": {
        "caption": "Wide hallway leading to cellar",
        "quality": {"usable": True, "issues": []},
        "slots": [{"item_id": "photo_access_path", "fit": 0.88}],
        "observations": [],
        "risks": [],
    },
}

TRANSCRIPT_TEXT = """Consultant: What are you interested in?
Homeowner: We want solar panels, a heat pump, and a battery.
Consultant: How is hot water supplied?
Homeowner: Just a combi boiler, no tank at all.
Consultant: Does the meter cabinet need replacing?
Homeowner: No, the meter cabinet is fine, no replacement needed."""

TRANSCRIPT_ANSWERS = {
    "answers": [
        {"item_id": "interested_products", "value": ["PV", "heat pump", "battery"], "segment": 1,
         "quote": "We want solar panels, a heat pump, and a battery."},
        {"item_id": "hot_water_supply", "value": ["combi boiler"], "segment": 3,
         "quote": "Just a combi boiler, no tank at all."},
        {"item_id": "current_heating", "value": "gas boiler", "segment": 3,
         "quote": "Just a combi boiler, no tank at all."},
        {"item_id": "meter_cabinet_replacement", "value": "no", "segment": 5,
         "quote": "no replacement needed"},
        {"item_id": "roof_condition", "value": "good", "segment": 0,
         "quote": "this quote was completely invented"},
    ],
    "risks": [{"level": "medium", "text": "Tight basement stairs", "segment": 5}],
}


async def _default_fake_backend(model, system, parts):
    first = str(parts[0]) if parts else ""
    if first.startswith("Translate to "):
        lang = first.split("Translate to ", 1)[1].split(":", 1)[0]
        arr = json.loads(first.split("\n", 1)[1])
        return json.dumps({"translations": [f"[{lang}] {x}" for x in arr]})
    names = [p for p in parts if isinstance(p, str) and p.startswith("Photo file name:")]
    if names:
        fn = names[0].split(":", 1)[1].strip()
        if fn in PHOTO_RESPONSES:
            return json.dumps(PHOTO_RESPONSES[fn])
        return json.dumps({
            "caption": f"Photo {fn}",
            "coach": "Good shot, saved.",
            "quality": {"usable": True, "issues": []},
            "slots": [{"item_id": "photo_access_path", "fit": 0.9}],
            "observations": [],
            "risks": [],
        })
    return json.dumps(TRANSCRIPT_ANSWERS)


@pytest.fixture()
def client(monkeypatch):
    main.VISITS.clear()
    main.STORE.clear()
    main.LIVE.clear()
    main._TRANSLATED_SCHEMAS.clear()
    main._TRANSLATION_CACHE.clear()
    main._THOUGHT_SIGS.clear()
    monkeypatch.setattr(main, "REONIC_WEBHOOK_URL", "")
    gemini.set_backend(_default_fake_backend)
    with TestClient(main.app) as c:
        yield c
    gemini.set_backend(None)
    main.LIVE.clear()
    main.STORE.clear()


def _wait_batch_done(client: TestClient, visit_id: str, timeout: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        s = client.get(f"/api/visits/{visit_id}").json()
        if s["progress"]["stage"] == "done":
            return s
        time.sleep(0.05)
    raise AssertionError(f"Batch visit {visit_id} did not finish in {timeout}s")


# ── 1. Static assets, metadata, and health ──────────────────────────────────


def test_static_assets_and_metadata_endpoints(client):
    import re

    r = client.get("/")
    assert r.status_code == 200
    assert r.headers.get("cache-control") == "no-cache"
    assert '<div id="root"></div>' in r.text
    assert "/static/styles.css" in r.text
    app_bundle = re.search(r'src="(/static/assets/app-[^"]+\.js)"', r.text)
    assert app_bundle is not None, f"Missing built app bundle in index.html: {r.text}"

    for asset in (
        app_bundle.group(1),
        "/static/styles.css",
        "/static/js/opus-encoder.js",
        "/static/js/audio-processor.js",
        "/static/js/synced-audio-player.js",
    ):
        assert client.get(asset).status_code == 200

    health = client.get("/api/health").json()
    assert {"gemini", "gradium", "tavily", "llm_model", "vision_model", "schema"} <= set(health)

    langs = client.get("/api/languages").json()["languages"]
    assert [x["code"] for x in langs] == ["en", "es", "de", "fr", "pt"]
    assert all(x["voice_id"] and x["voice_name"] for x in langs)

    audio = client.get("/api/audio-config").json()
    assert "pcm" in audio


# ── 2. Full batch visit HTTP E2E flow ───────────────────────────────────────


def test_batch_visit_full_lifecycle(client):
    # Upload valid photos (one with path separators), blurry photo, corrupt file, and transcript
    files = [
        ("photos", ("../../roof.jpg", _jpeg(), "image/jpeg")),
        ("photos", ("meter.jpg", _jpeg(), "image/jpeg")),
        ("photos", ("blurry.jpg", _jpeg(), "image/jpeg")),
        ("photos", ("not_an_image.txt", b"hello world", "text/plain")),
    ]
    r = client.post("/api/visits", files=files, data={"transcript": TRANSCRIPT_TEXT})
    assert r.status_code == 200
    created = r.json()
    vid = created["id"]
    assert created["progress"]["stage"] == "photos" and created["progress"]["total"] == 4

    # Corrupt file logged cleanly; traversal filename sanitized to "roof.jpg"
    assert any("not_an_image.txt" in e["text"] for e in created["events"])
    assert "roof.jpg" in {p["name"] for p in created["photos"]}

    state = _wait_batch_done(client, vid)
    items = state["result"]["items"]
    assert items["photo_roof_overview"]["status"] == "filled"
    assert items["roof_tile_type"]["value"] == "corrugated fibre cement"
    assert items["photo_heating_system"]["status"] == "needs human"
    assert items["roof_condition"]["status"] == "missing"  # invented quote dropped
    assert items["meter_cabinet_replacement"]["status"] == "conflict"
    assert items["meter_cabinet_replacement"]["value"] == "yes"

    # Polling with ?since=version returns unchanged
    unchanged = client.get(f"/api/visits/{vid}?since={state['version']}").json()
    assert unchanged["unchanged"] is True

    # Photo download works for sanitized filename; missing photo / visit return 404
    img_resp = client.get(f"/api/visits/{vid}/photos/roof.jpg")
    assert img_resp.status_code == 200 and img_resp.headers["content-type"] == "image/jpeg"
    assert client.get(f"/api/visits/{vid}/photos/missing.jpg").status_code == 404
    assert client.get("/api/visits/does-not-exist").status_code == 404

    # Resolve conflict via correction API -> filled, conflict flag gone
    corr = client.post(f"/api/visits/{vid}/items/meter_cabinet_replacement", json={"value": "yes", "note": "Verified"})
    assert corr.status_code == 200
    c_state = corr.json()
    assert c_state["version"] > state["version"]
    assert c_state["result"]["items"]["meter_cabinet_replacement"]["status"] == "filled"
    assert not any("Conflict on" in f["text"] for f in c_state["result"]["flags"])

    # Edit checkbox + freetext items
    cb = client.post(f"/api/visits/{vid}/items/roof_obstacles", json={"value": ["chimney", "skylight"]})
    assert cb.status_code == 200 and cb.json()["result"]["items"]["roof_obstacles"]["value"] == ["chimney", "skylight"]
    ft = client.post(f"/api/visits/{vid}/items/installer_notes", json={"value": "Easy cable route"})
    assert ft.status_code == 200 and ft.json()["result"]["items"]["installer_notes"]["value"] == "Easy cable route"

    # Reset correction back to AI restores conflict
    reset = client.post(f"/api/visits/{vid}/items/meter_cabinet_replacement", json={"value": None})
    assert reset.status_code == 200
    assert reset.json()["result"]["items"]["meter_cabinet_replacement"]["status"] == "conflict"

    # Validation errors on correction API
    assert client.post(f"/api/visits/{vid}/items/roof_tile_type", json={"value": "glass"}).status_code == 400
    assert client.post(f"/api/visits/{vid}/items/nonexistent_item", json={"value": "yes"}).status_code == 400
    assert client.post(f"/api/visits/{vid}/items/photo_roof_overview", json={"value": "x"}).status_code == 400
    assert client.post(f"/api/visits/{vid}/items/customer_signature", json={"value": "signed"}).status_code == 400

    # Project scope toggle hides & restores heat_pump block; unknown block -> 400
    off = client.post(f"/api/visits/{vid}/scope", json={"block_id": "heat_pump", "on": False})
    assert off.status_code == 200 and "current_heating" not in off.json()["result"]["items"]
    assert "heat_pump" in off.json()["blocks_off"]
    on = client.post(f"/api/visits/{vid}/scope", json={"block_id": "heat_pump", "on": True})
    assert on.status_code == 200 and "current_heating" in on.json()["result"]["items"]
    assert client.post(f"/api/visits/{vid}/scope", json={"block_id": "unknown_block", "on": False}).status_code == 400

    # Export JSON
    exp = client.get(f"/api/visits/{vid}/export")
    assert exp.status_code == 200
    assert f'checklist-{vid}.json' in exp.headers.get("content-disposition", "")
    exp_json = exp.json()
    assert exp_json["checklist"] == "site_visit_pv_hp"
    assert exp_json["items"]["roof_tile_type"]["value"] == "corrugated fibre cement"

    # Push to Reonic (demo mode)
    push = client.post(f"/api/visits/{vid}/push")
    assert push.status_code == 200
    pj = push.json()
    assert pj["sent"] is False and pj["target"] is None
    assert pj["payload"]["visitId"] == vid and pj["answers"] >= 5


def test_batch_visit_accepts_reonic_json_transcript_file(client):
    transcript_json = json.dumps({
        "segments": [
            {"timeSeconds": 1.2, "speaker": "Consultant", "text": "What do you want?"},
            {"timeSeconds": 3.4, "speaker": "Homeowner", "text": "We want solar panels, a heat pump, and a battery."},
            {"timeSeconds": 8.0, "speaker": "Homeowner", "text": "Just a combi boiler, no tank at all."},
            {"timeSeconds": 12.0, "speaker": "Homeowner", "text": "no replacement needed"},
        ]
    }).encode()
    r = client.post(
        "/api/visits",
        files=[("transcript_file", ("transcript-1.json", transcript_json, "application/json"))],
    )
    assert r.status_code == 200
    state = _wait_batch_done(client, r.json()["id"])
    assert len(state["segments"]) == 4
    assert state["result"]["items"]["interested_products"]["status"] == "filled"


def test_add_photos_handles_invalid_and_partial_gemini_failure(client):
    vid = client.post("/api/visits/empty").json()["id"]

    # All invalid photos -> 400
    bad = client.post(f"/api/visits/{vid}/photos", files=[("photos", ("bad.txt", b"nope", "text/plain"))])
    assert bad.status_code == 400

    # One photo throws in Gemini, second succeeds -> fuse still runs and fills second photo's slot!
    async def flaky_backend(model, system, parts):
        names = [p for p in parts if isinstance(p, str) and p.startswith("Photo file name:")]
        if names and "boom.jpg" in names[0]:
            raise RuntimeError("transient vision error")
        return await _default_fake_backend(model, system, parts)

    gemini.set_backend(flaky_backend)
    r = client.post(
        f"/api/visits/{vid}/photos",
        files=[
            ("photos", ("boom.jpg", _jpeg(), "image/jpeg")),
            ("photos", ("access.jpg", _jpeg(), "image/jpeg")),
        ],
    )
    assert r.status_code == 200 and set(r.json()["added"]) == {"boom.jpg", "access.jpg"}

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        s = client.get(f"/api/visits/{vid}").json()
        if s["result"]["items"]["photo_access_path"]["status"] == "filled":
            assert any("boom.jpg: analysis failed" in e["text"] for e in s["events"])
            return
        time.sleep(0.05)
    raise AssertionError("Partial failure in add_photos prevented fuse() from updating checklist")


def test_push_to_reonic_webhook_modes(client, monkeypatch):
    vid = client.post("/api/visits/empty").json()["id"]
    client.post(f"/api/visits/{vid}/items/roof_type", json={"value": "gable"})
    monkeypatch.setattr(main, "REONIC_WEBHOOK_URL", "https://reonic.example/hook")

    # 200 OK webhook
    class FakeOKClient:
        def __init__(self, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass
        async def post(self, url, json):
            return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(main.httpx, "AsyncClient", FakeOKClient)
    r = client.post(f"/api/visits/{vid}/push")
    assert r.status_code == 200 and r.json()["sent"] is True and r.json()["status"] == 200

    # 502 error webhook
    class FakeErrClient(FakeOKClient):
        async def post(self, url, json):
            return httpx.Response(502, request=httpx.Request("POST", url))

    monkeypatch.setattr(main.httpx, "AsyncClient", FakeErrClient)
    r = client.post(f"/api/visits/{vid}/push")
    assert r.status_code == 200 and r.json()["sent"] is False and r.json()["status"] == 502

    # Unreachable webhook does not crash with 500
    class FakeDownClient(FakeOKClient):
        async def post(self, url, json):
            raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(main.httpx, "AsyncClient", FakeDownClient)
    r = client.post(f"/api/visits/{vid}/push")
    assert r.status_code == 200 and r.json()["sent"] is False and r.json()["status"] == "connection error"


def test_sample_visit_safe_with_missing_or_partial_data(client, tmp_path, monkeypatch):
    # Partial Reonic folder (no images/ and no transcript-1.json) must not crash with 500
    partial = tmp_path / "data" / "reonic-challenge" / "data_reonic_big_hack"
    partial.mkdir(parents=True)
    monkeypatch.setattr(main, "ROOT", tmp_path)
    monkeypatch.setattr(main, "SAMPLE_VISIT", tmp_path / "data" / "sample_visit")
    r = client.post("/api/visits/sample")
    assert r.status_code == 200
    assert r.json()["photos"] == [] and r.json()["segments"] == []


def test_visit_eviction_keeps_active_live_call(client, monkeypatch):
    monkeypatch.setattr(main, "MAX_VISITS", 3)
    v1 = main._new_visit()
    main.LIVE["active-call-sid-1234"] = main.Live(sid="active-call-sid-1234", visit=v1)
    v2 = main._new_visit()
    v3 = main._new_visit()
    v4 = main._new_visit()
    # v1 is in LIVE so v2 should be evicted instead of v1
    assert v1.id in main.VISITS
    assert v2.id not in main.VISITS
    assert v3.id in main.VISITS and v4.id in main.VISITS


# ── 3. Translations & failure resilience ────────────────────────────────────


def test_schema_and_batch_translation_and_retry_after_failure(client):
    # Successful Spanish schema translation + caching
    calls = 0

    async def counting_backend(model, system, parts):
        nonlocal calls
        calls += 1
        return await _default_fake_backend(model, system, parts)

    gemini.set_backend(counting_backend)
    es1 = client.get("/api/schema?lang=es").json()
    es2 = client.get("/api/schema?lang=es").json()
    assert calls == 1  # cached on second call
    first_item = es1["blocks"][0]["segments"][0]["items"][0]
    assert first_item["label"].startswith("[Spanish] ")
    assert first_item["option_labels"]["PV"] == "[Spanish] PV"
    assert es2 == es1

    # Batch translate caches per-string and passes English through without Gemini call
    tr1 = client.post("/api/translate", json={"lang": "de", "texts": ["Hello", "Hello", "World"]}).json()
    assert tr1["translations"] == {"Hello": "[German] Hello", "World": "[German] World"}
    before = calls
    tr2 = client.post("/api/translate", json={"lang": "de", "texts": ["Hello"]}).json()
    assert calls == before and tr2["translations"]["Hello"] == "[German] Hello"
    en = client.post("/api/translate", json={"lang": "en", "texts": ["Hello"]}).json()
    assert calls == before and en["translations"]["Hello"] == "Hello"

    # Transient failure translating French schema must NOT permanently cache English fallback
    should_fail = True

    async def flaky_tr(model, system, parts):
        if should_fail:
            raise RuntimeError("quota blip")
        return await _default_fake_backend(model, system, parts)

    gemini.set_backend(flaky_tr)
    fr_fail = client.get("/api/schema?lang=fr").json()
    assert not fr_fail["blocks"][0]["title"].startswith("[French] ")
    assert "fr" not in main._TRANSLATED_SCHEMAS

    should_fail = False
    fr_ok = client.get("/api/schema?lang=fr").json()
    assert fr_ok["blocks"][0]["title"].startswith("[French] ")
    assert "fr" in main._TRANSLATED_SCHEMAS


def test_translate_endpoint_is_rate_limited():
    from fastapi import FastAPI
    mini = FastAPI()

    @mini.post("/api/translate")
    async def tr():
        return {"translations": {}}

    mini.add_middleware(guard.Guard, password="", limits=[("POST", r"^/api/translate$", 2, 60)])
    c = TestClient(mini)
    assert [c.post("/api/translate").status_code for _ in range(3)] == [200, 200, 429]


# ── 4. Option matching precision (regression tests) ─────────────────────────


def test_match_option_word_boundaries_prevent_false_no_match():
    yn = ["yes", "no", "not sure"]
    assert schema.match_option("not sure yet", yn) == "not sure"
    assert schema.match_option("I am not sure about that", yn) == "not sure"
    assert schema.match_option("not visible", yn) is None
    assert schema.match_option("No, definitely not", yn) == "no"

    roofs = ["gable", "hip", "flat", "mono-pitch", "other"]
    assert schema.match_option("no", roofs) is None
    assert schema.match_option("mono-pitch", roofs) == "mono-pitch"

    cab = ["modern (DIN rail, free meter space)", "old (wooden board / screw-in fuses)", "not sure"]
    assert schema.match_option("old", cab) == "old (wooden board / screw-in fuses)"

    dist = ["< 3 m", "3-6 m", "> 6 m", "not sure"]
    assert schema.match_option("< 3", dist) == "< 3 m"


# ── 5. Live call tools, frames, watch loop, TranscriptTap, WebSocket ────────


class FakeHandle:
    def __init__(self, name, args):
        self.name, self.args, self.out = name, args, None

    async def send_json(self, data):
        self.out = data

    async def send_error(self, msg):
        self.out = {"error": msg}


class FakeWS:
    def __init__(self):
        self.sent: list = []

    async def send_json(self, data):
        self.sent.append(data)


def _tool(lv: main.Live, name: str, input_handle=None, **args):
    h = FakeHandle(name, args)
    asyncio.run(main._on_tool(lv, h, input_handle=input_handle))
    return h.out


def test_transcript_tap_appends_and_merges_user_turns():
    v = main._new_visit()
    lv = main.Live(sid="tap-test", visit=v, lang="en")
    ws = FakeWS()
    tap = main.TranscriptTap(ws, {"live": lv})

    asyncio.run(tap.send_json({"type": "user_text", "turn_idx": 1, "text": "We have"}))
    asyncio.run(tap.send_json({"type": "user_text", "turn_idx": 1, "text": "a gable roof"}))
    asyncio.run(tap.send_json({"type": "agent_text", "turn_idx": 1, "text": "Got it"}))
    asyncio.run(tap.send_json({"type": "user_text", "turn_idx": 2, "text": "And flat tiles"}))

    assert len(v.segments) == 2
    assert v.segments[0]["text"] == "We have a gable roof"
    assert v.segments[1]["text"] == "And flat tiles"
    assert len(ws.sent) == 4


def test_transcript_tap_splits_turns_when_gradbot_omits_turn_idx():
    """Real gradbot sends user_text with turn_idx=None; turn boundaries arrive as
    end_of_turn / push_to_llm / agent_text and must start a fresh segment."""
    v = main._new_visit()
    lv = main.Live(sid="tap-none-test", visit=v, lang="en")
    ws = FakeWS()
    tap = main.TranscriptTap(ws, {"live": lv})

    for msg in (
        {"type": "user_text", "turn_idx": None, "text": "Ten to"},
        {"type": "user_text", "turn_idx": None, "text": "fifteen kWp"},
        {"type": "event", "event": "end_of_turn"},
        {"type": "event", "event": "push_to_llm"},
        {"type": "user_text", "turn_idx": None, "text": "Yes"},
        {"type": "user_text", "turn_idx": None, "text": "smart energy"},
        {"type": "agent_text", "turn_idx": 1, "text": "Noted."},
        {"type": "user_text", "turn_idx": None, "text": "As soon as possible"},
    ):
        asyncio.run(tap.send_json(msg))

    assert [s["text"] for s in v.segments] == [
        "Ten to fifteen kWp",
        "Yes smart energy",
        "As soon as possible",
    ]
    assert [s["idx"] for s in v.segments] == [0, 1, 2]


def test_english_prompt_has_no_contradictory_switch_rule():
    v = main._new_visit()
    lv_en = main.Live(sid="en-prompt", visit=v, lang="en")
    lv_es = main.Live(sid="es-prompt", visit=v, lang="es")
    assert "Never switch back to\n  English" not in main._prompt(lv_en)
    assert "Never switch back to" in main._prompt(lv_es)


def test_live_record_answer_fuzzy_quote_self_correction_conflict_and_photo_guard(client):
    v = main._new_visit()
    ws = FakeWS()
    lv = main.Live(sid="live-tools-test", visit=v, websocket=ws, lang="en")

    # 1. Fuzzy STT quote (minor typo) MUST be accepted and store the real segment text
    v.segments.append({"idx": 0, "speaker": "On site", "text": "It's a classic gable roof on the south side", "source": "live"})
    out = _tool(lv, "record_answer", item_id="roof_type", value="gable", quote="Its a classic gable roof on the south sde")
    assert out["recorded"] is True and out["value"] == "gable"
    ev = v.result["items"]["roof_type"]["evidence"][0]
    assert ev["quote"] == "It's a classic gable roof on the south side"

    # 2. Live self-correction (equal confidence) MUST update the answer to the newer statement
    v.segments.append({"idx": 1, "speaker": "On site", "text": "Actually sorry, looking from outside it is a hip roof", "source": "live"})
    out = _tool(lv, "record_answer", item_id="roof_type", value="hip", quote="it is a hip roof")
    assert out["recorded"] is True and out["value"] == "hip"
    assert v.result["items"]["roof_type"]["value"] == "hip"

    # 3. Calling record_answer on an image item returns helpful guidance to use check_camera
    out = _tool(lv, "record_answer", item_id="photo_roof_overview", value="done", quote="it is a hip roof")
    assert out["recorded"] is False and "check_camera" in out["ask"]

    # 4. Photo vs live speech disagreement returns conflict + ask to clarify
    engine.add_photo(v, "meter.jpg", _jpeg())
    asyncio.run(engine.analyze_photo(v, "meter.jpg"))
    engine.fuse(v)
    v.segments.append({"idx": 2, "speaker": "On site", "text": "The homeowner says no replacement needed", "source": "live"})
    out = _tool(lv, "record_answer", item_id="meter_cabinet_replacement", value="no", quote="no replacement needed")
    assert out["recorded"] is True and out["status"] == "conflict" and "disagrees" in out["ask"]


def test_live_camera_check_watch_frames_focus_switch_language_and_lookup(client, monkeypatch):
    v = main._new_visit()
    ws = FakeWS()
    sid = "live-session-1234567890"
    lv = main.Live(sid=sid, visit=v, websocket=ws, watching=True, lang="en")
    main.LIVE[sid] = lv

    # /api/frames validation
    assert client.post("/api/frames/unknown-sid", json={"image": _data_url(_jpeg())}).status_code == 404
    assert client.post(f"/api/frames/{sid}", json={"image": ""}).status_code == 400
    assert client.post(f"/api/frames/{sid}", json={"image": "data:image/jpeg;base64,"}).status_code == 400
    assert client.post(f"/api/frames/{sid}", json={"image": "not!!base64!!"}).status_code == 400
    monkeypatch.setattr(gemini, "MAX_IMAGE_BYTES", 50)
    assert client.post(f"/api/frames/{sid}", json={"image": _data_url(_jpeg())}).status_code == 413
    monkeypatch.setattr(gemini, "MAX_IMAGE_BYTES", 20 * 1024 * 1024)

    # /api/live/{sid}/watch toggle
    assert client.post(f"/api/live/{sid}/watch?on=false").json() == {"watching": False}
    assert lv.watching is False
    assert client.post("/api/live/unknown-sid/watch?on=true").status_code == 404

    # focus_item
    out = _tool(lv, "focus_item", item_id="photo_access_path")
    assert out["focused"] == "Photo: access path to technical room" and lv.focus == "photo_access_path"
    assert _tool(lv, "focus_item", item_id="no_such_id")["error"] == "unknown item_id"

    # check_camera with camera unavailable (short timeout via monkeypatch)
    async def no_frame(_live):
        return None

    monkeypatch.setattr(main, "_fresh_frame", no_frame)
    out = _tool(lv, "check_camera")
    assert out["camera_available"] is False

    # check_camera with usable frame fills photo_access_path and advances to next item
    async def good_frame(_live):
        return _jpeg()

    monkeypatch.setattr(main, "_fresh_frame", good_frame)
    out = _tool(lv, "check_camera", item_id="photo_access_path")
    assert out["saved"] is True
    assert v.result["items"]["photo_access_path"]["status"] == "filled"
    assert out["next"] is not None
    assert any(m.get("type") == "watch" and m.get("captured") for m in ws.sent)

    # Background watch loop captures a missing slot and pushes findings
    async def meter_backend(model, system, parts):
        return json.dumps({
            "caption": "Meter cabinet open", "coach": "Captured meter cabinet.",
            "quality": {"usable": True, "issues": []},
            "slots": [{"item_id": "photo_meter_cabinet_open", "fit": 0.9}],
            "observations": [], "risks": [{"level": "high", "text": "Old fuses"}],
        })

    gemini.set_backend(meter_backend)
    lv.watching = True
    lv.frame = _jpeg()
    asyncio.run(main._watch(lv))
    assert v.result["items"]["photo_meter_cabinet_open"]["status"] == "filled"
    assert len(lv.findings) == 1
    # get_next_item drains live.findings
    nxt = _tool(lv, "get_next_item")
    assert len(nxt["new_camera_findings"]) == 1 and lv.findings == []

    # switch_language updates live.lang, reconfigures gradbot input_handle, and notifies browser
    inp = AsyncMock()
    out = _tool(lv, "switch_language", input_handle=inp, language="de")
    assert out["switched"] is True and lv.lang == "de"
    inp.send_config.assert_awaited_once()
    assert inp.send_config.call_args.args[0].language == main.gradbot.Lang.De
    assert any(m == {"type": "language", "language": "de"} for m in ws.sent)

    # lookup without Tavily key vs with Tavily key
    monkeypatch.setattr(main, "TAVILY_API_KEY", "")
    assert "not" in _tool(lv, "lookup", query="Viessmann Vitodens 200")["say"].lower() or "isn't" in _tool(lv, "lookup", query="Viessmann")["say"].lower()

    monkeypatch.setattr(main, "TAVILY_API_KEY", "fake-tavily")

    class FakeTavilyClient:
        def __init__(self, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass
        async def post(self, url, json):
            return httpx.Response(200, request=httpx.Request("POST", url), json={
                "answer": "Max sound power is 54 dB(A).",
                "results": [{"title": "Datasheet", "url": "https://example.com/spec"}],
            })

    monkeypatch.setattr(main.httpx, "AsyncClient", FakeTavilyClient)
    lu = _tool(lv, "lookup", query="heat pump noise")
    assert "54 dB" in lu["answer"] and len(lu["sources"]) == 1

    # Unknown tool returns error
    assert "Unknown tool" in _tool(lv, "does_not_exist")["error"]


def test_ws_call_lifecycle_start_config_stop(client, monkeypatch):
    vid = client.post("/api/visits/empty").json()["id"]
    sid = "ws-e2e-session-0123456789"

    configs_seen = []

    class FakeInputHandle:
        async def send_audio(self, data): pass
        async def send_config(self, cfg): configs_seen.append(cfg)
        async def close(self): pass

    class FakeOutputHandle:
        def __init__(self):
            self._done = asyncio.Event()
        async def receive(self):
            await self._done.wait()
            return None

    async def fake_run(**kwargs):
        configs_seen.append(kwargs["session_config"])
        out_h = FakeOutputHandle()
        inp_h = FakeInputHandle()
        orig_close = inp_h.close

        async def close_both():
            out_h._done.set()
            await orig_close()

        inp_h.close = close_both
        return inp_h, out_h

    monkeypatch.setattr(main.gradbot.websocket.gradbot, "run", fake_run)

    with client.websocket_connect("/ws/call") as ws:
        ws.send_json({"type": "start", "sid": sid, "visit_id": vid, "watch": True, "language": "en"})
        # Wait briefly for start to register LIVE[sid]
        deadline = time.monotonic() + 2.0
        while sid not in main.LIVE and time.monotonic() < deadline:
            time.sleep(0.02)
        assert sid in main.LIVE and main.LIVE[sid].watching is True and main.LIVE[sid].lang == "en"

        # Send mid-call config change (watch=False, language=fr)
        ws.send_json({"type": "config", "watch": False, "language": "fr"})
        deadline = time.monotonic() + 2.0
        while main.LIVE[sid].lang != "fr" and time.monotonic() < deadline:
            time.sleep(0.02)
        assert main.LIVE[sid].watching is False and main.LIVE[sid].lang == "fr"
        assert main.VISITS[vid].language == "fr"

        ws.send_json({"type": "stop"})

    assert sid not in main.LIVE
    assert len(configs_seen) == 2
    assert configs_seen[0].language == main.gradbot.Lang.En
    assert configs_seen[1].language == main.gradbot.Lang.Fr
    assert any("Live call ended" in e["text"] for e in main.VISITS[vid].events)


def test_fresh_frame_roundtrip_and_unusable_camera_shot(client):
    v = main._new_visit()
    sid = "fresh-frame-roundtrip-sid"
    ws = FakeWS()
    lv = main.Live(sid=sid, visit=v, websocket=ws, lang="en")
    main.LIVE[sid] = lv

    jpeg = _jpeg(96, 72)

    async def run_roundtrip():
        async def responder():
            while not any(m.get("type") == "capture" for m in ws.sent):
                await asyncio.sleep(0.01)
            lv.frame = jpeg
            lv.frame_ts = time.monotonic()
            lv.frame_event.set()

        t = asyncio.create_task(responder())
        got = await main._fresh_frame(lv)
        await t
        return got

    assert asyncio.run(run_roundtrip()) == jpeg

    # Unusable shot from check_camera must NOT be saved into visit.photos
    async def blurry_backend(model, system, parts):
        return json.dumps({
            "caption": "Too dark to read",
            "coach": "Turn on the light and hold closer.",
            "quality": {"usable": False, "issues": ["too dark", "blurry"]},
            "slots": [{"item_id": "photo_meter_cabinet_open", "fit": 0.8}],
            "observations": [],
            "risks": [],
        })

    gemini.set_backend(blurry_backend)
    lv.frame = jpeg
    lv.frame_ts = time.monotonic()
    lv.frame_event.set()
    # Keep _fresh_frame fast by pre-populating via a quick capture responder
    orig_push = main._push

    async def auto_reply_push(live, payload):
        await orig_push(live, payload)
        if payload.get("type") == "capture":
            live.frame = jpeg
            live.frame_ts = time.monotonic()
            live.frame_event.set()

    main._push = auto_reply_push
    try:
        out = _tool(lv, "check_camera", item_id="photo_meter_cabinet_open")
    finally:
        main._push = orig_push
    assert out["saved"] is False
    assert out["issues"] == ["too dark", "blurry"]
    assert "light" in out["coach"].lower()
    assert len(v.photos) == 0


def test_domain_flag_rules_and_gemini_json_retry():
    # Domain rules across sample + Reonic-style questions
    v = engine.Visit(schema=schema.load())
    v.overrides["interested_products"] = {"value": ["PV", "heat pump", "wallbox"]}
    v.overrides["meter_cabinet_condition"] = {"value": "old (wooden board / screw-in fuses)"}
    v.overrides["meter_cabinet_replacement"] = {"value": "no"}
    v.overrides["free_meter_space"] = {"value": "no"}
    v.overrides["hot_water_supply"] = {"value": ["instantaneous water heater"]}
    v.overrides["electric_car"] = {"value": "planned"}
    v.overrides["main_fuse_rating"] = {"value": "35 A"}
    v.overrides["shading"] = {"value": "none"}  # contains "neighbouring buildings" — must NOT shadow distance_to_neighbour
    v.overrides["distance_to_neighbour"] = {"value": "< 3 m"}
    v.overrides["existing_systems"] = {"value": ["solar thermal"]}
    v.overrides["access_issues"] = {"value": "yes"}
    v.overrides["roof_obstacles"] = {"value": ["chimney"]}
    flags = " | ".join(f["text"] for f in engine.fuse(v)["flags"])
    for needle in (
        "Old meter cabinet",
        "replacement is marked 'no'",
        "No free meter space",
        "No hot-water tank",
        "verify main fuse capacity",
        "check noise limits",
        "Existing system on site",
        "Access problems reported",
        "Roof obstacles (chimney)",
    ):
        assert needle in flags

    # Reonic-wording rules: scaffolding, ownership, competing offer, neighbour distance alongside shading
    raw = {"blocks": [{"title": "PV", "segments": [{"title": "Site", "items": [
        {"id": "shade", "type": "radio", "label": "Shading from trees or neighbouring buildings?", "options": ["None", "Partial"]},
        {"id": "scaff", "type": "radio", "label": "Can scaffolding be put up?", "options": ["Yes", "No"]},
        {"id": "own", "type": "radio", "label": "Ownership status", "options": ["Owner", "Not the owner"]},
        {"id": "comp", "type": "radio", "label": "Competing offer received?", "options": ["Yes", "No"]},
        {"id": "hp_dist", "type": "radio", "label": "How far is the heat pump's location from neighbouring buildings?", "options": ["< 5 m", "5-10 m"]},
    ]}]}]}
    v2 = engine.Visit(schema=schema.normalize(raw))
    v2.overrides["shade"] = {"value": "None"}
    v2.overrides["scaff"] = {"value": "No"}
    v2.overrides["own"] = {"value": "Not the owner"}
    v2.overrides["comp"] = {"value": "Yes"}
    v2.overrides["hp_dist"] = {"value": "< 5 m"}
    flags2 = " | ".join(f["text"] for f in engine.fuse(v2)["flags"])
    assert "Scaffolding can't be put up" in flags2
    assert "owner's consent" in flags2
    assert "Competing offer received" in flags2
    assert "check noise limits" in flags2

    # gemini.parse_json strips markdown code fences and ask_json retries once on transient error
    assert gemini.parse_json('```json\n{"ok": true}\n```') == {"ok": True}
    attempts = 0

    async def retry_backend(model, system, parts):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("temporary glitch")
        return '```json\n{"recovered": 1}\n```'

    gemini.set_backend(retry_backend)
    try:
        assert asyncio.run(gemini.ask_json("sys", ["hi"], retries=1)) == {"recovered": 1}
        assert attempts == 2
    finally:
        gemini.set_backend(None)


# ── 6. Gemini OpenAI-compatible voice relay ─────────────────────────────────


def test_gemini_openai_proxy_streaming_and_thought_signature(client, monkeypatch):
    seen_upstream_payloads = []
    seen_upstream_auth = []

    class FakeStreamResp:
        status_code = 200
        headers = {"content-type": "text/event-stream"}

        async def aiter_lines(self):
            # Gemini omits `index` on delta.tool_calls and returns a thought_signature
            chunk1 = {
                "id": "c1",
                "choices": [{"delta": {"tool_calls": [{
                    "id": "call_abc",
                    "type": "function",
                    "function": {"name": "get_next_item", "arguments": "{}"},
                    "extra_content": {"google": {"thought_signature": "sig-real-123"}},
                }]}}],
            }
            # Edge case: extra_content.google is None -> must not crash
            chunk2 = {
                "id": "c2",
                "choices": [{"delta": {"tool_calls": [{"id": "call_null", "extra_content": {"google": None}}]}}],
            }
            yield "data: " + json.dumps(chunk1)
            yield ""
            yield "data: " + json.dumps(chunk2)
            yield ""
            yield "data: [DONE]"
            yield ""

        async def aclose(self): pass

    class FakeRelayClient:
        def __init__(self, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass

        def build_request(self, method, url, headers=None, json=None):
            seen_upstream_auth.append((headers or {}).get("Authorization"))
            seen_upstream_payloads.append(json)
            return httpx.Request(method, url)

        async def send(self, req, stream=False):
            return FakeStreamResp()

        async def post(self, url, headers=None, json=None):
            seen_upstream_auth.append((headers or {}).get("Authorization"))
            seen_upstream_payloads.append(json)
            return httpx.Response(200, request=httpx.Request("POST", url), json={
                "id": "c3",
                "choices": [{"message": {"role": "assistant", "content": "Hello!"}}],
            })

        async def aclose(self): pass

    monkeypatch.setattr(main.httpx, "AsyncClient", FakeRelayClient)
    monkeypatch.setattr(main, "_RELAY_UPSTREAM_KEY", "upstream-secret-key")
    auth_hdr = {"Authorization": f"Bearer {main._RELAY_TOKEN}"}

    # 1. Streaming call: adds missing `index` and captures `thought_signature`
    r1 = client.post(
        "/api/gemini-openai/chat/completions",
        headers=auth_hdr,
        json={"model": "gemini-3.8-flash", "stream": True, "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r1.status_code == 200
    data_lines = [line[6:] for line in r1.text.splitlines() if line.startswith("data: ") and line != "data: [DONE]"]
    c1 = json.loads(data_lines[0])
    assert c1["choices"][0]["delta"]["tool_calls"][0]["index"] == 0
    assert main._THOUGHT_SIGS["call_abc"] == "sig-real-123"
    assert seen_upstream_auth[0] == "Bearer upstream-secret-key"

    # 2. Follow-up non-streaming call injects remembered thought_signature for call_abc and fallback for unknown call
    r2 = client.post(
        "/api/gemini-openai/chat/completions",
        headers=auth_hdr,
        json={
            "model": "gemini-3.8-flash",
            "stream": False,
            "messages": [
                {"role": "assistant", "tool_calls": [
                    {"id": "call_abc", "type": "function", "function": {"name": "get_next_item", "arguments": "{}"}},
                    {"id": "call_unseen", "type": "function", "function": {"name": "finish_check", "arguments": "{}"}},
                ]},
            ],
        },
    )
    assert r2.status_code == 200
    tcs = seen_upstream_payloads[-1]["messages"][0]["tool_calls"]
    assert tcs[0]["extra_content"]["google"]["thought_signature"] == "sig-real-123"
    assert tcs[1]["extra_content"]["google"]["thought_signature"] == main._THOUGHT_SIG_FALLBACK


# ── 7. Conflict choices, manual not-possible, and customer signature ────────


def _sig_png(blank: bool = False) -> bytes:
    from PIL import ImageDraw
    img = Image.new("RGBA", (240, 90), (0, 0, 0, 0))
    if not blank:
        ImageDraw.Draw(img).line([(20, 60), (110, 25), (210, 55)], fill=(23, 23, 23, 255), width=4)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def test_conflict_choices_manual_not_possible_and_signature_lifecycle(client, monkeypatch):
    # 1. Conflict carries structured conflict_choices for 1-click UI resolution
    files = [("photos", ("meter.jpg", _jpeg(), "image/jpeg"))]
    r = client.post("/api/visits", files=files, data={"transcript": TRANSCRIPT_TEXT})
    vid = r.json()["id"]
    state = _wait_batch_done(client, vid)
    mr = state["result"]["items"]["meter_cabinet_replacement"]
    assert mr["status"] == "conflict"
    assert [c["source"] for c in mr["conflict_choices"]] == ["photo", "conversation"]
    assert mr["conflict_choices"][0]["value"] == "yes"
    assert mr["conflict_choices"][1]["value"] == "no"

    # 2. Manual not-possible marks item with human evidence, rejects empty/signature/unknown, and can reopen
    assert client.post(f"/api/visits/{vid}/items/photo_roof_overview/not-possible", json={"reason": "   "}).status_code == 400
    assert client.post(f"/api/visits/{vid}/items/customer_signature/not-possible", json={"reason": "no pen"}).status_code == 400
    assert client.post(f"/api/visits/{vid}/items/nonexistent/not-possible", json={"reason": "x"}).status_code == 400

    np = client.post(f"/api/visits/{vid}/items/photo_roof_overview/not-possible", json={"reason": "Roof covered in snow"})
    assert np.status_code == 200
    np_item = np.json()["result"]["items"]["photo_roof_overview"]
    assert np_item["status"] == "not possible"
    assert "Roof covered in snow" in np_item["note"]
    assert np_item["evidence"][0]["type"] == "human"

    reopened = client.post(f"/api/visits/{vid}/items/photo_roof_overview", json={"value": None})
    assert reopened.status_code == 200
    assert reopened.json()["result"]["items"]["photo_roof_overview"]["status"] == "missing"

    # Also test manual not-possible on an answerable item gets replaced when answered
    client.post(f"/api/visits/{vid}/items/roof_type/not-possible", json={"reason": "Too dark"})
    ans = client.post(f"/api/visits/{vid}/items/roof_type", json={"value": "gable", "note": "Selected by user"})
    assert ans.status_code == 200 and ans.json()["result"]["items"]["roof_type"]["status"] == "filled"

    # 3. Customer signature endpoint: validation, save, fetch PNG, export, clear
    sig_url = f"/api/visits/{vid}/signatures/customer_signature"
    assert client.get(sig_url).status_code == 404
    assert client.post(sig_url, json={"image": "not!!base64!!"}).status_code == 400
    assert client.post(sig_url, json={"image": "data:image/png;base64," + base64.b64encode(_sig_png(blank=True)).decode()}).status_code == 400
    assert client.post(f"/api/visits/{vid}/signatures/roof_type", json={"image": "data:image/png;base64," + base64.b64encode(_sig_png()).decode()}).status_code == 400
    monkeypatch.setattr(engine, "MAX_SIGNATURE_BYTES", 50)
    assert client.post(sig_url, json={"image": "data:image/png;base64," + base64.b64encode(_sig_png()).decode()}).status_code == 413
    monkeypatch.setattr(engine, "MAX_SIGNATURE_BYTES", 2 * 1024 * 1024)

    # Save valid signature with signer name
    data_url = "data:image/png;base64," + base64.b64encode(_sig_png()).decode()
    saved = client.post(sig_url, json={"image": data_url, "signer": "Maria Weber"})
    assert saved.status_code == 200
    sig_item = saved.json()["result"]["items"]["customer_signature"]
    assert sig_item["status"] == "filled" and sig_item["signed"] is True
    assert sig_item["value"] == "Signed by Maria Weber"

    # PNG endpoint serves valid white-backed PNG
    png_resp = client.get(sig_url)
    assert png_resp.status_code == 200 and png_resp.headers["content-type"] == "image/png"
    im = Image.open(io.BytesIO(png_resp.content))
    assert im.format == "PNG" and im.mode == "RGB"

    # Export carries signature status and signer evidence
    exp = client.get(f"/api/visits/{vid}/export").json()
    assert exp["items"]["customer_signature"]["status"] == "filled"
    assert exp["items"]["customer_signature"]["evidence"][0]["signer"] == "Maria Weber"

    # Clear signature returns item to needs human & 404 on GET
    cleared = client.post(sig_url, json={"image": None})
    assert cleared.status_code == 200
    assert cleared.json()["result"]["items"]["customer_signature"]["status"] == "needs human"
    assert client.get(sig_url).status_code == 404


# ── 8. SQLite persistence, visit management, targeted photo slots & demo ────


def test_sqlite_persistence_survives_restart_and_visit_management(client, tmp_path, monkeypatch):
    from copilot import store

    db_path = tmp_path / "visits.db"
    disk_store = store.VisitStore(db_path)
    monkeypatch.setattr(main, "STORE", disk_store)
    main.VISITS.clear()

    # Create visit with title, photo, override, not-possible, and signature
    r = client.post(
        "/api/visits",
        files=[("photos", ("roof.jpg", _jpeg(), "image/jpeg"))],
        data={"title": "Müller · Hauptstr. 12", "transcript": TRANSCRIPT_TEXT},
    )
    assert r.status_code == 200
    vid = r.json()["id"]
    _wait_batch_done(client, vid)
    client.post(f"/api/visits/{vid}/items/installer_notes", json={"value": "South gable"})
    client.post(f"/api/visits/{vid}/items/photo_access_path/not-possible", json={"reason": "Locked door"})
    sig_b64 = "data:image/png;base64," + base64.b64encode(_sig_png()).decode()
    client.post(f"/api/visits/{vid}/signatures/customer_signature", json={"image": sig_b64, "signer": "Hans Müller"})

    # Rename visit
    patched = client.patch(f"/api/visits/{vid}", json={"title": "Müller · Hauptstr. 12A"})
    assert patched.status_code == 200 and patched.json()["title"] == "Müller · Hauptstr. 12A"

    # Simulate a full server restart: wipe in-memory VISITS and open a brand-new SQLite connection
    main.VISITS.clear()
    disk_store.close()
    reopened_store = store.VisitStore(db_path)
    monkeypatch.setattr(main, "STORE", reopened_store)

    # Visit list and full visit state (including photo bytes + signature PNG) survive restart!
    listing = client.get("/api/visits").json()["visits"]
    assert len(listing) == 1 and listing[0]["id"] == vid and listing[0]["title"] == "Müller · Hauptstr. 12A"
    assert listing[0]["photo_count"] == 1 and listing[0]["signed"] is True

    reloaded = client.get(f"/api/visits/{vid}").json()
    assert reloaded["title"] == "Müller · Hauptstr. 12A"
    assert reloaded["result"]["items"]["installer_notes"]["value"] == "South gable"
    assert reloaded["result"]["items"]["photo_access_path"]["status"] == "not possible"
    assert reloaded["result"]["items"]["customer_signature"]["value"] == "Signed by Hans Müller"
    assert client.get(f"/api/visits/{vid}/photos/roof.jpg").status_code == 200
    assert client.get(f"/api/visits/{vid}/signatures/customer_signature").status_code == 200

    # Active live call protects visit from deletion (409); ending call allows deletion (200 -> 404)
    main.LIVE["active-sid-keep"] = main.Live(sid="active-sid-keep", visit=main.VISITS[vid])
    assert client.delete(f"/api/visits/{vid}").status_code == 409
    main.LIVE.pop("active-sid-keep", None)
    assert client.delete(f"/api/visits/{vid}").status_code == 200
    assert client.get(f"/api/visits/{vid}").status_code == 404
    assert client.delete(f"/api/visits/{vid}").status_code == 404
    reopened_store.close()


def test_targeted_photo_slot_upload_reassign_and_delete(client):
    vid = client.post("/api/visits/empty").json()["id"]

    # Invalid slot_id -> 400
    bad_slot = client.post(
        f"/api/visits/{vid}/photos",
        files=[("photos", ("custom.jpg", _jpeg(), "image/jpeg"))],
        data={"slot_id": "roof_type"},  # radio, not an image slot
    )
    assert bad_slot.status_code == 400

    # Upload targeting photo_meter_cabinet_open pins photo immediately even though fake Gemini defaults to photo_access_path
    r = client.post(
        f"/api/visits/{vid}/photos",
        files=[("photos", ("custom.jpg", _jpeg(), "image/jpeg"))],
        data={"slot_id": "photo_meter_cabinet_open"},
    )
    assert r.status_code == 200 and r.json()["slot_id"] == "photo_meter_cabinet_open"
    s1 = _wait_batch_done(client, vid)
    assert s1["result"]["items"]["photo_meter_cabinet_open"]["value"] == ["custom.jpg"]
    assert s1["result"]["items"]["photo_access_path"]["status"] == "missing"
    p_meta = next(p for p in s1["photos"] if p["name"] == "custom.jpg")
    assert p_meta["slot_id"] == "photo_meter_cabinet_open"

    # Reassign photo to photo_roof_overview
    reassigned = client.post(f"/api/visits/{vid}/photos/custom.jpg/slot", json={"item_id": "photo_roof_overview"})
    assert reassigned.status_code == 200
    items = reassigned.json()["result"]["items"]
    assert items["photo_roof_overview"]["value"] == ["custom.jpg"]
    assert items["photo_meter_cabinet_open"]["status"] == "missing"

    # Reset photo slot back to Auto (AI) -> falls back to fake Gemini's photo_access_path slot
    auto = client.post(f"/api/visits/{vid}/photos/custom.jpg/slot", json={"item_id": None})
    assert auto.status_code == 200
    assert auto.json()["result"]["items"]["photo_access_path"]["value"] == ["custom.jpg"]
    assert auto.json()["result"]["items"]["photo_roof_overview"]["status"] == "missing"

    # Invalid photo / slot -> 404 / 400
    assert client.post(f"/api/visits/{vid}/photos/nope.jpg/slot", json={"item_id": "photo_roof_overview"}).status_code == 404
    assert client.post(f"/api/visits/{vid}/photos/custom.jpg/slot", json={"item_id": "roof_type"}).status_code == 400

    # Delete photo removes it from photos & checklist
    deleted = client.delete(f"/api/visits/{vid}/photos/custom.jpg")
    assert deleted.status_code == 200
    assert deleted.json()["photos"] == []
    assert deleted.json()["result"]["items"]["photo_access_path"]["status"] == "missing"
    assert client.delete(f"/api/visits/{vid}/photos/custom.jpg").status_code == 404


def test_builtin_sample_visit_fallback_when_no_external_data(client, tmp_path, monkeypatch):
    # When neither sample_visit nor reonic-challenge exists, Load sample creates a populated built-in demo visit
    monkeypatch.setattr(main, "ROOT", tmp_path)
    monkeypatch.setattr(main, "SAMPLE_VISIT", tmp_path / "data" / "sample_visit")
    r = client.post("/api/visits/sample")
    assert r.status_code == 200
    body = r.json()
    assert body["title"] == "Sample visit · Musterstr. 14"
    assert len(body["photos"]) == 1 and len(body["segments"]) >= 6
    _wait_batch_done(client, body["id"])


def test_live_frame_focus_ignores_non_image_items_and_keeps_coach_prompt(client):
    """When live.focus is a radio/checkbox/freetext item, _analyze_frame must still use
    FRAME_SYSTEM ('any open checklist photo slot') instead of asking the installer to photograph a radio question."""
    v = main._new_visit()
    lv = main.Live(sid="non-image-focus-sid", visit=v, focus="roof_type", lang="en")
    seen_systems = []

    async def capture_sys(model, system, parts):
        seen_systems.append(system)
        return json.dumps({
            "caption": "Blurry wall",
            "coach": "Point the camera at the roof or meter cabinet.",
            "quality": {"usable": False, "issues": ["wrong subject"]},
            "slots": [],
            "observations": [],
            "risks": [],
        })

    gemini.set_backend(capture_sys)
    asyncio.run(main._analyze_frame(lv, _jpeg(), fast=False))
    assert len(seen_systems) == 1
    assert "any open checklist photo slot" in seen_systems[0]
    assert "Roof shape" not in seen_systems[0]
    assert 'Also return "coach"' in seen_systems[0]

    # When focused on an actual image item, it targets that specific photo slot
    lv.focus = "photo_meter_cabinet_open"
    asyncio.run(main._analyze_frame(lv, _jpeg(), fast=False))
    assert len(seen_systems) == 2
    assert '"Photo: meter cabinet (open)"' in seen_systems[1]


def test_sqlite_store_concurrent_startup_does_not_lock(tmp_path):
    """Opening the same SQLite DB concurrently across threads must configure busy_timeout cleanly."""
    from concurrent.futures import ThreadPoolExecutor
    from copilot import store

    db_path = tmp_path / "concurrent.db"

    def open_and_save(idx: int):
        s = store.VisitStore(db_path)
        try:
            v = engine.Visit(schema=schema.load(), title=f"Concurrent {idx}")
            engine.fuse(v)
            s.save(v)
            return v.id
        finally:
            s.close()

    with ThreadPoolExecutor(max_workers=6) as pool:
        ids = list(pool.map(open_and_save, range(6)))

    check = store.VisitStore(db_path)
    try:
        listed = {r["id"] for r in check.list_summaries(limit=20)}
        assert set(ids) <= listed
    finally:
        check.close()


# ── 9. Non-rewriting SQLite, live extraction, boxes/OCR, DE rules, readiness ──


def test_sqlite_store_skips_unchanged_photo_blob_rewrites(tmp_path):
    """Repeated fuse()/save() calls must update analysis metadata without rewriting JPEG BLOBs."""
    from copilot import store

    db_path = tmp_path / "no_rewrite.db"
    s = store.VisitStore(db_path)
    try:
        # Fail loudly if any UPDATE ever touches visit_photos.bytes after initial INSERT
        s._conn.execute(
            """
            CREATE TRIGGER forbid_blob_rewrite
            BEFORE UPDATE OF bytes ON visit_photos
            BEGIN
                SELECT RAISE(ABORT, 'photo bytes must not be rewritten');
            END;
            """
        )
        v = engine.Visit(schema=schema.load(), title="Blob test")
        v._persist = s.save
        engine.add_photo(v, "cabinet.jpg", _jpeg())
        engine.fuse(v)  # initial insert

        # Mutate analysis + checklist overrides -> fuse() saves again without touching bytes
        v.photos["cabinet.jpg"]["analysis"] = {"caption": "Updated analysis", "quality": {"usable": True, "issues": []}}
        engine.correct(v, "roof_type", "gable")
        engine.fuse(v)  # unchanged metadata -> skips photo UPDATE completely

        reloaded = s.load(v.id)
        assert reloaded is not None
        assert reloaded.photos["cabinet.jpg"]["analysis"]["caption"] == "Updated analysis"
        assert reloaded.photos["cabinet.jpg"]["bytes"] == v.photos["cabinet.jpg"]["bytes"]
    finally:
        s.close()


def test_live_transcript_extraction_captures_unrecorded_answers(client):
    """Multi-fact live STT turns that the voice agent didn't explicitly record are captured via /extract-live."""
    vid = client.post("/api/visits/empty").json()["id"]
    v = main.VISITS[vid]
    v.segments.extend([
        {"idx": 0, "speaker": "On site", "text": "We want solar panels and a heat pump.", "source": "live"},
        {"idx": 1, "speaker": "On site", "text": "We have a 20 year old gas boiler and radiators everywhere.", "source": "live"},
    ])
    # Voice agent only recorded interested_products; missed current_heating & heat_distribution
    v.live_answers.append({
        "item_id": "interested_products",
        "value": ["PV", "heat pump"],
        "segment": 0,
        "quote": "We want solar panels and a heat pump.",
        "confidence": 0.85,
    })
    engine.fuse(v)

    async def live_backend(model, system, parts):
        return json.dumps({
            "answers": [
                {"item_id": "interested_products", "value": ["PV", "heat pump"], "segment": 0,
                 "quote": "We want solar panels and a heat pump.", "confidence": 0.8},
                {"item_id": "current_heating", "value": "gas boiler", "segment": 1,
                 "quote": "20 year old gas boiler", "confidence": 0.85},
                {"item_id": "heat_distribution", "value": "radiators", "segment": 1,
                 "quote": "radiators everywhere", "confidence": 0.85},
            ],
            "risks": [{"level": "medium", "text": "20-year-old boiler near end of life", "segment": 1}],
        })

    gemini.set_backend(live_backend)
    r1 = client.post(f"/api/visits/{vid}/extract-live")
    assert r1.status_code == 200
    body1 = r1.json()
    assert body1["extracted"] == 2
    assert body1["result"]["items"]["current_heating"]["value"] == "gas boiler"
    assert body1["result"]["items"]["heat_distribution"]["value"] == "radiators"
    assert any("end of life" in f["text"] for f in body1["result"]["flags"])

    # Second call with no new live segments is an idempotent no-op
    r2 = client.post(f"/api/visits/{vid}/extract-live")
    assert r2.status_code == 200 and r2.json()["extracted"] == 0


def test_photo_vs_photo_conflict_ocr_boxes_and_german_rules(client):
    """Photo-vs-photo disagreement raises conflict; boxes/OCR specs sanitize cleanly; German checklists trigger rules."""
    v = main._new_visit("Box & OCR test")
    engine.add_photo(v, "cab_1.jpg", _jpeg())
    engine.add_photo(v, "cab_2.jpg", _jpeg())
    v.photos["cab_1.jpg"]["analysis"] = {
        "caption": "Old wooden board with screw fuses",
        "quality": {"usable": True, "issues": []},
        "slots": [{"item_id": "photo_meter_cabinet_open", "fit": 0.92}],
        "observations": [{
            "item_id": "meter_cabinet_condition",
            "value": "old (wooden board / screw-in fuses)",
            "confidence": 0.9,
            "detail": "Screw-in fuses",
            "box_2d": [100, 200, 600, 800],
        }],
        "risks": [
            {"level": "high", "text": "Old wooden board", "box_2d": [50, 50, 900, 900]},
            {"level": '"><script>', "text": "Bad box ignored", "box_2d": [500, 500, 502, 502]},  # too tiny -> dropped
        ],
        "specs": [{"label": "Brand", "value": "Viessmann"}, {"label": "Year", "value": "2009"}],
    }
    v.photos["cab_2.jpg"]["analysis"] = {
        "caption": "Modern DIN rail enclosure",
        "quality": {"usable": True, "issues": []},
        "slots": [{"item_id": "photo_meter_cabinet_open", "fit": 0.88}],
        "observations": [{
            "item_id": "meter_cabinet_condition",
            "value": "modern (DIN rail, free meter space)",
            "confidence": 0.82,
            "detail": "DIN rail",
        }],
        "risks": [],
    }
    engine.fuse(v)

    # Photo-vs-photo disagreement on a radio question surfaces conflict with both photos as choices
    mc = v.result["items"]["meter_cabinet_condition"]
    assert mc["status"] == "conflict"
    assert len(mc["conflict_choices"]) == 2
    assert {c["file"] for c in mc["conflict_choices"]} == {"cab_1.jpg", "cab_2.jpg"}

    # Sanitized boxes & OCR specs appear in state + export
    st = main._state(v)
    p1 = next(p for p in st["photos"] if p["name"] == "cab_1.jpg")
    assert len(p1["boxes"]) == 2
    assert p1["boxes"][0]["box"] == [50, 50, 900, 900] and p1["boxes"][0]["level"] == "high"
    assert p1["specs"] == [{"label": "Brand", "value": "Viessmann"}, {"label": "Year", "value": "2009"}]
    exp = engine.export(v)
    assert exp["specs"]["cab_1.jpg"] == p1["specs"]
    assert "readiness" in exp

    # German checklist wording triggers domain rules and German implied-absence hides photo slots
    de_raw = {"blocks": [{"title": "PV & WP", "segments": [{"title": "Bestand", "items": [
        {"id": "dach", "type": "radio", "label": "Dacheindeckung / Ziegel", "options": ["Ziegel", "Wellasbest / Faserzement"]},
        {"id": "zs", "type": "radio", "label": "Zählerschrank Zustand", "options": ["Modern", "Alt (Holztafel)"]},
        {"id": "ww", "type": "radio", "label": "Warmwasserbereitung", "options": ["Durchlauferhitzer", "Warmwasserspeicher"]},
        {"id": "denkmal", "type": "radio", "label": "Steht das Gebäude unter Denkmalschutz?", "options": ["Ja", "Nein"]},
        {"id": "st_q", "type": "radio", "label": "Gibt es eine Solarthermieanlage?", "options": ["Ja", "Nein"]},
        {"id": "st_img", "type": "image", "label": "Foto: Solarthermieanlage"},
    ]}]}]}
    v_de = engine.Visit(schema=schema.normalize(de_raw))
    v_de.overrides["dach"] = {"value": "Wellasbest / Faserzement"}
    v_de.overrides["zs"] = {"value": "Alt (Holztafel)"}
    v_de.overrides["ww"] = {"value": "Durchlauferhitzer"}
    v_de.overrides["denkmal"] = {"value": "Ja"}
    v_de.overrides["st_q"] = {"value": "Nein"}
    res_de = engine.fuse(v_de)
    flags_de = " | ".join(f["text"] for f in res_de["flags"])
    assert "asbestos" in flags_de
    assert "Old meter cabinet" in flags_de
    assert "No hot-water tank" in flags_de
    assert "Listed building" in flags_de
    assert "st_img" not in res_de["items"]  # hidden because "Gibt es eine Solarthermieanlage?" = Nein


def test_readiness_gate_and_localized_followup(client):
    """Offer readiness distinguishes blocked vs needs_review vs ready, and /followup returns a localized message."""
    vid = client.post("/api/visits/empty").json()["id"]
    st0 = client.get(f"/api/visits/{vid}").json()
    assert st0["readiness"]["status"] == "blocked"
    assert st0["readiness"]["blocker_count"] > 0

    fu_de = client.get(f"/api/visits/{vid}/followup?lang=de")
    assert fu_de.status_code == 200
    fbody = fu_de.json()
    assert fbody["language"] == "de" and fbody["empty"] is False
    assert "Guten Tag" in fbody["text"] and "Benötigte Fotos" in fbody["text"]

    # Fill/mark all visible items on a minimal 2-item visit to verify ready transition
    mini = {"blocks": [{"title": "General", "segments": [{"title": "Basics", "items": [
        {"id": "q1", "type": "radio", "label": "Roof condition", "options": ["good", "needs repair"], "required": True},
        {"id": "q2", "type": "freetext", "label": "Notes"},
    ]}]}]}
    vm = engine.Visit(schema=schema.normalize(mini))
    engine.fuse(vm)
    assert engine.readiness(vm)["status"] == "blocked"
    engine.correct(vm, "q1", "good")
    rd = engine.readiness(vm)
    assert rd["status"] == "ready" and rd["blocker_count"] == 0 and rd["optional_open"] == 1


def test_live_call_turn0_room_pivot_and_ui_sync(client):
    """Prompt embeds STARTING ITEM, /api/live/{sid}/focus steers rooms, and UI edits advance active live focus."""
    vid = client.post("/api/visits/empty").json()["id"]
    v = main.VISITS[vid]
    lv = main.Live(sid="room-sync-sid-1234", visit=v, focus="interested_products", lang="en")
    main.LIVE[lv.sid] = lv
    try:
        prompt = main._prompt(lv)
        assert "STARTING ITEM" in prompt and "interested_products" in prompt

        # Manual UI edit on the currently focused item syncs back to live session & advances focus
        r_edit = client.post(f"/api/visits/{vid}/items/interested_products", json={"value": ["PV", "heat pump"]})
        assert r_edit.status_code == 200
        assert lv.focus != "interested_products"
        assert any("user_updated" in f for f in lv.findings)

        # UI room-jump chip steers focus to the Heat pump segment
        r_focus = client.post(f"/api/live/{lv.sid}/focus", json={"segment": "Heat pump: Basics"})
        assert r_focus.status_code == 200
        assert r_focus.json()["segment"] == "Heat pump: Basics"
        assert lv.focus == r_focus.json()["item_id"]
    finally:
        main.LIVE.pop(lv.sid, None)


# ── 10. E2E v2 regressions: concurrent WAL, live extract safety, focus/persist ──


def test_sqlite_store_heavy_concurrent_startup_and_writes(tmp_path):
    """Multiple concurrent threads/connections initializing WAL + writing photos/overrides never lock."""
    from concurrent.futures import ThreadPoolExecutor
    from copilot import store

    db_path = tmp_path / "heavy_concurrent.db"

    def worker(idx: int):
        s = store.VisitStore(db_path)
        try:
            v = engine.Visit(schema=schema.load(), title=f"Worker {idx}")
            v._persist = s.save
            engine.add_photo(v, f"p_{idx}.jpg", _jpeg())
            engine.correct(v, "roof_type", "gable")
            engine.fuse(v)
            v.title = f"Worker {idx} updated"
            s.save(v)
            return v.id
        finally:
            s.close()

    with ThreadPoolExecutor(max_workers=10) as pool:
        ids = list(pool.map(worker, range(10)))

    check = store.VisitStore(db_path)
    try:
        listed = {r["id"] for r in check.list_summaries(limit=50)}
        assert set(ids) <= listed
        sample = check.load(ids[0])
        assert sample is not None and sample.title.endswith("updated")
        assert len(sample.photos) == 1
    finally:
        check.close()


def test_extract_live_transcript_never_clobbers_explicit_answers_or_skips(client, tmp_path, monkeypatch):
    """Background live extraction must never overwrite explicit record_answer/skips even at confidence 1.0,
    and must persist live_extracted_up_to even when zero new answers are added."""
    from copilot import store

    db_path = tmp_path / "extract_persist.db"
    disk_store = store.VisitStore(db_path)
    monkeypatch.setattr(main, "STORE", disk_store)
    main.VISITS.clear()

    vid = client.post("/api/visits/empty").json()["id"]
    v = main.VISITS[vid]
    v.segments.extend([
        {"idx": 0, "speaker": "On site", "text": "The roof has flat tiles and a chimney.", "source": "live"},
        {"idx": 1, "speaker": "On site", "text": "Actually sorry, beaver tail tiles, and I cannot check roof condition.", "source": "live"},
    ])
    # Voice agent explicitly recorded self-corrected beaver tail (0.8) and skipped roof_condition
    v.live_answers.append({
        "item_id": "roof_tile_type",
        "value": "beaver tail",
        "segment": 1,
        "quote": "beaver tail tiles",
        "confidence": 0.8,
    })
    engine.mark_not_possible(v, "roof_condition", "Too high to inspect", "cannot check roof condition")

    async def aggressive_backend(model, system, parts):
        return json.dumps({
            "answers": [
                # Tries to clobber explicit record_answer with earlier quote at confidence 1.0
                {"item_id": "roof_tile_type", "value": "flat tile", "segment": 0,
                 "quote": "The roof has flat tiles", "confidence": 1.0},
                # Tries to resurrect a skipped item
                {"item_id": "roof_condition", "value": "good", "segment": 0,
                 "quote": "The roof has flat tiles", "confidence": 1.0},
                # Legitimate missed answer that SHOULD be captured (confidence capped <= 0.75)
                {"item_id": "roof_obstacles", "value": ["chimney"], "segment": 0,
                 "quote": "and a chimney", "confidence": 1.0},
            ],
            "risks": [],
        })

    gemini.set_backend(aggressive_backend)
    r1 = client.post(f"/api/visits/{vid}/extract-live")
    assert r1.status_code == 200
    body1 = r1.json()
    assert body1["extracted"] == 1
    assert body1["result"]["items"]["roof_tile_type"]["value"] == "beaver tail"
    assert body1["result"]["items"]["roof_condition"]["status"] == "not possible"
    assert body1["result"]["items"]["roof_obstacles"]["value"] == ["chimney"]
    assert body1["result"]["items"]["roof_obstacles"]["confidence"] <= 0.75

    # Append a filler live segment that extracts 0 answers -> live_extracted_up_to still persists across restart
    v.segments.append({"idx": 2, "speaker": "On site", "text": "Okay thanks.", "source": "live"})
    async def empty_backend(model, system, parts):
        return json.dumps({"answers": [], "risks": []})
    gemini.set_backend(empty_backend)
    r2 = client.post(f"/api/visits/{vid}/extract-live")
    assert r2.status_code == 200 and r2.json()["extracted"] == 0

    main.VISITS.clear()
    reloaded = disk_store.load(vid)
    assert reloaded is not None and reloaded.live_extracted_up_to == 2
    disk_store.close()


def test_ws_call_honors_preselected_focus_and_persists_live_segments_on_close(client, tmp_path, monkeypatch):
    """WS start honors focus_item_id in STARTING ITEM and persists live segments + end event on close."""
    from copilot import store

    db_path = tmp_path / "ws_persist.db"
    disk_store = store.VisitStore(db_path)
    monkeypatch.setattr(main, "STORE", disk_store)
    main.VISITS.clear()

    vid = client.post("/api/visits/empty").json()["id"]
    sid = "ws-focus-persist-0123456789"
    seen_configs = []

    class FakeInputHandle:
        async def send_audio(self, data): pass
        async def send_config(self, cfg): seen_configs.append(cfg)
        async def close(self): pass

    class FakeOutputHandle:
        def __init__(self):
            self._done = asyncio.Event()
        async def receive(self):
            await self._done.wait()
            return None

    async def fake_run(**kwargs):
        seen_configs.append(kwargs["session_config"])
        out_h = FakeOutputHandle()
        inp_h = FakeInputHandle()
        async def close_both():
            out_h._done.set()
        inp_h.close = close_both
        return inp_h, out_h

    monkeypatch.setattr(main.gradbot.websocket.gradbot, "run", fake_run)
    monkeypatch.setattr(gemini, "available", lambda: False)  # keep test strictly offline (no background extract)

    with client.websocket_connect("/ws/call") as ws:
        ws.send_json({
            "type": "start",
            "sid": sid,
            "visit_id": vid,
            "watch": False,
            "language": "en",
            "focus_item_id": "current_heating",
        })
        deadline = time.monotonic() + 2.0
        while sid not in main.LIVE and time.monotonic() < deadline:
            time.sleep(0.02)
        assert sid in main.LIVE
        assert main.LIVE[sid].focus == "current_heating"
        assert "Current heating system" in seen_configs[0].instructions
        # Simulate an un-fused live STT segment right before hangup
        main.LIVE[sid].visit.segments.append({
            "idx": 0, "speaker": "On site", "text": "We have a Viessmann gas boiler", "source": "live", "lang": "en",
        })
        ws.send_json({"type": "stop"})

    # Simulate restart: wipe in-memory visits and verify live segment & call-ended event survived in SQLite
    main.VISITS.clear()
    reloaded = disk_store.load(vid)
    assert reloaded is not None
    assert any("Viessmann gas boiler" in s["text"] for s in reloaded.segments)
    assert any("Live call ended" in e["text"] for e in reloaded.events)
    disk_store.close()


def test_add_photos_without_slot_persists_immediately_and_bumps_version(client, tmp_path, monkeypatch):
    """Uploading photos without slot_id bumps version and persists photo bytes immediately before Gemini finishes."""
    from copilot import store

    db_path = tmp_path / "photo_persist.db"
    disk_store = store.VisitStore(db_path)
    monkeypatch.setattr(main, "STORE", disk_store)
    main.VISITS.clear()

    gate = asyncio.Event()

    async def slow_backend(model, system, parts):
        await gate.wait()
        return await _default_fake_backend(model, system, parts)

    gemini.set_backend(slow_backend)
    vid = client.post("/api/visits/empty").json()["id"]
    v0 = client.get(f"/api/visits/{vid}").json()["version"]

    r = client.post(
        f"/api/visits/{vid}/photos",
        files=[("photos", ("access.jpg", _jpeg(), "image/jpeg"))],
    )
    assert r.status_code == 200
    st = client.get(f"/api/visits/{vid}").json()
    assert st["version"] > v0
    assert any(p["name"] == "access.jpg" for p in st["photos"])

    # Verify photo bytes are already in SQLite even while Gemini is blocked
    reloaded = disk_store.load(vid)
    assert reloaded is not None and "access.jpg" in reloaded.photos
    gate.set()
    disk_store.close()


# ── 11. Forensic E2E regressions: delete race, concurrent photos, live override/extract, EXIF ──


def test_delete_visit_during_active_batch_does_not_resurrect_in_sqlite(client, tmp_path, monkeypatch):
    """Deleting a visit while background batch/photo analysis is still in-flight must never resurrect it."""
    from copilot import store

    db_path = tmp_path / "delete_race.db"
    disk_store = store.VisitStore(db_path)
    monkeypatch.setattr(main, "STORE", disk_store)
    main.VISITS.clear()

    started = asyncio.Event()
    release = asyncio.Event()

    async def gated_backend(model, system, parts):
        started.set()
        await release.wait()
        return await _default_fake_backend(model, system, parts)

    gemini.set_backend(gated_backend)
    try:
        r = client.post(
            "/api/visits",
            files=[("photos", ("roof.jpg", _jpeg(), "image/jpeg"))],
            data={"title": "Delete Me", "transcript": TRANSCRIPT_TEXT},
        )
        assert r.status_code == 200
        vid = r.json()["id"]
        v_obj = main.VISITS[vid]

        # Delete while batch task is running
        assert client.delete(f"/api/visits/{vid}").status_code == 200
        assert v_obj.deleted is True
        release.set()
        time.sleep(0.15)

        # Even if fuse() is invoked directly on the stale reference, SQLite stays clean
        engine.fuse(v_obj)
        assert disk_store.load(vid) is None
        assert client.get(f"/api/visits/{vid}").status_code == 404
    finally:
        release.set()
        disk_store.close()


def test_concurrent_photo_uploads_do_not_finish_progress_early(client):
    """Two overlapping POST /photos uploads keep progress.stage == 'photos' until BOTH complete."""
    gate1 = asyncio.Event()
    gate2 = asyncio.Event()

    async def staggered_backend(model, system, parts):
        names = [p for p in parts if isinstance(p, str) and p.startswith("Photo file name:")]
        fn = names[0] if names else ""
        if "first.jpg" in fn:
            await gate1.wait()
        elif "second.jpg" in fn:
            await gate2.wait()
        return await _default_fake_backend(model, system, parts)

    gemini.set_backend(staggered_backend)
    try:
        vid = client.post("/api/visits/empty").json()["id"]
        r1 = client.post(f"/api/visits/{vid}/photos", files=[("photos", ("first.jpg", _jpeg(), "image/jpeg"))])
        r2 = client.post(f"/api/visits/{vid}/photos", files=[("photos", ("second.jpg", _jpeg(), "image/jpeg"))])
        assert r1.status_code == 200 and r2.status_code == 200

        st_mid = client.get(f"/api/visits/{vid}").json()
        assert st_mid["progress"]["stage"] == "photos"
        assert st_mid["progress"]["total"] == 2

        # Complete upload #1 while upload #2 is still blocked -> stage MUST stay "photos"!
        gate1.set()
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            st = client.get(f"/api/visits/{vid}").json()
            if st["progress"]["done"] >= 1:
                assert st["progress"]["stage"] == "photos"
                break
            time.sleep(0.03)
        else:
            raise AssertionError("First upload did not increment done")

        # Complete upload #2 -> stage now transitions to "done"
        gate2.set()
        st_end = _wait_batch_done(client, vid, timeout=5.0)
        assert st_end["progress"]["done"] == 2 and st_end["progress"]["total"] == 2
    finally:
        gate1.set()
        gate2.set()


def test_live_record_answer_and_mark_not_possible_override_and_signature_guard(client):
    """Verbal live tool updates replace earlier manual overrides, and mark_not_possible rejects signatures."""
    v = main._new_visit()
    engine.correct(v, "roof_type", "gable")
    assert v.result["items"]["roof_type"]["value"] == "gable"

    v.segments.extend([
        {"idx": 0, "speaker": "On site", "text": "Actually looking outside it is a hip roof", "source": "live"},
        {"idx": 1, "speaker": "On site", "text": "Sorry we cannot check the roof today because of heavy snow", "source": "live"},
        {"idx": 2, "speaker": "On site", "text": "The homeowner left before signing", "source": "live"},
    ])
    lv = main.Live(sid="live-override-test", visit=v, lang="en")

    # 1. Verbal record_answer replaces earlier manual override ("gable" -> "hip")
    out = _tool(lv, "record_answer", item_id="roof_type", value="hip", quote="it is a hip roof")
    assert out["recorded"] is True and out["value"] == "hip"
    assert v.result["items"]["roof_type"]["value"] == "hip"

    # 2. Verbal mark_not_possible replaces manual override on roof_condition
    engine.correct(v, "roof_condition", "good")
    out_np = _tool(lv, "mark_not_possible", item_id="roof_condition", reason="Heavy snow on roof",
                   quote="cannot check the roof today because of heavy snow")
    assert out_np["recorded"] is True
    assert v.result["items"]["roof_condition"]["status"] == "not possible"

    # 3. Verbal mark_not_possible MUST reject signature items
    out_sig = _tool(lv, "mark_not_possible", item_id="customer_signature", reason="Homeowner left",
                    quote="homeowner left before signing")
    assert out_sig["recorded"] is False
    assert "signature" in out_sig["reason"].lower()
    assert v.result["items"]["customer_signature"]["status"] == "needs human"


def test_schedule_live_extract_queues_pending_pass_when_busy(client):
    """If post-call fast=False extract is requested while mid-call fast=True extract is running,
    a follow-up pass runs automatically so later segments are never lost."""
    v = main._new_visit()
    v.segments.append({"idx": 0, "speaker": "On site", "text": "We have a flat roof.", "source": "live"})
    lv = main.Live(sid="live-extract-queue", visit=v, lang="en")

    async def scenario():
        gate = asyncio.Event()
        calls: list[str] = []

        async def staged_backend(model, system, parts):
            calls.append(model)
            if len(calls) == 1:
                await gate.wait()
                return json.dumps({
                    "answers": [{"item_id": "roof_type", "value": "flat", "segment": 0, "quote": "a flat roof"}],
                    "risks": [],
                })
            return json.dumps({
                "answers": [{"item_id": "roof_tile_type", "value": "metal", "segment": 1, "quote": "metal sheets"}],
                "risks": [],
            })

        gemini.set_backend(staged_backend)
        main._schedule_live_extract(lv, fast=True)
        await asyncio.sleep(0.02)
        assert lv.extract_busy is True

        # New segment arrives and call ends (fast=False) while pass #1 is still running
        v.segments.append({"idx": 1, "speaker": "On site", "text": "And metal sheets on top.", "source": "live"})
        main._schedule_live_extract(lv, fast=False)
        assert lv.extract_pending is True and lv.extract_pending_fast is False

        gate.set()
        deadline = time.monotonic() + 3.0
        while (lv.extract_busy or lv.extract_pending or len(calls) < 2) and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        assert len(calls) == 2
        assert calls[0] == gemini.FAST_MODEL and calls[1] == gemini.MODEL
        assert v.result["items"]["roof_type"]["value"] == "flat"
        assert v.result["items"]["roof_tile_type"]["value"] == "metal"

    asyncio.run(scenario())


def test_prepare_image_honors_exif_orientation():
    """EXIF-rotated phone JPEGs (Orientation=6, 90° CW) are transposed before stripping EXIF."""
    img = Image.new("RGB", (400, 200), (120, 140, 160))
    exif = img.getexif()
    exif[0x0112] = 6  # Rotate 90° CW -> portrait 200x400
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes())

    out = Image.open(io.BytesIO(gemini.prepare_image(buf.getvalue())))
    assert out.size == (200, 400)
