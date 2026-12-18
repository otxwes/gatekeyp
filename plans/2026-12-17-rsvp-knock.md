# RSVP Knock Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an organizer-configured "knock" (1–5 insider questions) that gates the standard RSVP page behind a short-lived unlock token, making RSVP feel like a secret club / social filter.

**Architecture:** A new encrypted `events.rsvp_knock` column stores canonical question config (Argon2id-hashed answers, choice correct ids). `src/rsvp/knock.py` owns validation, normalization, hashing, config building, question shapes, answer verification, and stateless HMAC knock tokens. `RsvpService`/routes gate the public view, `POST /rsvp`, and public flyer/card-cover images on a stored knock while leaving legacy passphrase-only events unchanged until migrated. The SPA adds a knock screen + token in `sessionStorage`, and replaces the passphrase settings UI with a knock builder.

**Tech Stack:** Python 3.11, FastAPI, Pydantic, SQLite, Argon2id (`argon2-cffi`), `cryptography` Fernet, vanilla JS SPA, Playwright e2e.

**Spec:** `docs/superpowers/specs/2026-12-17-rsvp-knock-design.md`

## Global Constraints

- No third-party requests, analytics, cookies, or new PII; knock answers are never persisted or logged.
- Knock answers: short_answer normalized (trim, collapse internal whitespace, casefold); passphrase trimmed only (case-sensitive); hashed with the existing Argon2id params (`time_cost=2, memory_cost=19456, parallelism=1`); `_passphrase_matches`-style helper still accepts legacy HMAC hashes.
- Limits: 1–5 questions; prompt 1–200 chars; short_answer 1–10 accepted answers (1–128 chars each); passphrase exactly 1 answer; choice 2–10 options (labels 1–128 chars), exactly one correct.
- Legacy passphrase-only events (`rsvp_passphrase_hash` set, no stored `rsvp_knock`) keep today's exact behavior (public page, inline passphrase field, public cacheable flyer). Only a stored `rsvp_knock` activates the knock screen/gating.
- Token: `v1.<base64url(payload)>.<hexmac>`, HMAC-SHA256 over `"rsvp-knock-v1|" + "v1." + b64url(payload)` with `key_manager.hmac_secret`; payload `{"e": event_id, "k": knock_id, "x": expiry_epoch}`; TTL 7200 s; `hmac.compare_digest`; no DB row.
- Separate knock limiter: `RsvpRateLimiter(max_requests=10, window_seconds=600)`, keyed on `request.client.host`, 429 detail `"Too many attempts; try again later"` + `Retry-After: 600`.
- Gated flyer/card-cover: require valid knock token (`X-Knock-Token` header or `?knock=`) or any valid key granting the event (`?key=`, organizer or approved access key); 403 detail `"Answer the knock first"`; gated responses `Cache-Control: private, no-store`, no ETag; no-knock responses unchanged (`public, max-age=86400` + ETag).
- View shape: `knock_required` = stored knock configured (true in locked and unlocked responses); `locked` = must knock now. Locked response contains only `status`, `locked`, `knock_required`, `event: {id, title}`, `knock: {questions}` — no description, organizer_name, flyer_asset_id, card_style, passphrase_required, hashes, or correct marks.
- Zero-build vanilla JS; monochrome design system; terse copy, no helper paragraphs; token in `sessionStorage` (tab-scoped) with in-memory fallback; keys never in URLs except existing `?key=` GET pattern.
- Verification gate after every task: `uv run pytest -q`, `uv run ruff check src tests`, `node --check web/app.js` (and full e2e before completion).

## Review Focus

- Short-answer normalization variants (`"  Friday   night "`, `"FRIDAY NIGHT"`, Unicode casefold) must pass; passphrase stays case-sensitive; whitespace-only answers fail.
- Editing a saved short-answer question's prompt with answers left blank must preserve stored hashes (and change `knock_id`, invalidating old tokens); an unchanged knock saved with auto-approve must keep `knock_id` and live tokens.
- A stale/expired/tampered token stored in `sessionStorage` on page load must clear the token and show the knock screen (no crash, no leaked details).
- Gated flyer/card-cover must not be cacheable (`private, no-store`, no ETag) and must accept an approved access key / organizer key; a pending (ungranted) key must get 403.
- Clearing or editing the knock must restore the public page/flyer (cacheable again) or invalidate old tokens respectively; empty answers / unknown question ids must return the generic 400, never 500.

