# Roadmap: gatekeyp

## Project Objectives
- Build a privacy-preserving, federated event-organizing toolkit.
- Implement a secure "Key" system that gates access to event content.
- Prioritize data minimization, local-first architecture, and resistance to surveillance.
- Follow a security-first, test-driven development process.

---

## Phase 0: Foundation & Hardening ✅
*Goal: Fix critical bugs, establish package structure, and document the threat model.*

- [x] Fix import bugs in `key_manager.py` (missing `DatabaseHandler`, `datetime`).
- [x] Fix import bugs in `gateway.py` (missing `KeyManager`, `DatabaseHandler`, `Dict`, `Any`).
- [x] Add package structure (`__init__.py` for `src`, `src/core`, `src/db`, `src/api`, `tests`).
- [x] Expand `.gitignore` (Python, DB, env, IDE, OS artifacts).
- [x] Add `requirements.txt` (cryptography, argon2-cffi, pytest).
- [x] Write `docs/threat_model.md` (adversaries, trust boundaries, mitigations).
- [x] Verify all 6 existing unit tests pass.
- [x] Verify `src.api.gateway` and `src.core.key_manager` import cleanly.
- [x] Fix architectural bug: `KeyManager` now accepts a shared `DatabaseHandler` so Gateway and KeyManager use the same connection.
- [x] Write integration tests for the full request flow (Gateway → KeyManager → DatabaseHandler) — 7 tests covering success, invalid input, missing content, expired keys, and event fallback.
- [x] All 13 tests pass.

## Phase 1: Core Architecture (Security-Hardened) ✅
*Goal: Harden key management, database schema, and API gateway.*

### Key Management
- [x] Replace plain SHA-256 with HMAC-SHA256 (keyed by per-instance secret) for stored key verification.
- [x] Add optional Argon2id support for higher-cost key verification.
- [x] Add key rotation and revocation support.
- [x] Enforce minimum key entropy at generation (128 bits / 16 bytes).
- [x] Add constant-time key comparison (`hmac.compare_digest`).
- [x] Fail-secure: require `GATEKEYP_HMAC_SECRET` env var; refuse to start without it.

### Database
- [x] Add `created_at`, `location_data` columns to schema.
- [x] Add `key_content_links` join table (many-to-many key ↔ content mapping).
- [x] Add encryption-at-rest for sensitive payloads (Fernet/AES-GCM with organizer key).
- [x] Add federation fields (owner identifier prefix) to schema.
- [x] Add key revocation fields (`revoked`, `revoked_at`).
- [x] Fail-secure: require `GATEKEYP_ORGANIZER_KEY` env var; refuse to start without it.
- [x] Add schema migration for backward compatibility with existing databases.

### Gateway
- [x] Add rate limiting (per-IP and per-key) with exponential backoff.
- [x] Harden input validation (type checks, length limits, whitespace rejection).
- [x] Add structured audit logging (no PII, no raw keys).
- [x] Rate limiting resets on successful authentication.

### Tests
- [x] Unit tests for negative/edge cases (invalid, expired, revoked keys; brute-force attempts; unauthorized content access).
- [x] Integration tests for the full request flow.
- [x] Property-based tests (Hypothesis) for key hashing, generation, federation parsing, and encryption roundtrips.
- [x] Security audit tests validating the threat model checklist (encryption at rest, keyed hashing, rate limiting, no PII in logs, no third-party tracking).
- [x] All 77 tests pass.

## Phase 2: Content & Communication Layer ✅
*Goal: Build the interface for organizers and participants.*

### Content Hosting
- [x] Implement `ContentManager` for media assets (flyers, images, documents) with encryption-at-rest.
- [x] MIME-type validation and size limits for media uploads (10 MB max).
- [x] Key-gated access to all content (valid key required for upload/retrieval).
- [x] Media asset CRUD (upload, get, list, delete).

### Secure Communication Boards
- [x] Implement bulletins (communication board posts) with encrypted bodies.
- [x] Implement threaded comments with parent-comment support.
- [x] Key-gated access to bulletins and comments.
- [x] Bulletin CRUD (create, get, list, update, delete).
- [x] Comment posting, listing, and deletion.

### Event Lifecycle Management
- [x] Implement `EventLifecycleManager` for end-to-end event orchestration.
- [x] Event creation with organizer key generation (365-day default lifetime).
- [x] Attendee access key generation (30-day default lifetime), listing, and revocation.
- [x] Content block management (descriptions, schedules, etc.).
- [x] Event decommissioning (revokes organizer key and all access keys).

