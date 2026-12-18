/* gatekeyp — browser app for the organizer desk and the attendee door.
 *
 * Hash-routed, no framework. Talks to the same JSON API the server exposes.
 * Keys never leave this tab: the organizer key and attendee keys live in
 * sessionStorage (cleared when the tab closes), and the raw key is only ever
 * shown once, in a modal, at generation time.
 */

"use strict";

/* ------------------------------------------------------------------
 * Tiny DOM + formatting helpers
 * ------------------------------------------------------------------ */
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

/** Escape a value for safe insertion into innerHTML. */
function esc(value) {
    return String(value ?? "")
        .replaceAll("&", "&amp;")
        .replaceAll("<", "&lt;")
        .replaceAll(">", "&gt;")
        .replaceAll('"', "&quot;")
        .replaceAll("'", "&#39;");
}

/** Full readable timestamp from an ISO string. */
function fmtDate(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso);
    return d.toLocaleString(undefined, {
        year: "numeric", month: "short", day: "numeric",
        hour: "2-digit", minute: "2-digit",
    });
}

function fmtBytes(n) {
    const v = Number(n || 0);
    if (v < 1024) return `${v} B`;
    if (v < 1024 * 1024) return `${(v / 1024).toFixed(1)} KB`;
    return `${(v / (1024 * 1024)).toFixed(1)} MB`;
}

async function copyText(text) {
    try {
        await navigator.clipboard.writeText(text);
        return true;
    } catch {
        try {
            const ta = document.createElement("textarea");
            ta.value = text;
            ta.setAttribute("readonly", "");
            ta.style.position = "fixed";
            ta.style.opacity = "0";
            document.body.appendChild(ta);
            ta.select();
            document.execCommand("copy");
            ta.remove();
            return true;
        } catch {
            return false;
        }
    }
}

/* ------------------------------------------------------------------
 * Session state
 * ------------------------------------------------------------------ */
// Organizer workspace: { eventId, organizerKey, title }
let org = null;
// Attendee session: { eventId, accessKey, event: { ...event dict } }
let attendee = null;

const SESSION_ORG = "gatekeyp.org";
const SESSION_ATTENDEE = "gatekeyp.attendee";

function saveSession() {
    try {
        if (org) sessionStorage.setItem(SESSION_ORG, JSON.stringify(org));
        else sessionStorage.removeItem(SESSION_ORG);
        if (attendee) sessionStorage.setItem(SESSION_ATTENDEE, JSON.stringify(attendee));
        else sessionStorage.removeItem(SESSION_ATTENDEE);
    } catch {
        /* sessionStorage unavailable — keys live in memory for this tab only */
    }
}

function loadSession() {
    try {
        const o = sessionStorage.getItem(SESSION_ORG);
        const a = sessionStorage.getItem(SESSION_ATTENDEE);
        if (o) org = JSON.parse(o);
        if (a) attendee = JSON.parse(a);
    } catch {
        org = null;
        attendee = null;
    }
}

/* ------------------------------------------------------------------
 * API client
 * ------------------------------------------------------------------ */
async function api(path, options = {}) {
    const req = { method: options.method || "GET", headers: { ...(options.headers || {}) } };
    if (options.body !== undefined) {
        req.headers["Content-Type"] = "application/json";
        req.body = JSON.stringify(options.body);
    }
    let response;
    try {
        response = await fetch(path, req);
    } catch {
        throw new Error("Network error. Is the cellar server running?");
    }
    let data = null;
    try {
        data = await response.json();
    } catch {
        data = null;
    }
    if (!response.ok) {
        const detail = (data && (data.detail || data.message)) || `Request failed (${response.status})`;
        throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }
    return data;
}