---

### Task 1: Database `rsvp_knock` column

**Files:**
- Modify: `src/db/database_handler.py`
- Test: `tests/test_database_handler.py`

**Interfaces:**
- Consumes: existing `DatabaseHandler._encrypt`, `_decrypt`, `_ensure_column`, `get_event`.
- Produces: `events.rsvp_knock TEXT`; `DatabaseHandler.set_rsvp_knock(event_id: str, config: dict | None) -> None`; `get_event(...)["rsvp_knock"] -> dict | None`.

- [ ] **Step 1: Write failing tests** in `tests/test_database_handler.py`:
  - `test_legacy_events_table_gains_rsvp_knock_column`: build a legacy `events` table without the column (follow existing legacy-migration tests), open `DatabaseHandler`, assert `rsvp_knock` is in `PRAGMA table_info(events)`.
  - `test_rsvp_knock_roundtrips_encrypted`: `db.set_rsvp_knock(event_id, {"version": 1, "knock_id": "k_x", "questions": [{"id": "q_x", "type": "passphrase", "prompt": "Word", "answer": "$argon2id$secret"}]})`; raw `SELECT rsvp_knock` contains neither `"Word"` nor `"argon2"`; `db.get_event(event_id)["rsvp_knock"] == config`; `db.set_rsvp_knock(event_id, None)` → `None`.
  - `test_malformed_rsvp_knock_fails_safe_to_none`: raw-update column to `"not json"` → `get_event(...)["rsvp_knock"] is None`.
- [ ] **Step 2: Run** `uv run pytest tests/test_database_handler.py -q -k rsvp_knock`; new tests fail.
- [ ] **Step 3: Implement** in `src/db/database_handler.py`:
  - Add `rsvp_knock TEXT` at the end of the `events` CREATE TABLE and `_ensure_column("events", "rsvp_knock", "TEXT")`.
  - Add `_EVENT_KNOCK_MIN_COLS = 23`; in `get_event`, decrypt `result[23]` if present (Fernet failure → `DecryptionError` like `location_data`; JSON parse failure → log warning + `None`), return `"rsvp_knock": parsed`.
  - Add `set_rsvp_knock(event_id, config)`: `None` → `UPDATE events SET rsvp_knock = NULL`; dict → `self._encrypt(json.dumps(config, separators=(",", ":")))`.
- [ ] **Step 4: Run** the file; all pass.
- [ ] **Step 5: Commit** `feat(db): add encrypted rsvp_knock column`.

---

### Task 2: Knock module (`src/rsvp/knock.py`)

**Files:**
- Create: `src/rsvp/knock.py`
- Test: `tests/test_rsvp_knock.py`

**Interfaces:**
- Consumes: `KeyManager.hash_key`, `KeyManager.hmac_secret`, `argon2.PasswordHasher`.
- Produces:
  - Constants: `MAX_KNOCK_QUESTIONS = 5`, `MAX_PROMPT_LENGTH = 200`, `MAX_ACCEPTED_ANSWERS = 10`, `MAX_ANSWER_LENGTH = 128`, `MAX_CHOICE_OPTIONS = 10`, `MIN_CHOICE_OPTIONS = 2`, `KNOCK_TOKEN_TTL_SECONDS = 7200`, `KNOCK_TYPE_SHORT_ANSWER = "short_answer"`, `KNOCK_TYPE_PASSPHRASE = "passphrase"`, `KNOCK_TYPE_CHOICE = "choice"`.
  - `class KnockValidationError(ValueError)`.
  - `hash_secret(value: str) -> str`; `secret_matches(key_manager: KeyManager, given: str, stored_hash: str) -> bool` (Argon2 verify, legacy `hmac.compare_digest(key_manager.hash_key(given), stored_hash)`).
  - `normalize_short_answer(value: str) -> str` = `" ".join(value.split()).casefold()`; `normalize_passphrase(value: str) -> str` = `value.strip()`.
  - `stored_knock(event: dict) -> dict | None` (returns `event.get("rsvp_knock")` if dict with non-empty `questions`, else `None`).
  - `builder_knock(event: dict) -> dict | None` (stored knock, else if `rsvp_passphrase_hash` set synthesize `{"version": 1, "knock_id": "legacy-" + sha256(hash)[:16], "questions": [{"id": "passphrase", "type": "passphrase", "prompt": "Passphrase", "answer": hash}]}`, else `None`).
  - `build_knock_config(questions: list[dict], *, existing: dict | None, legacy_passphrase_hash: str | None, key_manager: KeyManager) -> dict | None` (raises `KnockValidationError`; `[]` → `None`).
  - `public_questions(config: dict) -> list[dict]`: short_answer/passphrase `{id, type, prompt}`; choice adds `options: [{id, label}]` (no correct/answers/hashes).
  - `organizer_questions(config: dict) -> list[dict]`: short_answer `{id, type, prompt, has_answer: True, answer_count: N}`; passphrase `{id, type, prompt, has_answer: True}`; choice `{id, type, prompt, options, correct}`.
  - `verify_answers(config: dict, answers: dict[str, str], key_manager: KeyManager) -> bool`.
  - `issue_knock_token(event_id: str, knock_id: str, *, secret: bytes, now: datetime) -> tuple[str, str]` (token, ISO expires_at); `verify_knock_token(token: str | None, event_id: str, knock_id: str, *, secret: bytes, now: datetime) -> bool`.

