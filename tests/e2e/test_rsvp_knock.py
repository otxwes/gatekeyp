"""RSVP knock: organizer-configured insider questions gate the funnel."""

import pytest
from pages import AttendeePage, OrganizerPage
from playwright.sync_api import expect

pytestmark = pytest.mark.e2e

MEDIA_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n\x2d\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _save_gate(organizer: OrganizerPage) -> None:
    """Click save and wait for the settings POST + the re-render it triggers."""
    with organizer.page.expect_response(
        lambda r: r.url.endswith("/rsvp/settings") and r.request.method == "POST"
    ) as info:
        organizer.page.click("#rsvp-settings-btn")
    assert info.value.ok
    organizer.page.wait_for_timeout(400)


def _share_link(organizer: OrganizerPage) -> str:
    return organizer.page.locator(".keycode-full .keycode").inner_text().strip()


def test_knock_screen_gates_and_unlocks(  # noqa: PLR0915 - full browser journey
    organizer_context, attendee_context, server, tmp_path
):
    """Wrong answers are refused; right answers reveal the page + form."""
    organizer = OrganizerPage(organizer_context.new_page(), server.base_url)
    handle = organizer.create_event("Knock Club", "Secret supper.")
    png = tmp_path / "poster.png"
    png.write_bytes(MEDIA_PNG)
    organizer.upload_flyer(png)
    organizer.tab("rsvps")

    organizer.page.click("#rsvp-knock-add")
    first = organizer.page.locator(".knock-q").nth(0)
    first.locator(".knock-prompt").fill("Who invited you?")
    first.locator(".knock-answers").fill("mira\njo")

    organizer.page.click("#rsvp-knock-add")
    second = organizer.page.locator(".knock-q").nth(1)
    second.locator(".knock-type").select_option("choice")
    second = organizer.page.locator(".knock-q").nth(1)
    second.locator(".knock-prompt").fill("Which night?")
    options = second.locator(".knock-option-label")
    options.nth(0).fill("Friday")
    options.nth(1).fill("Sunday")
    second.locator(".knock-correct").nth(0).check()
    _save_gate(organizer)
    expect(organizer.page.locator(".knock-q")).to_have_count(2)
    funnel = _share_link(organizer)

    attendee = AttendeePage(attendee_context.new_page(), server.base_url)
    attendee.page.goto(funnel)
    attendee.page.reload()
    attendee.page.locator("#knock-form").wait_for(state="visible")
    expect(attendee.page.locator(".ep-title")).to_have_text("Knock Club")
    expect(attendee.page.locator("#rsvp-form")).to_have_count(0)
    expect(attendee.page.locator("img.event-flyer")).to_have_count(0)
    assert "Secret supper." not in attendee.page.content()

    attendee.watcher.allow_http = (400,)
    attendee.page.locator("#knock-form input[type=text]").fill("wrong")
    attendee.page.locator("#knock-form input[type=radio]").nth(1).check()
    attendee.page.click("#knock-btn")
    expect(attendee.page.locator("#knock-note")).to_contain_text("not the knock")

    attendee.page.locator("#knock-form input[type=text]").fill("  MIRA ")
    attendee.page.locator("#knock-form input[type=radio]").nth(0).check()
    attendee.page.click("#knock-btn")
    attendee.page.locator("#rsvp-form").wait_for(state="visible")
    expect(attendee.page.locator("img.event-flyer")).to_be_visible()
    attendee.page.fill("#rsvp-name", "Knock Guest")
    attendee.page.click("#rsvp-form button[type=submit]")
    attendee.page.locator("#card-preview").wait_for(state="visible", timeout=15_000)

    attendee.page.reload()
    attendee.page.locator("#rsvp-form").wait_for(state="visible")
    expect(attendee.page.locator("#knock-form")).to_have_count(0)

    direct = attendee.page.request.get(f"{server.base_url}/api/events/{handle.event_id}/rsvp/flyer")
    assert direct.status == 403
    organizer.watcher.expect_clean()
    attendee.watcher.expect_clean()