/** Build a query string from params, skipping empty values. */
function qs(params) {
    const parts = Object.entries(params)
        .filter(([, v]) => v !== undefined && v !== null && v !== "")
        .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`);
    return parts.length ? `?${parts.join("&")}` : "";
}

/** Append one query parameter to a URL (keeps any existing query string). */
function withQuery(url, name, value) {
    if (!url || !value) return url;
    const sep = url.includes("?") ? "&" : "?";
    return `${url}${sep}${encodeURIComponent(name)}=${encodeURIComponent(value)}`;
}

/** Generate a well-formed server-compatible id (prefix + 32 hex chars). */
function newId(prefix) {
    const bytes = new Uint8Array(16);
    if (window.crypto && window.crypto.getRandomValues) {
        window.crypto.getRandomValues(bytes);
    } else {
        for (let i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256);
    }
    return `${prefix}_${Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("")}`;
}

/* Knock unlock tokens live only in this tab (sessionStorage + memory fallback). */
const KNOCK_TOKEN_PREFIX = "gkp_knock_";
const knockTokenMemory = new Map();

function readKnockToken(segment) {
    if (!segment) return "";
    try {
        const stored = sessionStorage.getItem(KNOCK_TOKEN_PREFIX + segment);
        if (stored) return stored;
    } catch {
        /* sessionStorage unavailable — use memory only */
    }
    return knockTokenMemory.get(segment) || "";
}

function storeKnockToken(segment, token) {
    if (!segment || !token) return;
    knockTokenMemory.set(segment, token);
    try {
        sessionStorage.setItem(KNOCK_TOKEN_PREFIX + segment, token);
    } catch {
        /* memory only */
    }
}

function clearKnockToken(segment) {
    if (!segment) return;
    knockTokenMemory.delete(segment);
    try {
        sessionStorage.removeItem(KNOCK_TOKEN_PREFIX + segment);
    } catch {
        /* memory only */
    }
}

/** Upload one media file to an event and return the asset metadata. */
async function uploadEventMedia(eventId, key, file) {
    const fd = new FormData();
    fd.append("file", file);
    const resp = await fetch(
        `/api/events/${encodeURIComponent(eventId)}/media${qs({ key })}`,
        { method: "POST", body: fd }
    );
    const body = await resp.json().catch(() => ({}));
    if (!resp.ok) {
        throw new Error(body.detail || `Upload failed (${resp.status})`);
    }
    return body;
}

/** A media asset's retrieval URL, keyed for the current session. */
function mediaUrl(assetId) {
    const key = (org && org.organizerKey) || (attendee && attendee.accessKey) || "";
    return `/api/media/${encodeURIComponent(assetId)}${qs({ key })}`;
}

/* ------------------------------------------------------------------
 * Toasts
 * ------------------------------------------------------------------ */
const TOAST_ICONS = { ok: "✓", error: "✕", info: "i" };

function toast(message, type = "info", title = "") {
    const region = $("#toast-region");
    if (!region) return;
    const node = document.createElement("div");
    node.className = `toast toast-${type}`;
    node.innerHTML =
        `<span class="toast-icon" aria-hidden="true">${TOAST_ICONS[type] || "i"}</span>` +
        `<div class="toast-body">${esc(title ? `${title}\n` : "")}${esc(message)}</div>` +
        `<button class="toast-close" type="button" aria-label="Dismiss">×</button>`;
    const dismiss = () => {
        node.classList.add("is-leaving");
        window.setTimeout(() => node.remove(), 200);
    };
    $(".toast-close", node).addEventListener("click", dismiss);
    region.appendChild(node);
    window.setTimeout(dismiss, 5000);
}

/* ------------------------------------------------------------------
 * Modal
 * ------------------------------------------------------------------ */
/** Lock/unlock the page behind a non-dismissable dialog: every top-level
 *  container except the modal root goes inert, so keyboard and pointer users
 *  cannot reach background controls — any of which could otherwise open
 *  another modal, force-closing this one and silently destroying the fresh
 *  key its card is the only copy of. */
function setBackgroundInert(on) {
    for (const el of document.body.children) {
        if (el.id === "modal-root" || el.tagName === "SCRIPT") continue;
        if (on) el.setAttribute("inert", "");
        else el.removeAttribute("inert");
    }
}

function closeModal() {
    const backdrop = $("#modal-root .modal-backdrop");
    if (backdrop) {
        setBackgroundInert(false);
        backdrop.remove();
    }
}

function openModal({ title, body = "", confirmText = "Confirm", cancelText = "Cancel", danger = false, dismissable = true, onConfirm }) {
    closeModal();
    const backdrop = document.createElement("div");
    backdrop.className = "modal-backdrop";
    // A non-dismissable dialog offers no way out except its action buttons:
    // no ×, no footer cancel, no backdrop click (used while a fresh key's card
    // is the only artifact and must be made before the flow continues).
    const showCancel = dismissable && Boolean(cancelText);
    backdrop.innerHTML =
        `<div class="modal" role="dialog" aria-modal="true" aria-labelledby="modal-title">` +
        `<div class="modal-head"><h3 class="modal-title" id="modal-title">${esc(title)}</h3>` +
        (dismissable ? `<button class="modal-close" type="button" aria-label="Close">×</button>` : "") +
        `</div>` +
        `<div class="modal-body">${body}</div>` +
        (showCancel || confirmText
            ? `<div class="modal-actions">` +
              (showCancel ? `<button class="btn btn-ghost" type="button" data-act="cancel">${esc(cancelText)}</button>` : "") +
              (confirmText
                  ? `<button class="btn ${danger ? "btn-danger" : "btn-primary"}" type="button" data-act="confirm">${esc(confirmText)}</button>`
                  : "") +
              `</div>`
            : "") +
        `</div>`;
    $("#modal-root").appendChild(backdrop);
    if (!dismissable) setBackgroundInert(true);

    const close = () => {
        setBackgroundInert(false);
        backdrop.remove();
    };
    if (dismissable) {
        $(".modal-close", backdrop).addEventListener("click", close);
        const cancelBtn = $('[data-act="cancel"]', backdrop);
        if (cancelBtn) cancelBtn.addEventListener("click", close);
        backdrop.addEventListener("click", (event) => {
            if (event.target === backdrop) close();
        });
    }
    const confirmBtn = $('[data-act="confirm"]', backdrop);
    if (confirmBtn) {
        confirmBtn.addEventListener("click", async () => {
            confirmBtn.disabled = true;
            confirmBtn.textContent = "Working…";
            try {
                await onConfirm();
                close();
            } catch (err) {
                if (err && err.silent) {
                    // A user dismissal (e.g. share-sheet swipe-away): not an error.
                    confirmBtn.disabled = false;
                    confirmBtn.textContent = confirmText;
                } else {
                    toast(err.message, "error", "Could not complete");
                    confirmBtn.disabled = false;
                    confirmBtn.textContent = confirmText;
                }
            }
        });
        confirmBtn.focus();
    }
}

/** Modal that turns a freshly generated key into its one artifact, the card.
 *  The raw key text is never displayed or copied — the card's pixels are the
 *  only copy — and the fresh-key dialog is locked (see openCardCoverModal), so
 *  making the card is the only exit. */
/* ------------------------------------------------------------------
 * Small UI hooks + render helpers
 * ------------------------------------------------------------------ */
function btnBusy(btn, busy, busyText) {
    if (!btn) return;
    if (busy) {
        btn.dataset.label = btn.textContent;
        btn.textContent = busyText;
        btn.disabled = true;
    } else {
        btn.textContent = btn.dataset.label || btn.textContent;
        btn.disabled = false;
    }
}

function note(elNode, message, kind) {
    // Monochrome UI: status is reinforced with glyphs, not hue.
    // Error / ok carries a leading mark so meaning survives color-blind
    // viewers, high-contrast overrides, and print.
    const text = message || "";
    if (kind === "error" && text) {
        elNode.textContent = `⚠ ${text}`;
    } else if (kind === "ok" && text) {
        elNode.textContent = `✓ ${text}`;
    } else {
        elNode.textContent = text;
    }
    elNode.classList.remove("is-error", "is-ok");
    if (kind === "error") elNode.classList.add("is-error");
    else if (kind === "ok") elNode.classList.add("is-ok");
}

function getField(form, name) {
    const input = form.elements[name];
    return input ? input.value.trim() : "";
}

function emptyState(title, sub) {
    return `<div class="empty"><div class="empty-title">${esc(title)}</div>` +
        (sub ? `<p class="empty-sub">${esc(sub)}</p>` : "") +
        `</div>`;
}

const CONTENT_TYPE_LABELS = {
    description: "Description",
    schedule: "Schedule",
    location: "Location",
    logistics: "Logistics",
    agenda: "Agenda",
    speakers: "Speakers",
    notes: "Notes",
    faq: "FAQ",
};

function contentTypeLabel(type) {
    return CONTENT_TYPE_LABELS[type] || type || "Note";
}

/* ------------------------------------------------------------------
 * Router
 * ------------------------------------------------------------------ */
function parseHash() {
    const h = (location.hash || "#/").replace(/^#/, "");
    if (h === "" || h === "/") return "home";
    return h.replace(/^\//, "").split("/")[0];
}

function showView(name) {
    $$(".view").forEach((view) => {
        view.hidden = view.id !== `view-${name}`;
    });
    $$(".nav-link").forEach((link) => {
        const target = (link.getAttribute("href") || "").replace(/^#\//, "");
        const active = target === name;
        link.classList.toggle("is-active", active);
        if (active) link.setAttribute("aria-current", "page");
        else link.removeAttribute("aria-current");
    });
}

function route() {
    const name = parseHash();
    showView(name);
    if (name === "home") renderHome();
    else if (name === "organize") renderOrganize();
    else if (name === "join") renderJoin();
    else if (name === "flyer") location.hash = "#/";
    else if (name === "e") {
        // Lite events: the share page (/i/{id}) IS the event page — the key
        // no longer gates anything on it, so the hash route just redirects.
        const { id } = parseLiteHash();
        if (id) {
            location.href = `/i/${encodeURIComponent(id)}`;
        } else {
            const root = $("#lite-views");
            if (root) root.innerHTML = emptyState("No event here", "This page needs an event id in the link.");
        }
    } else if (name === "rsvp") renderRsvp();
}

/* ------------------------------------------------------------------
 * Home
 * ------------------------------------------------------------------ */
function renderHome() {
    const session = $("#home-session");
    if (!session) return;
    if (org || attendee) {
        const isOrg = Boolean(org);
        const title = (org && org.title) ||
            (attendee && attendee.event && attendee.event.title) ||
            "an event";
        session.innerHTML =
            `<p class="session-msg"><strong>${isOrg ? "Organizer" : "Attendee"} session</strong> · ${esc(title)}</p>` +
            `<div class="session-actions">` +
            `<a class="btn btn-ghost" href="#/organize">${isOrg ? "Back to desk" : "Back to event"}</a>` +
            `<button class="btn btn-ghost" type="button" id="session-end">End session</button>` +
            `</div>`;
        session.hidden = false;
        $("#session-end").addEventListener("click", endAllSessions);
    } else {
        session.hidden = true;
        session.innerHTML = "";
    }
}

function endAllSessions() {
    org = null;
    attendee = null;
    saveSession();
    toast("Session ended. Keys were discarded from this tab.", "info", "Signed out");
    location.hash = "#/";
    renderHome();
}

/* ------------------------------------------------------------------
 * Organize entry (create / open)
 * ------------------------------------------------------------------ */
function bindOrganizeEntry() {
    // Paste an organizer card image while the organize entry is showing —
    // organize entry is showing — the card is the only way back in.
    document.addEventListener("paste", async (event) => {
        const view = $("#view-organize");
        const workspace = $("#organize-workspace");
        if (!view || view.hidden || !workspace || !workspace.hidden) return;
        const items = event.clipboardData && event.clipboardData.items;
        if (items) {
            for (const item of items) {
                if (item.type && item.type.startsWith("image/")) {
                    const file = item.getAsFile && item.getAsFile();
                    if (file) {
                        event.preventDefault();
                        const bytes = new Uint8Array(await file.arrayBuffer());
                        if (window.gkpStego.classifyInvite(bytes) !== "png") break; // not ours
                        const payload = await window.gkpStego.extract(bytes);
                        const parsed = payload !== null ? window.gkpStego.parsePayload(payload) : null;
                        if (parsed && parsed.role === "organizer") {
                            try {
                                await openOrganizerWorkspace(parsed.eventId, parsed.accessKey);
                                toast("Workspace restored from your organizer card.", "ok", "Welcome back");
                            } catch (err) {
                                toast(err.message, "error", "Could not read the card");
                            }
                        } else {
                            toast(
                                parsed
                                    ? "That is an attendee invite. Attendee cards belong on the Join tab."
                                    : "No event found in that image.",
                                "error",
                                "Could not read the card"
                            );
                        }
                        return;
                    }
                }
            }
        }
    });

    const createForm = $("#create-event-form");
    bindFilePicker("create-flyer-pick", "create-flyer", "create-flyer-name");
    createForm.addEventListener("submit", async (event) => {
        event.preventDefault();
        const noteEl = $("#create-note");
        const btn = $("#create-btn");
        note(noteEl, "");
        const title = getField(createForm, "title");
        const description = getField(createForm, "description");
        const location_data = getField(createForm, "location_data") || null;
        const organizer_name = getField(createForm, "organizer_name") || "";
        const event_date = getField(createForm, "event_date") || null;
        const event_time = getField(createForm, "event_time") || null;
        const event_timezone = getField(createForm, "event_timezone") || "";
        const show_map = Boolean(createForm.elements.show_map?.checked);
        if (!title || !description) {
            note(noteEl, "A title and description are required.", "error");
            return;
        }
        btnBusy(btn, true, "Creating…");
        try {
            const created = await api("/api/events", {
                method: "POST",
                body: {
                    title,
                    description,
                    organizer_id: "organizer",
                    location_data,
                    organizer_name,
                    show_map,
                    event_date,
                    event_time,
                    event_timezone,
                },
            });
            org = {
                eventId: created.event_id,
                organizerKey: created.organizer_key,
                title: created.title || title,
                slug: created.slug || "",
                meta: {
                    description,
                    locationData: location_data,
                    organizerName: organizer_name,
                    flyerId: null,
                    showMap: created.show_map ?? show_map,
                    eventDate: created.event_date ?? event_date,
                    eventTime: created.event_time ?? event_time,
                    eventTimezone: created.event_timezone ?? event_timezone,
                },
            };
            // Optional flyer: upload it onto the event, then record it as the
            // event's flyer so card covers can reuse it.
            const flyerInput = $("#create-flyer");
            if (flyerInput && flyerInput.files && flyerInput.files.length) {
                const uploaded = await uploadEventMedia(
                    org.eventId,
                    org.organizerKey,
                    flyerInput.files[0]
                );
                const newId = (uploaded && uploaded.id) || null;
                await api(`/api/events/${encodeURIComponent(org.eventId)}/flyer`, {
                    method: "POST",
                    body: { organizer_key: org.organizerKey, asset_id: newId },
                });
                org.meta.flyerId = newId;
            }
            createForm.reset();
            const createFlyerName = $("#create-flyer-name");
            if (createFlyerName) createFlyerName.textContent = "No file";
            saveSession();
            goWorkspace();
            openCardCoverModal({
                ...inviteCardOpts(),
                accessKey: created.organizer_key,
                organizer: true,
                fresh: true,
            });
            toast("Event created. Share access keys, never this organizer key.", "ok", "Ready");
            if (show_map && location_data && created.map_available === false) {
                toast("Map unavailable. The address could not be geocoded.", "info", "Event created");
            }
        } catch (err) {
            note(noteEl, err.message, "error");
            btnBusy(btn, false);
        }
    });

    const openForm = $("#open-event-form");
    if (openForm) openForm.addEventListener("submit", (event) => event.preventDefault());
}

/** Show the workspace container, then sync the URL hash so the router
 *  stays consistent — necessary when entering from another view (e.g.
 *  dropping an organizer card on the Join page). */
function goWorkspace() {
    const entry = $("#organize-entry");
    const workspace = $("#organize-workspace");
    if (entry) entry.hidden = true;
    if (workspace) workspace.hidden = false;
    renderWorkspace();
    if (location.hash !== "#/organize") {
        location.hash = "#/organize";
    }
}

function renderOrganize() {
    const entry = $("#organize-entry");
    const workspace = $("#organize-workspace");
    if (org) {
        if (entry) entry.hidden = true;
        if (workspace) {
            workspace.hidden = false;
            renderWorkspace();
        }
    } else {
        if (workspace) workspace.hidden = true;
        if (entry) entry.hidden = false;
    }
}

/* ------------------------------------------------------------------
 * Workspace shell
 * ------------------------------------------------------------------ */
let wsTab = "board";

const WS_TABS = [
    ["board", "Board"],
    ["details", "Event details"],
    ["keys", "Access keys"],
    ["rsvps", "RSVP funnel"],
];

const WS_LOADERS = {
    board: wsBoard,
    details: wsDetails,
    keys: wsKeys,
    rsvps: wsRsvps,
};

async function fetchEventDetails() {
    return api(`/api/events/${encodeURIComponent(org.eventId)}${qs({ organizer_key: org.organizerKey })}`);
}

function renderWorkspace() {
    const root = $("#organize-views");
    if (!root || !org) return;
    root.innerHTML =
        `<header class="ws-head">` +
        `<div class="ws-titles">` +
        `<h2 class="ws-title">${esc(org.title || "Event workspace")}</h2>` +
        (org.meta && org.meta.description ? `<p class="ws-sub">${esc(org.meta.description)}</p>` : "") +
        (org.meta && org.meta.locationData ? `<p class="ws-loc">${esc(org.meta.locationData)}</p>` : "") +
        (org.meta && org.meta.locationData
            ? `<label class="ws-map-toggle"><input type="checkbox" id="ws-map-toggle"${org.meta.showMap === false ? "" : " checked"} disabled> Map</label>`
            : "") +
        (org.meta && org.meta.flyerId
            ? `<img id="ws-flyer" class="event-flyer" src="${esc(mediaUrl(org.meta.flyerId))}" alt="Event flyer" loading="lazy" referrerpolicy="no-referrer">`
            : "") +
        `<span id="ws-event-id" hidden>${esc(org.eventId)}</span>` +
        `</div>` +
        `<div class="ws-actions">` +
        `<button class="btn btn-ghost" type="button" id="ws-organizer-card">Organizer card</button>` +
        `<button class="btn btn-ghost" type="button" id="ws-preview">Preview</button>` +
        `<button class="btn btn-ghost" type="button" id="ws-end">Close workspace</button>` +
        `<button class="btn btn-danger" type="button" id="ws-decommission">Decommission</button>` +
        `</div>` +
        `</header>` +
        `<nav class="tabs" role="tablist" aria-label="Workspace sections">` +
        WS_TABS.map(([id, label]) =>
            `<button class="tab" type="button" role="tab" data-tab="${id}" aria-selected="${id === wsTab}">${esc(label)}</button>`
        ).join("") +
        `</nav>` +
        `<div class="ws-body">` +
        `<main class="ws-main" role="tabpanel" id="ws-main"></main>` +
        `</div>`;

    const previewBtn = $("#ws-preview");
    if (previewBtn) {
        previewBtn.addEventListener("click", async () => {
            try {
                if (!org || !org.eventId || !org.organizerKey) return;
                const details = await fetchEventDetails();
                const ev = { ...(details.event || {}), content_blocks: details.content_blocks || [] };
                // Preview as an attendee in a new tab: seed the attendee
                // session (a same-origin popup inherits this tab's sessionStorage)
                // using the organizer key, which grants read access.
                sessionStorage.setItem(SESSION_ATTENDEE, JSON.stringify({
                    eventId: org.eventId,
                    accessKey: org.organizerKey,
                    event: ev,
                }));
                window.open("#/join", "_blank");
            } catch (err) {
                toast(err.message, "error", "Could not open preview");
            }
        });
    }

    const orgCardBtn = $("#ws-organizer-card");
    if (orgCardBtn) {
        orgCardBtn.addEventListener("click", async () => {
            if (!org || !org.organizerKey) return;
            let cover = { type: "none" };
            try {
                const settings = await api(
                    `/api/events/${encodeURIComponent(org.eventId)}/rsvp/settings${qs({ key: org.organizerKey })}`
                );
                cover = coverFromCardStyle(settings.card_style || { type: "none" }, org.eventId);
            } catch {
                cover = { type: "none" };
            }
            openCardCoverModal({
                ...inviteCardOpts(),
                accessKey: org.organizerKey,
                organizer: true,
                cover,
            });
        });
    }

    $("#ws-end").addEventListener("click", () => {
        org = null;
        saveSession();
        location.hash = "#/organize";
        renderOrganize();
        toast("Workspace closed. Organizer key discarded from this tab.", "info", "Signed out");
    });
    $$(".tab", root).forEach((tab) => {
        tab.addEventListener("click", () => {
            if (tab.dataset.tab !== wsTab) {
                wsTab = tab.dataset.tab;
                renderWorkspace();
            }
        });
    });
    $("#ws-decommission").addEventListener("click", openDecommissionModal);
    loadWorkspaceMapState();
    loadWsTab();
}

async function loadWorkspaceMapState() {
    const toggle = $("#ws-map-toggle");
    if (!toggle || !org) return;
    try {
        const details = await fetchEventDetails();
        const event = details.event || {};
        if (!event.location_data) return;
        toggle.checked = event.show_map !== false;
        toggle.disabled = false;
        org.meta.showMap = event.show_map !== false;
    } catch {
        toggle.disabled = true;
        return;
    }
    toggle.addEventListener("change", async () => {
        if (!org) return;
        const desired = toggle.checked;
        toggle.disabled = true;
        try {
            const result = await api(`/api/events/${encodeURIComponent(org.eventId)}/map`, {
                method: "POST",
                body: { organizer_key: org.organizerKey, show_map: desired },
            });
            org.meta.showMap = result.show_map;
            if (result.show_map && result.map_available === false) {
                toast("Map unavailable. The address could not be geocoded.", "info", "Map");
            }
        } catch (err) {
            toggle.checked = !desired;
            toast(err.message, "error", "Could not update the map");
        } finally {
            toggle.disabled = false;
        }
    });
}

async function loadWsTab() {
    const main = $("#ws-main");
    if (!main) return;
    main.innerHTML = `<div class="empty"><div class="empty-title">Loading…</div></div>`;
    const loader = WS_LOADERS[wsTab] || wsBoard;
    try {
        await loader(main);
    } catch (err) {
        main.innerHTML = emptyState("Could not load", err.message);
    }
}

/* ------------------------------------------------------------------
 * Workspace: Board tab (single post type: title + content + comments,
 * with an optional media attachment)
 * ------------------------------------------------------------------ */
/** Render a bulletin's optional attached media tile (if media_id matches). */
function bulletinMediaHTML(bulletin, assetsById) {
    const asset = bulletin && bulletin.media_id ? assetsById[bulletin.media_id] : null;
    if (!asset) return "";
    const isImage = (asset.mime_type || "").startsWith("image/");
    const preview = isImage
        ? `<img class="mt-preview" src="${esc(mediaUrl(asset.id))}" alt="${esc(asset.filename)}" loading="lazy" referrerpolicy="no-referrer">`
        : `<div class="mt-fallback" aria-hidden="true">📄</div>`;
    return `<div class="b-media">` +
        `<div class="media-tile" data-asset="${esc(asset.id)}">` +
        preview +
        `<div class="mt-info">` +
        `<span class="mt-name" title="${esc(asset.filename)}">${esc(asset.filename)}</span>` +
        `<span class="mt-size">${fmtBytes(asset.size_bytes)} · ${esc(asset.mime_type)}</span>` +
        `</div>` +
        `</div></div>`;
}

function boardPostHTML(post, assetsById) {
    const time = esc(fmtDate(post.created_at));
    if (post._type === "media") {
        return mediaTile(post);
    }
    if (post._type === "block") { // legacy content block
        const label = esc(contentTypeLabel(post.content_type));
        return `<div class="item board-post">` +
            `<div class="item-head">` +
            `<span class="tag">${label}</span>` +
            `<span class="item-title">${esc(post.content_type || "note")}</span>` +
            `</div>` +
            `<div class="item-body">${esc(post.payload || "")}</div>` +
            `<div class="item-meta">${time}</div>` +
            `</div>`;
    }
    // bulletin (keep card + attached media together so a delete removes both)
    return `<div class="board-entry">` +
        bulletinCardHTML(post, true) +
        bulletinMediaHTML(post, assetsById) +
        `</div>`;
}

/* ------------------------------------------------------------------
 * Workspace: Event details tab (editable fields + per-field visibility)
 * ------------------------------------------------------------------ */
async function wsDetails(main) {
    const details = await fetchEventDetails();
    const event = details.event || {};

    main.innerHTML =
        `<section class="card">` +
        `<h3 class="card-title">Event details</h3>` +
        `<form id="details-form" autocomplete="off">` +
        `<div class="field"><label for="details-title">Title <span class="req">*</span></label>` +
        `<input type="text" id="details-title" name="title" maxlength="256" required autocomplete="off"></div>` +
        `<div class="field"><label for="details-description">Description</label>` +
        `<textarea id="details-description" name="description" rows="4" maxlength="65536"></textarea></div>` +
        `<div class="field field-check"><label for="details-show-description"><input type="checkbox" id="details-show-description" name="description_visible"> Show description</label></div>` +
        `<div class="field"><label for="details-location">Location</label>` +
        `<input type="text" id="details-location" name="location_data" maxlength="1024" autocomplete="off"></div>` +
        `<div class="field field-check"><label for="details-show-location"><input type="checkbox" id="details-show-location" name="location_visible"> Show location</label></div>` +
        `<div class="field"><label for="details-date">Date</label>` +
        `<input type="date" id="details-date" name="event_date"></div>` +
        `<div class="field field-check"><label for="details-show-date"><input type="checkbox" id="details-show-date" name="date_visible"> Show date</label></div>` +
        `<div class="field"><label for="details-time">Time</label>` +
        `<input type="time" id="details-time" name="event_time"></div>` +
        `<div class="field"><label for="details-timezone">Timezone label</label>` +
        `<input type="text" id="details-timezone" name="event_timezone" maxlength="12" autocomplete="off" placeholder="EST"></div>` +
        `<div class="field field-check"><label for="details-show-time"><input type="checkbox" id="details-show-time" name="time_visible"> Show time &amp; timezone</label></div>` +
        `<p id="details-note" class="form-note" role="status" aria-live="polite"></p>` +
        `<button type="submit" class="btn btn-primary" id="details-save">Save</button>` +
        `</form>` +
        `</section>`;

    const set = (id, value) => {
        const el = $(id);
        if (el) el.value = value == null ? "" : value;
    };
    const check = (id, value) => {
        const el = $(id);
        if (el) el.checked = value !== false;
    };
    set("#details-title", event.title);
    set("#details-description", event.description);
    set("#details-location", event.location_data);
    set("#details-date", event.event_date);
    set("#details-time", event.event_time);
    set("#details-timezone", event.event_timezone);
    check("#details-show-description", event.description_visible);
    check("#details-show-location", event.location_visible);
    check("#details-show-date", event.date_visible);
    check("#details-show-time", event.time_visible);

    const form = $("#details-form");
    if (!form) return;
    form.addEventListener("submit", async (submitEvent) => {
        submitEvent.preventDefault();
        const btn = $("#details-save");
        const noteEl = $("#details-note");
        if (noteEl) noteEl.textContent = "";
        btnBusy(btn, true, "Saving…");
        try {
            const result = await api(`/api/events/${encodeURIComponent(org.eventId)}/details`, {
                method: "POST",
                body: {
                    organizer_key: org.organizerKey,
                    title: $("#details-title").value,
                    description: $("#details-description").value,
                    location_data: $("#details-location").value,
                    event_date: $("#details-date").value,
                    event_time: $("#details-time").value,
                    event_timezone: $("#details-timezone").value,
                    description_visible: $("#details-show-description").checked,
                    location_visible: $("#details-show-location").checked,
                    date_visible: $("#details-show-date").checked,
                    time_visible: $("#details-show-time").checked,
                },
            });
            const updated = result.event || {};
            org.title = updated.title || org.title;
            org.meta = {
                ...(org.meta || {}),
                description: updated.description || "",
                locationData: updated.location_data || "",
                showMap: updated.show_map !== false && Boolean(updated.location_data),
            };
            toast("Event details saved.", "ok", "Saved");
            renderWorkspace();
        } catch (err) {
            btnBusy(btn, false);
            if (noteEl) note(noteEl, err.message, "error");
            toast(err.message, "error", "Could not save details");
        }
    });
}

async function wsBoard(main) {
    const [details, bulletins, assets] = await Promise.all([
        fetchEventDetails(),
        api(`/api/events/${encodeURIComponent(org.eventId)}/bulletins${qs({ key: org.organizerKey })}`).catch(() => []),
        api(`/api/events/${encodeURIComponent(org.eventId)}/media${qs({ key: org.organizerKey })}`).catch(() => []),
    ]);
    const assetsById = {};
    assets.forEach((a) => { assetsById[a.id] = a; });
    const flyerAsset = (details.event && details.event.flyer_asset_id)
        ? (assetsById[details.event.flyer_asset_id] || null)
        : null;
    const flyerId = (details.event && details.event.flyer_asset_id) || null;
    const attached = new Set(bulletins.map((b) => b.media_id).filter(Boolean));
    const blocks = (details.content_blocks || []).map((b) => ({ ...b, _type: "block" }));
    const posts = [
        ...blocks,
        ...bulletins.map((b) => ({ ...b, _type: "bulletin" })),
        ...assets.filter((a) => !attached.has(a.id) && a.id !== flyerId).map((a) => ({ ...a, _type: "media" })),
    ].sort((a, b) => (a.created_at || "").localeCompare(b.created_at || ""));

    const flyerNote = flyerAsset
        ? `<p class="field-hint">Current flyer: ${esc(flyerAsset.filename)}</p>`
        : "";

    main.innerHTML =
        `<section class="card">` +
        `<h3 class="card-title">New post</h3>` +
        `<form id="board-post-form" class="composer" autocomplete="off">` +
        `<div class="composer-field"><label for="bulletin-title">Title</label>` +
        `<input id="bulletin-title" name="title" class="composer-title" type="text" maxlength="256" required></div>` +
        `<div class="composer-field"><label for="bulletin-body">Content</label>` +
        `<textarea id="bulletin-body" name="body" class="composer-body" rows="4" maxlength="65536" required></textarea></div>` +
        `<div class="composer-foot">` +
        `<div class="composer-attach">` +
        `<button class="btn btn-ghost btn-sm" type="button" id="board-post-attach">Attach file</button>` +
        `<span class="composer-file" id="board-post-file" aria-live="polite">No file</span>` +
        `<input type="file" id="media-file" name="media" hidden>` +
        `</div>` +
        `<button class="btn btn-primary" type="submit" id="board-post-btn">Post</button>` +
        `</div>` +
        `<p id="board-post-note" class="form-note" role="status" aria-live="polite"></p>` +
        `</form>` +
        `</section>` +

        (posts.length
            ? `<section class="card"><h3 class="card-title">Posts</h3>` +
              `<div id="board-posts">${posts.map((p) => boardPostHTML(p, assetsById)).join("")}</div>` +
              `</section>`
            : `<section class="card">${emptyState("No posts yet", "Write the first one above.")}</section>`) +

        `<section class="card">` +
        `<h3 class="card-title">Event flyer</h3>` +
        `<div id="board-flyer-current">${flyerNote}</div>` +
        `<form id="board-flyer-form" autocomplete="off">` +
        `<div class="field"><label for="board-flyer-file">Upload or replace the event flyer</label>` +
        `<div class="file-pick">` +
        `<button class="btn btn-ghost btn-sm" type="button" id="board-flyer-pick">Choose file</button>` +
        `<span class="file-pick-name" id="board-flyer-name" aria-live="polite">No file</span>` +
        `<input type="file" id="board-flyer-file" accept="image/*,application/pdf,text/plain" hidden>` +
        `</div></div>` +
        `<p id="board-flyer-note" class="form-note" role="status" aria-live="polite"></p>` +
        `<button class="btn btn-primary" type="submit" id="board-flyer-btn">Upload flyer</button>` +
        `</form>` +
        `</section>`;

    // Bind bulletin cards
    $$(".bulletin-card", main).forEach((card) => bindBulletinCard(card, true));
    // Bind standalone media tiles
    bindMediaTiles(main);
    // Custom file pickers (post attachment + flyer)
    bindFilePicker("board-post-attach", "media-file", "board-post-file");
    bindFilePicker("board-flyer-pick", "board-flyer-file", "board-flyer-name");

    // Upload or replace the event flyer.
    $("#board-flyer-form").addEventListener("submit", async (event) => {
        event.preventDefault();
        const noteEl = $("#board-flyer-note");
        note(noteEl, "");
        const input = $("#board-flyer-file");
        if (!input || !input.files || !input.files.length) {
            note(noteEl, "Choose a file first.", "error");
            return;
        }
        const btn = $("#board-flyer-btn");
        btnBusy(btn, true, "Uploading…");
        try {
            const uploaded = await uploadEventMedia(
                org.eventId,
                org.organizerKey,
                input.files[0]
            );
            const newId = (uploaded && uploaded.id) || null;
            await api(`/api/events/${encodeURIComponent(org.eventId)}/flyer`, {
                method: "POST",
                body: { organizer_key: org.organizerKey, asset_id: newId },
            });
            // Replace removes the old flyer asset to avoid bloat.
            const oldId = flyerAsset ? flyerAsset.id : null;
            if (oldId && oldId !== newId) {
                await api(`/api/media/${encodeURIComponent(oldId)}${qs({ key: org.organizerKey })}`, { method: "DELETE" }).catch(() => {});
            }
            // Refresh the centered header flyer too.
            org.meta = org.meta || {};
            org.meta.flyerId = newId;
            saveSession();
            toast("Event flyer updated.", "ok", "Saved");
            renderWorkspace();
        } catch (err) {
            note(noteEl, err.message, "error");
            btnBusy(btn, false);
        }
    });

    // Submit
    $("#board-post-form").addEventListener("submit", async (event) => {
        event.preventDefault();
        const title = getField(event.target, "title");
        const body = getField(event.target, "body");
        const noteEl = $("#board-post-note");
        note(noteEl, "");
        if (!title) {
            note(noteEl, "Add a title.", "error");
            $("#bulletin-title").focus();
            return;
        }
        if (!body) {
            note(noteEl, "Write the post.", "error");
            $("#bulletin-body").focus();
            return;
        }
        const btn = $("#board-post-btn");
        btnBusy(btn, true, "Posting…");
        try {
            // Optional attachment: upload first, then attach to the post.
            const input = $("#media-file");
            let mediaId = null;
            if (input && input.files && input.files.length) {
                const uploaded = await uploadEventMedia(
                    org.eventId,
                    org.organizerKey,
                    input.files[0]
                );
                mediaId = (uploaded && uploaded.id) || null;
            }

            await api(`/api/events/${encodeURIComponent(org.eventId)}/bulletins`, {
                method: "POST",
                body: {
                    key: org.organizerKey,
                    event_id: org.eventId,
                    title,
                    body,
                    author_id: "organizer",
                    media_id: mediaId,
                },
            });
            toast("Post published.", "ok", "Board updated");
            await wsBoard(main);
        } catch (err) {
            note(noteEl, err.message, "error");
            btnBusy(btn, false);
        }
    });
}

/* ------------------------------------------------------------------
 * Shared bulletin + comment rendering
 * ------------------------------------------------------------------ */
/** Wire a real button to a hidden file input and show the chosen name. */
function bindFilePicker(buttonId, inputId, nameId) {
    const button = $(`#${buttonId}`);
    const input = $(`#${inputId}`);
    const name = $(`#${nameId}`);
    if (!button || !input) return;
    button.addEventListener("click", () => input.click());
    input.addEventListener("change", () => {
        if (name) name.textContent = input.files && input.files[0] ? input.files[0].name : "No file";
    });
}