- [ ] **Step 1: Write failing tests** in `tests/test_rsvp_knock.py` (local `db`/`key_manager` fixtures copied from `tests/test_rsvp.py`):
  - `test_short_answer_normalization` (`"  Friday   night "` / `"FRIDAY NIGHT"` / `"Straße"` → `"strasse"`).
  - `test_passphrase_is_case_sensitive_and_trimmed`.
  - `test_build_config_validates_limits` (0 questions → `None`; 6 → error; empty prompt → error; short_answer no answers / 11 answers / empty answer → error; duplicate normalized answers → error; choice 1 option / 11 options / duplicate labels / missing or unknown `correct` → error; passphrase 2 answers → error).
  - `test_build_config_hashes_answers_and_generates_ids`: short_answer + choice config; stored answers start with `$argon2`, differ from plaintext; ids match `q_[0-9a-f]{32}` / `o_[0-9a-f]{32}`; `knock_id` matches `k_[0-9a-f]{32}`.
  - `test_build_config_preserves_hashes_and_knock_id`: rebuild with same questions but omitted answers for existing short_answer id → same hashes, same `knock_id`; prompt edited with answers omitted → same hashes, different `knock_id`; provided new `answers` → new hash; client-supplied well-formed option id preserved and referenced by `correct`.
  - `test_build_config_migrates_legacy_passphrase`: existing `None`, legacy hash `"$argon2id$legacy"`, incoming `{id: "passphrase", type: "passphrase", prompt: "Passphrase"}` → config answer equals legacy hash, no rehash.
  - `test_verify_answers_generic_and_fail_fast`: correct short_answer + choice → True; wrong choice → False; wrong short_answer → False; missing/unknown id → False; non-string value → False.
  - `test_token_roundtrip_expiry_tamper_and_scope`: issue at fixed `now`; verify same event/knock_id → True; wrong event or knock_id → False; tampered signature/payload → False; advance now by 7201 s → False; token starts with `v1.`.
  - `test_public_and_organizer_shapes_never_expose_answers_or_hashes`.
- [ ] **Step 2: Run** `uv run pytest tests/test_rsvp_knock.py -q`; fails (module missing).
- [ ] **Step 3: Implement `src/rsvp/knock.py`** per Interfaces. Details:
  - `build_knock_config`: preserve an incoming id only if it equals an existing question id (including legacy `"passphrase"`) or matches `^q_[0-9a-f]{32}$`, and is unique; otherwise generate `q_<secrets.token_hex(16)>`. Choice option ids preserved if they match existing option ids for that question or `^o_[0-9a-f]{32}$`, unique; else generate. Legacy hash copied only when `id == "passphrase"`, `type == "passphrase"`, no new `answers`, and `legacy_passphrase_hash` set.
  - Hash short_answer normalized answers; hash passphrase normalized answer; store canonical `answers` list (short_answer) / `answer` string (passphrase). Existing same-type question with `answers` omitted/`None` reuses stored hashes (`answers` / `answer`).
  - `verify_answers`: iterate questions in order; return `False` on first failure; short_answer uses `any(secret_matches(km, normalized, h) for h in q["answers"])`; passphrase `secret_matches(km, normalized, q["answer"])`; choice `answers.get(q["id"]) == q["correct"]`.
  - Token: base64url without padding; payload JSON with `separators=(",", ":")`; expires_at = `datetime.fromtimestamp(x, UTC).isoformat()`.