def test_organizer_edit_invalidates_and_clear_restores(
    organizer_context, attendee_context, server, tmp_path
):
    """Editing the knock re-asks; clearing it restores the public page."""
    organizer = OrganizerPage(organizer_context.new_page(), server.base_url)
    handle = organizer.create_event("Edit Knock", "Keep the room.")
    png = tmp_path / "poster.png"
    png.write_bytes(MEDIA_PNG)
    organizer.upload_flyer(png)
    organizer.tab("rsvps")
    expect(organizer.page.locator("#rsvp-settings-form .field-hint")).to_contain_text(
        "These questions are public"
    )
    organizer.page.click("#rsvp-knock-add")
    card = organizer.page.locator(".knock-q").nth(0)
    card.locator(".knock-prompt").fill("Who invited you?")
    card.locator(".knock-answers").fill("mira")
    _save_gate(organizer)

    settings = organizer.page.request.get(
        f"{server.base_url}/api/events/{handle.event_id}/rsvp/settings",
        params={"key": handle.organizer_key},
    ).text()
    assert "mira" not in settings
    expect(organizer.page.locator(".knock-answers")).to_have_value("")
    expect(organizer.page.locator(".knock-q .field-hint")).to_contain_text("Answers set")
    assert "mira" not in organizer.page.locator("#rsvp-knock-list").inner_text()
    funnel = _share_link(organizer)

    attendee = AttendeePage(attendee_context.new_page(), server.base_url)
    attendee.page.goto(funnel)
    attendee.page.reload()
    attendee.page.locator("#knock-form").wait_for(state="visible")
    attendee.page.locator("#knock-form input[type=text]").fill("mira")
    attendee.page.click("#knock-btn")
    attendee.page.locator("#rsvp-form").wait_for(state="visible")

    card = organizer.page.locator(".knock-q").nth(0)
    card.locator(".knock-prompt").fill("Who really invited you?")
    card.locator(".knock-answers").fill("jo")
    _save_gate(organizer)

    attendee.page.reload()
    attendee.page.locator("#knock-form").wait_for(state="visible")
    expect(attendee.page.locator("#rsvp-form")).to_have_count(0)

    organizer.page.locator(".knock-q [data-knock-remove]").click()
    _save_gate(organizer)
    expect(organizer.page.locator(".knock-q")).to_have_count(0)

    attendee.page.reload()
    attendee.page.locator("#rsvp-form").wait_for(state="visible")
    expect(attendee.page.locator("#knock-form")).to_have_count(0)
    flyer = attendee.page.request.get(f"{server.base_url}/api/events/{handle.event_id}/rsvp/flyer")
    assert flyer.status == 200
    assert flyer.headers["cache-control"] == "public, max-age=86400"
    organizer.watcher.expect_clean()
    attendee.watcher.expect_clean()


def test_stale_token_shows_knock_screen(organizer_context, attendee_context, server):
    """A tampered token in sessionStorage is cleared and the knock is asked."""
    organizer = OrganizerPage(organizer_context.new_page(), server.base_url)
    organizer.create_event("Stale Token", "No sneaking in.")
    organizer.tab("rsvps")
    organizer.page.click("#rsvp-knock-add")
    card = organizer.page.locator(".knock-q").nth(0)
    card.locator(".knock-prompt").fill("Who invited you?")
    card.locator(".knock-answers").fill("mira")
    _save_gate(organizer)
    funnel = _share_link(organizer)
    segment = funnel.rsplit("#/rsvp/", 1)[1]

    attendee = AttendeePage(attendee_context.new_page(), server.base_url)
    attendee.page.goto(funnel)
    attendee.page.evaluate(
        "([key, value]) => sessionStorage.setItem(key, value)",
        [f"gkp_knock_{segment}", "v1.tampered.token"],
    )
    attendee.page.reload()
    attendee.page.locator("#knock-form").wait_for(state="visible")
    stored = attendee.page.evaluate("(key) => sessionStorage.getItem(key)", f"gkp_knock_{segment}")
    assert stored is None
    expect(attendee.page.locator("img.event-flyer")).to_have_count(0)
    organizer.watcher.expect_clean()
    attendee.watcher.expect_clean()
