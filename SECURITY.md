# Security

This repo is scanned by **[Aikido Security](https://www.aikido.dev)** (Big Berlin Hack technology partner).
The first scan ran on **28 November 2026** against commit `0fb465a`. Every finding was fixed in the following
commits, each with a regression test in [`tests/test_security.py`](tests/test_security.py) (18 tests).

**Result:** after the fixes, a rescan of the merged `main` (`05d31c1`) plus Aikido's AI retests of every
finding show **0 open issues**: all 9 findings in 8 groups are marked Solved.

## How the scan is set up

- Aikido's GitHub app has **read-only** access to **this repository only** (code, metadata, pull requests,
  checks). It cannot push or change anything.
- Scanners that ran: dependencies (SCA), exposed secrets, static code analysis (SAST), infrastructure as
  code, licenses, and **Aikido AI code analysis** (attack-path review of the application logic).
- Before connecting Aikido we also ran `pip-audit` on the 177 locked packages, `bandit` on the Python
  code, and searched the whole git history for API keys: no vulnerable dependency, no medium/high
  Bandit finding, no leaked secret.

## Findings and fixes

| # | Aikido finding | Severity | Where | Fix | Test |
|---|---|---|---|---|---|
| 1 | Using document write methods (`innerHTML`) can lead to XSS (9 places) | High | Legacy `static/index.html` → rebuilt in `frontend/src/` | Initially fixed by escaping all values (`esc()` / `num()` / `CSS.escape`); subsequently **eliminated the `innerHTML` surface completely** by rebuilding the UI as a React 19 + TypeScript SPA with JSX auto-escaping. | browser E2E + #2 |
| 2 | Stored XSS through unvalidated Gemini risk levels | Medium | `copilot/engine.py`, `frontend/` | A flag's `level` must be `high`, `medium` or `low`; anything else from the model becomes `medium` before it is stored, and the React UI renders it safely as text. | `test_model_risk_level_never_reaches_the_ui_raw` |
| 3 | Unauthenticated image uploads permit unbounded resource consumption | High | `copilot/gemini.py`, `main.py` | Images over 20 MB or 60 megapixels are refused from the header **before** decoding (decompression-bomb safe); JPEGs decode at reduced size; requests over 60 MB get `413` (also for chunked uploads); camera frames and signatures (`2 MB` cap) are size-checked; max 150 photos per visit. | `test_oversized_upload_is_rejected_before_decoding`, `test_too_many_pixels_is_rejected`, `test_photos_per_visit_are_capped`, `test_request_size_is_capped` |
| 4 | Unauthenticated persistent memory exhaustion via unbounded visit creation | Medium | `main.py`, `copilot/store.py` | Only the 200 most recent visits are kept in memory and SQLite (oldest pruned first, never a visit on a live call). | app smoke test |
| 5 | Missing rate limiting: uploads can consume the configured Gemini account | Medium | `copilot/guard.py`, `main.py` | `copilot/guard.py` rate-limits, per client IP, every endpoint that costs Gemini calls or mutates state: visit creation/rename/delete, photo upload/slot/delete, signatures, not-possible marks, live extraction, follow-up generation, translation, Reonic push, camera frames, live focus, and `/ws/call` (`429` + `Retry-After`). | `test_expensive_endpoints_are_rate_limited` |
| 6 | Insecure direct object reference: visit IDs give access when the app is reachable | Medium | `copilot/guard.py`, `main.py` | Secure by default: requests from outside this computer (tunnel, proxy, other machine) are refused (`403`) unless `COPILOT_PASSWORD` is set; with it, every page, API call and `/ws/call` require the password (HTTP Basic once, then an `HttpOnly; SameSite=Strict` session cookie). Visit and call IDs are 128-bit random (`secrets.token_urlsafe(16)`). | `test_remote_access_is_refused_without_a_password`, `test_login_cookie_lets_the_call_websocket_in`, `test_optional_password_protects_pages_api_and_call`, `test_visit_ids_are_unguessable` |
| 7 | Business logic bypass: correction API fills required photo/signature items | Medium | `copilot/engine.py` | A correction can no longer give a photo or signature item a typed value; it requires a real uploaded photo or validated PNG signature. | `test_correction_cannot_fill_a_photo_or_signature_item` |
| 8 | Insufficient verification: fuzzy grounding accepts fabricated quotes as verbatim evidence | Medium | `copilot/engine.py` | A near match requires ≥85% of the quote (was 75%) to appear verbatim in one segment, and then the **speaker's own words** from the transcript are stored as evidence, never the model's rewording. | `test_near_match_stores_the_speakers_own_words`, `test_partly_invented_quote_is_rejected`, `test_exact_quote_is_kept` |
| 9 | External control of file path: evaluation-case symlinks can send local files to Gemini | Medium | `eval.py` | Case files must be regular files inside the case folder (photos inside `photos/`, listed photos inside Reonic's image folder): symlinks and `..` paths are refused. | `test_eval_refuses_symlinked_case_files` |

Aikido's AI marked two more legacy `innerHTML` places as false positives (health chips and camera list); both are now standard React JSX components as well.

## Running it safely

- **Local demo (`localhost`):** works out of the box with no password needed.
- **Reachable from outside** (e.g., `cloudflared tunnel` so a phone camera can join): the app refuses external/proxied requests (`403`) until `COPILOT_PASSWORD` is set in `.env`. The browser prompts once (any username + that password) and keeps a `SameSite=Strict; HttpOnly` session cookie for 12 hours (`Secure` when served over HTTPS). `COPILOT_ALLOW_REMOTE=1` explicitly disables the remote block without a password (not recommended outside a private/SSO-fronted network).
- **Configurable limits (`.env` / `.env.example`):** `MAX_REQUEST_BYTES` (60 MB), `IMAGE_MAX_BYTES` (20 MB), `IMAGE_MAX_PIXELS` (60 MP), `MAX_SIGNATURE_BYTES` (2 MB), `MAX_PHOTOS_PER_VISIT` (150), `MAX_VISITS` (200).
- **Customer data & storage:** Site photos, transcripts, and customer signatures are stored locally in `data/visits.db` (SQLite WAL mode, gitignored) so visits survive restarts, and are only sent to the Gemini API (and `REONIC_WEBHOOK_URL` if configured) for analysis/export. Set `VISITS_DB=:memory:` (or `off`) if you want **zero disk persistence**.

## Hardening after the initial scan

- **Gemini voice relay is locked to an internal token.** `/api/gemini-openai/chat/completions` normalizes Gemini 3.x streaming tool-call chunks (`index` and `thought_signature`) for `gradbot`. `gradbot` receives a random per-process token (`_RELAY_TOKEN`) instead of the Gemini key; the relay rejects every request without that token (`403`, even if the caller passes the real Gemini key) and swaps the real key in upstream. The password guard delegates this path to the relay's own token check so live calls still work when `COPILOT_PASSWORD` is enabled.
  - Tests: `test_gemini_relay_refuses_callers_without_the_internal_token`, `test_password_guard_lets_the_internal_relay_check_its_own_token`.
- **Signature upload validation.** `copilot/engine.py` (`_prepare_signature`) rejects empty, corrupt, blank-canvas, oversized (`>2 MB`), or decompression-bomb signature payloads before re-encoding to optimized RGB PNG.
- **React 19 + TypeScript SPA migration (PR #11).** The entire frontend was rebuilt from vanilla HTML/JS into React 19 + TypeScript + official shadcn/ui (`frontend/`), eliminating raw HTML string interpolation and adding Playwright Chromium regression tests (`tests/test_browser_e2e.py`).

## Reporting a problem

Open an issue on this repository, or message the team in the Big Berlin Hack Discord.
