"""Group D scenarios: the RSVP interlock — pending keys unlock nothing,
approved keys do, denied keys never do again. Plus the session-injection path
that locks in the content-blocks regression fix."""

import pytest
from pages import AttendeePage, OrganizerPage
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e

BLOCK_TEXT = "Arrive before the gates settle."


def test_pending_key_gets_pending_note_attendee_side(organizer_context, attendee_context, server):
    organizer = OrganizerPage(organizer_context.new_page(), server.base_url)
    handle = organizer.create_event("Orchard Walk", "Stroll.")
    organizer.set_gate_settings()  # manual gate
    attendee = AttendeePage(attendee_context.new_page(), server.base_url)
    attendee.rsvp(
        f"{server.base_url}/#/rsvp/{handle.event_id}", name="Orchard Botanist", message="Two spots?"
    )
    key = attendee.rsvp_key()
    attendee.unlock_by_stego_png(handle.attendee_card_png(key), expect_unlock=False)
    attendee.page.locator("#join-note").wait_for(state="visible")
    assert "awaiting" in attendee.page.locator("#join-note").inner_text().lower()
    title = attendee.page.locator("#join-views .ep-title")
    assert title.count() == 0 or not title.first.is_visible()


def test_denied_key_never_opens(organizer_context, attendee_context, server):
    organizer = OrganizerPage(organizer_context.new_page(), server.base_url)
    handle = organizer.create_event("Zine Table", "Fold and staple.")
    organizer.tab("rsvps")
    funnel_url = organizer.set_gate_settings()
    attendee = AttendeePage(attendee_context.new_page(), server.base_url)
    attendee.rsvp(funnel_url, name="Zine Friend")
    key = attendee.rsvp_key()
    organizer.open_workspace(handle)  # fresh reload picks up latest state
    organizer.tab("rsvps")
    organizer.deny_rsvp("Zine Friend")
    attendee.unlock_by_stego_png(handle.attendee_card_png(key), expect_unlock=False)
    # Rejected: stays on the door entry, event page never appears.
    assert attendee.page.locator("#join-views .ep-title").count() == 0
    assert attendee.page.locator("#join-event:not([hidden])").count() == 0


def test_approved_rsvp_unlocks_and_content_blocks_surface(
    organizer_context, attendee_context, server
):
    """The regression lock for the content-never-rendered bug: approved
    RSVP shortcut 'Open the event now' lazily fetches the board."""
    organizer = OrganizerPage(organizer_context.new_page(), server.base_url)
    handle = organizer.create_event("Print Run", "One-night run.")
    del handle  # workspace ref unused: the funnel link drives the flow below
    organizer.post_bulletin("Logistics", BLOCK_TEXT)
    # Auto-approve 1 means the RSVP result page is already approved, which is
    # the state whose "Open the event now" shortcut skipped content (the bug).
    funnel = organizer.set_gate_settings(auto_approve=1)
    attendee = AttendeePage(attendee_context.new_page(), server.base_url)
    attendee.rsvp(funnel, name="Print Pal")
    attendee.unlock_from_rsvp_result()
    attendee.expect_event_title("Print Run")
    # The approved shortcut passes no cached board: the lazy fetch must fill
    # it in or the post never surfaces (the bug this locks down).
    attendee.page.locator("#ep-board .bulletin-card", has_text="Logistics").wait_for(timeout=10_000)
    attendee.watcher.expect_clean()


def test_revoked_rsvp_key_shows_revoked_in_queue(organizer_context, attendee_context, server):
    """An approved RSVP's access key is named after the attendee, and when the
    key is revoked the RSVP queue reflects it as Revoked, not Approved."""
    organizer = OrganizerPage(organizer_context.new_page(), server.base_url)
    organizer.create_event("Gate Audit", "Trace the key.")
    funnel = organizer.set_gate_settings()  # manual gate
    attendee = AttendeePage(attendee_context.new_page(), server.base_url)
    attendee.rsvp(funnel, name="Pat Pal")
    attendee.rsvp_key()
    organizer.approve_rsvp("Pat Pal")
    # The access key carries the attendee's name, not 'unnamed key'.
    organizer.tab("keys")
    expect(organizer.page.locator(".key-detail-row", has_text="Pat Pal")).to_have_count(1)
    # Revoking the key flips the RSVP queue row to Revoked.
    organizer.revoke_key()
    organizer.tab("rsvps")
    row = organizer.page.locator(".key-detail-row", has_text="Pat Pal")
    expect(row.locator(".badge-revoked")).to_be_visible()
    organizer.watcher.expect_clean()


def test_stego_png_invite_unlock(organizer_context, attendee_context, server, tmp_path):
    organizer = OrganizerPage(organizer_context.new_page(), server.base_url)
    organizer.create_event("Stego Salon", "Pixels as proof.")
    card = tmp_path / "invite.png"
    organizer.mint_key_and_card(card, "Salon Guest")
    assert card.exists() and card.stat().st_size > 0
    attendee = AttendeePage(attendee_context.new_page(), server.base_url)
    attendee.unlock_by_stego_png(card)
    attendee.expect_event_title("Stego Salon")
    attendee.watcher.expect_clean()