### FastAPI Server & Web UI
- [x] Implement FastAPI HTTP server with RESTful endpoints for all features.
- [x] Static web UI served from the same process.
- [x] Mobile-first, privacy-preserving frontend (no third-party tracking).
- [x] CORS support for development.
- [x] All 136 tests pass.

## Phase 3: Frontend & UX/UI Design
*Goal: Ensure the platform is intuitive and aesthetically compelling.*
- [x] Refine Security UI to ensure seamless user experience during key entry.
- [x] Enhance web UI with additional event management features.
- [x] Add responsive design polish and accessibility improvements.

Delivered as `web/app.js` — a hash-routed, dependency-free SPA that drives the
repaired `web/index.html` and the Phase-3 editorial design in `web/style.css`:
- Organizer desk: create / open events (one-time organizer-key modal), then a
  four-tab workspace — Content, Bulletin board, Media, Access keys — plus a header
  Decommission action, framed by a organizer-key banner.
- Attendee door: unlock an invite with an access key, then read content, post
  on the bulletin board, leave comments, and view media — no account needed.
- Session keys live only in `sessionStorage` (dropped when the tab closes);
  raw keys are shown exactly once in a modal with copy-to-clipboard.
- Toasts, confirm modals, loading + empty states, light/dark theme toggle
  (respects `prefers-color-scheme`), full keyboard support, reduced motion.

## Phase 3.5: UX & Visual Design Iteration (Are.na-Minimal)
*Goal: Take the SPA from "functional" to a deliberate, handcrafted identity — Are.na-informed minimal & sleek: quiet editorial, monochrome paper & ink (Monochrome Edition, v1 — the warm/vermilion palette is retired), strong serif display type, generous air, hairline borders, one ink accent, texture instead of color, calm motion. This track *tightens* the Phase-3 editorial root rather than rebuilding it.*

- [x] Write `docs/design_system.md` — type pairing/scale/leading, light & dark theme tokens, spacing rhythm, radii/shadows, motion language (durations/easing + `prefers-reduced-motion`), and explicit "no generic generated-look" rules.
- [x] Typography + grid pass on `web/style.css` — tighten scale/measure/leading, impose a real grid on the desk & door surfaces, and tame the current "vibe-coded" looseness.
- [x] Component + state unification — buttons/cards/badges/toasts/modals/empty/loading/error/focus/disabled consistent across both themes.
- [x] Motion & micro-interactions — route/tab transitions, modal & toast entrances, button feedback (keep reduced-motion support).
- [x] Build a small in-house motif/ornament set (stamps, hatches, key-art) reused by the UI and the Phase-3.6 invite cards. — **Done 2026-08-30.** Monochrome texture language (`web/style.css` §17): `--hatch-soft/-fill/-strong` fills, `.voided` composite + `--dot` paper tooth; wired into organizer banner, empty states, decommission modal, state badges, and toasts. Primitive classes (`hatch-*`, `.voided`) are the vocabulary Phase 3.6 invite cards build on. Documented as design-system §12.
- [x] Accessibility + responsive review (WCAG AA in both themes, 44px targets) and a light/dark x mobile/desktop x owner/attendee QA matrix. — **Done 2026-08-30.** Grayscale ramp verified AA/AAA (ink 18.9:1 light / 18.0:1 dark; faint 5.3:1 / 7.0:1; chips ≥ 8:1 worst case); icon-btn raised 38→44px, tabs ≥ 40px; non-color status glyphs (`⚠`/`✓`) added to form notes; full matrix in `docs/qa_matrix.md`.

## Phase 3.6: Steganographic Invite Keys (Key-Distribution UX)
*Goal: Replace the "copy/paste a hex blob" moment with a beautiful, shareable invite artifact that *contains* the key — dropped at the attendee door instead of typed. Server surface unchanged (HMAC + expiry + revocation); keys never leave a client tab.*
*Sequencing: 3.5 founds the design system the invite cards are drawn on; 3.6 follows and may run in parallel with Phase 4 (Map).*