- [ ] **Step 4: Run** the file; all pass.
- [ ] **Step 5: Commit** `feat(rsvp): add knock config, hashing and token module`.

---

### Task 3: Service integration (`src/rsvp/service.py`)

**Files:**
- Modify: `src/rsvp/service.py`
- Test: `tests/test_rsvp.py`

**Interfaces:**
- Consumes: Task 1 DB setter, Task 2 knock module functions; existing `RsvpRateLimiter`, `_verify_event`, `_verify_organizer`, `_public_card_style`.
- Produces:
  - `RsvpService.__init__(..., knock_rate_limiter: RsvpRateLimiter | None = None)` → `self.knock_rate_limiter = knock_rate_limiter or RsvpRateLimiter(max_requests=10, window_seconds=600)`.
  - `verify_knock(event_id: str, answers: dict[str, str]) -> dict` → `{"knock_token": str, "expires_at": str}`; raises `RsvpValidationError("This event has no knock")` / `RsvpValidationError("That's not the knock.")` / `RsvpNotFoundError` / `RsvpGoneError`.
  - `get_public_view(event_id: str, knock_token: str | None = None) -> dict`; `get_public_view_by_slug(slug: str, knock_token: str | None = None) -> dict`.
  - `submit_rsvp(..., knock_token: str | None = None)`.
  - `update_rsvp_settings(..., knock: list[dict] | None = None)`; `get_rsvp_settings(...)` now includes `knock_required: bool` and `knock: {"questions": [...]}`.
  - `authorize_public_asset(event_id: str, *, knock_token: str | None = None, key: str | None = None) -> tuple[dict, bool]` (event, gated); raises `RsvpValidationError("Answer the knock first")` / `RsvpNotFoundError` / `RsvpGoneError`.
  - `key_grants_event(key: str | None, event_id: str) -> bool`.
  - Move `_rsvp_argon2`/`_hash_rsvp_passphrase`/`_passphrase_matches` to import `hash_secret`/`secret_matches` from `knock.py`; keep legacy passphrase behavior identical.

- [ ] **Step 1: Write failing tests** in `tests/test_rsvp.py` (reuse fixtures; update exact-shape assertions noted below):
  - Update `TestSettings.test_defaults_are_off` expected dict to include `"knock_required": False, "knock": {"questions": []}`; update `TestRoutes.test_settings_roundtrip_over_http` expected POST response `{event_id, passphrase_required, auto_approve, knock_required, knock}` and GET response to include the new keys.
  - `TestKnockSettings`:
    - `test_knock_roundtrip_and_organizer_shape`: save `[short_answer("Who invited you?", ["mira","jo"]), choice("Which night?", options with well-formed `o_<32 hex>` ids and matching `correct`, labels "Friday"/"Sunday")]`; `knock_required` True, `passphrase_required` False; organizer shape has `has_answer`/`answer_count`/`correct`, no plaintext answers or `$argon2`; raw DB `rsvp_knock` encrypted; `get_event(...)["rsvp_knock"]` canonical.
    - `test_legacy_passphrase_behavior_unchanged`: set legacy passphrase via `update_rsvp_settings(passphrase="pw")`; view is full, `locked` False, `knock_required` False, `passphrase_required` True; settings shows `knock.questions == [{id:"passphrase", type:"passphrase", prompt:"Passphrase", has_answer:True}]` and `knock_required` False; submit without passphrase → `"passphrase"` error; with passphrase → 201.
    - `test_migrate_legacy_passphrase_into_knock`: save `knock=[{id:"passphrase", type:"passphrase", prompt:"Passphrase"}]` on legacy event → `rsvp_passphrase_hash` cleared, stored config answer equals old hash, view now locked; knock with old passphrase yields token; submit with token works.
    - `test_knock_edit_preserves_answers_and_invalidates_tokens`: save short_answer; capture `knock_id` and token; save same question with new prompt and omitted answers → stored hashes equal, `knock_id` changed, old token invalid; save auto_approve via legacy call (`knock` omitted) → `rsvp_knock` untouched.
    - `test_clear_knock_restores_public_view`: save knock then `knock=[]` → `knock_required` False, `locked` False, full view, `rsvp_knock` None.
  - `TestKnockViewAndSubmit`:
    - `test_locked_view_hides_details`: event with description, organizer_name, flyer, card style, knock configured; view without token has `locked: True`, `knock_required: True`, `event == {"id", "title"}`, `knock.questions` public shape, and none of `description`/`organizer_name`/`flyer_asset_id`/`card_style`/`passphrase_required`/`correct`/hash strings; with valid token (arg or by_slug) → `locked: False`, `knock_required: True`, full event summary, `passphrase_required: False`.
    - `test_verify_knock_returns_token_and_generic_failure`: wrong answer/missing answer/unknown id → `RsvpValidationError` with exact message `"That's not the knock."`; correct answers → token/expires_at; unknown event → NotFound; wiped → Gone; event without knock → `"This event has no knock"`.
    - `test_submit_requires_knock_token`: stored knock configured → submit without token raises `"Answer the knock first"`, with valid token creates pending RSVP; legacy `passphrase` field ignored; token from another event/config rejected; legacy event (no stored knock) still accepts passphrase.
    - `test_authorize_public_asset_credentials`: gated event: no cred → ValidationError; valid token → `(event, True)`; organizer key → ok; approved access key → ok; pending access key → error; no-knock event → `(event, False)`; wiped → Gone.
    - `test_wipe_removes_knock_config`: wipe event; `get_event` None; view ended.
