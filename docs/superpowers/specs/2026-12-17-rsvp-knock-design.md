# RSVP knock — design

Date: 2026-12-17
Status: proposed (awaiting builder check and user approval)
Scope: organizer-configurable "insider questions" gate on the standard RSVP funnel.

## 1. Intent

The RSVP share link currently opens a public page showing the event title,
description, flyer, and form. The only hard gate is the optional shared
passphrase inside the form, and the optional "message to the organizer" field
gives the approval queue little signal. Organizers want the RSVP to feel like a
secret club and act as a social filter that keeps out people who wouldn't fit
the room.

The knock is a light, playful threshold in front of the RSVP page: the share
link opens a minimal screen with the event title and 1–5 organizer-authored
questions (short answer, passphrase, or single-choice multiple choice). Passing
unlocks the event details and the RSVP form for that browser tab. It is a
**social filter, not security**: answers travel by word of mouth, the token can
be replayed within its short life, and organizer approval (or the auto-approve
dial) still gates the pre-minted access key.

## 2. Goals

- Organizers configure a "knock" in the RSVP tab: 1–5 questions, each
  `short_answer`, `passphrase`, or single-choice `choice`.
- The share link opens a knock screen showing only the event title and the
  questions; description, flyer, card style, organizer name, and the RSVP form
  stay hidden until the knock is passed.
- Passing the knock returns a short-lived, event-scoped, stateless HMAC token.
  The public view and `POST /rsvp` require that token when a knock is
  configured.
- Fold the existing shared passphrase into the same builder as a `passphrase`
  question type. Existing passphrase events keep working.
- Correct answers never reach the browser (only Argon2id hashes are stored);
  question prompts and choice options are public by design.
- No new PII, no new DB tables, no third-party services, no analytics.
- Keep the existing RSVP approval queue, auto-approve dial, honeypot, and rate
  limits unchanged in behavior.

## 3. Non-goals

- Real bot protection or CAPTCHA. The honeypot and rate limits remain the
  anti-spam layer; the knock is a social filter.
- Hiding the event title (title is visible pre-knock, matching the share
  context) or hiding the existence of the RSVP link.
- Free-text application prompts reviewed by the organizer (the existing
  optional "message to the organizer" stays as-is).
- Multi-select choice questions, question randomization, per-question feedback,
  timers, image/audio challenges, or a live preview of the knock screen in the
  organizer desk.
- Accounts, cookies, or tracking of who knocked.

## 4. Constraints

- Privacy-preserving posture: no third-party requests, no PII, no per-attendee
  tracking. Knock answers are verified, never persisted.
- Low-entropy human answers must not be stored with fast HMAC; use the existing
  Argon2id `PasswordHasher` (`time_cost=2, memory_cost=19456, parallelism=1`)
  and the existing `_passphrase_matches` helper (accepts legacy HMAC hashes).
- Zero-build vanilla JS SPA; hash-routed; keys stay in `sessionStorage`; terse
  monochrome design system (design-system §3.4).
- Fail closed on verification, fail safe on malformed stored config (treated as
  no knock, logged, same pattern as `_parse_card_style`). Decryption errors
  raise `DecryptionError` like other encrypted fields.
- Rate limiter state is in-process (same accepted trade-off as the RSVP
  limiter).
- Existing API/tests should keep working where cheap (legacy passphrase
  synthesis and direct passphrase submission for legacy-only events).

## 5. Approaches considered

**A. Inline gate fields on the RSVP form.** Questions as required fields in the
existing form; server checks them in `POST /rsvp`; wrong answer returns a
generic refusal and mints no key. Smallest change, but the page still shows the
flyer, description, and form to anyone with the link — filters submitters, not
lurkers, and a typo burns one of five attempts. Not chosen.

**B. Separate knock screen + unlock token (chosen).** Share link opens a minimal
knock screen (title + questions only). `POST /api/events/{id}/rsvp/knock`
verifies answers and returns a short-lived HMAC token; the public view and
`POST /rsvp` require the token when a knock is configured; description, flyer,
and form reveal after passing. Delivers the actual threshold and hides the room
from link-forwarders. Costs a new endpoint, token, config schema, and builder
UI.

**C. Client-side gate only.** Dropped: answers would sit in page source and
anyone could bypass it; neither a filter nor honest.

## 6. Decided calls

- **1–5 questions**, all must be answered correctly.
- **Types**: `short_answer` (1–10 accepted answers, normalized by trimming,
  collapsing internal whitespace, and casefolding before Argon2id hashing),
  `passphrase` (exactly 1 accepted answer, trimmed only, case-sensitive —
  matches existing passphrase semantics; input rendered as password), and
  `choice` (2–10 options, exactly one correct option).