- [x] `web/stego.js` — zero-dependency PNG low-bit codec: manual PNG parse + `CompressionStream`/`DecompressionStream` inflate, LSB/RGB payload with checksum + repetition for robustness (avoids canvas colour-management corruption). — **Done 2026-08-30.** Full codec (`embed`/`extract`/payload/QR helpers) mirrored byte-for-byte in `tests/stego_ref.py`; golden vectors + the JXA (JavaScriptCore) cross-check pin JS↔Python agreement, and caught two real bugs during development (missing IIFE invocation; float64-`SEED` imprecision).
- [x] `web/invite_card.js` — canvas invite-card renderer (event title/date/location + Phase-3.5 ornament + QR fallback); embeds event id + access key. — **Done 2026-08-30.** Portrait 800×1200 paper-and-ink card (keyhole motif, hatch/keyline bands, dotted tooth, serif display type) + stego download.
- [x] Vendor MIT `qrcode-generator` (single-file, ~10 KB) as the "still scannable after social re-encode" fallback printed on the card. — **Done 2026-08-30.** `web/vendor/qrcode-generator.js` + LICENSE.
- [x] Organizer UX — "Download invite card" beside the existing copy-key flow in the Access-keys tab. — **Done 2026-08-30.** "Also make an invite card" in the one-shot key modal + per-row "Card" action (re-enters the raw key — keys are shown once by design and never stored).
- [x] Attendee UX — "drop or paste your invite" zone above the unlock form on the door; decode locally, auto-fill event id + access key (manual entry always works). — **Done 2026-08-30.** Drop / paste image / paste `gkp:` text / choose file; auto-fills the existing form.
- [x] Resilience batch — QR *decode* at the door (photos / re-encodes), honest per-kind rejection, share guidance. — **Done 2026-08-30.** Vendored `jsQR` (Apache-2.0, 256 KB UMD) + LICENSE; `web/door_qr.js` (canvas-capped, capped 1600 px, local decode); `classifyInvite`/`inviteRejectReason` in `stego.js` mirrored in `stego_ref.py` and pinned by the JXA cross-check; the door rejects with the fix ("scan it or share the original PNG") instead of a generic error; card modals say "send as a file, not a photo". +2 tests (166 total).
- [x] Docs — `docs/steganography_invites.md` + threat-model note (PNG-only / no-re-encode warning; opsec value vs. QR; payload = event id + access key; parity with expiry + revocation; no new server surface). — **Done 2026-08-30.**
- [x] Tests — Hypothesis encode<->decode round-trips, decode of a known fixture, E2E via the demo server. — **Done 2026-08-30.** 21 new tests (`tests/test_stego_invites.py`), committed fixture, JXA cross-check; live-server browser E2E is the final pass of this phase.

## Phase 3.7: Custom Card Covers (Client-Side)
*Goal: Let organizers personalize the invite card's top band — preset monochrome patterns by default, or their own image drawn cover-fit. Purely client-side (consistent with the keys-never-leave-tab design); the hidden key and the printed QR are untouched.*

- [x] Cover engine in `web/invite_card.js` — `coverFit` (object-fit:cover crop math), `drawPreset` (hatch / keyline / dots / keyhole motifs), `drawCoverBand`, `renderCover` (picker swatches), async image-cover loading; `render()` gained a `scale` option and draws the cover band (704×240) above the title. — **Done 2026-08-30.** Title/rule/meta shifted down; QR + bottom rail untouched (no tests pin the card geometry, so the shift was safe).
- [x] Cover picker in `web/app.js` — shared `openCardCoverModal` (preset chips with live canvas swatches + "Own image…" upload + live 200×300 card preview), routed from both the one-shot card button and the per-row "Card" action. — **Done 2026-08-30.**
- [x] Tests — `tests/card_ref.py` oracle + `tests/test_invite_card_cover.py` (golden vectors, Hypothesis object-fit:cover properties, JS↔oracle preset-id lock-step); the JXA cross-check now also loads `invite_card.js` and pins `coverFit` vs Python; E2E static needle. — **Done 2026-08-30.**

## Phase B: RSVP Pull-Flow Funnel (Organizer Approval Gate)
*Goal: attendees request a seat instead of pasting a key; the organizer approves, and only then does the attendee receive a pre-minted one-time access key — delivered as a single-show secret. Invite artifacts become opaque and stego-only: the printed QR is removed, because a scannable key is a secrecy downgrade (anything photographable can be harvested en masse without the harvester ever suspecting steganography).*

