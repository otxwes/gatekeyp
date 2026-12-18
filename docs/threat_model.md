# Threat Model: gatekeyp

## 1. Purpose

This document identifies the primary adversaries, trust boundaries, and data flows of gatekeyp. It guides security decisions across all development phases, prioritizing **data minimization**, **local-first architecture**, and **resistance to surveillance** per the project's core tenets.

## 2. Adversaries

| Adversary | Motivation | Capabilities |
| :--- | :--- | :--- |
| **State actors** | Identify attendees, map social networks, suppress organizing | Network surveillance, subpoenas, infrastructure compromise, legal coercion of hosts |
| **Corporations / data brokers** | Data mining, profiling, monetization of user data | Third-party SDKs, analytics, cross-site tracking, ad networks |
| **Malicious attendees** | Access restricted content, deanonymize others, disrupt events | Brute-force keys, social engineering, scraping public data |
| **Compromised instance host** | Data theft, censorship, surveillance | Full access to server, database, logs, network traffic |
| **Passive network observer** | Traffic analysis, metadata collection | Packet capture, DNS monitoring, TLS metadata |

## 3. Trust Boundaries

```
[User Client] --(TLS)--> [Instance Gateway] --(local)--> [Database]
                              |
                              | (federated, optional)
                              v
                        [Peer Instance]
```

- **Boundary A (Client ↔ Gateway):** User provides keys and requests content. Must be TLS-encrypted. No third-party analytics or tracking SDKs allowed.
- **Boundary B (Gateway ↔ Database):** Internal. Database must encrypt sensitive payloads at rest. Keys stored as keyed hashes, never plaintext.
- **Boundary C (Instance ↔ Peer):** Federated key validation. Must be opt-in, minimal data exchange (only key validity + content metadata), and authenticated.

## 4. Data Inventory & Sensitivity

| Data | Sensitivity | Storage Requirement |
| :--- | :--- | :--- |
| Event location coordinates | **High** | Encrypted at rest; only returned with valid key |
| Contact info (organizer/attendee) | **High** | Encrypted at rest; only returned with valid key |
| Communication board posts | **Medium** | Encrypted at rest; key-gated; author names self-declared |
| Event titles/descriptions | **Low-Medium** | Plaintext or encrypted; public/limited |
| Key hashes | **Medium** | Keyed hash (HMAC) or Argon2id; never plaintext |
| IP addresses / access logs | **Medium** | Minimize retention; no PII; aggregate only |
| Map tile requests (when opened) | **Medium** | Tap-to-load; venue area + IP reach OpenFreeMap/Cloudflare; no API key/cookies; per-event/global disable |
| Organizer identity (DID) | **Medium** | Public by design (federation); no real-world linkage |

## 5. Key Threats & Mitigations

### 5.1 Offline brute-force of keys
- **Threat:** Attacker obtains the database and brute-forces low-entropy keys stored as plain SHA-256.
- **Mitigation:** Store keys as **HMAC-SHA256** keyed by a per-instance secret, or **Argon2id** with per-key salt. Enforce minimum key entropy at generation.

### 5.2 Key enumeration / online brute-force
- **Threat:** Attacker guesses keys via the API.
- **Mitigation:** Rate limiting on the gateway (per-IP and per-key), exponential backoff, and audit logging of failed attempts.

### 5.3 Data exfiltration from compromised host
- **Threat:** Host compromise exposes event locations and contact info.
- **Mitigation:** Encryption at rest (Fernet/AES-GCM) with a organizer key stored outside the database (e.g., env var / KMS). Key-gated access enforced at the application layer.

### 5.4 Metadata leakage / traffic analysis
- **Threat:** Passive observer correlates requests to identify event attendees.
- **Mitigation:** Local-first resolution (minimize federated traffic), TLS everywhere, no third-party analytics, minimal logging (no PII), consider Tor/onion service support.

### 5.5 Key revocation / rotation
- **Threat:** A leaked key remains valid indefinitely.
- **Mitigation:** Support key expiration (TTL), revocation lists, and rotation workflows. Expired/revoked keys rejected at validation.