- **Builder lives in the RSVP tab's Gate settings card**, replacing the
  passphrase checkbox/input. Auto-approve stays in the same form; one save posts
  the whole gate.
- **Knock screen shows the event title only** (no organizer name, description,
  flyer, card style, or form). Passing reveals the existing RSVP page.
- **Token**: HMAC-SHA256 with the instance HMAC secret, 2-hour TTL, bound to
  event id and current knock config id, no DB row, no PII. It is not an access
  key and grants no content.
- **Separate knock limiter**: 10 requests / 600 s per IP (fixed window,
  injectable clock, in-process), 429 + `Retry-After: 600`.
- **Config encrypted at rest** (Fernet via the existing DB `_encrypt`) in a new
  `events.rsvp_knock` column; accepted answers stored as Argon2id hashes inside
  the encrypted JSON. No new table; event wipe removes the row/column.
- **Questions/options are public** pre-knock by design; organizer UI copy warns
  not to put secret venue details in prompts/options.
- **Existing passphrase events keep today's behavior unchanged** until the
  organizer saves the new builder (see §7.2): full public page, inline
  passphrase field, no knock screen. Only a stored `rsvp_knock` activates the
  knock screen and page gating. The settings GET shows a legacy passphrase as
  an editable synthesized `passphrase` question; saving the new builder migrates
  the stored hash into `rsvp_knock` and clears `rsvp_passphrase_hash`.
- **Flyer and card-cover routes are gated** when a stored knock is active: a
  valid knock token (`X-Knock-Token` header or `?knock=` query) **or any valid
  key granting this event** (organizer or approved access key, `?key=` query,
  matching the established GET pattern) is required; otherwise 403. This lets
  organizer previews and approved attendees' card art load without a knock
  token.
- **Gated image responses are not cacheable**: when a stored knock is active,
  flyer/card-cover responses use `Cache-Control: private, no-store` (no ETag),
  regardless of token/key. No-knock events keep `public, max-age=86400` + ETag.
- **Rate limiting uses `request.client.host`** exactly like the existing RSVP
  and lite limiters. Deployed nginx sets `X-Forwarded-For` and uvicorn's default
  proxy-header handling trusts loopback, so the real client IP reaches the app;
  in-process state / restart / shared-NAT caveats are the same as today.

## 7. Design

### 7.1 Stored config (`events.rsvp_knock`)

New nullable TEXT column on `events`, added to `CREATE TABLE`, `_ensure_column`,
and `get_event` (decrypted + parsed, index guard like other columns). Setter
`set_rsvp_knock(event_id, config: dict | None)` encrypts/clears. Canonical
decrypted shape:

```json
{
  "version": 1,
  "knock_id": "k_<32 hex>",
  "questions": [
    {
      "id": "q_<32 hex>",
      "type": "short_answer",
      "prompt": "Who invited you?",
      "answers": ["$argon2id$...", "$argon2id$..."]
    },
    {
      "id": "q_<32 hex>",
      "type": "passphrase",
      "prompt": "Passphrase",
      "answer": "$argon2id$..."
    },
    {
      "id": "q_<32 hex>",
      "type": "choice",
      "prompt": "Which night is the supper?",
      "options": [
        {"id": "o_<32 hex>", "label": "Friday"},
        {"id": "o_<32 hex>", "label": "Sunday"}
      ],
      "correct": "o_<32 hex>"
    }
  ]
}
```

Validation limits: prompt 1–200 chars (trimmed); short-answer accepted answers
1–10 each 1–128 chars, duplicates after normalization rejected; passphrase
answer 1–128 chars; choice options 2–10 labels each 1–128 chars, duplicate
labels rejected, `correct` must be one of the submitted option ids. Question and
option ids are server-generated unless the client supplies a well-formed id
(`q_<32 hex>` / `o_<32 hex>`, or the legacy `passphrase` question id); supplied
ids are preserved when unique, otherwise a fresh id is generated. The builder
generates option ids for new choice options so `correct` can reference them.
For an existing question whose type is unchanged, omitted/`null` `answers` keeps
the stored hashes; a provided non-empty list replaces them; an empty list is a
validation error. New questions (or type-changed questions) require answers.
For choice questions the organizer payload always includes options and the
correct option id (returned to the organizer in settings GET because the
organizer must edit it). `knock_id` is regenerated whenever the canonical
questions list changes (excluding `knock_id`); an unchanged knock saved
alongside an auto-approve edit keeps its `knock_id` so live tokens stay valid.
Empty question list clears the knock.