- [x] Web — attendee RSVP section on the door (`web/app.js`): "Request a seat" form with a `website` honeypot field (a bot fill gets a canned acknowledgement; nothing is stored or minted), passphrase gate when the organizer sets one, pending/approved result states, and the single-show access key revealed once on approval. — **Done 2026-09-13 (web half, commit `ccc0b8c`).**
- [x] Web — organizer workspace RSVP tab (`web/app.js`): copyable share link, gate settings (require passphrase + auto-approve toggle, passphrase re-entry rule), and the request queue with per-row approve/deny. — **Done 2026-09-13 (web half, commit `ccc0b8c`).**
- [x] Web — opaque, stego-only invite cards: `qrPayload`/`parseQrPayload` renamed to `keyLine`/`parseKeyLine` in `web/stego.js` (same `gkp:` text format — the paste-anywhere escape hatch); the printed-QR fallback is removed from the card renderer; mirrored in `tests/stego_ref.py` + the JXA harness. — **Done 2026-09-13.**
- [x] Web — QR removal: `web/door_qr.js`, `web/vendor/jsqr.js`, `web/vendor/qrcode-generator.js` (+ LICENSEs) deleted; `web/vendor/` gone; no QR references remain in `web/`. — **Done 2026-09-13.**
- [x] Tests — JXA harness/oracle follow the rename; the static-serving test pins the removed door assets to 404; suite 290 passing, ruff clean. — **Done 2026-09-13.**
- [x] Server — RSVP routes/service (`src/rsvp/`), gateway wiring, database tables for the request queue and pre-minted approved-but-unclaimed keys: submissions pre-mint an access key stored **only as a keyed HMAC** and returned exactly once; zero content grants until organizer approval (or the auto-approve dial); denial revokes; per-IP submission limiter (5 per 600 s, `Retry-After`), pending-queue cap (500/event), `website` honeypot; `wipe_event` removes RSVP rows and their pre-minted keys in one transaction. — **Done 2026-09-13 (commit `ec1a141`).**
- [x] Threat-model review of server-held pre-minted keys — four flagged questions cleared (at-rest HMAC-only storage; 30-day door-enforced TTL; three-layer request-queue bounding; auto-approve dial bounded + semantics corrected to "up to N currently-approved", now tested). — **Done 2026-09-13.**
- [x] Docs — threat-model note for the pull-flow (server holds pre-minted approved-but-unclaimed keys) written into `docs/threat_model.md` (§ Phase B Status); suite now 293 passing, ruff clean. — **Done 2026-09-13.**
- [x] Live E2E QA — full funnel driven against the running server on :8000 (clean arm64 QA venv at `/tmp/gkpqa`): create event → content block → passphrase gate (wrong passphrase → 400; correct → 201 pending + single-show key returned once) → pending key at the door gets "awaiting approval" with no content → organizer approve → door unlocks the payload → organizer list shows decrypted contact + hash-only keys; auto-approve dial N approves while approved_count < N (cap verified live); 6th per-IP submission → 429 `Retry-After: 600`; honeypot `website` fill → canned ack, no row minted, bypasses the limiter even at a full window; deny → door rejects the key; re-submission after denial → fresh pending row; decommission → wipe counts in the response, public view `{"status":"ended"}`, late submission → 410 Gone, door/list reject revoked keys. QA caught a real gap: the decommission route only revoked keys and never wiped/tombstoned (post-decommission submissions still minted keys; the view stayed "live") — fixed in `a9a6fc0` with a lifecycle-level regression test; suite 294 passing, ruff clean. — **Done 2026-09-14.**

## Phase B+: Organizer-Controlled Invite Cards (2026-11-08)
*Goal: the organizer sets one invite-card style per event in the RSVP funnel tab; every attendee card (RSVP-submitted, single, bulk) uses it. Attendees never get a cover picker. The organizer's own card keeps its picker, defaulting to the event style. The style is editable at any time and applies to cards generated after the save.*

- [x] Data + API — `events.card_style` JSON (none/preset/flyer/image) via additive migration; `get_media_asset_meta`; organizer-gated `POST /api/events/{id}/rsvp/card-style` with the validation matrix (preset id, flyer presence, image ownership/MIME); settings/public-view normalization with safe fallbacks; public `GET /api/events/{id}/rsvp/card-cover` with the flyer's caching/ETag/410 behavior. — **Done 2026-11-08.** Unit tests cover validation, fallbacks, route headers and the wipe cascade.
- [x] Web — RSVP-tab "Invite card" section (None / presets / Flyer / Own image, live 200×300 preview, explicit save); `coverFromCardStyle`; locked attendee/single/bulk card modals with no cover chips; organizer card keeps its picker and preselects the event style. — **Done 2026-11-08.**
- [x] Docs — README, `docs/steganography_invites.md` (§4/§5/§6/§7), `docs/threat_model.md` (public keyless card art), project memory. — **Done 2026-11-08.**
- [x] Verification — 430 unit tests, 65 E2E, `ruff check src tests`, `node --check web/app.js`. — **Done 2026-11-08.**