function bulletinCardHTML(bulletin, manage) {
    return `<article class="bulletin-card" data-bid="${esc(bulletin.id)}">` +
        `<div class="bulletin-head" role="button" tabindex="0" aria-expanded="false">` +
        `<span class="b-title">${esc(bulletin.title)}</span>` +
        `<span class="b-count" data-count></span>` +
        `<span class="b-toggle" aria-hidden="true">▾</span>` +
        `</div>` +
        `<div class="bulletin-body" data-body hidden>` +
        `<div class="b-body-text" data-body-text></div>` +
        `<div class="bulletin-meta">` +
        `<span class="badge badge-neutral">by ${esc(bulletin.author_id || "anon")}</span>` +
        `<span class="badge badge-ghost">${esc(fmtDate(bulletin.created_at))}</span>` +
        `</div>` +
        `<div class="comments" data-comments></div>` +
        (manage
            ? `<div class="bulletin-foot">` +
              `<button class="btn btn-danger btn-sm" type="button" data-act="delete-bulletin">Delete bulletin</button>` +
              `</div>`
            : `<form class="comment-form" autocomplete="off">` +
              `<div class="field cf-author"><label for="cf-a-${esc(bulletin.id)}">Your name</label>` +
              `<input class="cf-author" id="cf-a-${esc(bulletin.id)}" name="author" type="text" maxlength="256" autocomplete="off"></div>` +
              `<div class="field cf-body"><label for="cf-b-${esc(bulletin.id)}">Reply</label>` +
              `<input class="cf-body" id="cf-b-${esc(bulletin.id)}" name="body" type="text" maxlength="16384" required autocomplete="off"></div>` +
              `<button class="btn btn-ghost" type="submit">Post</button>` +
              `</form>`) +
        `</div>` +
        `</article>`;
}

async function bindBulletinCard(card, manage) {
    const head = $(".bulletin-head", card);
    const body = $(".bulletin-body", card);
    const countEl = $("[data-count]", card);
    const commentsBox = $("[data-comments]", card);
    const bodyText = $("[data-body-text]", card);
    // Posts are expanded by default so the content is visible without a click.
    let open = true;
    let loaded = false;
    body.hidden = false;
    card.classList.add("bulletin-open");
    head.setAttribute("aria-expanded", "true");

    const load = async () => {
        if (loaded) return;
        commentsBox.innerHTML = `<span class="badge badge-neutral">Loading…</span>`;
        try {
            const theKey = (org && org.organizerKey) || (attendee && attendee.accessKey) || "";
            const [detail, comments] = await Promise.all([
                api(`/api/bulletins/${encodeURIComponent(card.dataset.bid)}${qs({ key: theKey })}`),
                api(`/api/bulletins/${encodeURIComponent(card.dataset.bid)}/comments${qs({ key: theKey })}`),
            ]);
            loaded = true;
            if (bodyText) bodyText.textContent = detail.body || "";
            countEl.textContent = `${comments.length} comment${comments.length === 1 ? "" : "s"}`;
            renderComments(commentsBox, comments, manage);
        } catch {
            commentsBox.innerHTML = `<span class="badge badge-revoked">Could not load comments</span>`;
        }
    };

    const toggle = async () => {
        open = !open;
        body.hidden = !open;
        card.classList.toggle("bulletin-open", open);
        head.setAttribute("aria-expanded", String(open));
        if (open) await load();
    };
    head.addEventListener("click", toggle);
    head.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            toggle();
        }
    });

    // Load content immediately since the post starts expanded.
    load();

    if (manage) {
        const delBtn = $('[data-act="delete-bulletin"]', card);
        delBtn.addEventListener("click", () => {
            openModal({
                title: "Delete bulletin",
                body: "Delete this bulletin and all of its comments? This cannot be undone.",
                confirmText: "Delete",
                danger: true,
                onConfirm: async () => {
                    await api(`/api/bulletins/${encodeURIComponent(card.dataset.bid)}${qs({ key: org.organizerKey })}`, { method: "DELETE" });
                    const holder = card.closest(".board-entry") || card;
                    holder.remove();
                    toast("Bulletin deleted.", "ok", "Removed");
                },
            });
        });
    } else {
        const form = $(".comment-form", card);
        form.addEventListener("submit", async (event) => {
            event.preventDefault();
            const author = getField(form, "author") || "Anonymous";
            const bodyValue = getField(form, "body");
            if (!bodyValue) return;
            const btn = $("button[type=submit]", form);
            const theKey = attendee.accessKey;
            btnBusy(btn, true, "Posting…");
            try {
                await api(`/api/bulletins/${encodeURIComponent(card.dataset.bid)}/comments`, {
                    method: "POST",
                    body: { key: theKey, bulletin_id: card.dataset.bid, author_id: author, body: bodyValue },
                });
                form.querySelector(".cf-body").value = "";
                const comments = await api(`/api/bulletins/${encodeURIComponent(card.dataset.bid)}/comments${qs({ key: theKey })}`);
                renderComments(commentsBox, comments, false);
                countEl.textContent = `${comments.length} comment${comments.length === 1 ? "" : "s"}`;
                toast("Comment posted.", "ok", "Thanks");
            } catch (err) {
                toast(err.message, "error", "Could not post");
            } finally {
                btnBusy(btn, false);
            }
        });
    }
}

function renderComments(box, comments, manage) {
    if (!Array.isArray(comments) || !comments.length) {
        box.innerHTML = `<span class="badge badge-neutral">No comments yet.</span>`;
        return;
    }
    box.innerHTML = comments.map((comment) =>
        `<div class="comment" data-cid="${esc(comment.id)}">` +
        `<div class="c-body">${esc(comment.body)}</div>` +
        `<span class="c-meta">${esc(comment.author_id || "anon")} · ${esc(fmtDate(comment.created_at))}</span>` +
        (manage
            ? `<button class="c-del" type="button" data-act="delete-comment">delete</button>`
            : `<span></span>`) +
        `</div>`
    ).join("");
    if (!manage) return;
    $$("[data-act=delete-comment]", box).forEach((delBtn) => {
        delBtn.addEventListener("click", async () => {
            const row = delBtn.closest(".comment");
            try {
                await api(`/api/comments/${encodeURIComponent(row.dataset.cid)}${qs({ key: org.organizerKey })}`, { method: "DELETE" });
                row.remove();
                toast("Comment deleted.", "ok", "Removed");
            } catch (err) {
                toast(err.message, "error", "Could not delete");
            }
        });
    });
}

/* ------------------------------------------------------------------
 * Media tile helpers (used by the board and attendee views)
 * ------------------------------------------------------------------ */
function mediaTile(asset) {
    const isImage = (asset.mime_type || "").startsWith("image/");
    const preview = isImage
        ? `<img class="mt-preview" src="${esc(mediaUrl(asset.id))}" alt="" loading="lazy" referrerpolicy="no-referrer">`
        : `<div class="mt-fallback" aria-hidden="true">📄</div>`;
    return `<figure class="media-tile" data-asset="${esc(asset.id)}">` +
        preview +
        `<figcaption class="mt-info">` +
        `<span class="mt-name" title="${esc(asset.filename)}">${esc(asset.filename)}</span>` +
        `<span class="mt-size">${fmtBytes(asset.size_bytes)} · ${esc(asset.mime_type)}</span>` +
        `</figcaption>` +
        `<div class="mt-actions">` +
        `<button class="btn btn-danger btn-sm" type="button" data-act="delete-media">Delete</button>` +
        `</div>` +
        `</figure>`;
}

function bindMediaTiles(root) {
    $$("img.mt-preview", root).forEach((img) => {
        img.addEventListener("error", () => {
            const fallback = document.createElement("div");
            fallback.className = "mt-fallback";
            fallback.setAttribute("aria-hidden", "true");
            fallback.textContent = "📄";
            img.replaceWith(fallback);
        });
    });
    $$("[data-asset]", root).forEach((tile) => {
        const assetId = tile.dataset.asset;
        const delBtn = $('[data-act="delete-media"]', tile);
        if (delBtn) {
            delBtn.addEventListener("click", () => {
                openModal({
                    title: "Delete media",
                    body: "Delete this file? It cannot be recovered.",
                    confirmText: "Delete",
                    danger: true,
                    onConfirm: async () => {
                        await api(`/api/media/${encodeURIComponent(assetId)}${qs({ key: org.organizerKey })}`, { method: "DELETE" });
                        tile.remove();
                        toast("Media deleted.", "ok", "Removed");
                    },
                });
            });
        }
    });
}

/* ------------------------------------------------------------------
 * Workspace: Access keys tab
 * ------------------------------------------------------------------ */
/** Build the invite-card metadata for the current workspace event. The card
 *  carries no visible event metadata — `eventId` is hidden in the pixels and
 *  `title` is used only for the downloaded file name. */
function inviteCardOpts() {
    return {
        eventId: (org && org.eventId) || "",
        title: (org && org.title) || "Untitled event",
    };
}

/** Map the server's public card style onto the renderer's cover object.
 *  `flyer` uses the public poster route; `image` carries its own public URL. */
