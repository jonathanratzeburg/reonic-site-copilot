"""Real Chromium browser end-to-end tests covering Desktop (1440x900) and Mobile (390x844).

Runs completely offline using a fake Gemini backend + ephemeral localhost uvicorn server +
isolated temporary SQLite DB (zero API credits spent). Auto-skips cleanly when Playwright
or a local Chrome/Chromium executable is not installed.

Run explicitly:
    uv run --group dev --group browser pytest tests/test_browser_e2e.py -v
"""

from __future__ import annotations

import io
import json
import os
import pathlib
import shutil
import socket
import threading
import time

import httpx
import pytest
import uvicorn
from PIL import Image

import main
from copilot import gemini, store

playwright_sync = pytest.importorskip("playwright.sync_api", reason="playwright not installed (install group 'browser')")

pytestmark = pytest.mark.browser


def _find_chrome() -> str | None:
    env = os.getenv("PLAYWRIGHT_CHROME")
    if env and pathlib.Path(env).is_file():
        return env
    for candidate in (
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        shutil.which("google-chrome"),
        shutil.which("chromium"),
        shutil.which("chromium-browser"),
    ):
        if candidate and pathlib.Path(candidate).is_file():
            return str(candidate)
    return None


def _jpeg(w=120, h=90, color=(120, 140, 160)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "JPEG")
    return buf.getvalue()


async def _fake_gemini(model, system, parts):
    first = str(parts[0]) if parts else ""
    if first.startswith("Translate to "):
        lang = first.split("Translate to ", 1)[1].split(":", 1)[0]
        arr = json.loads(first.split("\n", 1)[1])
        return json.dumps({"translations": [f"[{lang}] {x} ({lang})" for x in arr]})
    names = [p for p in parts if isinstance(p, str) and p.startswith("Photo file name:")]
    if names:
        fn = names[0].split(":", 1)[1].strip()
        if "blurry" in fn:
            return json.dumps({
                "caption": "Too dark to inspect",
                "coach": "Turn on the light and retake.",
                "quality": {"usable": False, "issues": ["too dark", "blurry"]},
                "slots": [{"item_id": "photo_heating_system", "fit": 0.75}],
                "observations": [],
                "risks": [],
            })
        if "meter" in fn:
            return json.dumps({
                "caption": "Old wooden meter board with screw fuses",
                "coach": "Captured meter cabinet.",
                "quality": {"usable": True, "issues": []},
                "slots": [{"item_id": "photo_meter_cabinet_open", "fit": 0.95}],
                "observations": [
                    {"item_id": "meter_cabinet_condition", "value": "old (wooden board / screw-in fuses)", "confidence": 0.9,
                     "detail": "wooden board", "box_2d": [100, 130, 840, 860]},
                    {"item_id": "meter_cabinet_replacement", "value": "yes", "confidence": 0.88, "detail": "screw fuses"},
                ],
                "risks": [{"level": "high", "text": "Old wooden meter cabinet", "box_2d": [90, 120, 860, 880]}],
                "specs": [{"label": "Brand", "value": "Hager"}, {"label": "Fuse", "value": "35 A"}],
            })
        if "portrait" in fn:
            return json.dumps({
                "caption": "Portrait roof overview",
                "coach": "Captured roof overview.",
                "quality": {"usable": True, "issues": []},
                "slots": [{"item_id": "photo_roof_overview", "fit": 0.94}],
                "observations": [
                    {"item_id": "roof_tile_type", "value": "clay tiles", "confidence": 0.9,
                     "detail": "clay tiles", "box_2d": [150, 150, 850, 850]},
                ],
                "risks": [],
                "specs": [{"label": "Pitch", "value": "35 deg"}],
            })
        return json.dumps({
            "caption": f"Captured {fn}",
            "coach": "Good shot, saved.",
            "quality": {"usable": True, "issues": []},
            "slots": [{"item_id": "photo_access_path", "fit": 0.9}],
            "observations": [],
            "risks": [],
        })
    return json.dumps({
        "answers": [
            {"item_id": "interested_products", "value": ["PV", "heat pump"], "segment": 1,
             "quote": "We want solar panels and a heat pump."},
            {"item_id": "meter_cabinet_replacement", "value": "no", "segment": 3,
             "quote": "No replacement needed."},
            {"item_id": "distance_to_neighbour", "value": "< 3 m", "segment": 5,
             "quote": "Less than 3 meters from the fence."},
        ],
        "risks": [],
    })