### 5.6 Federated validation abuse
- **Threat:** A malicious peer instance harvests key validity data or content metadata.
- **Mitigation:** Federated validation is opt-in, authenticated (mutual TLS or signed requests), and returns only minimal data (valid/invalid + content type, not payloads).

### 5.7 Directions map and geocoding
- **Data flow:** the free-text event address is geocoded once at creation (or when the organizer enables the map) by Nominatim. The resulting coordinates are stored encrypted at rest in `events.location_geo`. Standard events return them only in the key-gated door response; the public lite page already publishes its when/where by design, so its map fields are public.
- **Threat:** opening the map reveals the attendee IP and the tile coordinates (venue area) to OpenFreeMap and its CDN (Cloudflare). A misconfigured Referer could leak the event URL or a URL-borne key.
- **Mitigation:** the map is tap-to-load — no MapLibre, style, or tile request happens on page load. Every response carries `Referrer-Policy: no-referrer`, the HTML carries the meta tag, and outbound links use `rel="noreferrer"`. The organizer can turn the map off per event (create-time or workspace), and `GATEKEYP_MAP_STYLE_URL=""` disables maps and geocoding globally. MapLibre is vendored, pinned, and hash-recorded; no CDN. OpenFreeMap's policy says no IP logging by default and no cookies; Cloudflare may process requests. Self-hosting OpenFreeMap is the zero-third-party option.
- **Residual risk:** when the map is opened, the provider can observe the venue area and the attendee IP. The lite page's location is already public. No geolocation permission is requested.

### 5.8 Board impersonation and spam
- **Threat:** an attendee with a valid event key posts under a misleading name (for example, pretending to be the organizer) or floods the board with posts.
- **Mitigation:** the board is key-gated — only holders of a valid event-access key can post, and revoked/expired keys stop working. Writes go through the existing per-IP write rate limiter, bodies are length-capped and encrypted at rest, and the organizer key can delete any bulletin or comment in its event (ordinary access keys cannot delete content they do not directly own). Author names are self-declared labels, not authenticated identities.
- **Residual risk:** there is no cryptographic identity on a board post; a determined attendee can choose a misleading display name. The organizer's moderation and the closed, invite-only event boundary are the controls. Do not treat board author names as verified identity.

## 6. Data Minimization Principles

1. **Collect only what's necessary:** No analytics SDKs, no device fingerprinting, no persistent cross-instance identifiers.
2. **Minimize log retention:** Logs contain no PII; aggregate counts only; auto-purge after a short window.
3. **Local-first:** Resolve keys locally whenever possible; federated lookups only when explicitly configured.
4. **Anonymity by default:** Users can interact without accounts where the feature allows; no mandatory social graph.

## 7. Security Checklist (per phase)

### Phase 1 Status
- [x] No third-party tracking/analytics dependencies
- [x] All sensitive payloads encrypted at rest (Fernet/AES-GCM)
- [x] Keys stored as keyed hashes (HMAC-SHA256), never plaintext
- [x] Rate limiting on all key-validation endpoints (per-IP and per-key, exponential backoff)
- [x] Audit logging without PII (structured, no raw keys)
- [x] TLS enforced on all external connections (FastAPI server with HTTPS support)
- [x] Key expiration + revocation supported
- [ ] Federated validation is opt-in and authenticated (deferred to Cross-Cutting: Federation)
- [x] Threat model reviewed and updated each phase

### Phase 2 Status
- [x] Media uploads validated (MIME-type allowlist, 10 MB size limit)
- [x] Media assets, bulletins, and comments encrypted at rest (Fernet/AES-GCM)
- [x] All content access key-gated (valid key required for upload/retrieval)
- [x] Board participation is key-gated, not identity-authenticated: any key with event access can create bulletins and comments, and author names are self-declared. The organizer key may delete any board content in its event (moderation), while ordinary access keys remain limited to their own direct links. Accepted trade-off: the board is a community surface for a closed event; the organizer is the trust anchor and moderator.
- [x] No third-party tracking/analytics in web UI
- [x] Web UI served from same process (no external CDN dependencies)
- [x] Event lifecycle management enforces key expiration and revocation
- [x] Threat model reviewed and updated each phase