### 7.2 Legacy passphrase compatibility

Two distinct views of the gate:

- **Stored knock** (`rsvp_knock` column, ≥1 question): activates the knock
  screen, page gating, token requirement on submit, and gated image routes.
- **Builder knock**: the stored knock if present; otherwise, if
  `rsvp_passphrase_hash` is set, a synthesized
  `{version: 1, knock_id: "legacy-" + sha256(stored_hash)[:16],
  questions: [{id: "passphrase", type: "passphrase", prompt: "Passphrase",
  answer: stored_hash}]}`; otherwise none. Used by the organizer settings GET
  and migration only.

Legacy passphrase-only events therefore keep today's exact public behavior
(full view, inline passphrase field, `POST /rsvp` passphrase check) until the
organizer saves a new-style knock. They do **not** get the knock screen or
hidden details automatically.

On organizer settings save with `knock` provided: if an incoming question has
`id == "passphrase"`, `type == "passphrase"`, and no new answer supplied while
`rsvp_passphrase_hash` is set, copy the stored hash into the new config (works
for both Argon2 and legacy HMAC hashes via `_passphrase_matches`); then clear
`rsvp_passphrase_hash` whenever `rsvp_knock` is written (including clear).

Once a stored new-style knock exists, `POST /rsvp` requires a valid knock token
and ignores the legacy `passphrase` field. The legacy `POST /rsvp/settings`
path (`knock` omitted) keeps its current passphrase/auto-approve semantics and
does not touch `rsvp_knock`.

### 7.3 Knock token

Format: `v1.<base64url(payload_json)>.<hex_hmac_sha256>`, where payload is
`{"e": event_id, "k": knock_id, "x": expiry_unix_seconds}` and the MAC covers
`"rsvp-knock-v1|" + "v1." + base64url(payload_json)` using
`key_manager.hmac_secret`. TTL 7200 s using the service's injectable clock.
Verification recomputes the MAC with `hmac.compare_digest` and checks payload
parsing, event id match, `knock_id` match against the current stored knock,
and `x > now`. Any failure is invalid. No DB writes; replay within TTL is
accepted (documented).

### 7.4 HTTP surface

**`POST /api/events/{event_id}/rsvp/knock`** (unauthenticated, knock limiter):
body `{"answers": {question_id: value}}` (strings; choice value is an option
id). Resolve event first: tombstone → 410, missing/non-standard → 404, no
stored knock configured → 400. Verify questions in order and **fail fast** on
the first wrong question; within a short-answer question stop at the first
matching accepted-answer hash. Choice compares option id to `correct`;
short_answer normalizes and checks stored hashes with the existing
Argon2/legacy matcher; passphrase trims and checks its stored hash. Any
wrong/missing/unknown answer → 400 with generic detail
`"That's not the knock."` (never says which question failed). Success → 200
`{"knock_token": "...", "expires_at": "<iso>"}`. Limiter: 10 per 600 s per IP
(`RsvpRateLimiter(max_requests=10, window_seconds=600)`), 429 detail
`"Too many attempts; try again later"` + `Retry-After: 600`. Worst-case
unauthenticated Argon2 work per request is bounded by the first question's
accepted answers (≤10 hashes); no separate work-time cap needed. Header/cookie
not used; answers are not logged.

**`GET /api/events/{event_id}/rsvp/view`** and **`.../by-slug/{slug}/rsvp/view`**:
accept optional token via `X-Knock-Token` header or `?knock=` query. Ended
event → unchanged `{"status":"ended","ended_at":...}`.

- **No stored knock** (including legacy passphrase-only events): current view
  shape plus `locked: false`, `knock_required: false`; `passphrase_required`
  keeps today's meaning.
- **Stored knock, token absent/invalid** → only:

```json
{
  "status": "live",
  "locked": true,
  "knock_required": true,
  "event": {"id": "...", "title": "..."},
  "knock": {
    "questions": [
      {"id": "q_...", "type": "short_answer", "prompt": "Who invited you?"},
      {"id": "q_...", "type": "choice", "prompt": "Which night?", "options": [{"id": "o_...", "label": "Friday"}, ...]}
    ]
  }
}
```

  No description, organizer_name, flyer_asset_id, card_style, correct marks,
  hashes, or answers. No `passphrase_required` field in the locked shape.
- **Stored knock, token valid** → current full view shape plus `locked: false`,
  `knock_required: true`, `passphrase_required: false`.