function coverFromCardStyle(style, eventId) {
    const s = style || { type: "none" };
    if (s.type === "preset" && s.id) return { type: "preset", id: s.id };
    if (s.type === "flyer") {
        return {
            type: "image",
            url: `/api/events/${encodeURIComponent(eventId)}/rsvp/flyer`,
            flyer: true,
        };
    }
    if (s.type === "image" && s.url) return { type: "image", url: s.url };
    return { type: "none" };
}

/* ------------------------------------------------------------------
 * Invite card cover picker (Phase 3.7)
 * ------------------------------------------------------------------ */
const COVER_PRESETS = [
    { id: "none", label: "None" },
    { id: "hatch", label: "Hatch" },
    { id: "keyline", label: "Keyline" },
    { id: "dots", label: "Dots" },
    { id: "keyhole", label: "Keyhole" },
];

/** Modal: preview the card and download/share it. Locked cards use the
 *  organizer-chosen event style (no picker); the organizer card keeps the
 *  preset/flyer/own-image picker. Purely client-side, the key never leaves
 *  the tab. */
function openCardCoverModal(card) {
    let cover = card.cover ? { ...card.cover } : { type: "none" };
    const locked = Boolean(card.lockedCover);
    let flyer = null; // { image, url } resolved from the event's flyer if any

    // Resolve the event's flyer as a cover option: organizer flows fetch the
    // keyed event details; the attendee funnel path falls back to the public
    // poster route when the card carries a flyer asset id. Locked cards skip
    // the picker, so they only need their initial cover loaded.
    const resolveFlyer = async () => {
        if (!org || !org.organizerKey) {
            let pubUrl = card.flyerAssetId
                ? `/api/events/${encodeURIComponent(card.eventId)}/rsvp/flyer`
                : null;
            if (!pubUrl) return;
            const token = readKnockToken(parseRsvpHash());
            if (token) pubUrl = withQuery(pubUrl, "knock", token);
            else if (card.accessKey) pubUrl = withQuery(pubUrl, "key", card.accessKey);
            try {
                flyer = { image: await window.gkpInviteCard.loadCoverImage({ type: "image", src: pubUrl }), url: pubUrl };
            } catch {
                flyer = null;
            }
            return;
        }
        try {
            const details = await fetchEventDetails();
            const fId = details.event && details.event.flyer_asset_id;
            if (!fId) return;
            flyer = { image: await window.gkpInviteCard.loadCoverImage({ type: "image", src: mediaUrl(fId) }), url: mediaUrl(fId) };
        } catch {
            flyer = null;
        }
    };

    const loadInitialCover = async () => {
        if (cover.type !== "image" || cover.image) return;
        try {
            await window.gkpInviteCard.loadCoverImage(cover);
        } catch {
            cover = { type: "none" };
            toast("Could not load the card cover. Using the classic card.", "error", "Cover");
        }
    };

    const prepare = async () => {
        if (!locked) await resolveFlyer();
        await loadInitialCover();
    };

    prepare().then(async () => {
        const initialFlyer = cover.type === "image" && cover.flyer === true;
        const initialImage = cover.type === "image" && !initialFlyer;
        const chips = COVER_PRESETS.map((p) => {
            const selected = (cover.type === "none" && p.id === "none")
                || (cover.type === "preset" && p.id === cover.id);
            return (
                `<button class="cover-chip${selected ? " is-selected" : ""}" type="button" data-cover="${esc(p.id)}" aria-pressed="${selected}">` +
                `<canvas width="176" height="60" data-swatch="${esc(p.id)}"></canvas>` +
                `<span>${esc(p.label)}</span>` +
                `</button>`
            );
        }).join("");
        const flyerChip = flyer
            ? `<button class="cover-chip${initialFlyer ? " is-selected" : ""}" type="button" data-cover="flyer" aria-pressed="${initialFlyer}">` +
              `<canvas width="176" height="60" data-flyer-swatch></canvas>` +
              `<span>Flyer</span></button>`
            : "";
        // iPhone save-flow: a web page cannot write to the Photos library
        // directly; the sanctioned path is the native share sheet
        // (`navigator.share` with files), whose "Save Image" action lands the
        // card in the photo library. Only iOS gets that single action — every
        // other platform (including desktop browsers whose Web Share API
        // accepts files) downloads the PNG directly; the share sheet is the
        // wrong UX on a desktop.
        const probeBlob = await new Promise((resolve) => {
            const probeCanvas = document.createElement("canvas");
            probeCanvas.width = 1;
            probeCanvas.height = 1;
            probeCanvas.toBlob(resolve, "image/png");
        });
        const shareCapable = Boolean(
            probeBlob &&
            typeof navigator.canShare === "function" &&
            typeof navigator.share === "function" &&
            navigator.canShare({ files: [new File([probeBlob], "probe.png", { type: "image/png" })] })
        );
        const isIOS = /iP(hone|ad|od)/.test(navigator.userAgent);
        const useShare = shareCapable && isIOS;
        const primaryLabel = useShare ? "Save to Photos" : "Download card";

        const cardOpts = () => ({ ...card, cover, coverImage: cover.image || null });

        const doDownload = async () => {
            await window.gkpInviteCard.download(cardOpts());
            toast(
                card.organizer
                    ? "Organizer card downloaded. It reopens the event on this tab."
                    : "Invite card downloaded. The key is hidden in its pixels.",
                "ok",
                "Card ready"
            );
        };

        const doShare = async () => {
            const file = await window.gkpInviteCard.cardFile(cardOpts());
            try {
                await navigator.share({ files: [file], title: card.title || "cellar card" });
                toast(card.organizer ? "Organizer card saved." : "Invite card saved.", "ok", "Saved");
            } catch (err) {
                const silent = err && (err.name === "AbortError" || err.name === "NotAllowedError");
                const wrapped = new Error(silent ? "" : (err && err.message) || "Could not share the card");
                wrapped.silent = silent;
                throw wrapped;
            }
        };

        const picker =
            `<div class="field"><label>Cover</label>` +
            `<div class="cover-picker">${chips}${flyerChip}` +
            `<button class="cover-chip${initialImage ? " is-selected" : ""} cover-upload" type="button" id="cover-upload-chip" aria-pressed="${initialImage}">` +
            `<span class="cover-upload-icon" aria-hidden="true">＋</span>` +
            `<span>Own image…</span>` +
            `</button>` +
            `<input type="file" id="cover-file" accept="image/*" hidden>` +
            `</div>` +
            `</div>`;

        const body =
            (card.organizer
                ? `<p class="field-hint ep-card-note">This card is the only copy of your organizer key. It's how you reopen the event.</p>`
                : `<p class="field-hint ep-card-note">This card is what identifies you and gets your invite approved. Keep it safe.</p>`) +
            (locked ? "" : picker) +
            `<div class="card-preview-wrap"><canvas id="card-preview" width="200" height="300" aria-label="Invite card preview"></canvas></div>` +
            // iOS saves through the native share sheet as its one action; the
            // bottom confirm row is dropped entirely.
            (useShare
                ? `<button class="btn btn-primary btn-block" type="button" data-act="save-share">${esc(primaryLabel)}</button>`
                : "");

        openModal({
            title: card.organizer ? "Make an organizer card" : "Save card",
            body,
            confirmText: useShare ? null : primaryLabel,
            cancelText: null,
            dismissable: !card.fresh,
            onConfirm: useShare ? undefined : doDownload,
        });

        if (useShare) {
            const shareBtn = $('#modal-root [data-act="save-share"]');
            if (shareBtn) {
                shareBtn.addEventListener("click", async () => {
                    shareBtn.disabled = true;
                    shareBtn.textContent = "Working…";
                    try {
                        await doShare();
                        closeModal();
                    } catch (err) {
                        if (!err.silent) toast(err.message, "error", "Could not complete");
                    } finally {
                        shareBtn.disabled = false;
                        shareBtn.textContent = primaryLabel;
                    }
                });
            }
        }

        const backdrop = $("#modal-root .modal-backdrop");
        const preview = $("#card-preview");

        const refreshPreview = () => {
            window.gkpInviteCard.render(preview, {
                ...card,
                cover,
                coverImage: cover.image || null,
                scale: 0.25,
            });
        };

        if (!locked) {
            // Paint a live swatch of each preset onto its chip.
            $$("[data-swatch]", backdrop).forEach((swatch) => {
                window.gkpInviteCard.renderCover(swatch, swatch.width, swatch.height, { type: "preset", id: swatch.dataset.swatch });
            });
            // Paint the flyer onto its chip.
            if (flyer) {
                const fs = $(`[data-flyer-swatch]`, backdrop);
                if (fs) window.gkpInviteCard.renderCover(fs, fs.width, fs.height, { type: "image" }, flyer.image);
            }

            const selectCover = (next) => {
                cover = next;
                const isImage = next.type === "image";
                const isFlyer = next.flyer === true;
                $$(".cover-chip[data-cover]", backdrop).forEach((chip) => {
                    const sel = (next.type === "none" && chip.dataset.cover === "none")
                        || (next.type === "preset" && chip.dataset.cover === next.id)
                        || (isFlyer && chip.dataset.cover === "flyer");
                    chip.classList.toggle("is-selected", sel);
                    chip.setAttribute("aria-pressed", String(sel));
                });
                const upload = $("#cover-upload-chip");
                if (upload) {
                    upload.classList.toggle("is-selected", isImage && !isFlyer);
                    upload.setAttribute("aria-pressed", String(isImage && !isFlyer));
                }
                refreshPreview();
            };

            $$(".cover-chip[data-cover]", backdrop).forEach((chip) => {
                chip.addEventListener("click", () => {
                    const id = chip.dataset.cover;
                    if (id === "flyer" && flyer) {
                        selectCover({ type: "image", image: flyer.image, url: flyer.url, name: "Flyer", flyer: true });
                    } else {
                        selectCover(id === "none" ? { type: "none" } : { type: "preset", id });
                    }
                });
            });

            const uploadChip = $("#cover-upload-chip");
            if (uploadChip) uploadChip.addEventListener("click", () => $("#cover-file").click());

            const fileInput = $("#cover-file");
            if (fileInput) {
                fileInput.addEventListener("change", () => {
                    const file = fileInput.files && fileInput.files[0];
                    if (!file) return;
                    const url = URL.createObjectURL(file);
                    const img = new Image();
                    img.onload = () => {
                        selectCover({ type: "image", image: img, url, name: file.name });
                    };
                    img.onerror = () => toast("Could not read that image file.", "error", "Cover");
                    img.src = url;
                });
            }
        }

        refreshPreview();
    });
}

function keyRowHTML(key) {
    const expires = key.expires_at ? new Date(key.expires_at) : null;
    const expired = Boolean(expires) && expires.getTime() < Date.now();
    const active = !key.revoked && !expired;
    const label = key.revoked ? "Revoked" : expired ? "Expired" : "Active";
    const badgeClass = key.revoked ? "badge-revoked" : expired ? "badge-warn" : "badge-active";
    const owner = key.owner_id ? key.owner_id : "unnamed key";
    const revokeBtn = active
        ? `<button class="btn btn-danger btn-sm" type="button" data-act="revoke-key" aria-label="Revoke ${esc(owner)}">Revoke</button>`
        : "";
    return `<div class="key-detail-row" data-key-hash="${esc(key.id || key.hash_key)}">` +
        `<span class="badge ${badgeClass}">${esc(label)}</span>` +
        `<div class="kd-info">` +
        `<div class="kd-name">${esc(owner)}</div>` +
        `<div class="kd-sub">created ${esc(fmtDate(key.created_at))} · expires ${esc(fmtDate(key.expires_at))}</div>` +
        `</div>` +
        revokeBtn +
        `</div>`;
}

/** Build `count` unique owner names from a base, avoiding any used names. */
function makeUniqueNames(base, count, used) {
    const taken = new Set((used || []).filter(Boolean).map((n) => String(n).trim().toLowerCase()));
    const names = [];
    let i = 1;
    while (names.length < count) {
        const candidate = (i === 1 && base) ? base : (base ? `${base} ${i}` : `Guest ${i}`);
        const key = candidate.trim().toLowerCase();
        if (!taken.has(key)) {
            names.push(candidate.trim());
            taken.add(key);
        }
        i += 1;
    }
    return names;
}

async function wsKeys(main) {
    const eventId = encodeURIComponent(org.eventId);
    const [keys, settings] = await Promise.all([
        api(`/api/events/${eventId}/access-keys${qs({ organizer_key: org.organizerKey })}`),
        api(`/api/events/${eventId}/rsvp/settings${qs({ key: org.organizerKey })}`).catch(() => ({
            card_style: { type: "none" },
        })),
    ]);
    const eventCover = coverFromCardStyle(settings.card_style || { type: "none" }, org.eventId);
    main.innerHTML =
        `<section class="card">` +
        `<h3 class="card-title">Access keys</h3>` +
        `<div class="key-list">` +
        (keys.length
            ? keys.map(keyRowHTML).join("")
            : emptyState("No access keys yet")) +
        `</div>` +
        `</section>` +
        `<section class="card">` +
        `<h3 class="card-title">Generate a key</h3>` +
        `<form id="gen-key-form" class="inline-form" autocomplete="off">` +
        `<div class="field"><label for="key-owner">For (name or handle)</label>` +
        `<input id="key-owner" name="owner" type="text" maxlength="256" autocomplete="off"></div>` +
        `<div class="field"><label for="key-days">Lifetime (days)</label>` +
        `<input id="key-days" name="days" type="number" min="1" max="365" value="30"></div>` +
        `<button class="btn btn-primary" type="submit" id="gen-key-btn">Generate</button>` +
        `</form>` +
        `</section>` +
        `<section class="card">` +
        `<h3 class="card-title">Generate multiple keys</h3>` +
        `<form id="bulk-key-form" class="inline-form" autocomplete="off">` +
        `<div class="field"><label for="bulk-count">Number of keys</label>` +
        `<input id="bulk-count" name="count" type="number" min="1" max="50" value="5"></div>` +
        `<div class="field"><label for="bulk-name">Name base <span class="opt">optional</span></label>` +
        `<input id="bulk-name" name="base" type="text" maxlength="200" placeholder="e.g. Guest (each key gets a unique number)"></div>` +
        `<div class="field"><label for="bulk-days">Lifetime (days)</label>` +
        `<input id="bulk-days" name="days" type="number" min="1" max="365" value="30"></div>` +
        `<p class="field-hint">Uses the event's invite card style.</p>` +
        `<p class="field-hint" id="bulk-note"></p>` +
        `<button class="btn btn-primary" type="submit" id="bulk-key-btn">Generate &amp; download</button>` +
        `</form>` +
        `</section>`;

    $("#gen-key-form").addEventListener("submit", async (event) => {
        event.preventDefault();
        const form = event.currentTarget;
        const owner_id = getField(form, "owner") || null;
        const days = Math.min(Math.max(parseInt(getField(form, "days"), 10) || 30, 1), 365);
        const btn = $("#gen-key-btn");
        btnBusy(btn, true, "Generating…");
        try {
            const key = await api(`/api/events/${encodeURIComponent(org.eventId)}/access-keys`, {
                method: "POST",
                body: { organizer_key: org.organizerKey, event_id: org.eventId, days, owner_id },
            });
            openCardCoverModal({
                ...inviteCardOpts(),
                accessKey: key.access_key,
                fresh: true,
                fileName: owner_id || "",
                cover: eventCover,
                lockedCover: true,
            });
            toast("Access key generated.", "ok", "New key");
            await wsKeys(main);
        } catch (err) {
            toast(err.message, "error", "Could not generate");
            btnBusy(btn, false);
        }
    });

    // Bulk generation: unique names, one event style for every card.
    const bulkForm = $("#bulk-key-form");

    if (bulkForm) {
        bulkForm.addEventListener("submit", async (event) => {
            event.preventDefault();
            const f = event.currentTarget;
            const count = Math.min(Math.max(parseInt(getField(f, "count"), 10) || 1, 1), 50);
            const base = (getField(f, "base") || "").trim();
            const days = Math.min(Math.max(parseInt(getField(f, "days"), 10) || 30, 1), 365);
            const btn = $("#bulk-key-btn");
            const noteEl = $("#bulk-note");
            if (noteEl) noteEl.textContent = "";
            btnBusy(btn, true, "Generating…");
            try {
                const names = makeUniqueNames(base, count, keys.map((k) => k.owner_id));
                const results = await api(`/api/events/${encodeURIComponent(org.eventId)}/access-keys/bulk`, {
                    method: "POST",
                    body: { organizer_key: org.organizerKey, event_id: org.eventId, count, days, owners: names },
                });
                if (noteEl) noteEl.textContent = `Generated ${results.length} keys. Downloading cards…`;
                for (let i = 0; i < results.length; i += 1) {
                    const owner = results[i].owner_id || "";
                    await window.gkpInviteCard.download({
                        ...inviteCardOpts(),
                        accessKey: results[i].access_key,
                        cover: eventCover,
                        fileName: owner || `card-${i + 1}`,
                    });
                    // Small spacing between downloads for the browser.
                    await new Promise((r) => setTimeout(r, 120));
                }
                toast(`${results.length} invite cards ready.`, "ok", "Cards saved");
                await wsKeys(main);
            } catch (err) {
                toast(err.message, "error", "Could not generate");
                btnBusy(btn, false);
            }
        });
    }

    // Revoke an active key by its stored hash (the raw key is only in
    // card pixels, so there's nothing to type).
    $$("[data-act=revoke-key]", main).forEach((revokeBtn) => {
        revokeBtn.addEventListener("click", () => {
            const row = revokeBtn.closest("[data-key-hash]");
            const hash = row ? row.dataset.keyHash : "";
            if (!hash) return;
            openModal({
                title: "Revoke access key",
                body: `Revoke this access key? The attendee's card will stop working immediately.`,
                confirmText: "Revoke",
                danger: true,
                onConfirm: async () => {
                    try {
                        await api(`/api/events/${encodeURIComponent(org.eventId)}/access-keys/revoke-by-hash`, {
                            method: "POST",
                            body: { organizer_key: org.organizerKey, event_id: org.eventId, key_hash: hash },
                        });
                        toast("Access key revoked.", "ok", "Done");
                        await wsKeys(main);
                    } catch (err) {
                        toast(err.message, "error", "Could not revoke");
                    }
                },
            });
        });
    });
}