### Phase 3.6 Status (Steganographic Invite Keys)
- [x] Invite-card distribution is **PNG-only and stego-only for keys**: LSB stego is destroyed by lossy re-encode — documented in `docs/steganography_invites.md` §6. The Phase-3.6 printed-QR fallback was **removed in Phase B** (a scannable key is a secrecy downgrade — a photographed card yields its credential to anyone, no steganography suspicion required), and the clipboard `gkp:` key line was **removed in the cards-only sweep** for the same reason. There is no re-encode fallback: the door rejects unreadable files with a specific, honest message and a lost card is replaced by re-submitting. **2026-11-04:** the card now carries a printed stamp that encodes ONLY the public join page (`https://cellar.otxwes.nohost.me/#/join`) — never a key, event id, or access material — so scanning it reveals nothing that is not already public; the stego payload remains the only key channel.
- [x] The card embeds only the same bearer credential the attendee would type (`event_id` + `access_key`); expiry, revocation, rate limiting and server-side HMAC verification are unchanged — no new key storage. The organizer-chosen card style is a separate public image/style with no key material (see the Phase B status note).
- [x] Keys remain 128-bit random, shown once, never persisted; the per-row card action re-asks for the raw key rather than retrieving it.
- [x] Decode happens entirely client-side; a non-PNG or keyless image is rejected locally with no server round-trip.
- [x] Detectability is documented as casual-opacity, not cryptographic secrecy: LSB replacement is statistically detectable by a motivated analyst who already suspects steganography; the key itself remains the secret.
- [x] No vendored third-party assets remain (Phase B removed `qrcode-generator` and `jsQR` with the QR path); no third-party tracking/analytics in the web UI. The public-URL stamp uses a baked 29×29 matrix in `web/invite_card.js` — no QR encoder ships to the browser.
- [x] Threat model reviewed and updated each phase