## Phase B++: Attendee Board Posts + Event-Page Layout (2026-11-09)
*Goal: attendees can start their own board posts, not just comment; the event page's map attribution sits beside the Open map button and the Leave button moves to the bottom.*

- [x] Attendee posts — the attendee event page gained a **New post** form (name, title, content, optional attachment); the backend already allowed any event-access key to create a bulletin. Organizer moderation now lets the organizer key delete any board content in its event, while ordinary access keys remain limited to their direct links. — **Done 2026-11-09.**
- [x] Event-page layout — the Open map button and the OpenFreeMap/OpenMapTiles/OSM attribution share one row; the Leave button moved below the board. — **Done 2026-11-09.**
- [x] Verification — 433 unit tests, 69 E2E, `ruff check src tests`, `ruff format --check`, `node --check web/app.js`. — **Done 2026-11-09.**

## Phase B+++: RSVP Knock — Organizer Insider Questions (2026-12-17)
*Goal: let organizers gate the RSVP funnel with 1–5 insider questions (short answer, passphrase, or single-choice), so the share link opens a minimal knock screen and the event page/form reveal only after a short-lived unlock token.*

- [x] Schema + config — `events.rsvp_knock` (Fernet-encrypted canonical JSON via additive migration; malformed JSON fails safe to no knock); `src/rsvp/knock.py` owns validation, normalization (short answers trim/collapse/casefold; passphrases trim only), Argon2id hashing, legacy hash verification, config building with answer preservation + `knock_id` rotation only on change, public/organizer shapes, fail-fast answer verification, and stateless `v1` HMAC knock tokens (2 h, event + `knock_id` scoped). — **Done 2026-12-17.**
- [x] Service + routes — `RsvpService.verify_knock`, token-gated public view (locked shape = id/title/questions only), `POST /rsvp` token requirement, `authorize_public_asset` (knock token or any valid event key), settings `knock` round-trip with legacy passphrase migration + unchanged legacy-only behavior; `POST /api/events/{id}/rsvp/knock` with separate 10/600 s per-IP limiter; gated flyer/card-cover `private, no-store` + no ETag. — **Done 2026-12-17.**
- [x] Web — attendee knock screen (`#knock-form`) with tab-scoped token in `sessionStorage`, token threaded into flyer/card art/submit; organizer RSVP tab Knock builder (add/remove questions, type switch, accepted answers, choice options + correct, keep-existing-answer semantics, keyed previews). — **Done 2026-12-17.**
- [x] Docs + tests — threat-model Phase B+++ note; unit tests for config/token/service/routes; e2e knock journey (gate, wrong/right answers, unlock, edit invalidation, clear restore, stale token, passphrase builder flow); full gate green. — **Done 2026-12-17.**

## Phase A: Embeddable Pivot — Ephemeral ("Lite") Events ✅
*Goal: First step of the embeddable pivot — let anyone fly a short-lived, no-account event: a public flyer page with Open Graph tags for social sharing, key-gated details behind it, and a self-wipe deadline. Unauthenticated creation funnel with a hard rate limit.*
*Full engineering detail: `docs/project_memory.md` → "Phase A: ephemeral ('lite') events landed" (2026-09-08).*

