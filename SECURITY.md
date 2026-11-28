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
| 1 | Using document write methods (`innerHTML`) can lead to XSS (9 places) | High | `static/index.html` | Every value that goes into HTML now passes through `esc()` (text and attributes, now also `'`) or `num()` (counters). Image URLs encode the visit id, row lookups use `CSS.escape`. | browser check + #2 |
| 2 | Stored XSS through unvalidated Gemini risk levels | Medium | `static/index.html`, `copilot/engine.py` | A flag's `level` must be `high`, `medium` or `low`; anything else from the model becomes `medium` before it is stored, and the UI escapes it too. | `test_model_risk_level_never_reaches_the_ui_raw` |
| 3 | Unauthenticated image uploads permit unbounded resource consumption | High | `copilot/gemini.py`, `main.py` | Images over 20 MB or 60 megapixels are refused from the header **before** decoding (decompression-bomb safe); JPEGs decode at reduced size; requests over 60 MB get 413 (also for chunked uploads); camera frames are size-checked; max 150 photos per visit. | `test_oversized_upload_is_rejected_before_decoding`, `test_too_many_pixels_is_rejected`, `test_photos_per_visit_are_capped`, `test_request_size_is_capped` |
| 4 | Unauthenticated persistent memory exhaustion via unbounded visit creation | Medium | `main.py` | Only the 200 most recent visits are kept in memory (oldest dropped first, never one on a live call). | app smoke test |
| 5 | Missing rate limiting: uploads can consume the configured Gemini account | Medium | `main.py` | `copilot/guard.py` limits, per client IP, the endpoints that cost Gemini calls: new visits, photo uploads, camera frames, "send to Reonic", call starts (429 + `Retry-After`). | `test_expensive_endpoints_are_rate_limited` |
| 6 | Insecure direct object reference: visit IDs give access when the app is reachable | Medium | `main.py` | Secure by default: requests from outside this computer (tunnel, proxy, other machine) are refused unless `COPILOT_PASSWORD` is set; with it, every page, API call and the call websocket need the password (Basic login once, then an HttpOnly `SameSite=Strict` session cookie). Visit and call IDs are also 128-bit random now (was 40 bits). | `test_remote_access_is_refused_without_a_password`, `test_login_cookie_lets_the_call_websocket_in`, `test_optional_password_protects_pages_api_and_call`, `test_visit_ids_are_unguessable` |
| 7 | Business logic bypass: correction API fills required photo/signature items | Medium | `copilot/engine.py` | A correction can no longer give a photo or signature item a typed value; it needs a real photo/signature. | `test_correction_cannot_fill_a_photo_or_signature_item` |
| 8 | Insufficient verification: fuzzy grounding accepts fabricated quotes as verbatim evidence | Medium | `copilot/engine.py` | A near match now needs 85% of the quote (was 75%) to appear verbatim in one segment, and then the **installer's own words** from the transcript are stored as evidence, never the model's wording. | `test_near_match_stores_the_speakers_own_words`, `test_partly_invented_quote_is_rejected`, `test_exact_quote_is_kept` |
| 9 | External control of file path: evaluation-case symlinks can send local files to Gemini | Medium | `eval.py` | Case files must be regular files inside the case folder (photos inside `photos/`, listed photos inside Reonic's image folder): symlinks and `..` paths are refused. | `test_eval_refuses_symlinked_case_files` |

Aikido's AI marked two more `innerHTML` places as false positives (the health chips and the camera list).
The camera list escapes its value now anyway.

## Running it safely

- **Local demo** (`localhost`): works as before, no password needed.
- **Reachable from outside** (e.g. a tunnel so a phone camera can join): the app refuses these requests
  until you set `COPILOT_PASSWORD` in `.env`. The browser then asks for it once (any user name) and keeps
  a session cookie for 12 hours. `COPILOT_ALLOW_REMOTE=1` opens remote access without a password (not
  recommended).
- All limits can be tuned in `.env` (see `.env.example`): `MAX_REQUEST_BYTES`, `IMAGE_MAX_BYTES`,
  `IMAGE_MAX_PIXELS`, `MAX_PHOTOS_PER_VISIT`, `MAX_VISITS`.
- Site photos and transcripts are customer data: they stay in memory on this server and are only sent to
  the Gemini API for analysis. Nothing is written to disk.

## Reporting a problem

Open an issue on this repository, or message the team in the Big Berlin Hack Discord.

## After the scan: the redesign merge

- **Gemini voice relay is not an open proxy.** The redesign added `/api/gemini-openai/chat/completions`, a
  relay that fixes Gemini 3.x streaming tool calls for gradbot. As first written it forwarded any request
  with the server's Gemini key when the caller sent none, so anyone with the URL could use the account.
  Now gradbot gets a random per-process token instead of the key, the relay refuses everything without
  that token (even the real Gemini key) and swaps the real key in upstream. The password guard leaves this
  one path to the relay's own check, so calls still work with `COPILOT_PASSWORD` set.
  Tests: `test_gemini_relay_refuses_callers_without_the_internal_token`,
  `test_password_guard_lets_the_internal_relay_check_its_own_token`.
- **XSS fixes carried over to the new page.** The escaping from the scan (`esc` incl. `'`, `num`, `sel` with
  `CSS.escape`, encoded ids in URLs) was applied to the redesigned `static/index.html` as well.