### Phase B Status (RSVP Pull-Flow Funnel — organizer approval gate)
- [x] Web half committed (`ccc0b8c`): attendee RSVP form with a `website` honeypot (a bot fill gets a canned acknowledgement; nothing is stored or minted), passphrase gate when the organizer sets one, pending/approved result states, single-show access key on approval; organizer RSVP tab with share link, gate settings (passphrase + auto-approve) and the approve/deny queue.
- [x] Invite cards are opaque and stego-only **for credentials**: the key-bearing printed QR and the door's QR decode fallback (`web/door_qr.js`, `web/vendor/` — jsQR, qrcode-generator) are removed, and the paste-anywhere text key line is gone with the cards-only sweep. **QR/text = secrecy downgrade for keys**: a scannable or copyable key can be harvested en masse from photos/screenshots/chats without any suspicion of steganography; the hidden-pixels form at least forces targeted suspicion. The 2026-11-04 public-URL stamp is exempt because it encodes no key material. A damaged card is replaced by re-submitting.
- [x] Server half landed (`ec1a141`): RSVP request queue (`src/rsvp/`), gateway pending gate, database tables for server-held pre-minted approved-but-unclaimed keys. Threat-model review of that storage, 2026-09-13 — all four flagged questions cleared:
- [x] **At-rest exposure: none beyond the existing boundary.** A pre-minted key is stored **only as a keyed HMAC** (`keys.hash_key` via `KeyManager.hash_key`, mirrored in `rsvps.key_hash`) — the same digest-only representation as every other GateKeyP key. The raw key is returned exactly once in the 201 response and never persisted. A stolen DB copy yields digests, not credentials; recovering raw keys would require the server HMAC secret, which is already total compromise (the same secret decrypts the Fernet-encrypted contacts, which are stored encrypted and tested as such).
- [x] **TTL: inherited and door-enforced.** Every pre-minted key carries `expires_at = now + 30 days` (`DEFAULT_ACCESS_KEY_DAYS`, same as organizer-issued access keys), and `validate_key` rejects expired keys at the door independent of RSVP status — a never-decided key self-deadlines in 30 days even if the organizer never looks. The leftover `rsvps` row is inert, bounded bookkeeping, destroyed with the event; no security-critical cleanup job exists.
- [x] **Request queue: bounded three ways.** (1) Per-IP sliding-window limiter on the unauthenticated submission endpoint — 5 per 600 s, then 429 + `Retry-After: 600`; `X-Forwarded-For` is not trusted, so header spoofing cannot rotate buckets. (2) `MAX_PENDING_RSVP_PER_EVENT = 500` — the bound that survives IP rotation, capping attacker-minted key rows per event (denial frees slots; tested). (3) The `website` honeypot — bot fills get a canned acknowledgement and mint nothing. Documented accepted limits: limiter state is in-process (per-worker, resets on restart — same trade-off as the lite funnel limiter), and a shared NAT IP gives many humans one bucket — a funnel-availability annoyance, not a key-growth path.
- [x] **Auto-approve surface: explicit organizer opt-in per event, bounded by `MAX_AUTO_APPROVE = 100000`.** Semantics as implemented and now tested: the dial keeps *up to N currently-approved* (denying one frees the slot for the next submission) — not literally "first N ever"; a denied key is revoked, and any re-approval mints a fresh granted key. Dial-on ≈ open-door mode by definition.
- [x] **Wipe cascade holds.** `wipe_event` deletes RSVP rows **and their pre-minted keys** (captured before rows vanish — pending keys carry no content links) in the same transaction, tombstone intact. Organizer endpoints are organizer-key-gated like the rest of the API; GETs accept `?key=` matching the established API pattern (`list_bulletins`, `get_media`, …).
- [x] **Funnel flyer is public by design (R2b).** A standard event's flyer referenced on the RSVP funnel is served unauthenticated on `GET /api/events/{event_id}/rsvp/flyer` while the event is live. Exposure is consistent with the funnel already publishing title/description publicly: the flyer is the event poster, not gated content. It is ETagged per asset id and cacheable (`public, max-age=86400`, `nosniff`), carries no key material, and ended (tombstoned) events stop serving it (410).
- [x] **Organizer card style is public and keyless.** `events.card_style` stores one of none/preset/flyer/image. The organizer-gated `POST /api/events/{event_id}/rsvp/card-style` sets it; the organizer settings GET and the public RSVP view expose the normalized style so attendee browsers can render the card. A dedicated image is served unauthenticated on `GET /api/events/{event_id}/rsvp/card-cover` while the event is live, with the same caching/ETag/410 behavior as the flyer. It carries no key material, is stored as an ordinary event media asset, and is deleted by the existing wipe cascade; switching away from the image style stops serving the old asset. The card style is a distribution/aesthetic setting only — key validity, approval, expiry and revocation are unchanged.