- [x] Schema — `events` gained `mode` + `expires_at` (additive `_ensure_column` migration so pre-existing DBs upgrade on open; verified against a backup copy before touching `keys.db`); new `event_tombstones` table; `wipe_event()` single-transaction wipe of event + blocks + media + links + now-orphaned keys, leaving an honest tombstone. — **Done 2026-09-08.**
- [x] `src/ephemeral/` — `EphemeralService` (TTL 1–336 h, fail-closed expiry check, injectable clock, `sweep_expired()`, dedicated fixed-window rate limiter) plus routes: `POST /api/lite/events`, `GET /i/{event_id}` OG page, public flyer bytes (`nosniff`), keyed attendee view. Organizer keys get ceil(TTL/24)+1 days so they outlive the event. — **Done 2026-09-08.**
- [x] Server profiles — `create_app(profile=…)`, `GATEKEYP_PROFILE` (full|lite; unknown → ValueError); the lite profile mounts only funnel routes + `/health` + static UI; startup sweep wipes events whose TTL elapsed while the process was down. `make serve-lite` added. — **Done 2026-09-08.**
- [x] Frontend — `#/flyer` creation funnel (title; gated description/when/where; optional public flyer upload; TTL) → one-shot organizer key with copyable share/organizer links; `#/e/{event_id}` attendee page with `?k=` unlock and an honest "Event ended" state. — **Done 2026-09-08.**
- [x] Tests — 36 in `tests/test_ephemeral.py` (schema migration incl. a legacy-DB fixture, wipe semantics incl. shared-key preservation, views/expiry with an injectable clock, HTTP surface incl. OG-page leak checks and 429 on the sixth creation) + `TestEphemeralSecurityAudit` (gated content + flyer encrypted at rest; wipe leaves no plaintext in any table; tombstone records nothing sensitive). Suite: 217 passing. — **Done 2026-09-08.**
- [x] Live QA (browser, lite profile on :8775) — funnel fill + flyer upload → one-shot organizer key panel; OG page shows title + flyer + wipe deadline and **no gated content**; `?k=` attendee unlock renders when/where + flyer; expired OG page → "Event ended" tombstone; keyed attendee page → "Event ended — All data for this event was wiped."; `sweep_expired()` wiped event + media + blocks from the live DB, leaving the tombstone only. — **Done 2026-09-08.**
- [x] De-caption pass (design-system §3.4) — live QA also caught the funnel reintroducing helper prose/captions ("No account, gone by itself", `key holders only` ×3, two-sentence key hints, "This page is temporary…" notices) — the exact pattern the 2026-08-30 de-chrome pass had removed. Stripped back to the stripped baseline: noun-phrase card titles, no paragraphs under titles, single-word `.opt` tags, canonical one-shot-key line only; rule codified in §3.4 so new views can't regress. — **Done 2026-09-08.**
- [x] Simplification + dark-only pass (2026-09-08) — lite expiry anchored to the event time: a timestamp `when` makes the wipe deadline `event time + ttl hours` (past event times → 400; free text keeps creation-anchored expiry; organizer-key lifetime now computed from the real deadline); flyer label "Gone after (hours after the event)" + live computed wipe note; OG page states an absolute wipe moment. Copy trims: browser title is just `gatekeyp`; "An event and a key.", "Attendee door"/"Unlock an invite", the join key-hint sentence, "Lite events"/"Fly a short-lived event" removed; all field placeholders removed (design §3.4); join page is the invite upload alone (manual key card removed, card read unlocks immediately). Organizer handle field removed from the create form (display-only metadata; API contract unchanged). UI is dark-only — light theme + topbar toggle removed, dark tokens promoted to `:root`. — **Done 2026-09-08.**
- [x] Known cosmetic gap (favicon) — resolved in the 2026-09-08 simplification pass: the OG pages now carry an inline data-URI key mark (dark-ground friendly), so no favicon route is needed and `GET /favicon.ico` noise is gone on those pages.
- [ ] Phase A+ (next, proposed — not yet scoped): embeddable surface — `<script>`/iframe widget so the flyer can live anywhere, richer OG/Twitter card tags, embed-ready share links; scope the embed-hosting boundary in `docs/threat_model.md` before building.

## Phase 4: Map & Navigation (Privacy-Preserving)
*Goal: Integrate open-source maps without third-party tracking.*
- [x] Select open-source map tiles (e.g., OpenStreetMap, self-hosted). — **Done 2026-10-22:** OpenFreeMap vector tiles + vendored MapLibre GL JS 6.11.1; tap-to-load map on standard and lite event pages; Nominatim geocoding at creation/toggle; coordinates encrypted at rest; per-event workspace switch; global disable via `GATEKEYP_MAP_STYLE_URL=""`.
- [ ] Implement basic routing/geofencing without third-party tracking. — Directions hand off to a single "Open map" button (OpenStreetMap); no routing or geofencing yet.
- [ ] Link specific Keys to geographic coordinates or routes. — Events now carry encrypted coordinates; key-level routes remain future work.
- [ ] Surveillance recon (organizer-only public-camera datasets) — separate project; camera data must never render on the attendee page.

## Phase 5: Payment & Ticketing System
*Goal: Implement privacy-preserving financial transactions.*
- [ ] Research and integrate privacy-focused payment rails (e.g., Monero).
- [ ] Develop ticketing logic that generates a "ticket" upon successful payment.