- [ ] **Step 2: Run** `uv run pytest tests/test_rsvp.py -q`; new tests fail.
- [ ] **Step 3: Implement** in `src/rsvp/service.py`:
  - Constructor kwarg + limiter.
  - `verify_knock`: `_verify_event`, `stored_knock`, `verify_answers` (convert `KnockValidationError` if any), issue token with `self._clock()` and `self.key_manager.hmac_secret`.
  - `get_public_view`: shapes exactly per Global Constraints; legacy branch keeps current fields + `locked: False, knock_required: False`; stored branch with valid token returns full summary + `locked: False, knock_required: True, passphrase_required: False`; invalid/absent token returns locked shape. `get_public_view_by_slug` forwards `knock_token`.
  - `submit_rsvp`: if `stored_knock(event)` is not None → validate token via `verify_knock_token` (else raise `RsvpValidationError("Answer the knock first")`), skip `_check_passphrase`; else current `_check_passphrase` path.
  - `get_rsvp_settings`: add `knock_required`, `knock: {"questions": organizer_questions(builder_knock(event))}` (empty list when none).
  - `update_rsvp_settings`: keep auto_approve validation; if `knock is not None`: `build_knock_config(..., existing=stored_knock(event), legacy_passphrase_hash=event.get("rsvp_passphrase_hash"), key_manager=self.key_manager)` converting `KnockValidationError` → `RsvpValidationError`; `db.set_rsvp_settings(event_id, None, dial)` then `db.set_rsvp_knock(event_id, config)`; return `{event_id, passphrase_required: False, auto_approve: dial, knock_required: config is not None, knock: {"questions": organizer_questions(config) if config else []}}`. If `knock is None`: current legacy behavior; response adds `knock_required` (stored knock present) and `knock` builder shape.
  - `authorize_public_asset` / `key_grants_event`: as in Interfaces; `key_grants_event` validates key (`InvalidKeyFormatError` → False), status must be `"valid"`, checks `db.get_content_ids_for_key(hash)` contains `event_id`. `authorize_public_asset` uses `verify_knock_token` with stored knock's `knock_id`, or `key_grants_event(key, event_id)`.
- [ ] **Step 4: Run** `uv run pytest tests/test_rsvp.py -q`; all pass.
- [ ] **Step 5: Commit** `feat(rsvp): gate views, submission and assets on the knock`.

---

### Task 4: HTTP routes (`src/rsvp/routes.py`)

**Files:**
- Modify: `src/rsvp/routes.py`
- Test: `tests/test_rsvp.py`

**Interfaces:**
- Consumes: Task 3 service methods; `RsvpRateLimiter`.
- Produces:
  - `KnockOptionInput(id: str | None = None, label: str = "")`, `KnockQuestionInput(id, type, prompt, answers: list[str] | None, options: list[KnockOptionInput] | None, correct: str | None)`, `KnockRequest(answers: dict[str, str])`.
  - `RsvpSubmissionRequest.knock_token: str | None = Field(default=None, max_length=1024)`.
  - `RsvpSettingsRequest.knock: list[KnockQuestionInput] | None = None`.
  - `POST /api/events/{event_id}/rsvp/knock` → 200 `{knock_token, expires_at}`.
  - View/flyer/card-cover accept optional token header `X-Knock-Token` or query `?knock=`; flyer/card-cover also `?key=`.

