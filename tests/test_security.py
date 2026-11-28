"""Regression tests for the fixes made after the Aikido security scan on 2026-11-28 (see SECURITY.md).
Each test names the Aikido finding it covers."""

import asyncio
import base64
import importlib
import io
import json

import pytest
from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient
from PIL import Image
from starlette.websockets import WebSocketDisconnect

from copilot import engine, gemini, guard, schema


def _jpeg(w=64, h=48) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (120, 120, 120)).save(buf, "JPEG")
    return buf.getvalue()


# ── "Stored XSS through unvalidated Gemini risk levels" ──────────────────────
def test_model_risk_level_never_reaches_the_ui_raw():
    evil = '"><img src=x onerror=alert(1)>'

    async def backend(model, system, parts):
        if any(isinstance(p, str) and p.startswith("Photo file name:") for p in parts):
            return json.dumps({"caption": "roof", "quality": {"usable": True, "issues": []}, "slots": [],
                               "observations": [], "risks": [{"level": evil, "text": "Possible asbestos sheets"}]})
        return json.dumps({"answers": [], "risks": []})

    gemini.set_backend(backend)
    try:
        v = engine.Visit(schema=schema.load())
        engine.add_photo(v, "roof.jpg", _jpeg())
        asyncio.run(engine.run_batch(v))
    finally:
        gemini.set_backend(None)
    flags = v.result["flags"]
    assert any("asbestos" in f["text"].lower() for f in flags)
    assert {f["level"] for f in flags} <= set(engine.FLAG_LEVELS)


# ── "Correction API bypasses required photo/signature evidence" ──────────────
def test_correction_cannot_fill_a_photo_or_signature_item():
    v = engine.Visit(schema=schema.load())
    for kind in ("image", "signature"):
        item = next((i for i in v.items if i.type == kind), None)
        if item is None:
            continue
        with pytest.raises(ValueError):
            engine.correct(v, item.id, "done, trust me")
        assert item.id not in v.overrides


# ── "Fuzzy transcript grounding accepts fabricated quotes as verbatim evidence" ──
SAID = "Homeowner: The main fuse is thirty five amps, we checked it last week with the electrician."


def test_near_match_stores_the_speakers_own_words():
    segs = engine.parse_transcript(SAID)
    hit = engine.ground_quote("the main fuse is thirty five amps we checked it last weak", segs)  # STT slip
    assert hit is not None
    assert hit[1] == segs[0]["text"].strip()  # evidence = what was really said, not the model's wording


def test_partly_invented_quote_is_rejected():
    segs = engine.parse_transcript(SAID)
    # real start, invented ending: was accepted with the old 75% rule
    assert engine.ground_quote("the main fuse is thirty five amps and the roof has asbestos", segs) is None
    assert engine.ground_quote("the main fuse is thirty five amps we checked, no asbestos", segs) is None


def test_exact_quote_is_kept():
    segs = engine.parse_transcript(SAID)
    assert engine.ground_quote("we checked it last week", segs) == (segs[0]["idx"], "we checked it last week")


# ── "Unauthenticated image uploads permit unbounded resource consumption" ────
def test_oversized_upload_is_rejected_before_decoding(monkeypatch):
    monkeypatch.setattr(gemini, "MAX_IMAGE_BYTES", 1000)
    with pytest.raises(ValueError, match="larger than"):
        gemini.prepare_image(b"\xff" * 2000)


def test_too_many_pixels_is_rejected(monkeypatch):
    monkeypatch.setattr(gemini, "MAX_IMAGE_PIXELS", 1000)
    with pytest.raises(ValueError, match="too many pixels"):
        gemini.prepare_image(_jpeg(64, 48))  # 3072 px


def test_photos_per_visit_are_capped(monkeypatch):
    monkeypatch.setattr(engine, "MAX_PHOTOS_PER_VISIT", 2)
    v = engine.Visit(schema=schema.load())
    engine.add_photo(v, "a.jpg", _jpeg())
    engine.add_photo(v, "b.jpg", _jpeg())
    with pytest.raises(ValueError):
        engine.add_photo(v, "c.jpg", _jpeg())


# ── "Unauthenticated visit-ID access (IDOR)" ─────────────────────────────────
def test_visit_ids_are_unguessable():
    ids = {engine.Visit(schema={"blocks": []}).id for _ in range(50)}
    assert len(ids) == 50 and min(map(len, ids)) >= 22  # 128 random bits


def _client(**kw) -> TestClient:
    app = FastAPI()

    @app.post("/api/visits")
    async def create():
        return {"ok": True}

    @app.get("/api/health")
    async def health():
        return {"ok": True}

    @app.websocket("/ws/call")
    async def call(ws: WebSocket):
        await ws.accept()
        await ws.send_json({"hello": True})
        await ws.close()

    app.add_middleware(guard.Guard, **kw)
    return TestClient(app)