## Phase 6: Local Situation Awareness (Public Safety Radio + AI)
*Goal: A privacy-preserving "situation layer" for an event — real-time, event-adjacent awareness for organizers & attendees, derived from public-safety radio and interpreted locally by an open ML pipeline.*

### Research findings (2026-08) — see `docs/research_notes/06_scanner_intel.md` for sources
- **Broadcastify has NO public live-audio API.** The Feed Catalog API (v1.3) is *metadata-only* and licensee-gated ("currently not issuing additional licenses"); the Feed Owner API is feed-providers-only; the Calls Upload API is *push-only* (you upload clips to them). Live streams are not consumable programmatically.
- **Sanctioned bulk audio:** Broadcastify archives via RadioReference **premium** (fee), licensed **CC BY 3.0** ("Audio Provided by Broadcastify") — suited to post-event analysis/training, not real-time.
- **The viable real-time path is self-production:** RTL-SDR/AirSpy + **trunk-recorder** (GPL — the open-source engine that actually supplies Broadcastify & OpenMHz feeds) decodes per-talkgroup audio + JSON metadata locally, surfaced via **Rdio Scanner / Trunk Player** or a small local `src/intel/` service. Fully self-hosted — fits the project's local-first, no-third-party-tracking ethos, with zero API-key/ToS dependency.
- **Fallback feed source:** **OpenMHz** (free JSON-call API, by the same author as trunk-recorder) where a system is already monitored; verify availability at build time.
- **Dominant risk = encryption:** growing P25-AES adoption means many metros' police audio simply does not exist for anyone (Broadcastify, OpenMHz, or self-hosted). Documented example: OpenMHz's origin city (DC) broadcasts Fire/EMS/City on the open system, but DC PD is encrypted. A per-metro pre-flight check is mandatory.
- **Legal/ethical baseline:** receiving unencrypted public-safety radio is lawful federally; some states restrict scanners (in-vehicle use, "in furtherance of a crime"). Never decrypt or circumvent encryption. Broadcastify's own LE ToS restricts feeds to *routine dispatch* channels (no tactical/NCIC/records).

### Phase 6 work
- [x] Write `docs/research_notes/06_scanner_intel.md` (seeded from 2026-08 research; expand and add per-metro pre-flight at build time).
- [ ] **Path A (recommended): self-hosted SDR capture** (near-venue or venue receiver). RTL-SDR/AirSpy + `trunk-recorder` -> per-talkgroup audio clips + JSON call records (talkgroup/site/frequency/source); expose via Rdio Scanner or a minimal local `src/intel/` service.
- [ ] **Path B: OpenMHz API** ingestion where coverage already exists (zero hardware), flagged per-metro availability.
- [ ] **Path C: Broadcastify** — Feed Catalog API (metadata) for audience discovery/monitoring + premium archives (CC-BY) for post-event analysis & model training. Not real-time.
- [ ] AI interpretation pipeline (local-first): per-clip STT (`faster-whisper` / `vosk` local; cloud optional), talkgroup-aware structuring (dispatch = the permissible channel; filter routine traffic), incident-type + location extraction, geofence/alerting tied to Phase-4 map coordinates, LLM "situation brief" for organizers/attendees; **no raw audio retained by default**.
- [ ] Ethics & privacy position: monitoring agencies, not attendees; civilian PII/medical redaction; transparent labeling; opt-in visibility; publish the position in `docs/threat_model.md`.
- [ ] Module boundaries: separate `src/intel/` service + ephemeral/encrypted DB tables; no third-party analytics; consistent with the federated/self-hosted architecture.
- [ ] Open decisions to revisit: target metro(s)? real-time vs post-event only? local vs cloud ML? hardware/cloud budget?

## Cross-Cutting: Federation
*Goal: Support multi-instance key validation without a central registry.*
- [ ] Implement local-first resolution (partially done in `resolve_federation_prefix`).
- [ ] Explore DIDs for organizer identity.
- [ ] Define federated key validation protocol (opt-in, authenticated, minimal data).

---

## Technical Stack Notes
- **Language:** Python 3.11 (use `python3` on this machine).
- **Infrastructure:** Target Co-op Cloud / Self-hosted instances.
- **Maps:** OpenStreetMap (OSM) or similar.
- **Security Focus:** Minimal data retention, no third-party analytics, encryption at rest.