- [ ] **Step 1: Write failing tests** in `tests/test_rsvp.py`:
  - Update `TestAppWiring._EXPECTED_PATHS` add `"/api/events/{event_id}/rsvp/knock"`.
  - `test_knock_route_returns_token_and_generic_failure`: configure knock over HTTP settings; wrong/missing/unknown answer → 400 `{"detail": "That's not the knock."}`; correct → 200 with `knock_token` and `expires_at`.
  - `test_knock_route_rate_limited`: 10 posts allowed, 11th → 429, `retry-after: "600"`, detail `"Too many attempts; try again later"`.
  - `test_knock_route_404_410_and_no_knock`: unknown → 404; wiped → 410; live event without knock → 400.
  - `test_view_locked_and_unlocked_over_http`: locked JSON matches locked shape and omits hidden keys; header token and `?knock=` query both return unlocked view; cache-control `no-store` unchanged.
  - `test_gated_flyer_and_card_cover_require_credentials`: with stored knock: no cred → 403 `"Answer the knock first"`; token → 200 `cache-control: private, no-store`, no `etag`; organizer `?key=` → 200; approved access key `?key=` → 200; pending access key → 403; no-knock flyer still `public, max-age=86400` + ETag (existing tests).
  - `test_submit_requires_knock_token_over_http`: no token → 400 `"Answer the knock first"`; token → 201 pending.
  - `test_settings_knock_roundtrip_over_http`: POST knock list → 200 with organizer shape, no answers/hashes; GET matches; POST `knock: []` → `knock_required` False; POST bad input (>5, empty prompt, bad choice) → 400.
- [ ] **Step 2: Run** `uv run pytest tests/test_rsvp.py -q -k "knock or app_wiring"`; new tests fail.
- [ ] **Step 3: Implement** in `src/rsvp/routes.py`:
  - Models as above; `RsvpSettingsRequest` passes `knock = [q.model_dump() for q in body.knock] if body.knock is not None else None`.
  - Knock route: limiter check on `request.client.host` first → 429 with `Retry-After: "600"`; call `service.verify_knock`; map ValidationError 400, NotFound 404, Gone 410.
  - View routes: `token = request.headers.get("x-knock-token") or knock`.
  - Flyer route: `event, gated = service.authorize_public_asset(event_id, knock_token=token, key=key)` (map ValidationError→403, NotFound→404 `"Event not found"`, Gone→410 `"This event has ended"`); `asset_id = event.get("flyer_asset_id")` (None → 404 `"No flyer for this event"`); fetch asset via `service.db.get_media_asset(asset_id)` (DecryptionError → 500 `"Flyer could not be decrypted"`, None → 404 `"Flyer not found"`); headers: gated → `Cache-Control: private, no-store` (no ETag), else existing `public, max-age=86400` + ETag; always `nosniff` + inline disposition.
  - Card-cover route: `event, gated = service.authorize_public_asset(...)` first (same error mapping); then existing `service.get_card_cover_asset(event_id)` (map NotFound/Gone/DecryptionError as today); headers gated → `private, no-store` no ETag, else existing.
  - Submit route passes `knock_token=body.knock_token`.
- [ ] **Step 4: Run** `uv run pytest tests/test_rsvp.py -q`; all pass.
- [ ] **Step 5: Commit** `feat(rsvp): add knock endpoint and token-gated public routes`.

---

### Task 5: Web attendee knock flow (`web/app.js`, `web/style.css`)

**Files:**
- Modify: `web/app.js`, `web/style.css`
- Test: `tests/e2e/test_rsvp_knock.py` (added in Task 7) + manual `node --check web/app.js`