`knock_required` always means "a stored knock is configured" (true in both
locked and unlocked responses); `locked` means "you must knock right now". The
SPA guard is `if (view.locked) renderKnock()`. Keep `Cache-Control: no-store`.

**`GET /api/events/{event_id}/rsvp/flyer`** and **`.../rsvp/card-cover`**: when a
stored knock exists, require a valid knock token (`X-Knock-Token` or `?knock=`)
or any valid key granting this event (organizer or approved access key,
`?key=`); otherwise 403 `"Answer the knock first"`. Gated responses use
`Cache-Control: private, no-store` (no ETag) regardless of which credential was
used. Ended events still 410; no-knock events keep `public, max-age=86400` +
ETag.

**`POST /api/events/{event_id}/rsvp`**: body adds `knock_token: str | None`
(max 1024). Honeypot check stays first (canned ack, mints nothing). If a stored
knock exists: require a valid token; otherwise 400 `"Answer the knock first"`
(the legacy `passphrase` field is ignored). No stored knock (including legacy
passphrase-only events) → no token needed; legacy `_check_passphrase` behavior
unchanged. Existing 5/600 s limiter unchanged.

**`GET /api/events/{event_id}/rsvp/settings`** (organizer-gated): existing
fields plus `knock_required: bool` (a stored knock is active), and
`knock: {"questions": [...]}` in organizer shape from the **builder knock**
(so a legacy passphrase appears as `{id: "passphrase", type: "passphrase",
prompt: "Passphrase", has_answer: true}` and can be edited/migrated/removed):
`short_answer` → `{id, type, prompt, has_answer: true, answer_count: N}`;
`passphrase` → `{id, type, prompt, has_answer: true}`; `choice` →
`{id, type, prompt, options: [{id, label}], correct: option_id}`. Never returns
plaintext answers or hashes. `passphrase_required` keeps its meaning (a legacy
`rsvp_passphrase_hash` is stored).

**`POST /api/events/{event_id}/rsvp/settings`** (organizer-gated): body adds
optional `knock: list[KnockQuestionInput] | None`. If provided: validate,
build canonical config (reusing stored hashes for existing questions with
omitted answers, migrating the legacy passphrase hash as in §7.2), store
encrypted, clear `rsvp_passphrase_hash`; `[]` clears the knock; legacy
`passphrase` field is ignored when `knock` is provided. If omitted: legacy
passphrase/auto-approve behavior unchanged; `rsvp_knock` untouched.
`auto_approve` semantics unchanged. Response includes the same settings shape
(builder knock).

### 7.5 Web UI (`web/app.js`, `web/style.css`)

**Attendee (`renderRsvp`)**:
- Read the tab's knock token from `sessionStorage` (per-event key, e.g.
  `gkp_knock_<eventId>`); in-memory fallback if storage is unavailable. Call the
  view with the token header. A locked response clears the stored token.
- Locked view (`view.locked`) → knock screen: eyebrow "Knock", `h2` event
  title, a form with one labeled control per question (`text` input for
  short_answer, `password` input for passphrase, `fieldset`/`legend` + radios
  for choice), terse copy, no helper paragraphs, submit button "Knock". On
  success store the token and re-render the unlocked RSVP page; on failure show
  the API's generic error in a live-region note (clear password inputs). 429
  shows its message.
- Unlocked view → existing header/flyer/form; the inline passphrase field is
  removed (legacy passphrase-only events still render it, since their view has
  `passphrase_required: true` and `locked: false`). When `knock_required` is
  true, flyer `src` carries `?knock=<token>`, form submission includes
  `knock_token`, and the result screen's card-cover URL carries
  `?knock=<token>`. Refresh within the tab keeps the unlock until the token
  expires (2 h); after expiry the knock screen returns.
- Card cover art paths: the RSVP result card and any attendee-side flyer fetch
  append `?knock=<token>` when the tab has one; otherwise, if the tab holds an
  access key for the event, append `?key=<access key>`. Organizer-side card
  art/previews use `?key=<organizer key>` when `knock_required` is true.
- Accessibility: real labels, fieldsets/legends, keyboard operable, no timers,
  no images/audio, error `role=status` live region, reduced-motion safe.

**Organizer (`wsRsvps`)**:
- Replace the passphrase checkbox/input in the Gate settings card with a Knock
  builder populated from the settings GET's builder knock (so a legacy
  passphrase event shows a `Passphrase` question with "Passphrase set" and can
  be kept, edited, removed, or migrated on save): question list (max 5) with
  type select (`Short answer` / `Multiple choice` / `Passphrase`), prompt
  input, remove-question control, and "Add question". Per type: short answer
  textarea "Accepted answers (one per line)" with a "leave blank to keep
  current answers" state when `has_answer` and an "Answers set" indicator;
  passphrase password input with the same keep-blank semantics and "Passphrase
  set" indicator; choice option rows with correct-option radio, add/remove
  option (2–10). Auto-approve input and one "Save gate settings" button post
  `{organizer_key, knock, auto_approve}` and refresh from the response (ids,
  `has_answer`, correct option). Inline validation messages for missing
  answers/correct option; terse copy.