/* ------------------------------------------------------------------
 * Workspace: RSVP funnel tab (Phase B)
 * ------------------------------------------------------------------ */
function rsvpBadge(status) {
    if (status === "approved") return `<span class="badge badge-active">Approved</span>`;
    if (status === "denied") return `<span class="badge badge-revoked">Denied</span>`;
    if (status === "revoked") return `<span class="badge badge-revoked">Revoked</span>`;
    return `<span class="badge badge-neutral">Pending</span>`;
}

function rsvpRowHTML(rsvp) {
    const revoked = rsvp.key_revoked === true;
    const actions =
        revoked
            ? ""
            : rsvp.status === "pending"
              ? `<button class="btn btn-secondary btn-sm" type="button" data-act="approve" data-rsvp="${esc(rsvp.id)}">Approve</button>` +
                `<button class="btn btn-danger btn-sm" type="button" data-act="deny" data-rsvp="${esc(rsvp.id)}">Deny</button>`
              : rsvp.status === "approved"
                ? `<button class="btn btn-danger btn-sm" type="button" data-act="deny" data-rsvp="${esc(rsvp.id)}">Deny</button>`
                : "";
    const decided = rsvp.status === "pending" ? "" : ` · decided ${esc(fmtDate(rsvp.decided_at))}`;
    const note = rsvp.message
        ? `<div class="kd-sub kd-msg">“${esc(rsvp.message)}”</div>`
        : "";
    return `<div class="key-detail-row" data-rsvp-id="${esc(rsvp.id)}">` +
        rsvpBadge(revoked ? "revoked" : rsvp.status) +
        `<div class="kd-info">` +
        `<div class="kd-name">${esc(rsvp.display_name || "Unnamed")}</div>` +
        `<div class="kd-sub">${rsvp.contact ? `${esc(rsvp.contact)} · ` : ""}asked ${esc(fmtDate(rsvp.created_at))}${decided}</div>` +
        note +
        `</div>` +
        (actions ? `<div class="kd-actions">${actions}</div>` : "") +
        `</div>`;
}


async function wsRsvps(main) {
    const eventId = encodeURIComponent(org.eventId);
    const [rsvps, settings] = await Promise.all([
        api(`/api/events/${eventId}/rsvp/list${qs({ key: org.organizerKey })}`),
        api(`/api/events/${eventId}/rsvp/settings${qs({ key: org.organizerKey })}`),
    ]);
    const shareUrl = `${location.href.split("#")[0]}#/rsvp/${org.slug || org.eventId}`;
    const dial = settings.auto_approve;
    const cardStyle = settings.card_style || { type: "none" };
    const flyerId = settings.flyer_asset_id || null;
    const knockRequired = Boolean(settings.knock_required);
    const previewUrl = (url) =>
        knockRequired && url ? withQuery(url, "key", org.organizerKey) : url;
    const flyerUrl = previewUrl(coverFromCardStyle({ type: "flyer" }, org.eventId).url);
    let selectedCover = { ...coverFromCardStyle(cardStyle, org.eventId), file: null };
    if (selectedCover.url) selectedCover.url = previewUrl(selectedCover.url);
    let flyerImage = null;
    let pendingCardUrl = null;
    const knockQuestions = (settings.knock && settings.knock.questions ? settings.knock.questions : []).map((q) => ({
        id: q.id || "",
        type: q.type || "short_answer",
        prompt: q.prompt || "",
        has_answer: Boolean(q.has_answer),
        answer_count: q.answer_count || 0,
        options: (q.options || []).map((o) => ({ id: o.id, label: o.label })),
        correct: q.correct || "",
        answersText: "",
        answerText: "",
    }));

    const styleChips = COVER_PRESETS.map((p) => {
        const selected = (cardStyle.type === "none" && p.id === "none")
            || (cardStyle.type === "preset" && p.id === cardStyle.id);
        return (
            `<button class="cover-chip${selected ? " is-selected" : ""}" type="button" data-cover="${esc(p.id)}" aria-pressed="${selected}">` +
            `<canvas width="176" height="60" data-swatch="${esc(p.id)}"></canvas>` +
            `<span>${esc(p.label)}</span>` +
            `</button>`
        );
    }).join("");
    const flyerChip = flyerId
        ? `<button class="cover-chip${cardStyle.type === "flyer" ? " is-selected" : ""}" type="button" data-cover="flyer" aria-pressed="${cardStyle.type === "flyer"}">` +
          `<canvas width="176" height="60" data-flyer-swatch></canvas>` +
          `<span>Flyer</span></button>`
        : "";
    const uploadSelected = cardStyle.type === "image";

    main.innerHTML =
        `<section class="card">` +
        `<div class="keycode-full"><code class="keycode">${esc(shareUrl)}</code>` +
        `<button class="btn btn-secondary" type="button" id="rsvp-copy-link">Copy link</button></div>` +
        `</section>` +
        `<section class="card">` +
        `<h3 class="card-title">Invite card</h3>` +
        `<p class="field-hint">Attendees get this card when they RSVP. Changes apply to new cards.</p>` +
        `<form id="rsvp-card-form" class="inline-form" autocomplete="off">` +
        `<div class="field"><label>Cover</label>` +
        `<div class="cover-picker">${styleChips}${flyerChip}` +
        `<button class="cover-chip${uploadSelected ? " is-selected" : ""} cover-upload" type="button" id="rsvp-card-upload" aria-pressed="${uploadSelected}">` +
        `<span class="cover-upload-icon" aria-hidden="true">＋</span>` +
        `<span>Own image…</span>` +
        `</button>` +
        `<input type="file" id="rsvp-card-file" accept="image/*" hidden>` +
        `</div></div>` +
        `<div class="card-preview-wrap"><canvas id="rsvp-card-preview" width="200" height="300" aria-label="Invite card preview"></canvas></div>` +
        `<p id="rsvp-card-note" class="form-note" role="status" aria-live="polite"></p>` +
        `<button class="btn btn-primary" type="submit" id="rsvp-card-save">Save card style</button>` +
        `</form>` +
        `</section>` +
        `<section class="card">` +
        `<h3 class="card-title">Gate settings</h3>` +
        `<form id="rsvp-settings-form" class="inline-form" autocomplete="off">` +
        `<div class="field">` +
        `<label>Knock</label>` +
        `<p class="field-hint">These questions are public — don't put secrets in prompts or options.</p>` +
        `<div id="rsvp-knock-list"></div>` +
        `<button class="btn btn-ghost btn-sm" type="button" id="rsvp-knock-add">Add question</button>` +
        `</div>` +
        `<div class="field">` +
        `<label for="rsvp-auto">Auto-approve the first N RSVPs</label>` +
        `<input type="number" id="rsvp-auto" min="0" step="1" placeholder="Off (every request waits for you)"` +
        `${Number.isInteger(dial) ? ` value="${dial}"` : ""}>` +
        `</div>` +
        `<p id="rsvp-settings-note" class="form-note" role="status" aria-live="polite"></p>` +
        `<button class="btn btn-primary" type="submit" id="rsvp-settings-btn">Save gate settings</button>` +
        `</form>` +
        `</section>` +
        `<section class="card">` +
        `<h3 class="card-title">RSVP queue</h3>` +
        `<div class="key-list">` +
        (rsvps.length ? rsvps.map(rsvpRowHTML).join("") : emptyState("No RSVPs yet", "Share the funnel link above.")) +
        `</div>` +
        `</section>`;


    $("#rsvp-copy-link").addEventListener("click", async () => {
        const ok = await copyText(shareUrl);
        toast(ok ? "RSVP link copied to clipboard." : "Copy blocked. Select the link manually.", ok ? "ok" : "error", "Copy");
    });

    // Invite card: the organizer picks the one style every attendee card uses.
    // The preview and swatches are client-side; the choice is stored per event.
    const cardPreview = $("#rsvp-card-preview");
    const cardNote = $("#rsvp-card-note");
    const cardFileInput = $("#rsvp-card-file");

    const renderCardPreview = () => {
        const cover = selectedCover.type === "image"
            ? { type: "image", image: selectedCover.image || null, url: selectedCover.url, flyer: selectedCover.flyer }
            : selectedCover.type === "preset"
              ? { type: "preset", id: selectedCover.id }
              : { type: "none" };
        window.gkpInviteCard.render(cardPreview, {
            eventId: org.eventId,
            title: org.title,
            cover,
            coverImage: cover.image || null,
            scale: 0.25,
        });
    };

    const selectCardCover = (next) => {
        selectedCover = next;
        const isImage = next.type === "image";
        const isFlyer = next.flyer === true;
        $$("#rsvp-card-form .cover-chip[data-cover]").forEach((chip) => {
            const sel = (next.type === "none" && chip.dataset.cover === "none")
                || (next.type === "preset" && chip.dataset.cover === next.id)
                || (isFlyer && chip.dataset.cover === "flyer");
            chip.classList.toggle("is-selected", sel);
            chip.setAttribute("aria-pressed", String(sel));
        });
        const upload = $("#rsvp-card-upload");
        if (upload) {
            upload.classList.toggle("is-selected", isImage && !isFlyer);
            upload.setAttribute("aria-pressed", String(isImage && !isFlyer));
        }
        renderCardPreview();
    };

    $$("#rsvp-card-form [data-swatch]").forEach((swatch) => {
        window.gkpInviteCard.renderCover(swatch, swatch.width, swatch.height, { type: "preset", id: swatch.dataset.swatch });
    });

    if (flyerId) {
        window.gkpInviteCard.loadCoverImage({ type: "image", src: flyerUrl }).then((img) => {
            flyerImage = img;
            const fs = $("#rsvp-card-form [data-flyer-swatch]");
            if (fs) window.gkpInviteCard.renderCover(fs, fs.width, fs.height, { type: "image" }, img);
            if (cardStyle.type === "flyer") {
                selectCardCover({ type: "image", image: img, url: flyerUrl, flyer: true, file: null });
            } else if (selectedCover.flyer && !selectedCover.image) {
                // The organizer clicked Flyer before the swatch finished
                // loading; attach the image now instead of leaving the
                // preview blank.
                selectCardCover({ ...selectedCover, image: img, url: flyerUrl });
            }
        }).catch(() => {});
    }

    (async () => {
        if (selectedCover.type === "image" && !selectedCover.image && selectedCover.url) {
            try {
                selectedCover.image = await window.gkpInviteCard.loadCoverImage({ type: "image", url: selectedCover.url });
            } catch {
                selectedCover = { type: "none", file: null };
            }
        }
        renderCardPreview();
    })();

    $$("#rsvp-card-form .cover-chip[data-cover]").forEach((chip) => {
        chip.addEventListener("click", () => {
            const id = chip.dataset.cover;
            if (id === "flyer") {
                // Select Flyer even before its swatch image has loaded; the
                // loader attaches the image when it arrives.
                selectCardCover({ type: "image", image: flyerImage, url: flyerUrl, flyer: true, file: null });
            } else if (id === "none") {
                selectCardCover({ type: "none", file: null });
            } else {
                selectCardCover({ type: "preset", id, file: null });
            }
        });
    });

    if (cardFileInput) {
        const cardUploadChip = $("#rsvp-card-upload");
        if (cardUploadChip) {
            cardUploadChip.addEventListener("click", () => cardFileInput.click());
        }
        cardFileInput.addEventListener("change", () => {
            const file = cardFileInput.files && cardFileInput.files[0];
            if (!file) return;
            const url = URL.createObjectURL(file);
            if (pendingCardUrl) URL.revokeObjectURL(pendingCardUrl);
            pendingCardUrl = url;
            // Select the file synchronously so a save clicked before the
            // image finishes decoding still uploads this file (the preview
            // paints paper until the load lands).
            selectedCover = { type: "image", image: null, url, file };
            selectCardCover(selectedCover);
            const img = new Image();
            img.onload = () => {
                if (selectedCover.file !== file) return; // a newer file replaced it
                selectedCover = { ...selectedCover, image: img };
                selectCardCover(selectedCover);
            };
            img.onerror = () => {
                if (selectedCover.file !== file) return;
                selectedCover = { type: "none", file: null };
                selectCardCover(selectedCover);
                toast("Could not read that image file.", "error", "Cover");
            };
            img.src = url;
        });
    }

    $("#rsvp-card-form").addEventListener("submit", async (event) => {
        event.preventDefault();
        note(cardNote, "");
        const btn = $("#rsvp-card-save");
        btnBusy(btn, true, "Saving…");
        try {
            let payload;
            if (selectedCover.type === "image" && selectedCover.file) {
                const uploaded = await uploadEventMedia(
                    org.eventId,
                    org.organizerKey,
                    selectedCover.file
                );
                payload = { type: "image", asset_id: uploaded.id };
            } else if (selectedCover.type === "image" && selectedCover.flyer) {
                payload = { type: "flyer" };
            } else if (selectedCover.type === "image") {
                // The current image style is already saved. The settings
                // response exposes the public URL, not the asset id, so there
                // is nothing new to post.
                note(cardNote, "Card style saved.", "ok");
                return;
            } else if (selectedCover.type === "preset") {
                payload = { type: "preset", id: selectedCover.id };
            } else {
                payload = { type: "none" };
            }
            const result = await api(`/api/events/${eventId}/rsvp/card-style`, {
                method: "POST",
                body: { organizer_key: org.organizerKey, style: payload },
            });
            const nextStyle = result.card_style || { type: "none" };
            selectedCover = { ...coverFromCardStyle(nextStyle, org.eventId), file: null };
            if (selectedCover.url) selectedCover.url = previewUrl(selectedCover.url);
            if (nextStyle.type === "image" && nextStyle.url) {
                try {
                    selectedCover.image = await window.gkpInviteCard.loadCoverImage({ type: "image", url: previewUrl(nextStyle.url) });
                } catch {
                    selectedCover = { type: "none", file: null };
                }
            } else if (nextStyle.type === "flyer") {
                // The flyer cover is dynamic; reload it so the preview shows
                // the poster immediately after a save instead of a blank band.
                try {
                    selectedCover.image = flyerImage || await window.gkpInviteCard.loadCoverImage({ type: "image", url: flyerUrl });
                    flyerImage = selectedCover.image;
                } catch {
                    selectedCover = { type: "none", file: null };
                }
            }
            if (pendingCardUrl) {
                URL.revokeObjectURL(pendingCardUrl);
                pendingCardUrl = null;
            }
            if (cardFileInput) cardFileInput.value = "";
            selectCardCover(selectedCover);
            note(cardNote, "Card style saved.", "ok");
            toast("Invite card updated.", "ok", "Saved");
        } catch (err) {
            note(cardNote, err.message, "error");
        } finally {
            btnBusy(btn, false);
        }
    });

    // Approve / deny per row. Approving grants the pre-minted key (idempotent);
    // denying revokes it. A denied row shows no actions — the attendee must
    // submit a fresh RSVP, which mints a fresh key.
    $$('[data-act="approve"], [data-act="deny"]', main).forEach((btn) => {
        btn.addEventListener("click", async () => {
            const decision = btn.dataset.act;
            btnBusy(btn, true, decision === "approve" ? "Approving…" : "Denying…");
            try {
                await api(`/api/events/${eventId}/rsvp/decide`, {
                    method: "POST",
                    body: { organizer_key: org.organizerKey, rsvp_id: btn.dataset.rsvp, decision },
                });
                toast(
                    decision === "approve"
                        ? "RSVP approved. The attendee's card opens the event now."
                        : "RSVP denied. That card will be rejected at the door.",
                    "ok",
                    "Decision saved",
                );
                await wsRsvps(main);
            } catch (err) {
                toast(err.message, "error", "Could not save the decision");
                btnBusy(btn, false);
            }
        });
    });


    // Knock builder: organizer-authored insider questions that gate the funnel.
    const knockList = $("#rsvp-knock-list");
    const knockAdd = $("#rsvp-knock-add");

    const readKnockCard = (card, q) => {
        const promptEl = card.querySelector(".knock-prompt");
        if (promptEl) q.prompt = promptEl.value;
        if (q.type === "short_answer") {
            const ta = card.querySelector(".knock-answers");
            if (ta) q.answersText = ta.value;
        } else if (q.type === "passphrase") {
            const inp = card.querySelector(".knock-passphrase");
            if (inp) q.answerText = inp.value;
        } else {
            const labels = card.querySelectorAll(".knock-option-label");
            q.options.forEach((o, i) => {
                if (labels[i]) o.label = labels[i].value;
            });
            const picked = card.querySelector(".knock-correct:checked");
            if (picked) q.correct = picked.value;
        }
    };

    const renderKnockQuestions = () => {
        if (!knockList) return;
        knockList.innerHTML = knockQuestions
            .map((q, idx) => {
                const typeOptions = [
                    ["short_answer", "Short answer"],
                    ["choice", "Multiple choice"],
                    ["passphrase", "Passphrase"],
                ]
                    .map(([value, label]) => `<option value="${value}"${q.type === value ? " selected" : ""}>${label}</option>`)
                    .join("");
                let fields = "";
                if (q.type === "short_answer") {
                    const ph = q.has_answer ? "Leave blank to keep current answers" : "One accepted answer per line";
                    fields =
                        `<textarea class="knock-answers" rows="2" placeholder="${ph}">${esc(q.answersText || "")}</textarea>` +
                        (q.has_answer ? `<p class="field-hint">Answers set (${q.answer_count})</p>` : "");
                } else if (q.type === "passphrase") {
                    const ph = q.has_answer ? "Leave blank to keep current passphrase" : "Passphrase";
                    fields =
                        `<input type="password" class="knock-passphrase" placeholder="${ph}" value="${esc(q.answerText || "")}" autocomplete="off">` +
                        (q.has_answer ? `<p class="field-hint">Passphrase set</p>` : "");
                } else {
                    if (!q.options || q.options.length < 2) {
                        q.options = [
                            { id: newId("o"), label: "" },
                            { id: newId("o"), label: "" },
                        ];
                    }
                    fields =
                        q.options
                            .map(
                                (o, oi) =>
                                    `<div class="knock-option">` +
                                    `<input type="radio" class="knock-correct" name="knock-correct-${idx}" value="${esc(o.id)}"${q.correct === o.id ? " checked" : ""} aria-label="Correct option">` +
                                    `<input type="text" class="knock-option-label" maxlength="128" value="${esc(o.label)}" placeholder="Option">` +
                                    (q.options.length > 2
                                        ? `<button type="button" class="btn btn-ghost btn-sm" data-knock-remove-option="${oi}" aria-label="Remove option">×</button>`
                                        : "") +
                                    `</div>`
                            )
                            .join("") +
                        `<button type="button" class="btn btn-ghost btn-sm" data-knock-add-option>Add option</button>`;
                }
                return (
                    `<div class="knock-q" data-index="${idx}" data-qid="${esc(q.id || "")}" data-type="${esc(q.type)}" data-has-answer="${q.has_answer ? "1" : "0"}">` +
                    `<div class="knock-q-head">` +
                    `<select class="knock-type" aria-label="Question type">${typeOptions}</select>` +
                    `<button type="button" class="btn btn-ghost btn-sm" data-knock-remove>Remove</button>` +
                    `</div>` +
                    `<div class="field"><label>Prompt</label><input type="text" class="knock-prompt" maxlength="200" value="${esc(q.prompt)}"></div>` +
                    `<div class="field">${fields}</div>` +
                    `</div>`
                );
            })
            .join("");
        if (knockAdd) knockAdd.disabled = knockQuestions.length >= 5;
    };

    if (knockList) {
        knockList.addEventListener("input", (event) => {
            const card = event.target.closest(".knock-q");
            if (!card) return;
            const q = knockQuestions[Number(card.dataset.index)];
            if (q) readKnockCard(card, q);
        });
        knockList.addEventListener("change", (event) => {
            if (!event.target.classList.contains("knock-type")) return;
            const card = event.target.closest(".knock-q");
            const q = knockQuestions[Number(card.dataset.index)];
            if (!q) return;
            readKnockCard(card, q);
            q.type = event.target.value;
            q.has_answer = false;
            q.answer_count = 0;
            q.correct = "";
            if (q.type === "choice" && (!q.options || q.options.length < 2)) {
                q.options = [
                    { id: newId("o"), label: "" },
                    { id: newId("o"), label: "" },
                ];
            }
            renderKnockQuestions();
        });
        knockList.addEventListener("click", (event) => {
            const card = event.target.closest(".knock-q");
            if (!card) return;
            const idx = Number(card.dataset.index);
            const q = knockQuestions[idx];
            if (!q) return;
            if (event.target.closest("[data-knock-remove]")) {
                knockQuestions.splice(idx, 1);
                renderKnockQuestions();
                return;
            }
            readKnockCard(card, q);
            if (event.target.closest("[data-knock-add-option]")) {
                if (q.options.length < 10) {
                    q.options.push({ id: newId("o"), label: "" });
                    renderKnockQuestions();
                }
            } else if (event.target.closest("[data-knock-remove-option]")) {
                const removeBtn = event.target.closest("[data-knock-remove-option]");
                const oi = Number(removeBtn.dataset.knockRemoveOption);
                if (q.options.length > 2) {
                    const [removed] = q.options.splice(oi, 1);
                    if (removed && q.correct === removed.id) q.correct = "";
                    renderKnockQuestions();
                }
            }
        });
    }
    if (knockAdd) {
        knockAdd.addEventListener("click", () => {
            if (knockQuestions.length >= 5) return;
            knockQuestions.push({
                id: "",
                type: "short_answer",
                prompt: "",
                has_answer: false,
                answer_count: 0,
                options: [],
                correct: "",
                answersText: "",
                answerText: "",
            });
            renderKnockQuestions();
        });
    }
    renderKnockQuestions();

    const collectKnockPayload = () => {
        const cards = $$("#rsvp-knock-list .knock-q", main);
        const payload = [];
        for (let i = 0; i < knockQuestions.length; i++) {
            const q = knockQuestions[i];
            const card = cards[i];
            if (card) readKnockCard(card, q);
            const prompt = (q.prompt || "").trim();
            if (!prompt) return { error: "Each knock question needs a prompt." };
            const item = { type: q.type, prompt };
            if (q.id) item.id = q.id;
            if (q.type === "short_answer") {
                const lines = (q.answersText || "")
                    .split(/\r?\n/)
                    .map((s) => s.trim())
                    .filter(Boolean);
                if (lines.length) item.answers = lines;
                else if (!q.has_answer) return { error: "Each short-answer question needs an answer." };
            } else if (q.type === "passphrase") {
                const value = (q.answerText || "").trim();
                if (value) item.answers = [value];
                else if (!q.has_answer) return { error: "Each passphrase question needs an answer." };
            } else {
                const options = (q.options || []).map((o) => ({ id: o.id, label: (o.label || "").trim() }));
                if (options.length < 2 || options.some((o) => !o.label)) {
                    return { error: "Each multiple-choice question needs at least two labeled options." };
                }
                if (!q.correct || !options.some((o) => o.id === q.correct)) {
                    return { error: "Each multiple-choice question needs one correct answer." };
                }
                item.options = options;
                item.correct = q.correct;
            }
            payload.push(item);
        }
        return { payload };
    };

    $("#rsvp-settings-form").addEventListener("submit", async (event) => {
        event.preventDefault();
        const noteEl = $("#rsvp-settings-note");
        const btn = $("#rsvp-settings-btn");
        note(noteEl, "");
        const collected = collectKnockPayload();
        if (collected.error) {
            note(noteEl, collected.error, "error");
            return;
        }
        const autoRaw = $("#rsvp-auto").value.trim();
        const auto = autoRaw === "" ? null : Number(autoRaw);
        if (auto !== null && (!Number.isInteger(auto) || auto < 0)) {
            note(noteEl, "Auto-approve must be a whole number of 0 or more.", "error");
            return;
        }
        btnBusy(btn, true, "Saving…");
        try {
            await api(`/api/events/${eventId}/rsvp/settings`, {
                method: "POST",
                body: {
                    organizer_key: org.organizerKey,
                    knock: collected.payload,
                    auto_approve: auto,
                },
            });
            toast("RSVP gate updated.", "ok", "Saved");
            await wsRsvps(main);
        } catch (err) {
            note(noteEl, err.message, "error");
            btnBusy(btn, false);
        }
    });
}