**Interfaces:**
- Consumes: Task 4 HTTP shapes; existing `renderRsvp`, `bindRsvpForm`, `showRsvpResult`, `coverFromCardStyle`, `openCardCoverModal`, `api`, `btnBusy`, `note`, `emptyState`.
- Produces: `api(path, options)` honors `options.headers`; `readKnockToken(segment)`, `storeKnockToken(segment, token)`, `clearKnockToken(segment)` (`sessionStorage` key `gkp_knock_<segment>` + in-memory `Map` fallback); `renderKnockScreen(root, segment, eventId, view)`; `bindRsvpForm(eventId, event, passphraseRequired, knockToken)`; `showRsvpResult(eventId, event, result, knockToken)`; helper `withQuery(url, name, value)` appending encoded query param.

- [ ] **Step 1: Implement token storage + `api()` headers** in `web/app.js`; run `node --check web/app.js`.
- [ ] **Step 2: Update `renderRsvp()`**:
  - Read token via `readKnockToken(parseRsvpHash())`; include `{headers: {"X-Knock-Token": token}}` on the view calls.
  - `if (view.locked)`: `clearKnockToken(segment); renderKnockScreen(root, segment, resolvedEventId, view); return;`.
  - Unlocked render: flyer `src` = `/api/events/{id}/rsvp/flyer` + `withQuery(..., "knock", token)` when `view.knock_required`; call `bindRsvpForm(resolvedEventId, event, Boolean(view.passphrase_required), view.knock_required ? token : null)`.
  - Keep legacy passphrase field rendering (`view.passphrase_required`), which is false for stored-knock unlocked views.
- [ ] **Step 3: Implement `renderKnockScreen`**: form `#knock-form` with eyebrow "Knock", `h2.ep-title` title, per-question labeled controls (`input#knock-q-<id>` text/password maxlength 128; choice `<fieldset><legend>prompt</legend>` radios `name=<qid>` value `<option id>`), `#knock-note`, `#knock-btn` text "Knock". Submit builds `answers` map, POSTs `/api/events/{eventId}/rsvp/knock` with `{answers}`; success stores token and calls `await renderRsvp()`; error shows `note(noteEl, err.message, "error")`; busy via `btnBusy`.
- [ ] **Step 4: Thread token into form submit + card art**:
  - `bindRsvpForm`: body adds `knock_token: knockToken || null`.
  - `showRsvpResult`: compute `cover = coverFromCardStyle(result.card_style || event.card_style, eventId)`; if `cover.url && knockToken` append `?knock=`; pass cover to `openCardCoverModal`; existing call sites pass the token from `bindRsvpForm`.
  - `openCardCoverModal` attendee fallback flyer URL: append `?knock=<token>` when `readKnockToken(parseRsvpHash())` exists, else `?key=<card.accessKey>` when present. Organizer previews are handled in Task 6.
- [ ] **Step 5: Add minimal styles** in `web/style.css` reusing existing card/form classes (`.knock-q` spacing, choice fieldset reset) matching monochrome tokens.
- [ ] **Step 6: Verify** `node --check web/app.js`; commit `feat(web): add attendee knock screen and token threading`.

---

### Task 6: Organizer knock builder (`web/app.js`, `web/style.css`)

**Files:**
- Modify: `web/app.js`, `web/style.css`
- Test: `tests/e2e/test_rsvp_knock.py` (Task 7) + `node --check web/app.js`

**Interfaces:**
- Consumes: Task 4 settings GET/POST shapes (`knock: {questions: [...]}` organizer shape); existing `wsRsvps`, `note`, `toast`, `btnBusy`, `esc`, `$$`.
- Produces DOM contract: `#rsvp-knock-list`, `#rsvp-knock-add`, cards `.knock-q[data-qid][data-type][data-has-answer]`, `.knock-type` select, `.knock-prompt`, `.knock-answers` textarea, `.knock-passphrase` input, `.knock-option` rows with `.knock-option-label` + `.knock-correct` radio, `[data-knock-remove]`, `[data-knock-remove-option]`, `[data-knock-add-option]`; `newId(prefix)` using `crypto.getRandomValues` (16 bytes → 32 hex).