- When `knock_required`, organizer flyer/card-cover preview URLs append
  `?key=<organizer_key>` (route allows any valid event key). Knock screen and
  builder styled with existing monochrome tokens/components.

### 7.6 Data / wipe / docs

- DB: add column + migration + get/set; `wipe_event` already deletes the event
  row (including `rsvp_knock`), no new table or cascade step.
- Docs: `docs/threat_model.md` Phase B knock status note (social filter not
  auth; hashed answers, encrypted config; public prompts/options/title; legacy
  passphrase events keep today's public page until migrated; token
  stateless/HMAC/2 h/event+config scoped/replay accepted; separate limiter and
  client-IP caveat; flyer/card-cover gating with token or event-key access and
  `private, no-store` when gated; fail-fast Argon2 verification; no PII; wipe
  unchanged). `roadmap.md` phase entry; README RSVP feature line.

## 8. Threat-model notes

- The knock is not a security boundary: anyone told the answers passes, tokens
  replay for up to 2 h, and no content is granted by a token. Keys, HMAC
  verification, approval/auto-approve, expiry, and revocation remain the access
  control.
- Answer guessing is bounded by the 10/600 s per-IP limiter; generic failure
  detail avoids per-question oracles; verification fails fast on the first wrong
  question and short-circuits within a question, so unauthenticated wrong-answer
  work is bounded (≤10 Argon2 checks).
- Questions/options/title are intentionally public pre-knock; the organizer UI
  warns not to include secret details in prompts/options. Description, flyer,
  card art, organizer name, and form are withheld server-side, not just hidden
  in CSS.
- Gated flyer/card-cover responses are `private, no-store` (no shared/browser
  cache replay); `?key=` access uses the same valid-event-key rule as other GET
  endpoints (organizer or approved access key), so a pending key cannot fetch
  art.
- Tokens are bearer proof of passing the knock only; not logged, no PII, no DB
  row, invalidated by knock edits (new `knock_id`) and expiry.
- Legacy passphrase events are unchanged until the organizer saves the new
  builder, so no existing live event silently changes exposure.
- No new tracking, cookies, or third-party calls.

## 9. Verification

- Unit tests (`tests/test_rsvp_knock.py` plus targeted updates):
  config validation matrix and normalization; hash storage/answer preservation;
  legacy passphrase behavior unchanged (public page, inline field, no knock
  screen) until builder save, then migration + synthesized settings question;
  token format, TTL, tamper, wrong event, `knock_id` invalidation; knock
  endpoint generic errors, fail-fast/short-circuit, rate limit, 404/410/no-knock;
  view gating leak checks (no description, flyer, card style, organizer name,
  hashes, correct marks pre-knock; full view with token; `locked`/`knock_required`
  semantics); flyer/card-cover 403/200 with token, organizer key, approved access
  key (and pending key rejected), plus `private, no-store` when gated and
  unchanged caching when no knock; submit token requirement; settings API
  auth/validation/no-secret-leak; wipe clears config.
- E2E (`tests/e2e/test_rsvp_knock.py` plus updates to RSVP e2e): organizer adds
  short-answer + choice knock, saves, reloads (answers never shown); share link
  shows knock screen without description/flyer; wrong answer generic error;
  right answers reveal form; submit mints card; refresh stays unlocked; editing
  knock re-asks; clearing knock restores public page; flyer not fetchable
  without token/key; existing passphrase e2e flow unchanged.
- Commands per `AGENTS.md`: `uv run pytest -q`,
  `uv run pytest tests/e2e -m e2e -q`, `uv run ruff check src tests`,
  `node --check web/app.js`.

## 10. Left to the builder

- Exact CSS classes/markup structure for the knock screen and builder within
  the existing design system; wording of terse labels/notes beyond the fixed
  API error strings; focus/scroll behavior after unlock.
- Helper/function names and module split (service helpers vs routes); whether
  the knock limiter is a separate `RsvpRateLimiter` instance or a subclass.
- Whether to expose `?knock=` on the view route in addition to the header (both
  specified as accepted; frontend uses header).
- Any additional static/JS tests following existing repo patterns.