/* ------------------------------------------------------------------
 * Workspace: Decommission (header action)
 * ------------------------------------------------------------------ */
function openDecommissionModal() {
    openModal({
        title: "Decommission event?",
        body:
            `<p>This permanently revokes every access key for <strong>${esc(org.title || "this event")}</strong>, and ` +
            `content access ends. No attendee will be able to unlock this event again. ` +
            `This cannot be undone.</p>` +
            `<div class="field"><label for="decom-confirm">Type the event title to confirm</label>` +
            `<input id="decom-confirm" type="text" required spellcheck="false" autocomplete="off"></div>`,
        confirmText: "Decommission",
        danger: true,
        onConfirm: async () => {
            const input = $("#decom-confirm");
            const typed = input ? input.value.trim() : "";
            if (typed !== org.title) {
                throw new Error("Type the event title exactly as shown to confirm.");
            }
            await api(`/api/events/${encodeURIComponent(org.eventId)}/decommission`, {
                method: "POST",
                body: { organizer_key: org.organizerKey, event_id: org.eventId },
            });
            org = null;
            saveSession();
            location.hash = "#/organize";
            renderOrganize();
            toast("Event decommissioned. All keys revoked.", "ok", "Archived");
        },
    });
    const input = $("#decom-confirm");
    if (input) window.setTimeout(() => input.focus(), 0);
}

/**
 * Restore the organizer workspace for an event from its organizer key.
 * Shared by the two-field form and the organizer card / gkporg: keyline
 * decoders — the organizer key travels the same way in all three.
 */
async function openOrganizerWorkspace(eventId, organizerKey) {
    const details = await api(`/api/events/${encodeURIComponent(eventId)}${qs({ organizer_key: organizerKey })}`);
    const eventInfo = details.event || {};
    org = {
        eventId,
        organizerKey,
        title: eventInfo.title || "Untitled event",
        slug: eventInfo.slug || "",
        meta: {
            description: eventInfo.description || "",
            locationData: eventInfo.location_data || "",
            organizerName: eventInfo.organizer_name || "",
            createdAt: eventInfo.created_at || "",
            flyerId: eventInfo.flyer_asset_id || null,
        },
    };
    saveSession();
    goWorkspace();
}

/**
 * Route an invite payload where its role says: attendee keys unlock the event
 * page on this tab; organizer (organizer) payloads restore the workspace.
 */
async function routeInvitePayload(parsed) {
    if (parsed.role === "organizer") {
        await openOrganizerWorkspace(parsed.eventId, parsed.accessKey);
        toast("Workspace restored from your organizer card.", "ok", "Welcome back");
        return;
    }
    await unlockEvent(parsed.eventId, parsed.accessKey);
}

/* ------------------------------------------------------------------
 * Door: invite-card drop / paste / choose (Phase 3.6)
 * ------------------------------------------------------------------ */
function setDropBusy(drop, busy, label) {
    if (!drop) return;
    const title = drop.querySelector(".key-drop-title");
    const sub = drop.querySelector(".key-drop-sub");
    if (busy) {
        drop.classList.add("is-busy");
        if (title) title.textContent = label || "Reading…";
    } else {
        drop.classList.remove("is-busy");
        if (title) title.textContent = drop.dataset.resetTitle || "Drop your invite here";
        if (sub) sub.textContent = drop.dataset.resetSub || "or paste it with ⌘V";
    }
}

async function handleInvitePng(file) {
    if (!file) return;
    const drop = $("#key-drop");
    const noteEl = $("#join-note");
    if (noteEl) note(noteEl, "");
    setDropBusy(drop, true, "Reading the key…");
    try {
        const bytes = new Uint8Array(await file.arrayBuffer());
        const kind = window.gkpStego.classifyInvite(bytes);

        // Hidden-key path — PNG cards drop the key straight out of the pixels.
        // The stego layer is the only channel (Phase B removed the printed-QR
        // fallback: a scannable key is a secrecy downgrade).
        let parsed = null;
        if (kind === "png") {
            const payload = await window.gkpStego.extract(bytes);
            parsed = payload !== null ? window.gkpStego.parsePayload(payload) : null;
        }
        // Honest, specific rejection instead of a generic failure.
        if (!parsed) throw new Error(window.gkpStego.inviteRejectReason(kind));

        // The payload's role routes it: attendee keys unlock the event page,
        // organizer organizer cards restore the workspace.
        await routeInvitePayload(parsed);
    } catch (err) {
        toast(err.message, "error", "Could not read the card");
    } finally {
        setDropBusy(drop, false);
    }
}

/**
 * Organizer card drop / paste / choose on the organize entry: organizer
 * payloads restore the workspace; anything else gets a clear rejection.
 */
async function handleOrganizerCardFile(file) {
    if (!file) return;
    const drop = $("#org-drop");
    setDropBusy(drop, true, "Reading the card…");
    try {
        const bytes = new Uint8Array(await file.arrayBuffer());
        const kind = window.gkpStego.classifyInvite(bytes);
        let parsed = null;
        if (kind === "png") {
            const payload = await window.gkpStego.extract(bytes);
            parsed = payload !== null ? window.gkpStego.parsePayload(payload) : null;
        }
        if (!parsed) throw new Error(window.gkpStego.inviteRejectReason(kind));
        if (parsed.role !== "organizer") {
            throw new Error("That is an attendee invite. Attendee cards belong on the Join tab.");
        }
        await openOrganizerWorkspace(parsed.eventId, parsed.accessKey);
        toast("Workspace restored from your organizer card.", "ok", "Welcome back");
    } catch (err) {
        toast(err.message, "error", "Could not read the card");
    } finally {
        setDropBusy(drop, false);
    }
}

function bindOrgDrop() {
    const drop = $("#org-drop");
    const fileInput = $("#org-drop-file");
    if (!drop) return;
    drop.addEventListener("click", () => {
        if (fileInput) fileInput.click();
    });
    drop.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            if (fileInput) fileInput.click();
        }
    });
    ["dragenter", "dragover"].forEach((type) => {
        drop.addEventListener(type, (event) => {
            event.preventDefault();
            drop.classList.add("is-drag");
        });
    });
    ["dragleave", "drop"].forEach((type) => {
        drop.addEventListener(type, (event) => {
            event.preventDefault();
            drop.classList.remove("is-drag");
        });
    });
    drop.addEventListener("drop", (event) => {
        const file = event.dataTransfer && event.dataTransfer.files && event.dataTransfer.files[0];
        handleOrganizerCardFile(file);
    });
    if (fileInput) {
        fileInput.addEventListener("change", () => {
            handleOrganizerCardFile(fileInput.files && fileInput.files[0]);
            fileInput.value = "";
        });
    }
}