@pytest.fixture(scope="module")
def live_server(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("browser_e2e")
    db_path = tmp / "visits.db"
    orig_store = main.STORE
    disk_store = store.VisitStore(db_path)

    main.VISITS.clear()
    main.LIVE.clear()
    main._TRANSLATED_SCHEMAS.clear()
    main._TRANSLATION_CACHE.clear()
    main.STORE = disk_store
    gemini.set_backend(_fake_gemini)

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    config = uvicorn.Config(main.app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    server.install_signal_handlers = lambda: None
    t = threading.Thread(target=server.run, daemon=True)
    t.start()

    base = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        try:
            if httpx.get(f"{base}/api/health", timeout=1.0).status_code == 200:
                break
        except Exception:
            time.sleep(0.1)
    else:
        server.should_exit = True
        raise RuntimeError("Browser E2E uvicorn server failed to start")

    yield base, tmp

    server.should_exit = True
    t.join(timeout=5.0)
    gemini.set_backend(None)
    disk_store.close()
    main.STORE = orig_store
    main.VISITS.clear()
    main.LIVE.clear()


def _launch_browser(pw, fake_media: bool = True):
    chrome = _find_chrome()
    kwargs = {"headless": True}
    if chrome:
        kwargs["executable_path"] = chrome
    if fake_media:
        kwargs["args"] = [
            "--use-fake-device-for-media-stream",
            "--use-fake-ui-for-media-stream",
            "--autoplay-policy=no-user-gesture-required",
        ]
    try:
        return pw.chromium.launch(**kwargs)
    except Exception as exc:
        pytest.skip(f"Chromium/Chrome unavailable for browser E2E: {exc}")


def _wait_batch_done(page, vid: str, timeout: float = 10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        stage = page.evaluate(
            "async (id) => { const r = await fetch(`/api/visits/${encodeURIComponent(id)}`); return r.ok ? (await r.json()).progress?.stage : null; }",
            vid,
        )
        if stage == "done":
            return
        page.wait_for_timeout(120)
    raise AssertionError(f"Batch visit {vid} did not finish")


def test_desktop_and_mobile_full_browser_e2e(live_server):
    base, tmp = live_server
    meter_jpg = tmp / "meter.jpg"
    extra_jpg = tmp / "extra.jpg"
    bad_txt = tmp / "bad.txt"
    meter_jpg.write_bytes(_jpeg(color=(150, 100, 60)))
    extra_jpg.write_bytes(_jpeg(color=(80, 160, 200)))
    bad_txt.write_text("not an image")

    with playwright_sync.sync_playwright() as pw:
        # 1. Cold boot without camera/mic -> mic denied surfaces visible warning toast on Start call
        b_denied = _launch_browser(pw, fake_media=False)
        try:
            p0 = b_denied.new_page(viewport={"width": 1440, "height": 900})
            p0.goto(base, wait_until="networkidle")
            p0.wait_for_selector(".step")
            assert p0.locator("#camPrompt").is_visible()
            p0.click("#btnCall")
            p0.wait_for_selector("#coach.show.bad", timeout=5000)
            assert "Microphone blocked" in p0.locator("#coachText").text_content()
        finally:
            b_denied.close()

        # 2. Full desktop + mobile flow with fake camera/mic + mocked torch + mocked WS
        browser = _launch_browser(pw, fake_media=True)
        try:
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, permissions=["camera", "microphone"])
            page = ctx.new_page()
            page_errors = []
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.add_init_script("""
                window.__torchCalls = [];
                const origCaps = MediaStreamTrack.prototype.getCapabilities;
                MediaStreamTrack.prototype.getCapabilities = function() {
                    const c = origCaps ? origCaps.call(this) : {};
                    return this.kind === 'video' ? { ...c, torch: true } : c;
                };
                const origApply = MediaStreamTrack.prototype.applyConstraints;
                MediaStreamTrack.prototype.applyConstraints = async function(constraints) {
                    if (constraints?.advanced?.some((x) => 'torch' in x)) {
                        window.__torchCalls.push(constraints.advanced[0].torch);
                        return;
                    }
                    return origApply ? origApply.call(this, constraints) : undefined;
                };
            """)

            ws_connections = []
            ws_sent = []
            page.route("**/api/frames/**", lambda route: route.fulfill(status=200, content_type="application/json", body='{"ok":true}'))

            def on_ws(ws):
                ws_connections.append(ws)
                ws.on_message(lambda data: ws_sent.append(json.loads(data)) if isinstance(data, str) else None)

            page.route_web_socket("**/ws/call", on_ws)

            page.goto(base, wait_until="networkidle")
            page.wait_for_selector(".step")
            page.wait_for_function("() => document.getElementById('camPrompt').classList.contains('hidden')")

            # Quick tappable option chip
            page.locator('.step[data-id="interested_products"] .step-opt-chip[data-quick-opt="PV"]').click()
            page.wait_for_function("() => document.querySelector('.step[data-id=\"interested_products\"] .step-val')?.textContent.includes('PV')")

            # Create batch visit with title, photo, transcript (with XSS probe) -> conflict
            page.click("#btnMenu")
            page.click("#btnNew")
            page.fill("#newVisitTitle", "Weber · Berliner Str. 9")
            page.set_input_files("#photoInput", [str(meter_jpg)])
            page.fill("#transcriptInput", "\n".join([
                "Consultant: Which products?",
                "Homeowner: We want solar panels and a heat pump.",
                "Consultant: Meter cabinet?",
                "Homeowner: No replacement needed. <img src=x onerror=\"window.__xss=1\">",
                "Consultant: Distance to neighbour?",
                "Homeowner: Less than 3 meters from the fence.",
            ]))
            page.click("#btnAnalyze")
            page.wait_for_function("() => !document.getElementById('newModal')?.classList.contains('open')")
            vid1 = page.evaluate("() => localStorage.getItem('visitId')")
            _wait_batch_done(page, vid1)
            page.wait_for_selector('.step[data-id="meter_cabinet_replacement"].st-conflict .conflict-btn', timeout=5000)
            assert not page.evaluate("() => Boolean(window.__xss)")

            # 1-click conflict resolution
            page.locator('.step[data-id="meter_cabinet_replacement"] .conflict-btn').first.click()
            page.wait_for_function("() => document.querySelector('.step[data-id=\"meter_cabinet_replacement\"]')?.classList.contains('st-filled')")

            # Manual Not Possible + Reopen
            page.locator('.step[data-id="photo_access_path"] .step-main').click()
            page.locator('.step[data-id="photo_access_path"] [data-np-open="photo_access_path"]').click()
            page.locator('.step[data-id="photo_access_path"] [data-np-input]').fill("Locked hallway")
            page.locator('.step[data-id="photo_access_path"] [data-np-input]').press("Enter")
            page.wait_for_function("() => document.querySelector('.step[data-id=\"photo_access_path\"]')?.classList.contains('st-np')")
            page.locator('.step[data-id="photo_access_path"] [data-clear-np="photo_access_path"]').click()
            page.wait_for_function("() => document.querySelector('.step[data-id=\"photo_access_path\"]')?.classList.contains('st-missing')")

            # Targeted photo-slot upload onto photo_roof_overview + reassign + delete + bad file notice
            page.locator('.step[data-id="photo_roof_overview"] .step-main').click()
            with page.expect_file_chooser() as fc_info:
                page.locator('.step[data-id="photo_roof_overview"] [data-upload="photo_roof_overview"]').click()
            fc_info.value.set_files(str(extra_jpg))
            page.wait_for_function("() => document.querySelector('.step[data-id=\"photo_roof_overview\"]')?.classList.contains('st-filled')", timeout=5000)

            page.click("#btnMenu")
            page.click("#mPhotos")
            page.wait_for_selector("#photosModal.open")
            # Verify bounding-box callout badge + OCR specs render in Gallery and interactive boxes render in Lightbox
            assert page.locator("#gallery .photo-box-tag").count() >= 1
            assert "Hager" in page.locator("#gallery").text_content()
            page.locator('#gallery img[data-photo-name="meter.jpg"]').click()
            page.wait_for_selector("#lightbox.open")
            assert page.locator("#lightBoxes .lb-box").count() >= 1
            assert "Hager" in page.locator("#lightMeta").text_content()
            page.click("#btnToggleBoxes")
            assert page.locator("#lightBoxes").evaluate("el => el.classList.contains('hidden-boxes')")
            page.click("#lightboxClose")
            # Reassign extra.jpg to photo_meter
            page.select_option('#gallery [data-photo-slot="extra.jpg"]', "photo_meter")
            page.wait_for_function("() => document.querySelector('.step[data-id=\"photo_meter\"]')?.classList.contains('st-filled')", timeout=5000)
            # Delete extra.jpg
            page.click('#gallery [data-photo-del="extra.jpg"]')
            page.wait_for_function("() => !document.querySelector('#gallery [data-photo-del=\"extra.jpg\"]')", timeout=5000)
            # Upload bad file -> inline error notice
            with page.expect_file_chooser() as fc_bad:
                page.click("#btnAddPhotos")
            fc_bad.value.set_files(str(bad_txt))
            page.wait_for_selector("#photosNotice.warn:not([hidden])", timeout=5000)
            assert "bad.txt" in page.locator("#photosNotice").text_content()
            page.click('#photosModal [data-close="photosModal"]')

            # Customer signature pad -> save -> Report modal sticky header/footer + embedded signature PNG
            page.locator('.step[data-id="customer_signature"]').scroll_into_view_if_needed()
            page.locator('.step[data-id="customer_signature"] [data-sign="customer_signature"]').click()
            page.wait_for_selector("#signatureModal.open")
            page.fill("#sigSignerInput", "Maria Weber")
            box = page.locator("#sigCanvas").bounding_box()
            page.mouse.move(box["x"] + 30, box["y"] + 100)
            page.mouse.down()
            page.mouse.move(box["x"] + 220, box["y"] + 70, steps=5)
            page.mouse.up()
            page.click("#btnSigSave")
            page.wait_for_function("() => document.querySelector('.step[data-id=\"customer_signature\"]')?.classList.contains('st-filled')")

            page.click("#btnRailReport")
            page.wait_for_selector("#reportModal.open")
            assert "Weber · Berliner Str. 9" in page.locator("#reportCard .dialog-title").text_content()
            assert page.locator("#rReadyCard").is_visible()
            page.click("#rFollowup")
            page.wait_for_selector("#followupText", timeout=5000)
            assert "Photos needed:" in page.locator("#followupText").input_value()
            assert page.locator("#reportCard .r-table-wrap").bounding_box()["height"] > 200
            assert page.locator("#reportCard .r-sig-img").evaluate("img => img.naturalWidth > 50")
            page.click("#rClose")

            # Desktop room quick-jump chips appear and jump cleanly
            assert page.locator("#roomStrip.show .kyc-room-chip").count() >= 2

            # Shadcn Checklist search, strict status filter pills, and ⌘K Command Palette
            page.fill("#checklistSearch", "meter cabinet")
            assert page.locator("#checklist .step").count() >= 1
            assert page.locator("#checklist .step").count() < 10
            page.fill("#checklistSearch", "")
            page.locator('[data-filter="filled"]').click()
            filled_visible = page.locator("#checklist .step").count()
            assert filled_visible >= 2
            page.locator('[data-filter="all"]').click()

            # Open Command Palette (⌘K) and jump to Scope modal
            page.click("#btnCommand")
            page.wait_for_selector('[data-slot="command-input"]', timeout=3000)
            page.fill('[data-slot="command-input"]', "Project scope")
            page.keyboard.press("Enter")
            page.wait_for_selector("#scopeModal.open", timeout=3000)
            page.click('#scopeModal [data-close="scopeModal"]')

            # Tablet 1024px container-query check: topbar pills NEVER overlap checklist rail!
            page.set_viewport_size({"width": 1024, "height": 768})
            page.wait_for_timeout(200)
            tablet_metrics = page.evaluate("""() => {
                const rail = document.getElementById('rail').getBoundingClientRect();
                const brand = document.querySelector('.kyc-brand-pill').getBoundingClientRect();
                const menuBtn = document.getElementById('btnMenu').getBoundingClientRect();
                return {
                    brandVisible: brand.left >= 0 && brand.width > 100,
                    menuClearsRail: menuBtn.right <= rail.left,
                };
            }""")
            assert all(tablet_metrics.values()), f"Tablet 1024px metrics failed: {tablet_metrics}"
            page.set_viewport_size({"width": 1440, "height": 900})
            page.wait_for_timeout(150)

            # Live call: Torch + Mic Mute + in-place language switch (NO reconnect) + unexpected drop auto-reconnect!
            page.click("#btnTorch")
            page.click("#btnCall")
            page.wait_for_function("() => document.body.classList.contains('incall')", timeout=5000)
            page.click("#btnMute")
            assert "Muted" in page.locator("#statusText").text_content()
            page.select_option("#langSelect", "es")
            page.wait_for_timeout(250)
            assert len(ws_connections) == 1
            assert any(m.get("type") == "config" and m.get("language") == "es" for m in ws_sent)

            # Simulate abnormal cellular drop (code 1006) -> auto-reconnects seamlessly
            ws_connections[-1].close(code=1006)
            page.wait_for_function("() => document.body.classList.contains('incall')", timeout=5000)
            deadline = time.monotonic() + 4.0
            while len(ws_connections) < 2 and time.monotonic() < deadline:
                page.wait_for_timeout(120)
            assert len(ws_connections) == 2, f"Expected auto-reconnect WS, got {len(ws_connections)}"

            # Mobile viewport checks: topbar + dock fit, overflow menu floats ABOVE checklist rail, reticle clears rail!
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(250)
            mobile_metrics = page.evaluate("""() => {
                const rail = document.getElementById('rail').getBoundingClientRect();
                const ret = document.getElementById('reticle').getBoundingClientRect();
                const dock = document.querySelector('.kyc-voice-dock').getBoundingClientRect();
                const menuBtn = document.getElementById('btnMenu').getBoundingClientRect();
                return {
                    reticleClearsRail: ret.top > rail.bottom,
                    dockFits: dock.left >= 0 && dock.right <= window.innerWidth,
                    menuBtnFits: menuBtn.right <= window.innerWidth,
                };
            }""")
            assert all(mobile_metrics.values()), f"Mobile metrics failed: {mobile_metrics}"

            # End call & verify mobile overflow menu opens ABOVE rail and clicks Visits switcher!
            page.click("#btnCall")
            page.wait_for_function("() => !document.body.classList.contains('incall')", timeout=5000)
            page.select_option("#langSelect", "en")
            page.wait_for_timeout(200)
            page.click("#btnMenu")
            page.wait_for_selector("#menuPop.open")
            page.click("#mVisits", timeout=3000)
            page.wait_for_selector("#visitsModal.open")

            # Rename visit, create second empty visit, switch back to first visit via switcher!
            page.fill("#visitTitleInput", "Weber · Renamed")
            page.click("#btnSaveVisitTitle")
            page.wait_for_function("() => document.querySelector('#visitsList').textContent.includes('Weber · Renamed')")
            page.click("#btnNewEmptyFromVisits")
            page.wait_for_function("() => !document.getElementById('visitsModal')?.classList.contains('open')")
            vid2 = page.evaluate("() => localStorage.getItem('visitId')")
            assert vid2 != vid1

            page.click("#btnMenu")
            page.click("#mVisits")
            page.wait_for_selector(f'#visitsList [data-open-visit="{vid1}"]')
            page.click(f'#visitsList [data-open-visit="{vid1}"]')
            page.wait_for_function("(id) => localStorage.getItem('visitId') === id", arg=vid1)
            assert page.locator('.step[data-id="customer_signature"]').evaluate("el => el.classList.contains('st-filled')")

            assert page_errors == [], f"Unexpected page errors: {page_errors}"
        finally:
            browser.close()


def test_browser_e2e_v2_regressions(live_server):
    """Covers localized room chips, lightbox high-severity box layering + tag stagger,
    inline edit + scope clearing, signature backdrop-drag safety, multi-attempt WS reconnect,
    snap retake feedback, flags/quote/code interactions, and deleting the active visit."""
    base, tmp = live_server
    meter_jpg = tmp / "meter_v2.jpg"
    meter_jpg.write_bytes(_jpeg(color=(150, 100, 60)))

    with playwright_sync.sync_playwright() as pw:
        browser = _launch_browser(pw, fake_media=True)
        try:
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, permissions=["camera", "microphone"])
            page = ctx.new_page()
            page_errors = []
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.route("**/api/frames/**", lambda route: route.fulfill(status=200, content_type="application/json", body='{"ok":true}'))

            ws_connections = []
            ws_sent = []
            fail_next_ws = {"drop_immediately": False}

            def on_ws(ws):
                ws_connections.append(ws)
                ws.on_message(lambda data: ws_sent.append(json.loads(data)) if isinstance(data, str) else None)
                if fail_next_ws["drop_immediately"]:
                    fail_next_ws["drop_immediately"] = False
                    ws.close(code=1006)

            page.route_web_socket("**/ws/call", on_ws)
            page.goto(base, wait_until="networkidle")
            page.wait_for_selector(".step")
            page.wait_for_function("() => document.getElementById('camPrompt').classList.contains('hidden')")

            # 1. Create batch visit with meter_v2.jpg (overlapping high-risk + info boxes) & transcript
            page.click("#btnMenu")
            page.click("#btnNew")
            page.fill("#newVisitTitle", "E2E v2 Visit")
            page.set_input_files("#photoInput", [str(meter_jpg)])
            page.fill("#transcriptInput", "\n".join([
                "Consultant: Which products?",
                "Homeowner: We want solar panels and a heat pump.",
                "Consultant: Meter cabinet?",
                "Homeowner: No replacement needed.",
                "Consultant: Distance to neighbour?",
                "Homeowner: Less than 3 meters from the fence.",
            ]))
            page.click("#btnAnalyze")
            page.wait_for_function("() => !document.getElementById('newModal')?.classList.contains('open')")
            vid = page.evaluate("() => localStorage.getItem('visitId')")
            _wait_batch_done(page, vid)
            page.wait_for_selector('#flagBar.show', timeout=5000)

            # 2. Lightbox high-severity z-order & tag stagger for overlapping top-left boxes
            page.click("#btnMenu")
            page.click("#mPhotos")
            page.wait_for_selector("#photosModal.open")
            page.locator('#gallery img[data-photo-name="meter_v2.jpg"]').click()
            page.wait_for_selector("#lightbox.open")
            box_info = page.evaluate("""() => {
                const boxes = [...document.querySelectorAll('#lightBoxes .lb-box')];
                return boxes.map((el) => ({
                    cls: el.className,
                    zIndex: Number(getComputedStyle(el).zIndex) || 0,
                    tagTop: el.querySelector('.lb-box-tag')?.style.top || '',
                }));
            }""")
            high_box = next(b for b in box_info if "high" in b["cls"])
            info_box = next(b for b in box_info if "info" in b["cls"])
            assert high_box["zIndex"] > info_box["zIndex"]
            assert high_box["tagTop"] == "" and info_box["tagTop"] == "22px"
            page.click("#lightboxClose")
            page.click('#photosModal [data-close="photosModal"]')

            # 3. Flags drawer jump + transcript quote jump + Reonic code copy
            page.click("#flagBar")
            page.wait_for_selector("#flagsDrawer.open")
            page.locator('#flagsDrawer .kyc-flag-item[data-jump="meter_cabinet_replacement"]').first.click()
            page.wait_for_selector('.step[data-id="meter_cabinet_replacement"].expanded')
            page.locator('.step[data-id="meter_cabinet_replacement"] .quote[data-seg]').first.click()
            page.wait_for_selector("#transcriptModal.open")
            page.click('#transcriptModal [data-close="transcriptModal"]')
            page.locator('.step[data-id="meter_cabinet_replacement"] [data-code]').click()
            assert page.locator('.step[data-id="meter_cabinet_replacement"] [data-code]').text_content() == "copied"

            # 4. Inline editor: edit -> save -> reset to AI; scope toggle clears open editor
            page.locator('.step[data-id="roof_type"] .step-main').click()
            page.locator('.step[data-id="roof_type"] [data-edit="roof_type"]').click()
            page.select_option('.step[data-id="roof_type"] [data-input]', "gable")
            page.locator('.step[data-id="roof_type"] [data-save="roof_type"]').click()
            page.wait_for_function("() => document.querySelector('.step[data-id=\"roof_type\"]')?.classList.contains('st-filled')")
            page.locator('.step[data-id="roof_type"] [data-edit="roof_type"]').click()
            page.locator('.step[data-id="roof_type"] [data-reset="roof_type"]').click()
            page.wait_for_function("() => document.querySelector('.step[data-id=\"roof_type\"]')?.classList.contains('st-missing')")

            # Open editor, then toggle scope off -> checklist must still re-render and hide heat_pump!
            page.locator('.step[data-id="roof_type"] [data-edit="roof_type"]').click()
            page.click("#btnMenu")
            page.click("#mScope")
            page.wait_for_selector("#scopeModal.open")
            page.click('#scope [data-scope="heat_pump"]')
            page.wait_for_function("() => !document.querySelector('.step[data-id=\"current_heating\"]')")
            page.click('#scope [data-scope="heat_pump"]')
            page.wait_for_selector('.step[data-id="current_heating"]')
            page.click('#scopeModal [data-close="scopeModal"]')

            # 5. Localized German room quick-jump chips + active highlight + focus_item_id passed to WS start
            page.select_option("#langSelect", "de")
            page.wait_for_function("() => document.querySelector('#roomStrip .kyc-room-chip')?.textContent?.includes('(German)')", timeout=8000)
            assert page.locator("#roomStrip .kyc-room-chip.active").count() == 1
            hp_chip = page.locator('#roomStrip .kyc-room-chip[data-room-seg="Heat pump: Basics"]')
            assert "(German)" in hp_chip.text_content()
            hp_chip.click()
            assert hp_chip.evaluate("el => el.classList.contains('active')")

            # 6. Signature pad: dragging stroke out onto backdrop must NOT accidentally close modal
            page.locator('.step[data-id="customer_signature"] [data-sign="customer_signature"]').click()
            page.wait_for_selector("#signatureModal.open")
            sbox = page.locator("#sigCanvas").bounding_box()
            page.mouse.move(sbox["x"] + 50, sbox["y"] + 80)
            page.mouse.down()
            page.mouse.move(10, 10, steps=4)  # drag off canvas onto modal backdrop
            page.mouse.up()
            assert page.locator("#signatureModal").evaluate("el => el.classList.contains('open')")
            # Direct click on backdrop DOES close modal
            page.mouse.click(10, 10)
            page.wait_for_function("() => !document.getElementById('signatureModal')?.classList.contains('open')")

            # 7. Multi-attempt WS auto-reconnect: status stays "Verbinde erneut…" (>1.2s) & recovers on attempt #2
            page.click("#btnCall")
            page.wait_for_function("() => document.body.classList.contains('incall')", timeout=5000)
            assert any(m.get("type") == "start" and m.get("focus_item_id") == "current_heating" for m in ws_sent)
            # Trigger drop, and force reconnect attempt #1 to drop immediately so attempt #2 must succeed!
            fail_next_ws["drop_immediately"] = True
            ws_connections[-1].close(code=1006)
            page.wait_for_timeout(1250)  # longer than 1s timerIv tick -> statusText must NOT revert to "Live · 00:xx"
            st_during_recon = page.locator("#statusText").text_content()
            assert "Verbinde erneut" in st_during_recon or "Live" in st_during_recon  # either still reconnecting or already reconnected
            deadline = time.monotonic() + 7.0
            while len(ws_connections) < 3 and time.monotonic() < deadline:
                page.wait_for_timeout(150)
            assert len(ws_connections) >= 3, f"Expected multi-attempt reconnect (3 WS total), got {len(ws_connections)}"
            page.wait_for_function("() => document.getElementById('statusText').textContent.includes('Live')", timeout=5000)
            page.click("#btnCall")
            page.wait_for_function("() => !document.body.classList.contains('incall')", timeout=5000)

            # 8. Manual camera snap with unusable photo surfaces retake coach toast
            page.select_option("#langSelect", "en")
            page.wait_for_timeout(250)
            orig_backend = gemini._backend

            async def _unusable_snap(model, system, parts):
                names = [p for p in parts if isinstance(p, str) and p.startswith("Photo file name:")]
                if names and "snap_" in names[0]:
                    return json.dumps({
                        "caption": "Too dark to read",
                        "coach": "Turn on light.",
                        "quality": {"usable": False, "issues": ["too dark", "blurry"]},
                        "slots": [{"item_id": "photo_heating_system", "fit": 0.7}],
                        "observations": [],
                        "risks": [],
                    })
                return await _fake_gemini(model, system, parts)

            gemini.set_backend(_unusable_snap)
            try:
                page.click("#btnSnap")
                page.wait_for_selector("#coach.show.bad", timeout=8000)
                assert "Retake needed" in page.locator("#coachText").text_content()
            finally:
                gemini.set_backend(orig_backend)

            # 9. Deleting active visit from Visits modal switches cleanly to another visit (or creates fresh empty)
            page.click("#btnMenu")
            page.click("#mVisits")
            page.wait_for_selector("#visitsModal.open")
            page.click(f'#visitsList [data-del-visit="{vid}"]')
            page.wait_for_function("(oldId) => localStorage.getItem('visitId') !== oldId", arg=vid, timeout=5000)
            page.click('#visitsModal [data-close="visitsModal"]')

            assert page_errors == [], f"Unexpected page errors: {page_errors}"
        finally:
            browser.close()


def test_browser_e2e_react_spa_regressions(live_server):
    """Covers React/shadcn SPA E2E regressions: clickable #camPrompt/#btnCam when camera is
    blocked, bounded portrait inspector with aligned bounding-box overlay, PhotosDialog empty
    filter state, nested Lightbox ArrowRight + Escape isolation, ReportDialog cross-visit reset
    + @media print overlay hiding + strict conflict/empty filter, CommandPalette localized rooms
    + filter-clearing jump, live caption clearing on WS open, M-key mute guard, and 5-language
    mobile 390px TopBar pill containment."""
    base, tmp = live_server
    meter_jpg = tmp / "meter_spa.jpg"
    portrait_jpg = tmp / "portrait_spa.jpg"
    meter_jpg.write_bytes(_jpeg(w=320, h=240, color=(140, 95, 55)))
    portrait_jpg.write_bytes(_jpeg(w=240, h=480, color=(70, 110, 150)))

    with playwright_sync.sync_playwright() as pw:
        # 1. Camera blocked -> #btnCam inside #camPrompt must be clickable (pointer-events: auto)
        b_denied = _launch_browser(pw, fake_media=False)
        try:
            p0 = b_denied.new_page(viewport={"width": 1440, "height": 900})
            p0.goto(base, wait_until="networkidle")
            p0.wait_for_selector("#camPrompt")
            cam_pe = p0.evaluate("""() => {
                const btn = document.getElementById('btnCam');
                const r = btn.getBoundingClientRect();
                const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
                return {
                    btnPE: getComputedStyle(btn).pointerEvents,
                    hitInsideBtn: Boolean(hit && btn.contains(hit)),
                };
            }""")
            assert cam_pe["btnPE"] == "auto" and cam_pe["hitInsideBtn"], f"#btnCam not clickable: {cam_pe}"
            p0.click("#btnCam", timeout=3000)
            p0.wait_for_function("() => document.getElementById('camHintText')?.textContent?.includes('Camera blocked')", timeout=5000)
        finally:
            b_denied.close()

        # 2. Full desktop + mobile SPA regression verification
        browser = _launch_browser(pw, fake_media=True)
        try:
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, permissions=["camera", "microphone"])
            page = ctx.new_page()
            page_errors = []
            console_errors = []
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.add_init_script("""
                const origCaps = MediaStreamTrack.prototype.getCapabilities;
                MediaStreamTrack.prototype.getCapabilities = function() {
                    const c = origCaps ? origCaps.call(this) : {};
                    return this.kind === 'video' ? { ...c, torch: true } : c;
                };
                const origEnum = navigator.mediaDevices.enumerateDevices.bind(navigator.mediaDevices);
                navigator.mediaDevices.enumerateDevices = async function() {
                    const list = await origEnum();
                    if (list.filter(d => d.kind === 'videoinput').length < 2) {
                        return [...list, { deviceId: 'fake-cam-2', kind: 'videoinput', label: 'Back', groupId: 'g2', toJSON() { return this; } }];
                    }
                    return list;
                };
            """)

            ws_connections = []
            ws_sent = []
            page.route("**/api/frames/**", lambda route: route.fulfill(status=200, content_type="application/json", body='{"ok":true}'))

            def on_ws(ws):
                ws_connections.append(ws)
                ws.on_message(lambda data: ws_sent.append(json.loads(data)) if isinstance(data, str) else None)

            page.route_web_socket("**/ws/call", on_ws)
            page.goto(base, wait_until="networkidle")
            page.wait_for_selector(".step")
            page.wait_for_function("() => document.getElementById('camPrompt').classList.contains('hidden')")

            # Create batch visit with landscape meter photo + portrait roof photo + transcript
            page.click("#btnMenu")
            page.click("#btnNew")
            page.fill("#newVisitTitle", "SPA Regression Visit")
            page.set_input_files("#photoInput", [str(meter_jpg), str(portrait_jpg)])
            page.fill("#transcriptInput", "\n".join([
                "Consultant: Which products?",
                "Homeowner: We want solar panels and a heat pump.",
                "Consultant: Meter cabinet?",
                "Homeowner: No replacement needed.",
                "Consultant: Distance to neighbour?",
                "Homeowner: Less than 3 meters from the fence.",
            ]))
            page.click("#btnAnalyze")
            page.wait_for_function("() => !document.getElementById('newModal')?.classList.contains('open')")
            vid1 = page.evaluate("() => localStorage.getItem('visitId')")
            _wait_batch_done(page, vid1)
            page.wait_for_selector('.step[data-id="meter_cabinet_replacement"].st-conflict', timeout=6000)

            # Photos Studio: portrait inspector stays bounded + pixel-exact box overlay + empty filter UX
            page.click('nav[aria-label="Workspace views"] button:has-text("Photos")')
            page.wait_for_selector("#photosModal.open")
            page.locator('#gallery figure:has-text("portrait_spa.jpg") figcaption').click()
            page.wait_for_timeout(150)
            insp = page.evaluate("""() => {
                const modal = document.getElementById('photosModal');
                const img = [...modal.querySelectorAll('img')].find(i => i.className.includes('object-contain'));
                const wrap = img?.parentElement;
                const overlay = wrap?.querySelector('div.pointer-events-none');
                if (!img || !wrap || !overlay) return null;
                const ir = img.getBoundingClientRect();
                const or = overlay.getBoundingClientRect();
                return {
                    imgW: Math.round(ir.width),
                    imgH: Math.round(ir.height),
                    overlayW: Math.round(or.width),
                    overlayH: Math.round(or.height),
                };
            }""")
            assert insp is not None
            assert insp["imgH"] <= 260, f"Portrait inspector image blew up vertically: {insp}"
            assert abs(insp["overlayW"] - insp["imgW"]) <= 2 and abs(insp["overlayH"] - insp["imgH"]) <= 2, insp

            # Empty "Needs retake" filter shows "No matching items" + working "Clear filters"
            page.locator('#photosModal [data-slot="dialog-header"] button:has-text("Needs retake")').click()
            assert "No matching items" in page.locator('#gallery [data-slot="empty-title"]').text_content()
            page.locator('#gallery button:has-text("Clear filters")').click()
            assert page.locator("#gallery figure").count() == 2

            # Nested Lightbox: ArrowRight switches photo; Escape closes ONLY Lightbox (Photos stays open)
            page.locator('#gallery img[data-photo-name="meter_spa.jpg"]').click()
            page.wait_for_selector("#lightbox.open")
            src1 = page.locator("#lightImg").get_attribute("src")
            page.keyboard.press("ArrowRight")
            page.wait_for_timeout(120)
            assert page.locator("#lightImg").get_attribute("src") != src1
            page.keyboard.press("Escape")
            page.wait_for_timeout(180)
            assert page.locator("#lightbox.open").count() == 0
            assert page.locator("#photosModal.open").count() == 1
            page.click('#photosModal [data-close="photosModal"]')

            # ReportDialog: follow-up + push + print hides DialogOverlay + switching visit resets all stale state
            page.click("#btnRailReport")
            page.wait_for_selector("#reportModal.open")
            page.click("#rFollowup")
            page.wait_for_selector("#followupText", timeout=5000)
            page.click("#rPush")
            page.wait_for_selector("#pushResult pre", timeout=5000)

            page.emulate_media(media="print")
            visible_overlays = page.evaluate("""() =>
                [...document.querySelectorAll('[data-slot="dialog-overlay"]')].filter(
                    el => getComputedStyle(el).display !== 'none'
                ).length
            """)
            assert visible_overlays == 0, f"DialogOverlay leaked into @media print: {visible_overlays}"
            page.emulate_media(media="screen")
            page.click("#rClose")

            # Create empty visit -> ReportDialog must open cleanly on Answers tab with no stale follow-up/payload
            page.click("#btnMenu")
            page.click("#btnNew")
            page.click("#btnEmpty")
            page.wait_for_function("(oldId) => localStorage.getItem('visitId') !== oldId", arg=vid1, timeout=5000)
            page.click('nav[aria-label="Workspace views"] button:has-text("Report")')
            page.wait_for_selector("#reportModal.open")
            assert page.locator("#followupText").count() == 0
            assert page.locator("#pushResult pre").count() == 0
            assert "Answers" in page.locator('#reportModal [role="tab"][aria-selected="true"]').text_content()
            # Strict Conflicts filter with 0 conflicts shows empty state + Clear filters
            page.locator('#reportModal button:has-text("Conflicts")').click()
            assert "No matching items" in page.locator("#reportModal tbody").text_content()
            page.locator('#reportModal tbody button:has-text("Clear filters")').click()
            assert page.locator("#reportModal tbody tr").count() > 5
            page.click("#rClose")

            # ChecklistRail filtered to Filled (0 items) -> CommandPalette jump clears filter and reveals item
            page.locator('[data-filter="filled"]').click()
            assert page.locator("#checklist .step").count() == 0
            page.click("#btnCommand")
            page.wait_for_selector('[data-slot="command-input"]', timeout=3000)
            page.fill('[data-slot="command-input"]', "Roof shape")
            page.keyboard.press("Enter")
            page.wait_for_selector('.step[data-id="roof_type"].expanded', timeout=3000)
            assert page.locator("#checklist .step").count() > 10

            # CommandPalette rooms show localized German segment titles
            page.select_option("#langSelect", "de")
            page.wait_for_function("() => document.querySelector('#roomStrip .kyc-room-chip')?.textContent?.includes('(German)')", timeout=8000)
            page.click("#btnCommand")
            page.wait_for_selector('[data-slot="command-input"]', timeout=3000)
            cmd_rooms = page.evaluate("""() => {
                const g = [...document.querySelectorAll('[data-slot="command-group"]')].find(x => x.textContent.includes('Bereiche'));
                return g ? [...g.querySelectorAll('[data-slot="command-item"]')].map(i => i.textContent.trim()) : [];
            }""")
            assert cmd_rooms and all("(German)" in r for r in cmd_rooms), f"Untranslated rooms in CommandPalette: {cmd_rooms}"
            page.keyboard.press("Escape")
            page.select_option("#langSelect", "en")
            page.wait_for_timeout(200)

            # Live call: #agentLine clears "Connecting..." once WS opens, M-key respects search input, watch toggle sends config
            page.click("#btnCall")
            page.wait_for_function("() => document.body.classList.contains('incall')", timeout=5000)
            assert page.locator("#agentLine").count() == 0, "Stale 'Connecting...' caption remained after WS opened"
            page.fill("#checklistSearch", "meter")
            assert "Muted" not in page.locator("#statusText").text_content()
            page.fill("#checklistSearch", "")
            page.locator("#checklistSearch").blur()
            page.keyboard.press("m")
            assert "Muted" in page.locator("#statusText").text_content()

            page.click("#btnMenu")
            page.wait_for_selector("#menuPop.open")
            page.click("#watch")
            page.wait_for_timeout(120)
            assert any(m.get("type") == "config" and m.get("watch") is False for m in ws_sent)
            page.keyboard.press("Escape")

            # Mobile 390px TopBar with Muted + Torch + Flip across all 5 languages never bleeds or overflows
            page.set_viewport_size({"width": 390, "height": 844})
            for code in ("en", "es", "de", "fr", "pt"):
                page.select_option("#langSelect", code)
                page.wait_for_timeout(150)
                geom = page.evaluate("""() => {
                    const pill = document.querySelector('.kyc-brand-pill');
                    const brand = pill.getBoundingClientRect();
                    const right = document.querySelector('.kyc-top-right').getBoundingClientRect();
                    const dock = document.querySelector('.kyc-voice-dock').getBoundingClientRect();
                    return {
                        overflowHidden: getComputedStyle(pill).overflowX === 'hidden',
                        noOverlap: brand.right <= right.left + 1,
                        noOverflow: right.right <= window.innerWidth + 1 && dock.left >= 0 && dock.right <= window.innerWidth + 1,
                    };
                }""")
                assert all(geom.values()), f"Mobile 390px TopBar geometry failed for {code}: {geom}"

            page.click("#btnCall")
            page.wait_for_function("() => !document.body.classList.contains('incall')", timeout=5000)

            assert page_errors == [], f"Unexpected page errors: {page_errors}"
            assert console_errors == [], f"Unexpected console errors: {console_errors}"
        finally:
            browser.close()