def test_optional_password_protects_pages_api_and_call():
    c = _client(password="s3cret")
    r = c.get("/api/health")
    assert r.status_code == 401 and "basic" in r.headers["www-authenticate"].lower()
    assert c.get("/api/health", auth=("anyone", "wrong")).status_code == 401
    assert c.get("/api/health", auth=("anyone", "s3cret")).status_code == 200
    c.cookies.clear()  # forget the session cookie that login just set
    with pytest.raises(WebSocketDisconnect):
        with c.websocket_connect("/ws/call") as ws:
            ws.receive_json()
    token = base64.b64encode(b"x:s3cret").decode()
    with c.websocket_connect("/ws/call", headers={"Authorization": f"Basic {token}"}) as ws:
        assert ws.receive_json() == {"hello": True}


def test_no_password_by_default_keeps_local_demo_open():
    assert _client(password="").get("/api/health").status_code == 200


def test_remote_access_is_refused_without_a_password(monkeypatch):
    """IDOR fix: a request through a tunnel/proxy (or from another machine) needs COPILOT_PASSWORD."""
    monkeypatch.delenv("COPILOT_ALLOW_REMOTE", raising=False)
    monkeypatch.delenv("COPILOT_PASSWORD", raising=False)
    c = _client(password="")
    for hdr in ({"X-Forwarded-For": "203.0.113.7"}, {"CF-Connecting-IP": "203.0.113.7"}):
        r = c.get("/api/health", headers=hdr)
        assert r.status_code == 403 and "COPILOT_PASSWORD" in r.text
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect("/ws/call", headers=hdr) as ws:
                ws.receive_json()
    assert _client(password="", allow_remote=True).get("/api/health", headers={"X-Forwarded-For": "1.2.3.4"}).status_code == 200


def test_login_cookie_lets_the_call_websocket_in():
    """After one Basic login the HttpOnly cookie authenticates later requests and the websocket."""
    c = _client(password="s3cret")
    r = c.get("/api/health", auth=("x", "s3cret"), headers={"X-Forwarded-For": "203.0.113.7"})
    assert r.status_code == 200 and "HttpOnly" in r.headers["set-cookie"] and "SameSite=Strict" in r.headers["set-cookie"]
    assert c.get("/api/health", headers={"X-Forwarded-For": "203.0.113.7"}).status_code == 200  # cookie only
    with c.websocket_connect("/ws/call") as ws:
        assert ws.receive_json() == {"hello": True}
    c.cookies.clear()
    assert c.get("/api/health").status_code == 401


# ── "Unauthenticated uploads can consume the configured Gemini account" (rate limit) ──
def test_expensive_endpoints_are_rate_limited():
    c = _client(password="", limits=[("POST", r"^/api/visits$", 2, 60)])
    assert [c.post("/api/visits").status_code for _ in range(3)] == [200, 200, 429]
    assert c.get("/api/health").status_code == 200  # cheap reads are not limited


def test_request_size_is_capped():
    c = _client(password="", max_bytes=100)
    r = c.post("/api/visits", content=b"x" * 1000)
    assert r.status_code == 413


# ── "Untrusted evaluation case symlinks can send readable local files to Gemini" ──
def test_eval_refuses_symlinked_case_files(tmp_path):
    ev = importlib.import_module("eval")
    secret = tmp_path / "secret.jpg"
    secret.write_bytes(_jpeg())
    case = tmp_path / "case1"
    (case / "photos").mkdir(parents=True)
    (case / "photos" / "real.jpg").write_bytes(_jpeg())
    (case / "photos" / "link.jpg").symlink_to(secret)
    assert [p.name for p in ev._photos(case)] == ["real.jpg"]

    (case / "transcript.txt").symlink_to(tmp_path / "anything.txt")
    (tmp_path / "anything.txt").write_text("Owner: hello")
    with pytest.raises(SystemExit):
        ev._read_case_text(case, "transcript.txt")


# ── Gemini voice relay (added with the redesign merge): not an open proxy to the Gemini account ──
def test_gemini_relay_refuses_callers_without_the_internal_token():
    import main
    client = TestClient(main.app)
    body = {"model": "x", "messages": [{"role": "user", "content": "hi"}]}
    assert client.post("/api/gemini-openai/chat/completions", json=body).status_code == 403
    r = client.post("/api/gemini-openai/chat/completions", json=body,
                    headers={"Authorization": f"Bearer {main.GEMINI_API_KEY or 'guess'}"})
    assert r.status_code == 403  # not even with the real Gemini key: only gradbot's per-process token


def test_password_guard_lets_the_internal_relay_check_its_own_token():
    app = FastAPI()

    @app.post("/api/gemini-openai/chat/completions")
    async def relay():
        return {"ok": True}

    @app.get("/api/schema")
    async def page():
        return {"ok": True}

    client = TestClient(guard.Guard(app, password="secret"))
    assert client.get("/api/schema").status_code == 401
    assert client.post("/api/gemini-openai/chat/completions", json={}).status_code == 200