function bindJoinDrop() {
    const drop = $("#key-drop");
    const fileInput = $("#key-drop-file");
    if (!drop) return;
    drop.addEventListener("click", () => {
        if (fileInput) fileInput.click();
    });
    drop.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            if (fileInput) fileInput.click();
        }
    });
    ["dragenter", "dragover"].forEach((type) => {
        drop.addEventListener(type, (event) => {
            event.preventDefault();
            drop.classList.add("is-drag");
        });
    });
    ["dragleave", "drop"].forEach((type) => {
        drop.addEventListener(type, (event) => {
            event.preventDefault();
            drop.classList.remove("is-drag");
        });
    });
    drop.addEventListener("drop", (event) => {
        const file = event.dataTransfer && event.dataTransfer.files && event.dataTransfer.files[0];
        handleInvitePng(file);
    });
    if (fileInput) {
        fileInput.addEventListener("change", () => {
            handleInvitePng(fileInput.files && fileInput.files[0]);
            fileInput.value = "";
        });
    }
    // Paste anywhere while the join entry is visible: an invite or organizer
    // card image, routed by the payload's role.
    document.addEventListener("paste", async (event) => {
        const entry = $("#join-entry");
        if (!entry || entry.hidden) return;
        const items = event.clipboardData && event.clipboardData.items;
        if (items) {
            for (const item of items) {
                if (item.type && item.type.startsWith("image/")) {
                    const file = item.getAsFile && item.getAsFile();
                    if (file) {
                        event.preventDefault();
                        handleInvitePng(file);
                        return;
                    }
                }
            }
        }
    });
}

/* ------------------------------------------------------------------
 * Join unlock (invite → key → event page)
 * ------------------------------------------------------------------ */
async function unlockEvent(eventId, accessKey) {
    const drop = $("#key-drop");
    const noteEl = $("#join-note");
    note(noteEl, "");
    setDropBusy(drop, true, "Unlocking…");
    try {
        // The gateway answers any valid key+content pair with the event dict.
        const result = await api("/api/access", {
            method: "POST",
            body: { key: accessKey, content_id: eventId },
        });
        if (result && result.status === "pending") {
            // Pre-minted RSVP key: valid but awaiting the organizer's approval.
            note(noteEl, result.message || "Your RSVP is awaiting organizer approval.", "info");
            return;
        }
        if (!result || result.status !== "success") {
            throw new Error((result && result.message) || "The key did not unlock this event.");
        }
        attendee = { eventId, accessKey, event: result.data || {} };
        saveSession();
        const entry = $("#join-entry");
        const evt = $("#join-event");
        if (entry) entry.hidden = true;
        if (evt) {
            evt.hidden = false;
            renderEventPage();
        }
        toast("Event unlocked.", "ok", "Welcome");
    } catch (err) {
        note(noteEl, err.message, "error");
    } finally {
        setDropBusy(drop, false);
    }
}

function renderJoin() {
    const entry = $("#join-entry");
    const evt = $("#join-event");
    if (attendee) {
        if (entry) entry.hidden = true;
        if (evt) {
            evt.hidden = false;
            renderEventPage();
        }
    } else {
        if (evt) evt.hidden = true;
        if (entry) entry.hidden = false;
    }
}

/* ------------------------------------------------------------------
 * RSVP funnel (Phase B): public attendee page (#/rsvp/{event_id})
 * ------------------------------------------------------------------ */