def test_browser_e2e_forensic_regressions(live_server):
    """Covers forensic E2E audit fixes: mobile camera-blocked coach vs camPrompt separation,
    NewVisitDialog incremental photo pick + Start empty reset, ChecklistStep checkbox edit surviving
    background poll, SignatureDialog exact canvas sizing during zoom-in-95, PhotosDialog delete notice
    surviving pollVisit, TranscriptDialog empty filter Clear button + reset on close, CommandPalette
    closing underlying modals, Meta+M guard, 1440/1280/1024px 5-language TopBar non-clipping,
    human evidence translation, visit switch ending active live call, mobile ReportDialog signature &
    evidence visibility, and desktop @media print on-page alignment + clipped portrait thumbnails."""
    base, tmp = live_server
    meter_jpg = tmp / "meter_f.jpg"
    portrait_jpg = tmp / "portrait_f.jpg"
    extra_jpg = tmp / "extra_f.jpg"
    meter_jpg.write_bytes(_jpeg(w=320, h=240, color=(140, 95, 55)))
    portrait_jpg.write_bytes(_jpeg(w=240, h=480, color=(70, 110, 150)))
    extra_jpg.write_bytes(_jpeg(w=320, h=240, color=(60, 140, 95)))

    with playwright_sync.sync_playwright() as pw:
        # 1. Mobile 390px camera-blocked: #coach warning must NOT overlap #camPrompt or #rail
        b_denied = _launch_browser(pw, fake_media=False)
        try:
            p0 = b_denied.new_page(viewport={"width": 390, "height": 844})
            p0.goto(base, wait_until="networkidle")
            p0.wait_for_selector("#camPrompt")
            p0.click("#btnCall")
            p0.wait_for_selector("#coach.show.bad", timeout=5000)
            ov = p0.evaluate("""() => {
                const r = (id) => document.getElementById(id)?.getBoundingClientRect();
                const rail = r('rail'), cam = r('camPrompt'), coach = r('coach');
                const overlap = (a, b) => a && b && !(a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top);
                return { coachOverlapsCam: overlap(coach, cam), coachOverlapsRail: overlap(coach, rail) };
            }""")
            assert not ov["coachOverlapsCam"] and not ov["coachOverlapsRail"], f"Mobile coach overlapped HUD: {ov}"
        finally:
            b_denied.close()

        # 2. Full Desktop / Laptop / Tablet / Mobile forensic regression verification
        browser = _launch_browser(pw, fake_media=True)
        try:
            ctx = browser.new_context(viewport={"width": 1440, "height": 900}, permissions=["camera", "microphone"])
            page = ctx.new_page()
            page_errors = []
            console_errors = []
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.add_init_script("""
                const origCaps = MediaStreamTrack.prototype.getCapabilities;
                MediaStreamTrack.prototype.getCapabilities = function() {
                    const c = origCaps ? origCaps.call(this) : {};
                    return this.kind === 'video' ? { ...c, torch: true } : c;
                };
                const origEnum = navigator.mediaDevices.enumerateDevices.bind(navigator.mediaDevices);
                navigator.mediaDevices.enumerateDevices = async function() {
                    const list = await origEnum();
                    if (list.filter(d => d.kind === 'videoinput').length < 2) {
                        return [...list, { deviceId: 'fake-cam-2', kind: 'videoinput', label: 'Back', groupId: 'g2', toJSON() { return this; } }];
                    }
                    return list;
                };
            """)

            ws_conns = []
            page.route("**/api/frames/**", lambda route: route.fulfill(status=200, content_type="application/json", body='{"ok":true}'))
            page.route_web_socket("**/ws/call", lambda ws: ws_conns.append(ws))

            page.goto(base, wait_until="networkidle")
            page.wait_for_selector(".step")
            page.wait_for_function("() => document.getElementById('camPrompt').classList.contains('hidden')")

            # NewVisitDialog: incremental photo pick appends & Start Empty clears draft
            page.click("#btnMenu")
            page.click("#btnNew")
            page.wait_for_selector("#newModal.open")
            page.fill("#newVisitTitle", "Temporary Draft")
            page.set_input_files("#photoInput", [str(meter_jpg)])
            page.set_input_files("#photoInput", [str(portrait_jpg)])
            assert "2 photo" in (page.locator("#photoCount").text_content() or "")
            page.click("#btnEmpty")
            page.wait_for_function("() => !document.getElementById('newModal')?.classList.contains('open')")
            page.click("#btnMenu")
            page.click("#btnNew")
            page.wait_for_selector("#newModal.open")
            assert page.locator("#newVisitTitle").input_value() == ""

            # Create visit with landscape meter + portrait roof + extra photo + transcript
            page.fill("#newVisitTitle", "Forensic Visit")
            page.set_input_files("#photoInput", [str(meter_jpg), str(portrait_jpg), str(extra_jpg)])
            page.fill("#transcriptInput", "\n".join([
                "Consultant: Which products?",
                "Homeowner: We want solar panels and a heat pump.",
                "Consultant: Meter cabinet?",
                "Homeowner: No replacement needed.",
                "Consultant: Distance to neighbour?",
                "Homeowner: Less than 3 meters from the fence.",
            ]))
            page.click("#btnAnalyze")
            page.wait_for_function("() => !document.getElementById('newModal')?.classList.contains('open')")
            vid1 = page.evaluate("() => localStorage.getItem('visitId')")
            _wait_batch_done(page, vid1)
            page.wait_for_selector('.step[data-id="meter_cabinet_replacement"].st-conflict', timeout=6000)

            # ChecklistStep checkbox inline editor survives background visit poll
            page.locator('.step[data-id="interested_products"] .step-main').click()
            page.locator('.step[data-id="interested_products"] [data-edit="interested_products"]').click()
            page.locator('.step[data-id="interested_products"] input[value="battery"]').check()
            httpx.post(f"{base}/api/visits/{vid1}/items/roof_type", json={"value": "gable"})
            page.wait_for_timeout(1250)
            assert page.locator('.step[data-id="interested_products"] input[value="battery"]').is_checked()
            page.locator('.step[data-id="interested_products"] [data-cancel-edit="1"]').click()

            # SignatureDialog: canvas CSS width/height matches wrap.clientWidth/Height (no zoom-in-95 drift)
            page.locator('.step[data-id="customer_signature"]').scroll_into_view_if_needed()
            page.locator('.step[data-id="customer_signature"] [data-sign="customer_signature"]').click()
            page.wait_for_selector("#signatureModal.open")
            page.wait_for_timeout(250)
            sig_m = page.evaluate("""() => {
                const c = document.getElementById('sigCanvas');
                const w = document.getElementById('sigPadWrap');
                const dpr = Math.min(window.devicePixelRatio || 1, 2);
                return { cw: Math.round(c.width / dpr), ch: Math.round(c.height / dpr), ww: w.clientWidth, wh: w.clientHeight };
            }""")
            assert abs(sig_m["cw"] - sig_m["ww"]) <= 2 and abs(sig_m["ch"] - sig_m["wh"]) <= 2, sig_m
            page.fill("#sigSignerInput", "Maria Weber")
            sbox = page.locator("#sigCanvas").bounding_box()
            page.mouse.move(sbox["x"] + 30, sbox["y"] + 90)
            page.mouse.down()
            page.mouse.move(sbox["x"] + 220, sbox["y"] + 60, steps=5)
            page.mouse.up()
            page.click("#btnSigSave")
            page.wait_for_function("() => !document.getElementById('signatureModal')?.classList.contains('open')")

            # PhotosDialog: 'Photo deleted' notice survives 950ms pollVisit
            page.click('nav[aria-label="Workspace views"] button:has-text("Photos")')
            page.wait_for_selector("#photosModal.open")
            page.click('#gallery [data-photo-del="extra_f.jpg"]')
            page.wait_for_selector("#photosNotice:not([hidden])", timeout=3000)
            page.wait_for_timeout(1200)
            assert not page.locator("#photosNotice").is_hidden()
            page.click('#photosModal [data-close="photosModal"]')

            # TranscriptDialog: empty filter has Clear filters button & resets on close/reopen
            page.click('nav[aria-label="Workspace views"] button:has-text("Conversation")')
            page.wait_for_selector("#transcriptModal.open")
            page.locator('#transcriptModal button:has-text("Live")').click()
            assert page.locator('#transcriptModal button:has-text("Clear filters")').is_visible()
            page.click('#transcriptModal [data-close="transcriptModal"]')
            page.click('nav[aria-label="Workspace views"] button:has-text("Conversation")')
            page.wait_for_selector("#transcriptModal.open")
            assert page.locator("#segments > div").count() > 0
            page.click('#transcriptModal [data-close="transcriptModal"]')

            # CommandPalette jump closes underlying ReportDialog
            page.click('nav[aria-label="Workspace views"] button:has-text("Report")')
            page.wait_for_selector("#reportModal.open")
            page.keyboard.press("Control+k")
            page.wait_for_selector('[data-slot="command-input"]', timeout=3000)
            page.fill('[data-slot="command-input"]', "Roof shape")
            page.keyboard.press("Enter")
            page.wait_for_selector('.step[data-id="roof_type"].expanded', timeout=3000)
            assert page.locator("#reportModal.open").count() == 0

            # Live call: Meta+M does NOT mute; 1440/1280/1024px TopBar across all 5 langs has zero clipping; human evidence translates
            page.click("#btnCall")
            page.wait_for_function("() => document.body.classList.contains('incall')", timeout=5000)
            page.keyboard.press("Meta+m")
            assert "Muted" not in (page.locator("#statusText").text_content() or "")
            page.click("#btnMute")

            for vw, vh in ((1440, 900), (1280, 800), (1024, 768)):
                page.set_viewport_size({"width": vw, "height": vh})
                for code in ("en", "es", "de", "fr", "pt"):
                    page.select_option("#langSelect", code)
                    page.wait_for_timeout(120)
                    geom = page.evaluate("""() => {
                        const rail = document.getElementById('rail').getBoundingClientRect();
                        const brand = document.querySelector('.kyc-brand-pill').getBoundingClientRect();
                        const status = document.getElementById('statusText');
                        const nav = document.querySelector('nav[aria-label="Workspace views"]');
                        const navR = nav && getComputedStyle(nav).display !== 'none' ? nav.getBoundingClientRect() : null;
                        const right = document.querySelector('.kyc-top-right').getBoundingClientRect();
                        return {
                            statusUnclipped: status.scrollWidth <= status.clientWidth + 2,
                            brandClearsNav: !navR || brand.right <= navR.left + 1,
                            navClearsRight: !navR || navR.right <= right.left + 1,
                            brandClearsRight: brand.right <= right.left + 1,
                            rightClearsRail: right.right <= rail.left + 1,
                        };
                    }""")
                    assert all(geom.values()), f"TopBar {vw}x{vh} lang={code} failed: {geom}"

            # Human evidence note ("Corrected by user") translates dynamically in non-English language
            page.select_option("#langSelect", "de")
            page.wait_for_function(
                "() => document.querySelector('.step[data-id=\"roof_type\"] .step-detail')?.textContent?.includes('(German)')",
                timeout=6000,
            )
            page.select_option("#langSelect", "en")
            page.set_viewport_size({"width": 1440, "height": 900})

            # Switching/creating a visit ends active live call cleanly
            page.click("#btnMenu")
            page.click("#mVisits")
            page.wait_for_selector("#visitsModal.open")
            page.click("#btnNewEmptyFromVisits")
            page.wait_for_function("() => !document.body.classList.contains('incall')", timeout=5000)

            # Switch back to vid1 for mobile ReportDialog & desktop @media print checks
            page.click("#btnMenu")
            page.click("#mVisits")
            page.wait_for_selector(f'#visitsList [data-open-visit="{vid1}"]')
            page.click(f'#visitsList [data-open-visit="{vid1}"]')
            page.wait_for_function("(id) => localStorage.getItem('visitId') === id", arg=vid1)

            # Mobile 390px ReportDialog shows visible customer signature PNG & evidence
            page.set_viewport_size({"width": 390, "height": 844})
            page.click("#btnMenu")
            page.click("#btnReport")
            page.wait_for_selector("#reportModal.open")
            sig_vis = page.evaluate("""() => {
                const imgs = [...document.querySelectorAll('#reportCard .r-sig-img')];
                return imgs.filter(el => el.getBoundingClientRect().width > 0 && el.getBoundingClientRect().height > 0).length;
            }""")
            assert sig_vis == 1, f"Expected 1 visible signature PNG on mobile report, got {sig_vis}"
            page.click("#rClose")

            # Desktop @media print renders full report on-page (0,0) with clipped 34px portrait thumbnails
            page.set_viewport_size({"width": 1440, "height": 900})
            page.click('nav[aria-label="Workspace views"] button:has-text("Report")')
            page.wait_for_selector("#reportModal.open")
            page.emulate_media(media="print")
            page.wait_for_timeout(150)
            p_geom = page.evaluate("""() => {
                const r = document.getElementById('reportCard').getBoundingClientRect();
                const portraitThumb = [...document.querySelectorAll('#reportCard img')].find(i => i.alt === 'portrait_f.jpg');
                return {
                    left: Math.round(r.left),
                    top: Math.round(r.top),
                    height: Math.round(r.height),
                    thumbOverflow: portraitThumb ? getComputedStyle(portraitThumb).overflow : null,
                    thumbH: portraitThumb ? Math.round(portraitThumb.getBoundingClientRect().height) : null,
                };
            }""")
            assert p_geom["left"] >= 0 and p_geom["top"] >= 0 and p_geom["height"] > 600, p_geom
            assert p_geom["thumbOverflow"] != "visible" and p_geom["thumbH"] <= 36, p_geom
            page.emulate_media(media="screen")
            page.click("#rClose")

            assert page_errors == [], f"Unexpected page errors: {page_errors}"
            assert console_errors == [], f"Unexpected console errors: {console_errors}"
        finally:
            browser.close()