- [ ] **Step 1: Replace the passphrase block** in `wsRsvps` Gate settings form with the Knock section (`#rsvp-knock-list` + `#rsvp-knock-add`), keeping `#rsvp-auto`, `#rsvp-settings-note`, `#rsvp-settings-btn`.
- [ ] **Step 2: Implement builder render/collect**:
  - Render from `settings.knock.questions`; add/remove/type-switch handlers; enforce max 5 questions, 2–10 choice options; new choice question starts with 2 blank options each with `newId("o_")`.
  - Save handler: collect payload per question — `id` if present, `type`, trimmed `prompt`; short_answer: non-empty lines from textarea as `answers`, or omit when empty and `data-has-answer="1"`; passphrase: `answers: [value]` when non-empty, or omit when `has_answer`; choice: `options: [{id, label}]`, `correct` = checked radio value. Validate: each question has prompt; new/empty-answer questions need answers; choice needs ≥2 non-empty labels and a selected correct radio (inline error in `#rsvp-settings-note`). POST `/api/events/{eventId}/rsvp/settings` with `{organizer_key, knock: payload, auto_approve: auto}`; on success toast `"RSVP gate updated."`, then `await wsRsvps(main)` to reflect canonical ids/has_answer/correct.
- [ ] **Step 3: Organizer preview URLs**: when `settings.knock_required`, append `?key=<organizer key>` (via `withQuery`) to `flyerUrl`, `coverFromCardStyle(...).url`, and `nextStyle.url` used for previews; `mediaUrl(fId)` path already keyed.
- [ ] **Step 4: Verify** `node --check web/app.js`; commit `feat(web): add organizer knock builder`.

---

### Task 7: E2E tests, docs, full verification

**Files:**
- Create: `tests/e2e/test_rsvp_knock.py`
- Modify: `tests/e2e/test_rsvp_flow.py` (rewrite `test_gate_settings_passphrase_round_trip` for builder), `tests/e2e/pages.py` (optional helpers), `docs/threat_model.md`, `roadmap.md`, `README.md`

**Interfaces:**
- Consumes: all previous tasks.

- [ ] **Step 1: Add e2e helpers/tests** in `tests/e2e/test_rsvp_knock.py`:
  - `test_knock_screen_gates_and_unlocks`: organizer creates event, uploads flyer, RSVP tab adds short_answer ("Who invited you?", answers "mira\njo") and choice ("Which night?", options "Friday"/"Sunday", correct Friday), saves (toast). Fetch share link; attendee opens: `#knock-form` visible, `.ep-title` shows title, no `#rsvp-form`, no `img.event-flyer`, page text lacks description; wrong answers → `#knock-note` contains `"not the knock"`; correct answers → `#rsvp-form` + flyer visible; fill RSVP → `#card-preview` visible; reload → still unlocked (no `#knock-form`); direct `GET /rsvp/flyer` without credentials → 403.
  - `test_organizer_edit_invalidates_and_clear_restores`: organizer builder reload shows prompt and `"Answers set"` hint with empty textarea (assert plaintext answers absent from settings response and DOM); edit prompt/answer via builder and save → attendee reload shows `#knock-form`; clear all questions and save → attendee page shows full form without knock and flyer response is public/cacheable again.
  - `test_stale_token_shows_knock_screen`: seed the tab's `gkp_knock_<segment>` sessionStorage with a tampered/expired token, load the funnel → `#knock-form` is shown and the stored token is cleared (no crash, no description/flyer leak).
  - Update `test_gate_settings_passphrase_round_trip` in `tests/e2e/test_rsvp_flow.py` to use the builder: add question, select `passphrase`, fill `.knock-passphrase` "sesame", save; wrong passphrase on knock screen → error; right → form; submit RSVP; remove question + save → public page restored.
- [ ] **Step 2: Run** `uv run pytest tests/e2e -m e2e -q`; fix failures.
- [ ] **Step 3: Update docs**:
  - `docs/threat_model.md`: add Phase B knock status note covering social-filter-not-auth, hashed answers/encrypted config, public prompts/options/title, legacy events unchanged until migrated, token stateless/HMAC/2 h/event+knock_id scoped/replay accepted, 10/600 s limiter + client-IP caveat, gated images `private, no-store` with token or valid event key, fail-fast verification, no PII, wipe unchanged.
  - `roadmap.md`: add Phase B+++ RSVP Knock entry checked off with verification counts; update Context for Future Sessions.
  - `README.md`: mention the knock in the Web UI / RSVP feature bullets.
- [ ] **Step 4: Run full verification** from repo root and report real output:
  - `uv run pytest -q`
  - `uv run pytest tests/e2e -m e2e -q`
  - `uv run ruff check src tests`
  - `node --check web/app.js`
- [ ] **Step 5: Commit** `feat(rsvp): add organizer knock gates to the RSVP funnel`.