function parseRsvpHash() {
    const h = (location.hash || "#/").replace(/^#/, "");
    if (!h.startsWith("/rsvp/")) return "";
    return h.slice("/rsvp/".length).split("/")[0];
}

async function renderRsvp() {
    const root = $("#rsvp-views");
    if (!root) return;
    const eventId = parseRsvpHash();
    if (!eventId) {
        root.innerHTML = emptyState("No event here", "This RSVP link is missing its event id.");
        return;
    }
    root.innerHTML = emptyState("Loading…");
    try {
        const token = readKnockToken(eventId);
        const viewHeaders = token ? { headers: { "X-Knock-Token": token } } : {};
        // The share segment is a human-readable slug (never "event_...");
        // links that still carry a raw event id go straight to the id route
        // so we don't fire a 404 probe that trips console watchers.
        let view;
        let resolvedEventId = eventId;
        if (/^event_/.test(eventId)) {
            view = await api(`/api/events/${encodeURIComponent(eventId)}/rsvp/view`, viewHeaders);
        } else {
            try {
                view = await api(`/api/events/by-slug/${encodeURIComponent(eventId)}/rsvp/view`, viewHeaders);
                if (view && view.event && view.event.id) resolvedEventId = view.event.id;
            } catch {
                view = await api(`/api/events/${encodeURIComponent(eventId)}/rsvp/view`, viewHeaders);
            }
        }
        if (view.status === "ended") {
            root.innerHTML = emptyState("Event ended", "All data for this event was wiped at the end of its life.");
            return;
        }
        if (view.locked) {
            clearKnockToken(eventId);
            renderKnockScreen(root, eventId, resolvedEventId, view);
            return;
        }
        const event = (view && view.event) || {};
        let flyerUrl = `/api/events/${encodeURIComponent(resolvedEventId)}/rsvp/flyer`;
        if (view.knock_required && token) flyerUrl = withQuery(flyerUrl, "knock", token);
        root.innerHTML =
            `<header class="ep-head">` +
            `<p class="eyebrow ep-eyebrow">RSVP</p>` +
            `<h2 class="ep-title">${esc(event.title || "Untitled event")}</h2>` +
            (event.organizer_name ? `<p class="ep-organizer">organized by ${esc(event.organizer_name)}</p>` : "") +
            `<p class="ep-lede">${esc(event.description || "")}</p>` +
            (event.flyer_asset_id
                ? `<img class="event-flyer" src="${flyerUrl}" alt="Event flyer" loading="lazy" referrerpolicy="no-referrer">`
                : "") +
            `</header>` +
            `<form id="rsvp-form" class="card form-card" autocomplete="off">` +
            `<h3 class="card-title">Request an invite</h3>` +
            `<div class="field">` +
            `<label for="rsvp-name">Name <span class="req">*</span></label>` +
            `<input type="text" id="rsvp-name" name="display_name" required maxlength="64" autocomplete="off">` +
            `</div>` +
            `<div class="field">` +
            `<label for="rsvp-contact">How the organizer can reach you <span class="opt">optional</span></label>` +
            `<input type="text" id="rsvp-contact" name="contact" maxlength="256" autocomplete="off">` +
            `</div>` +
            `<div class="field">` +
            `<label for="rsvp-message">Message to the organizer <span class="opt">optional</span></label>` +
            `<textarea id="rsvp-message" name="message" rows="3" maxlength="512" autocomplete="off"></textarea>` +
            `</div>` +
            (view.passphrase_required
                ? `<div class="field">` +
                  `<label for="rsvp-passphrase">Passphrase <span class="req">*</span></label>` +
                  `<input type="password" id="rsvp-passphrase" name="passphrase" autocomplete="off">` +
                  `<p class="field-hint">The organizer gated this event with a shared passphrase.</p>` +
                  `</div>`
                : "") +
            // Honeypot: humans never see this field (CSS-hidden + no tab
            // focus). Bots that fill it get a canned acknowledgement and
            // nothing is stored or minted.
            `<div class="field field-hp" aria-hidden="true">` +
            `<label for="rsvp-website">Website</label>` +
            `<input type="text" id="rsvp-website" name="website" tabindex="-1" autocomplete="off">` +
            `</div>` +
            `<p id="rsvp-note" class="form-note" role="status" aria-live="polite"></p>` +
            `<button type="submit" class="btn btn-primary btn-block" id="rsvp-btn">Request invite</button>` +
            `</form>`;
        bindRsvpForm(
            resolvedEventId,
            event,
            Boolean(view.passphrase_required),
            view.knock_required ? token : null
        );
    } catch (err) {
        root.innerHTML = emptyState("Could not load this event", err.message);
    }
}

/** Minimal threshold screen: event title + the organizer's knock questions. */
function renderKnockScreen(root, segment, eventId, view) {
    const event = (view && view.event) || {};
    const questions = (view && view.knock && view.knock.questions) || [];
    const fields = questions
        .map((q) => {
            const qid = esc(q.id);
            if (q.type === "choice") {
                const opts = (q.options || [])
                    .map(
                        (opt) =>
                            `<label class="check-wrap">` +
                            `<input type="radio" name="${qid}" value="${esc(opt.id)}" required>` +
                            `<span>${esc(opt.label)}</span>` +
                            `</label>`
                    )
                    .join("");
                return `<fieldset class="field knock-q"><legend>${esc(q.prompt)}</legend>${opts}</fieldset>`;
            }
            const inputType = q.type === "passphrase" ? "password" : "text";
            const inputClass = q.type === "passphrase" ? "knock-passphrase" : "knock-answer";
            return (
                `<div class="field knock-q">` +
                `<label for="knock-q-${qid}">${esc(q.prompt)}</label>` +
                `<input class="${inputClass}" type="${inputType}" id="knock-q-${qid}" name="${qid}" maxlength="128" autocomplete="off" required>` +
                `</div>`
            );
        })
        .join("");
    root.innerHTML =
        `<header class="ep-head">` +
        `<p class="eyebrow ep-eyebrow">Knock</p>` +
        `<h2 class="ep-title">${esc(event.title || "Untitled event")}</h2>` +
        `</header>` +
        `<form id="knock-form" class="card form-card" autocomplete="off">` +
        fields +
        `<p id="knock-note" class="form-note" role="status" aria-live="polite"></p>` +
        `<button type="submit" class="btn btn-primary btn-block" id="knock-btn">Knock</button>` +
        `</form>`;
    const form = $("#knock-form");
    const noteEl = $("#knock-note");
    const btn = $("#knock-btn");
    form.addEventListener("submit", async (submitEvent) => {
        submitEvent.preventDefault();
        note(noteEl, "");
        const answers = {};
        for (const q of questions) {
            if (q.type === "choice") {
                const picked = form.querySelector(`input[name="${CSS.escape(q.id)}"]:checked`);
                if (picked) answers[q.id] = picked.value;
            } else {
                const input = form.querySelector(`#knock-q-${CSS.escape(q.id)}`);
                if (input) answers[q.id] = input.value;
            }
        }
        btnBusy(btn, true, "Knocking…");
        try {
            const result = await api(`/api/events/${encodeURIComponent(eventId)}/rsvp/knock`, {
                method: "POST",
                body: { answers },
            });
            storeKnockToken(segment, result.knock_token);
            await renderRsvp();
        } catch (err) {
            note(noteEl, err.message, "error");
            btnBusy(btn, false);
        }
    });
}


function bindRsvpForm(eventId, event, passphraseRequired, knockToken) {
    const form = $("#rsvp-form");
    if (!form) return;
    const noteEl = $("#rsvp-note");
    const btn = $("#rsvp-btn");
    form.addEventListener("submit", async (submitEvent) => {
        submitEvent.preventDefault();
        note(noteEl, "");
        const name = getField(form, "display_name");
        if (!name) {
            note(noteEl, "A name is required.", "error");
            return;
        }
        const passphrase = passphraseRequired ? getField(form, "passphrase") : null;
        if (passphraseRequired && !passphrase) {
            note(noteEl, "This event needs its passphrase.", "error");
            return;
        }
        btnBusy(btn, true, "Sending…");
        try {
            const result = await api(`/api/events/${encodeURIComponent(eventId)}/rsvp`, {
                method: "POST",
                body: {
                    display_name: name,
                    contact: getField(form, "contact") || null,
                    message: getField(form, "message") || null,
                    passphrase: passphrase || null,
                    knock_token: knockToken || null,
                    website: getField(form, "website") || null,
                },
            });
            showRsvpResult(eventId, event, result, knockToken);
        } catch (err) {
            note(noteEl, err.message, "error");
        } finally {
            btnBusy(btn, false);
        }
    });
}


/** The one-time RSVP result: the pre-minted key's only artifact is the invite
 *  card — the raw key text is never displayed. */
function showRsvpResult(eventId, event, result, knockToken) {
    const root = $("#rsvp-views");
    if (!root) return;
    const key = (result && result.access_key) || "";
    if (!key) {
        // Honeypot-style canned reply — humans never reach this (their
        // submissions always mint a key).
        root.innerHTML = emptyState("Request received", "Your access card will arrive once approved.");
        return;
    }
    const approved = result.status === "approved";
    root.innerHTML =
        `<header class="ep-head">` +
        `<p class="eyebrow ep-eyebrow">RSVP received</p>` +
        `<h2 class="ep-title">${esc(result.display_name || "You're on the list")}</h2>` +
        `<p class="ep-lede">${approved
            ? "You're approved. The card below opens the event right now. It's how the organizer recognizes you at the door."
            : "Your card works the moment the organizer approves your RSVP. It's how they identify and approve your request. Keep it safe."}</p>` +
        `</header>` +
        (approved
            ? `<button class="btn btn-secondary btn-block" type="button" id="rsvp-unlock">Open the event now</button>`
            : `<a class="btn btn-ghost btn-block" href="#/join">Go to the door →</a>`);
    // Immediate card creation: the fresh key's only artifact is its card, so
    // the organizer-styled modal opens on top of the result without a button
    // hop. Attendees never get a cover picker. The submission response carries
    // the style at submit time, so a funnel page opened before an organizer
    // edit still gets the new look.
    let cover = coverFromCardStyle(result.card_style || event.card_style, eventId);
    if (cover.url && knockToken) {
        cover = { ...cover, url: withQuery(cover.url, "knock", knockToken) };
    }
    openCardCoverModal({
        eventId,
        title: event.title,
        accessKey: key,
        fresh: true,
        fileName: result.display_name || "",
        flyerAssetId: event.flyer_asset_id || null,
        cover,
        lockedCover: true,
    });
    const unlock = $("#rsvp-unlock");
    if (unlock) {
        unlock.addEventListener("click", () => {
            // An approved RSVP's key already carries the content grants, so
            // the door flow (and this shortcut) both work immediately.
            attendee = { eventId, accessKey: key, event };
            saveSession();
            toast("Event unlocked.", "ok", "Welcome");
            location.hash = "#/join";
        });
    }
}


/* ------------------------------------------------------------------
 * Attendee event page
 * ------------------------------------------------------------------ */
/** One terse Open map button linking to OpenStreetMap for this location. */
function mapLinks(event) {
    if (!event.location_data) return "";
    const address = event.location_data;
    if (event.location_lat == null || event.location_lon == null) {
        const search = `https://www.openstreetmap.org/search?query=${encodeURIComponent(address)}`;
        return `<div class="event-map-links">` +
            `<a class="btn btn-ghost btn-sm" href="${esc(search)}" target="_blank" rel="noopener noreferrer">Open map</a>` +
            mapAttribution() +
            `</div>`;
    }
    const lat = event.location_lat;
    const lon = event.location_lon;
    const osm = `https://www.openstreetmap.org/?mlat=${lat}&mlon=${lon}#map=17/${lat}/${lon}`;
    return `<div class="event-map-links">` +
        `<a class="btn btn-ghost btn-sm" href="${esc(osm)}" target="_blank" rel="noopener noreferrer">Open map</a>` +
        mapAttribution() +
        `</div>`;
}

function mapFigure(event) {
    if (!event.show_map || event.location_lat == null || event.location_lon == null || !event.map_style_url) {
        return "";
    }
    return `<figure class="event-map" data-gatekeyp-map data-lat="${event.location_lat}" data-lon="${event.location_lon}" data-style="${esc(event.map_style_url)}" data-title="${esc(event.title || "")}" data-address="${esc(event.location_data || "")}">` +
        `<div class="event-map-canvas"></div>` +
        `<button class="event-map-load" type="button">Show map</button>` +
        `</figure>`;
}

function mapAttribution() {
    return `<p class="map-attribution">` +
        `<a href="https://openfreemap.org" target="_blank" rel="noopener noreferrer">OpenFreeMap</a>` +
        ` · <a href="https://www.openmaptiles.org/" target="_blank" rel="noopener noreferrer">© OpenMapTiles</a>` +
        ` · Data from <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap</a>` +
        `</p>`;
}

/** Mount the shared map widget; when its script never arrived (a stale
 * cached page), mark the card unavailable instead of leaving an inert
 * button that silently does nothing on tap. */
function mountMap(mapEl) {
    if (!mapEl) return;
    if (window.GatekeypMap) {
        window.GatekeypMap.mount(mapEl);
        return;
    }
    const button = mapEl.querySelector(".event-map-load");
    if (button) {
        button.textContent = "Map unavailable";
        button.disabled = true;
    }
}

function locationHtml(event) {
    if (!event.location_data) return "";
    return `<p class="ep-meta">${esc(event.location_data)}</p>` +
        mapFigure(event) + mapLinks(event);
}

/** Date, time, and the organizer's timezone label — each rendered only when
 * present. The label follows the time; a hidden time hides it too. */
function scheduleHtml(event) {
    const clock = event.event_time
        ? `${event.event_time}${event.event_timezone ? ` ${event.event_timezone}` : ""}`
        : "";
    const parts = [event.event_date || "", clock].filter(Boolean);
    if (!parts.length) return "";
    return `<p class="ep-meta ep-when">${esc(parts.join(" · "))}</p>`;
}

function renderEventPage() {
    const root = $("#join-views");
    if (!root || !attendee) return;
    const event = attendee.event || {};
    root.innerHTML =
        `<header class="ep-head">` +
        `<p class="eyebrow ep-eyebrow">You're invited</p>` +
        `<h2 class="ep-title">${esc(event.title || "Untitled event")}</h2>` +
        (event.organizer_name ? `<p class="ep-organizer">organized by ${esc(event.organizer_name)}</p>` : "") +
        scheduleHtml(event) +
        (event.description ? `<p class="ep-lede">${esc(event.description)}</p>` : "") +
        (event.flyer_asset_id
            ? `<img class="event-flyer" src="${esc(mediaUrl(event.flyer_asset_id))}" alt="Event flyer" loading="lazy" referrerpolicy="no-referrer">`
            : "") +
        `<div id="ep-location">${locationHtml(event)}</div>` +
        `</header>` +
        `<div class="ep-main">` +
        `<section class="card board-card">` +
        `<h3 class="card-title">Board</h3>` +
        `<form id="ep-post-form" class="composer" autocomplete="off">` +
        `<h4 class="composer-label">New post</h4>` +
        `<div class="composer-field"><label for="ep-post-title">Title</label>` +
        `<input id="ep-post-title" name="title" class="composer-title" type="text" maxlength="256" required></div>` +
        `<div class="composer-field"><label for="ep-post-body">Content</label>` +
        `<textarea id="ep-post-body" name="body" class="composer-body" rows="4" maxlength="65536" required></textarea></div>` +
        `<div class="composer-foot">` +
        `<label class="composer-author" for="ep-post-author"><span>Your name <span class="opt">optional</span></span>` +
        `<input id="ep-post-author" name="author" type="text" maxlength="256" autocomplete="off"></label>` +
        `<div class="composer-attach">` +
        `<button class="btn btn-ghost btn-sm" type="button" id="ep-post-attach">Attach file</button>` +
        `<span class="composer-file" id="ep-post-file" aria-live="polite">No file</span>` +
        `<input type="file" id="ep-post-media" name="media" hidden>` +
        `</div>` +
        `<button class="btn btn-primary" type="submit" id="ep-post-btn">Post</button>` +
        `</div>` +
        `<p id="ep-post-note" class="form-note" role="status" aria-live="polite"></p>` +
        `</form>` +
        `<div id="ep-board">Loading…</div>` +
        `</section>` +
        `</div>` +
        `<div class="ep-actions"><button class="btn btn-ghost btn-sm" type="button" id="attendee-end">Leave</button></div>`;

    const mapEl = root.querySelector("[data-gatekeyp-map]");
    mountMap(mapEl);

    $("#attendee-end").addEventListener("click", () => {
        attendee = null;
        saveSession();
        location.hash = "#/join";
        renderJoin();
        toast("Key dropped. To re-enter, use the invite again.", "info", "Signed out");
    });

    // Attendees can post to the board too: the backend already allows any
    // event-access key to create a bulletin; this is the same flow as the
    // organizer's form, with the author's own name and an optional attachment.
    bindFilePicker("ep-post-attach", "ep-post-media", "ep-post-file");

    $("#ep-post-form").addEventListener("submit", async (event) => {
        event.preventDefault();
        const form = event.currentTarget;
        const title = getField(form, "title");
        const body = getField(form, "body");
        const author = getField(form, "author") || "Anonymous";
        const noteEl = $("#ep-post-note");
        note(noteEl, "");
        if (!title) {
            note(noteEl, "Add a title.", "error");
            $("#ep-post-title").focus();
            return;
        }
        if (!body) {
            note(noteEl, "Write the post.", "error");
            $("#ep-post-body").focus();
            return;
        }
        const btn = $("#ep-post-btn");
        btnBusy(btn, true, "Posting…");
        try {
            let mediaId = null;
            const input = $("#ep-post-media");
            if (input && input.files && input.files.length) {
                const uploaded = await uploadEventMedia(
                    attendee.eventId,
                    attendee.accessKey,
                    input.files[0]
                );
                mediaId = (uploaded && uploaded.id) || null;
            }
            await api(`/api/events/${encodeURIComponent(attendee.eventId)}/bulletins`, {
                method: "POST",
                body: {
                    key: attendee.accessKey,
                    event_id: attendee.eventId,
                    title,
                    body,
                    author_id: author,
                    media_id: mediaId,
                },
            });
            form.reset();
            const fileEl = $("#ep-post-file");
            if (fileEl) fileEl.textContent = "No file";
            toast("Post published.", "ok", "Board updated");
            await loadAttendeeBoard();
        } catch (err) {
            note(noteEl, err.message, "error");
        } finally {
            btnBusy(btn, false);
        }
    });

    loadAttendeeBoard();
}

async function loadAttendeeBoard() {
    const box = $("#ep-board");
    if (!box) return;
    try {
        // Refresh the event on every load so organizer changes (the map
        // switch) reach an attendee who reloads without re-unlocking.
        const result = await api("/api/access", {
            method: "POST",
            body: { key: attendee.accessKey, content_id: attendee.eventId },
        });
        const fresh = (result && result.data) || {};
        const blocks = fresh.content_blocks || [];
        const mapChanged = ["show_map", "location_lat", "location_lon", "map_style_url"].some(
            (field) => fresh[field] !== attendee.event[field]
        );
        attendee.event = { ...attendee.event, ...fresh, content_blocks: blocks };
        saveSession();
        if (mapChanged) {
            const location = $("#ep-location");
            if (location) {
                location.innerHTML = locationHtml(attendee.event);
                const mapEl = location.querySelector("[data-gatekeyp-map]");
                mountMap(mapEl);
            }
        }
        const [bulletins, assets] = await Promise.all([
            api(`/api/events/${encodeURIComponent(attendee.eventId)}/bulletins${qs({ key: attendee.accessKey })}`).catch(() => []),
            api(`/api/events/${encodeURIComponent(attendee.eventId)}/media${qs({ key: attendee.accessKey })}`).catch(() => []),
        ]);
        const assetsById = {};
        assets.forEach((a) => { assetsById[a.id] = a; });
        const attached = new Set(bulletins.map((b) => b.media_id).filter(Boolean));
        const flyerId = (attendee.event && attendee.event.flyer_asset_id) || null;

        const posts = [
            ...blocks.map((b) => ({ ...b, _type: "block" })),
            ...bulletins.map((b) => ({ ...b, _type: "bulletin" })),
            ...assets.filter((a) => !attached.has(a.id) && a.id !== flyerId).map((a) => ({ ...a, _type: "media" })),
        ].sort((a, b) => (a.created_at || "").localeCompare(b.created_at || ""));

        if (!posts.length) {
            box.innerHTML = emptyState("Nothing posted yet");
            return;
        }
        box.innerHTML = posts.map((post) => {
            switch (post._type) {
            case "bulletin":
                return `<div class="board-entry">` +
                    bulletinCardHTML(post, false) +
                    bulletinMediaHTML(post, assetsById) +
                    `</div>`;
            case "media":
                return attendeeMediaTile(post);
            default:
                return `<div class="item board-post">` +
                    `<div class="item-head">` +
                    `<span class="tag">${esc(contentTypeLabel(post.content_type))}</span>` +
                    `<span class="item-title">${esc(post.content_type || "note")}</span>` +
                    `</div>` +
                    `<div class="item-body">${esc(post.payload || "")}</div>` +
                    `<div class="item-meta">${esc(fmtDate(post.created_at))}</div>` +
                    `</div>`;
            }
        }).join("");

        $$(".bulletin-card", box).forEach((card) => bindBulletinCard(card, false));
        // Attendee media tiles: open links, no delete/copy
        $$("img.mt-preview", box).forEach((img) => {
            img.addEventListener("error", () => {
                const fallback = document.createElement("div");
                fallback.className = "mt-fallback";
                fallback.setAttribute("aria-hidden", "true");
                fallback.textContent = "📄";
                img.replaceWith(fallback);
            });
        });
    } catch (err) {
        box.innerHTML = emptyState("Could not load the board", err.message);
    }
}

function attendeeMediaTile(asset) {
    const isImage = (asset.mime_type || "").startsWith("image/");
    const preview = isImage
        ? `<img class="mt-preview" src="${esc(mediaUrl(asset.id))}" alt="${esc(asset.filename)}" loading="lazy" referrerpolicy="no-referrer">`
        : `<div class="mt-fallback" aria-hidden="true">📄</div>`;
    return `<div class="media-tile" data-asset="${esc(asset.id)}">` +
        preview +
        `<div class="mt-info">` +
        `<span class="mt-name" title="${esc(asset.filename)}">${esc(asset.filename)}</span>` +
        `<span class="mt-size">${fmtBytes(asset.size_bytes)} · ${esc(asset.mime_type)}</span>` +
        `</div>` +
        `</div>`;
}

/* ------------------------------------------------------------------
 * Lite events (ephemeral flyer funnel)
 * ------------------------------------------------------------------ */

/** Ask the instance to relay the organizer key to an attendee's LXMF address. */
async function deliverByMesh(eventId, organizerKey, statusEl) {
    const address = prompt(
        "LXMF address of the attendee (32 hex characters, e.g. from Sideband):"
    );
    if (!address) return;
    statusEl.textContent = "Queueing over mesh…";
    try {
        const body = await api(
            `/api/lite/events/${encodeURIComponent(eventId)}/deliver`,
            { body: { destination: address.trim(), organizer_key: organizerKey }, method: "POST" }
        );
        statusEl.textContent = body.detail || "Queued over mesh.";
    } catch (err) {
        statusEl.textContent = `Mesh delivery failed: ${err.message}`;
    }
}

/** Render the flyer creation funnel result panel. */
function showFlyerDone(done, body) {
    const publicUrl = body.public_url || `${location.origin}/i/${body.event_id}`;
    const eventHref = `/i/${encodeURIComponent(body.event_id)}`;
    const meshPanel = body.mesh_delivery_available
        ? `<div class="item"><button type="button" class="btn" id="mesh-deliver-btn">` +
          `Send key over mesh (LXMF)</button>` +
          `<p class="key-hint" id="mesh-deliver-status"></p></div>`
        : "";
    const mapNote = body.map_unavailable
        ? `<p class="form-note">Map unavailable.</p>`
        : "";
    done.innerHTML =
        `<header class="view-head"><h2 class="view-title">Your event is live</h2></header>` +
        `<div class="card form-card">` +
        `<div class="field"><label>Share link</label>` +
        `<div class="item"><code>${esc(publicUrl)}</code></div></div>` +
        mapNote +
        meshPanel +
        `<div class="item"><a class="btn btn-primary" href="${esc(eventHref)}">` +
        `Open the event page</a></div>` +
        `</div>`;
    const meshBtn = document.getElementById("mesh-deliver-btn");
    if (meshBtn) {
        meshBtn.addEventListener("click", () => {
            deliverByMesh(
                body.event_id,
                body.organizer_key,
                document.getElementById("mesh-deliver-status")
            );
        });
    }
}

async function renderFlyer() {
    const entry = $("#flyer-entry");
    const done = $("#flyer-done");
    if (!entry || !done) return;
    entry.hidden = false;
    done.hidden = true;

    const form = $("#flyer-form");
    if (!form || form.dataset.bound) return;
    form.dataset.bound = "1";

    // Past-time validation: the page vanishes ttl hours after the event
    // time, so a time already in the past can never hold an event.
    const noteEl = $("#flyer-note");
    const updateNote = () => {
        if (!noteEl) return;
        const ttl = Number($("#flyer-ttl")?.value || 48);
        const whenRaw = $("#flyer-when")?.value;
        const whenDate = whenRaw ? new Date(whenRaw) : null;
        if (whenDate && !Number.isNaN(whenDate.getTime())) {
            const wipes = new Date(whenDate.getTime() + ttl * 3600 * 1000);
            if (wipes.getTime() <= Date.now()) {
                note(noteEl, "The event time has already passed. Pick a time in the future.", "error");
                return;
            }
        }
        noteEl.textContent = "";
    };
    ["#flyer-when", "#flyer-ttl"].forEach((sel) => {
        const el = $(sel);
        if (el) el.addEventListener("input", updateNote);
        if (el) el.addEventListener("change", updateNote);
    });
    updateNote();

    // Oversized flyer: tell the human at pick time, not at submit. The cap
    // mirrors the server's MAX_MEDIA_SIZE_BYTES - keep the two in sync.
    const MAX_FLYER_BYTES = 25 * 1024 * 1024;
    const flyerFileEl = $("#flyer-file");
    if (flyerFileEl) {
        flyerFileEl.addEventListener("change", () => {
            const f = flyerFileEl.files?.[0];
            if (f && f.size > MAX_FLYER_BYTES) {
                note(noteEl, `Flyer is too large (${fmtBytes(f.size)}). Pick a file under 25 MB (every invitee downloads it).`, "error");
            } else {
                updateNote();
            }
        });
    }

    form.addEventListener("submit", async (event) => {
        event.preventDefault();
        const note = $("#flyer-note");
        const btn = $("#flyer-btn");
        note.textContent = "";
        btn.disabled = true;
        try {
            const fd = new FormData();
            fd.set("title", $("#flyer-title").value);
            fd.set("description", $("#flyer-description").value);
            const whenRaw = $("#flyer-when")?.value;
            if (whenRaw) fd.set("when", new Date(whenRaw).toISOString());
            const where = $("#flyer-where").value;
            fd.set("where", where);
            fd.set("ttl_hours", String(Number($("#flyer-ttl")?.value || 48)));
            fd.set("show_map", $("#flyer-show-map")?.checked ? "1" : "0");
            const file = $("#flyer-file")?.files?.[0];
            if (file && file.size > MAX_FLYER_BYTES) {
                throw new Error(`Flyer is too large (${fmtBytes(file.size)}). Pick a file under 25 MB (every invitee downloads it).`);
            }
            if (file) fd.set("flyer", file, file.name);
            const resp = await fetch("/api/lite/events", { method: "POST", body: fd });
            const body = await resp.json().catch(() => ({}));
            if (!resp.ok) throw new Error(body.detail || `HTTP ${resp.status}`);
            body.map_unavailable = Boolean(
                where.trim() && body.show_map && body.map_available === false
            );
            entry.hidden = true;
            showFlyerDone(done, body);
            done.hidden = false;
            // Same immediate card creation as every other mint: the card is
            // the only copy of the organizer key.
            openCardCoverModal({
                eventId: body.event_id,
                title: body.title,
                accessKey: body.organizer_key,
                organizer: true,
                fresh: true,
            });
            toast("Copy the organizer key before leaving this page.", "ok", "Event is live");
        } catch (err) {
            note.textContent = err.message;
        } finally {
            btn.disabled = false;
        }
    });
}

/** Pull the lite event id (and optional key) out of `#/e/{id}?k=…`. */
function parseLiteHash() {
    const raw = (location.hash || "#/").replace(/^#/, "");
    const [path, query] = raw.split("?");
    if (!path.startsWith("/e/")) return { id: "", key: "" };
    const params = new URLSearchParams(query || "");
    return { id: path.slice(3), key: params.get("k") || "" };
}

/* ------------------------------------------------------------------
 * Boot
 * ------------------------------------------------------------------ */
function init() {
    loadSession();
    bindOrganizeEntry();
    bindOrgDrop();
    bindJoinDrop();
    window.addEventListener("hashchange", route);
    route();
}

if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
} else {
    init();
}