### Phase B+++ Status (RSVP knock — 2026-12-17)
- [x] **Social filter, not authentication/authorization.** Organizers can add 1–5 knock questions (`short_answer`, `passphrase`, single-choice `choice`) that gate the RSVP funnel. Passing yields a short-lived unlock token only — no content grants; keys, HMAC verification, approval/auto-approve, expiry and revocation remain the access control. Answers travel by word of mouth and tokens replay for up to 2 h (accepted).
- [x] **Secrets at rest.** `events.rsvp_knock` stores Fernet-encrypted canonical JSON; short-answer/passphrase answers are stored as Argon2id hashes (legacy keyed-HMAC passphrase hashes still verify). Settings GET returns `has_answer`/`answer_count`/choice `correct` only — never plaintext answers or hashes; attendee answers are never persisted or logged.
- [x] **Public by design pre-knock.** Prompts, choice options and the event title are served to locked visitors; the organizer UI copy warns not to put secret venue details in prompts/options. Description, organizer name, flyer/card style and the RSVP form are withheld server-side until a valid token; locked view returns only id/title/questions.
- [x] **Legacy events unchanged until migrated.** Passphrase-only events (`rsvp_passphrase_hash`, no stored `rsvp_knock`) keep the full public page + inline passphrase field. Saving the new builder migrates the legacy hash into a `passphrase` knock question and clears the old column.
- [x] **Token.** Stateless `v1.<b64url payload>.<hexmac>` HMAC-SHA256 (instance HMAC secret, domain-separated), 2 h TTL, bound to event id and current `knock_id` (config edits rotate it; unchanged saves keep it). Not a key; no DB row; no PII; invalidated by expiry/edit/wipe.
- [x] **Rate limiting / verification work.** Separate in-process per-IP fixed-window limiter on `POST /rsvp/knock` — 10 per 600 s, 429 + `Retry-After: 600`, same client-IP caveat as the existing RSVP limiter (in-process, resets on restart, shared NAT bucket). Verification fails fast on the first wrong question and short-circuits at the first matching accepted answer (≤10 Argon2 checks per wrong unauthenticated request); generic 400 detail avoids per-question oracles.
- [x] **Gated images.** When a stored knock exists, `rsvp/flyer` and `rsvp/card-cover` require a valid knock token (`X-Knock-Token` or `?knock=`) or any valid key granting the event (`?key=`, organizer or approved access key; pending keys rejected), else 403. Responses are `Cache-Control: private, no-store` with no ETag (no shared/browser cache replay); no-knock events keep `public, max-age=86400` + ETag. No key material in images.
- [x] **Wipe/no new tables.** Knock config lives on the `events` row and is removed by the existing `wipe_event` cascade; no new table or PII.
- [x] Threat model reviewed and updated each phase


### Phase 4 Status (Directions map — 2026-10-22)
- [x] OpenFreeMap vector tiles + vendored MapLibre; the map loads only after the attendee taps "Show map".
- [x] Nominatim geocoding once at creation or map-enable time; coordinates encrypted at rest (`events.location_geo`).
- [x] Per-event workspace switch + global `GATEKEYP_MAP_STYLE_URL` disable; geocoding is skipped when the map is off.
- [x] `Referrer-Policy: no-referrer` on every response and meta tags on both HTML surfaces; no third-party request before tap.
- [ ] Routing/geofencing and key-level routes remain future work.
- [ ] Surveillance recon remains a separate organizer-only project; camera data must never render on the attendee page.
- [x] Threat model reviewed and updated each phase


### Phase 3.9 Status (Mesh key delivery prototype — considered and parked)
- [x] **Decision: the LXMF/Reticulum mesh option for organizer-key delivery was evaluated and documented but is not enabled by default.** A working prototype exists (`src/ephemeral/lxmf_delivery.py`, opt-in via `GATEKEYP_LXMF_ENABLED=1` + the `mesh` extra) that relays an event organizer key to an attendee's LXMF address through the organizer's own instance; `scripts/lxmf_loopback.py` proves the send/decrypt path end to end.
- [x] **Why it was parked rather than shipped:** it re-centralises distribution on the instance's always-on network presence, the operator's node holds ciphertext (and its metadata) indefinitely instead of "browser only, wiped at expiry", and LXMF's retry/job-thread delivery model conflicts with the "key exists for the TTL, then nothing" expiry model.
- [x] **What the prototype guarantees when enabled:** the endpoint only relays keys that were actually displayed for that event (same HMAC check as the attendee unlock, via `get_keyed_view`), the destination must be a 32-hex-character LXMF destination hash, payloads are end-to-end encrypted by Reticulum (relays see ciphertext only), and gatekeyp never logs or persists the key.
- [x] **The browser "show once" flow remains the default** delivery path; mesh delivery is an explicit operator opt-in aimed at closed meshes.
- [x] Threat model reviewed and updated each phase