## Context for Future Sessions
*This section is updated as we progress to maintain continuity.*
- Current focus: Phase 3 - Frontend & UX/UI Design is **complete** (full SPA in `web/app.js`; redesign in `web/style.css`; markup repaired in `web/index.html`). Phase 3.5 - UX & Visual Design Iteration is **complete** (Monochrome Edition: B&W palette + motif set §19, a11y + QA matrix). Phase 3.6 - Steganographic Invite Keys is **complete** (codec + card + QR encode/fallback + organizer/attendee UX + door QR decode + honest rejection + share guidance + docs + tests). Phase 3.7 - Custom Card Covers is **complete** (preset monochrome covers + own-image upload drawn cover-fit; client-side only). Phase A - Ephemeral ("Lite") Events (embeddable pivot, first step) is **complete** (`src/ephemeral/`, `#/flyer` funnel, `#/e/{id}` attendee door, self-wipe + tombstones, `GATEKEYP_PROFILE=lite` server profile; live QA on 2026-09-08 passed end-to-end). Phase B - RSVP Pull-Flow Funnel is **complete** (web half `ccc0b8c`; server half `ec1a141`: `src/rsvp/` routes/service, gateway pending gate, pre-minted HMAC-only keys with zero grants until approval, request-queue rate limiting + 500/event pending cap, DB migrations + wipe cascade; threat-model review passed 2026-09-13; live E2E QA passed 2026-09-14 and caught + fixed the decommission wipe/tombstone gap (`a9a6fc0`); suite 294 passing, ruff clean). Phase B+ - Organizer-Controlled Invite Cards is **complete** (per-event `card_style`; presets/flyer/dedicated image; public `rsvp/card-cover` route; attendee cards have no picker; organizer card keeps its picker; 430 unit + 65 E2E passing). Phase B++ - Attendee Board Posts + Event-Page Layout is **complete** (attendee New post form with optional attachment; organizer-key moderation for any board content; Open map + attribution one row; Leave below the board; 433 unit + 69 E2E passing). Phase B+++ - RSVP Knock is **complete** (organizer-configured 1–5 insider questions gate the RSVP page behind a short-lived HMAC unlock token; legacy passphrase events unchanged until migrated; builder in the RSVP tab; unit + E2E passing).
- Next: Terminology rename "master" -> "organizer" landed as a hard cutoff (`9513c1a`): legacy `master_key` field/param/kwarg, `GATEKEYP_MASTER_KEY` env var, and the `MissingMasterKeyError` alias are all removed and now fail loudly; `tests/test_organizer_key_compat.py` pins the rejection (6 tests). Then: Phase A+ embeddable surface (iframe/script widget, richer OG cards — proposed, needs scoping + threat-model boundary) and/or Phase 4 - Map & Navigation. Invite-card art reuses the Phase-3.5 motif primitives (`--hatch-*`, `.voided`) — design-system §12.
- Test suite: 300 tests passing (`uv run pytest` — venv is native arm64;
  `cryptography`'s `_rust.abi3.so` verified arm64 via `file`, so the old
  `arch -x86_64 python -m pytest` workaround is obsolete). Plus `python -m tests.jxa_stego_check` for the JS↔Python codec agreement (now incl. `coverFit` pins + `keyLine`/`parseKeyLine`), and `python -m tests.stego_ref --write-fixture` to regenerate the invite-card fixture.
- Commit D landed (`5c57b4b`) — custom card covers complete and pushed; the local dev server (`src.api.server`) is live on `127.0.0.1:8000` and serves `web/` from disk (web/* edits go live per-request, no restart; `src/*` changes need a restart).
- Environment uses `python3` (not `python`).
- `KeyManager` accepts an optional shared `DatabaseHandler`; `Gateway` passes its own `db` to `KeyManager`.
- `ContentManager` requires shared `DatabaseHandler` and `KeyManager` instances.
- `EventLifecycleManager` requires shared `DatabaseHandler`, `KeyManager`, and `ContentManager` instances.
- FastAPI server (`src/api/server.py`) wires all services together and serves the static web UI.
- **Required environment variables:**
  - `GATEKEYP_ORGANIZER_KEY`: Fernet-compatible organizer key for encryption-at-rest (fail-secure).
  - `GATEKEYP_HMAC_SECRET`: Per-instance secret for HMAC keyed hashing (fail-secure).
- **Test setup:** `pytest.ini` configures `pythonpath = . tests`; `tests/helpers.py` provides shared test constants.
- **Dependencies:** `cryptography`, `argon2-cffi`, `fastapi`, `python-multipart`, `uvicorn`, `pytest`, `hypothesis`.