def test_queue_row_shows_attendee_message(organizer_context, attendee_context, server):
    """D3: the message an attendee brings is quoted in the queue row."""
    organizer = OrganizerPage(organizer_context.new_page(), server.base_url)
    handle = organizer.create_event("Message Pipe", "Say it with your RSVP.")
    funnel = organizer.set_gate_settings()
    attendee = AttendeePage(attendee_context.new_page(), server.base_url)
    attendee.rsvp(funnel, name="Quote Seeker", message="Bring the big kettle.")
    organizer.open_workspace(handle)
    organizer.tab("board")
    organizer.tab("rsvps")
    row = organizer.page.locator(".key-detail-row", has_text="Quote Seeker")
    expect(row.locator(".kd-msg")).to_contain_text("Bring the big kettle.")
    organizer.watcher.expect_clean()


def test_gate_settings_passphrase_round_trip(organizer_context, attendee_context, server):
    """D7: a passphrase question gates the funnel, then removing it reopens."""
    organizer = OrganizerPage(organizer_context.new_page(), server.base_url)
    handle = organizer.create_event("Password Parlor", "Knock twice.")
    organizer.tab("board")
    organizer.tab("rsvps")
    organizer.page.click("#rsvp-knock-add")
    card = organizer.page.locator(".knock-q").nth(0)
    card.locator(".knock-type").select_option("passphrase")
    card = organizer.page.locator(".knock-q").nth(0)
    card.locator(".knock-prompt").fill("Passphrase")
    card.locator(".knock-passphrase").fill("sesame")
    with organizer.page.expect_response(
        lambda r: r.url.endswith("/rsvp/settings") and r.request.method == "POST"
    ) as info:
        organizer.page.click("#rsvp-settings-btn")
    assert info.value.ok
    expect(organizer.page.locator(".toast", has_text="RSVP gate updated.")).to_be_visible()
    organizer.page.wait_for_timeout(400)
    funnel = organizer.page.locator(".keycode-full .keycode").inner_text().strip()

    attendee = AttendeePage(attendee_context.new_page(), server.base_url)
    attendee.watcher.allow_http = (400,)  # a wrong passphrase is a 400 by design
    attendee.page.goto(funnel)
    attendee.page.reload()
    attendee.page.locator("#knock-form").wait_for(state="visible")
    attendee.page.locator("#knock-form .knock-passphrase").fill("antlers")
    attendee.page.click("#knock-btn")
    expect(attendee.page.locator("#knock-note")).to_contain_text("not the knock")
    attendee.page.locator("#knock-form .knock-passphrase").fill("sesame")
    attendee.page.click("#knock-btn")
    attendee.page.locator("#rsvp-form").wait_for(state="visible")
    attendee.page.fill("#rsvp-name", "Right Knock")
    attendee.page.click("#rsvp-form button[type=submit]")
    attendee.page.locator("#card-preview").wait_for(state="visible", timeout=15_000)
    attendee.rsvp_key()  # key arrives via POST response, not rendered text
    expect(attendee.page.locator("#rsvp-views .kc-value")).to_have_count(0)
    expect(attendee.page.locator("#rsvp-views #rsvp-copy")).to_have_count(0)
    # Removing the question + saving opens the funnel again.
    organizer.open_workspace(handle)
    organizer.tab("board")
    organizer.tab("rsvps")
    organizer.page.locator(".knock-q [data-knock-remove]").click()
    with organizer.page.expect_response(
        lambda r: r.url.endswith("/rsvp/settings") and r.request.method == "POST"
    ) as info:
        organizer.page.click("#rsvp-settings-btn")
    assert info.value.ok
    expect(organizer.page.locator(".toast", has_text="RSVP gate updated.")).to_be_visible()
    attendee.rsvp(f"{server.base_url}/#/rsvp/{handle.event_id}", name="No Gate Needed")
    organizer.watcher.expect_clean()
    attendee.watcher.expect_clean()


def test_decided_rsvp_row_is_final(organizer_context, attendee_context, server):
    """D8: an approved row shows its decision and no more Approve button —
    the queue can't double-grant."""
    organizer = OrganizerPage(organizer_context.new_page(), server.base_url)
    handle = organizer.create_event("Single Grant", "One yes per friend.")
    funnel = organizer.set_gate_settings()
    attendee = AttendeePage(attendee_context.new_page(), server.base_url)
    attendee.rsvp(funnel, name="Once Only")
    organizer.open_workspace(handle)
    organizer.tab("board")
    organizer.tab("rsvps")
    organizer.approve_rsvp("Once Only")
    organizer.tab("board")
    organizer.tab("rsvps")
    row = organizer.page.locator('.key-detail-row:has-text("Once Only")')
    expect(row.locator(".badge-active")).to_contain_text("Approved")
    expect(row.locator('[data-act="approve"]')).to_have_count(0)
    expect(row.locator(".kd-sub")).to_contain_text("decided")
    organizer.watcher.expect_clean()


def test_funnel_url_uses_slug(organizer_context, server):
    """The RSVP share link uses the event's human-readable slug, not the raw id."""
    org = OrganizerPage(organizer_context.new_page(), server.base_url)
    org.create_event("Kitchen Table Rundown", "A cozy one.")
    funnel = org.set_gate_settings()
    assert "/#/rsvp/" in funnel
    hash_part = funnel.split("#")[1]
    assert "event_" not in hash_part, f"share link still uses a raw event id: {funnel}"
    org.watcher.expect_clean()
