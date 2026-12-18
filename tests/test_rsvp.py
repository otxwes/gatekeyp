# Copyright (c) 2026 gatekeyp contributors

"""Tests for the RSVP funnel: service, routes, gateway gate and wipe behavior."""

import json
import os
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from src.api.gateway import Gateway
from src.api.server import create_app
from src.core.content_manager import ContentManager
from src.core.event_lifecycle import EventLifecycleManager
from src.core.key_manager import KeyManager
from src.db.database_handler import DatabaseHandler
from src.rsvp.service import (
    MAX_DISPLAY_NAME_LENGTH,
    RsvpGoneError,
    RsvpNotFoundError,
    RsvpRateLimiter,
    RsvpService,
    RsvpValidationError,
)
from tests import card_ref

TEST_ORGANIZER_KEY = Fernet.generate_key().decode()
TEST_HMAC_SECRET = "test-hmac-secret-for-unit-tests-only-1234567890"

# A minimal valid 1x1 PNG (stand-in for an uploaded event flyer).
_FLYER_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n\x2d\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)

os.environ.setdefault("GATEKEYP_ORGANIZER_KEY", TEST_ORGANIZER_KEY)
os.environ.setdefault("GATEKEYP_HMAC_SECRET", TEST_HMAC_SECRET)


class _FakeClock:
    """Advanceable clock standing in for datetime.now(UTC)."""

    def __init__(self, start: datetime) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def timestamp(self) -> float:
        """The current fake time as a POSIX timestamp."""
        return self.now.timestamp()

    def advance(self, **kwargs: object) -> None:
        self.now += timedelta(**kwargs)


@pytest.fixture
def db():
    """Create an in-memory database for testing."""
    database = DatabaseHandler(db_path=":memory:", organizer_key=TEST_ORGANIZER_KEY)
    yield database
    database.close()


@pytest.fixture
def key_manager(db):
    """Create a KeyManager with the test database."""
    return KeyManager(db=db, hmac_secret=TEST_HMAC_SECRET)


@pytest.fixture
def content_manager(db, key_manager):
    """Create a ContentManager with the test database."""
    return ContentManager(db=db, key_manager=key_manager)


@pytest.fixture
def lifecycle(db, key_manager, content_manager):
    """Create an EventLifecycleManager with the test database."""
    return EventLifecycleManager(db=db, key_manager=key_manager, content_manager=content_manager)


@pytest.fixture
def clock():
    """A controllable clock for expiry tests."""
    return _FakeClock(datetime.now(UTC))


@pytest.fixture
def rsvp(db, key_manager, lifecycle, clock):
    """Create an RsvpService wired to the fake clock."""
    return RsvpService(db=db, key_manager=key_manager, lifecycle=lifecycle, clock=clock)


def _make_event(lifecycle: EventLifecycleManager, title: str = "Launch") -> dict:
    """Create a standard event and return its metadata (organizer_key included)."""
    return lifecycle.create_event(title, "A test event", "org_1")


def _key_hash(rsvp_service: RsvpService, raw_access_key: str) -> str:
    """Hash a `local:` access key the way storage does."""
    return rsvp_service.key_manager.hash_key(raw_access_key.removeprefix("local:"))


def _set_flyer_over_http(client: TestClient, created: dict) -> str:
    """Organizer flow over HTTP: upload a flyer asset, point the event at it."""
    uploaded = client.post(
        f"/api/events/{created['event_id']}/media",
        params={"key": created["organizer_key"]},
        files={"file": ("flyer.png", _FLYER_BYTES, "image/png")},
    )
    assert uploaded.status_code == 200, uploaded.text
    asset_id = uploaded.json()["id"]
    set_flyer = client.post(
        f"/api/events/{created['event_id']}/flyer",
        json={"organizer_key": created["organizer_key"], "asset_id": asset_id},
    )
    assert set_flyer.status_code == 200, set_flyer.text
    return asset_id


def _upload_media_over_http(
    client: TestClient, created: dict, *, filename: str = "card.png"
) -> str:
    """Upload an image asset to the event and return its id."""
    uploaded = client.post(
        f"/api/events/{created['event_id']}/media",
        params={"key": created["organizer_key"]},
        files={"file": (filename, _FLYER_BYTES, "image/png")},
    )
    assert uploaded.status_code == 200, uploaded.text
    return uploaded.json()["id"]


def _set_card_style_over_http(client: TestClient, created: dict, style: dict):
    """Set the event card style through the organizer route."""
    response = client.post(
        f"/api/events/{created['event_id']}/rsvp/card-style",
        json={"organizer_key": created["organizer_key"], "style": style},
    )
    assert response.status_code == 200, response.text
    return response


def _oid(n: int = 1) -> str:
    """A well-formed 32-hex choice option id."""
    return "o_" + f"{n:032x}"


def _short_q(prompt: str = "Who invited you?", answers=None, qid: str | None = None) -> dict:
    """A short-answer knock question payload."""
    payload: dict = {"type": "short_answer", "prompt": prompt}
    if qid:
        payload["id"] = qid
    if answers is not None:
        payload["answers"] = answers
    return payload


def _choice_q(
    prompt: str = "Which night?",
    labels: tuple[str, ...] = ("Friday", "Sunday"),
    correct_index: int = 0,
    qid: str | None = None,
) -> dict:
    """A single-choice knock question payload with well-formed option ids."""
    options = [{"id": _oid(i + 1), "label": label} for i, label in enumerate(labels)]
    payload: dict = {
        "type": "choice",
        "prompt": prompt,
        "options": options,
        "correct": options[correct_index]["id"],
    }
    if qid:
        payload["id"] = qid
    return payload


def _set_knock_over_http(client: TestClient, created: dict, questions: list[dict]):
    """Set the event's knock through the organizer settings route."""
    return client.post(
        f"/api/events/{created['event_id']}/rsvp/settings",
        json={"organizer_key": created["organizer_key"], "knock": questions},
    )


def _knock_token_over_http(client: TestClient, event_id: str, answers: dict) -> str:
    """Pass the knock over HTTP and return the unlock token."""
    response = client.post(f"/api/events/{event_id}/rsvp/knock", json={"answers": answers})
    assert response.status_code == 200, response.text
    return response.json()["knock_token"]


class TestSubmitRsvp:
    """Attendee submissions pre-mint grant-free keys, shown exactly once."""

    def test_pending_by_default_with_pre_minted_key(self, rsvp, lifecycle):
        """Default gate: pending status, key returned once, only HMAC stored."""
        created = _make_event(lifecycle)
        result = rsvp.submit_rsvp(created["event_id"], "Ada Lovelace", contact="ada@example.com")

        assert result["status"] == "pending"
        assert result["access_key"].startswith("local:")
        row = rsvp.db.get_rsvp(result["rsvp_id"])
        assert row["status"] == "pending"
        assert row["key_hash"] == _key_hash(rsvp, result["access_key"])
        assert result["access_key"] not in str(row)

    def test_pending_key_has_no_grants(self, rsvp, lifecycle):
        """A pending key unlocks nothing — not even the event row."""
        created = _make_event(lifecycle)
        result = rsvp.submit_rsvp(created["event_id"], "Ada")
        grants = rsvp.db.get_content_ids_for_key(_key_hash(rsvp, result["access_key"]))
        assert grants == []

    def test_name_is_required(self, rsvp, lifecycle):
        """Whitespace-only names are rejected."""
        created = _make_event(lifecycle)
        with pytest.raises(RsvpValidationError, match="name"):
            rsvp.submit_rsvp(created["event_id"], "   ")

    def test_name_length_is_capped(self, rsvp, lifecycle):
        """Names beyond the display cap are rejected."""
        created = _make_event(lifecycle)
        with pytest.raises(RsvpValidationError, match="too long"):
            rsvp.submit_rsvp(created["event_id"], "A" * (MAX_DISPLAY_NAME_LENGTH + 1))

    def test_contact_length_is_capped(self, rsvp, lifecycle):
        """Contacts beyond the contact cap are rejected."""
        created = _make_event(lifecycle)
        with pytest.raises(RsvpValidationError, match="too long"):
            rsvp.submit_rsvp(created["event_id"], "Ada", contact="x" * 257)

    def test_non_string_name_is_rejected(self, rsvp, lifecycle):
        """JSON junk (numbers, objects) fails validation instead of crashing."""
        created = _make_event(lifecycle)
        with pytest.raises(RsvpValidationError):
            rsvp.submit_rsvp(created["event_id"], 12345)

    def test_contact_is_encrypted_at_rest(self, rsvp, lifecycle):
        """The contact column never holds the plaintext email."""
        created = _make_event(lifecycle)
        result = rsvp.submit_rsvp(created["event_id"], "Ada", contact="ada@example.com")
        rsvp.db.cursor.execute("SELECT contact FROM rsvps WHERE rsvp_id = ?", (result["rsvp_id"],))
        stored = rsvp.db.cursor.fetchone()[0]
        assert "ada@example.com" not in stored
        assert rsvp.db.get_rsvp(result["rsvp_id"])["contact"] == "ada@example.com"

    def test_unknown_event_is_not_found(self, rsvp):
        """RSVPs to unknown events fail with a not-found error."""
        with pytest.raises(RsvpNotFoundError):
            rsvp.submit_rsvp("event_nope", "Ada")

    def test_ended_event_is_gone(self, rsvp, lifecycle):
        """Wiped events raise the gone error (tombstone only)."""
        created = _make_event(lifecycle)
        rsvp.db.wipe_event(created["event_id"])
        with pytest.raises(RsvpGoneError):
            rsvp.submit_rsvp(created["event_id"], "Ada")

    def test_passphrase_gate_fails_closed(self, rsvp, lifecycle):
        """With the gate on, missing or wrong passphrases never mint access."""
        created = _make_event(lifecycle)
        rsvp.update_rsvp_settings(created["organizer_key"], created["event_id"], passphrase="pw")
        with pytest.raises(RsvpValidationError, match="passphrase"):
            rsvp.submit_rsvp(created["event_id"], "Ada")
        with pytest.raises(RsvpValidationError, match="not correct"):
            rsvp.submit_rsvp(created["event_id"], "Ada", passphrase="wrong")
        ok = rsvp.submit_rsvp(created["event_id"], "Ada", passphrase="pw")
        assert ok["status"] == "pending"


class TestAutoApprove:
    """The dial auto-approves the first N submissions, then goes manual."""

    def test_first_n_approved_then_pending(self, rsvp, lifecycle):
        """Dial of 1: the first submission is approved, later ones pending."""
        created = _make_event(lifecycle)
        rsvp.update_rsvp_settings(created["organizer_key"], created["event_id"], auto_approve=1)
        first = rsvp.submit_rsvp(created["event_id"], "First")
        second = rsvp.submit_rsvp(created["event_id"], "Second")
        assert first["status"] == "approved"
        assert second["status"] == "pending"

    def test_auto_approved_key_is_granted(self, rsvp, lifecycle):
        """An auto-approved RSVP's key is wired to the event and its content."""
        created = _make_event(lifecycle)
        lifecycle.add_content_block(created["organizer_key"], created["event_id"], "location", "x")
        rsvp.update_rsvp_settings(created["organizer_key"], created["event_id"], auto_approve=2)
        first = rsvp.submit_rsvp(created["event_id"], "First")
        grants = rsvp.db.get_content_ids_for_key(_key_hash(rsvp, first["access_key"]))
        granted = {g["content_id"] for g in grants}
        assert created["event_id"] in granted
        block_id = rsvp.db.list_content_blocks_for_event(created["event_id"])[0]["id"]
        assert block_id in granted


class TestDecide:
    """Organizer decisions stamp the row and wire (or cut) the key."""

    def test_approve_grants_event_and_content(self, rsvp, lifecycle):
        """Approve stamps the row and grants the key to event and blocks."""
        created = _make_event(lifecycle)
        block = lifecycle.add_content_block(
            created["organizer_key"], created["event_id"], "location", "x"
        )
        result = rsvp.submit_rsvp(created["event_id"], "Ada")
        rsvp.decide(created["organizer_key"], created["event_id"], result["rsvp_id"], "approve")

        row = rsvp.db.get_rsvp(result["rsvp_id"])
        assert row["status"] == "approved"
        assert row["decided_at"] is not None
        grants = {g["content_id"] for g in rsvp.db.get_content_ids_for_key(row["key_hash"])}
        assert created["event_id"] in grants
        assert block["id"] in grants

    def test_approve_is_idempotent(self, rsvp, lifecycle):
        """Approving an approved RSVP changes nothing (links are ignored)."""
        created = _make_event(lifecycle)
        result = rsvp.submit_rsvp(created["event_id"], "Ada")
        rsvp.decide(created["organizer_key"], created["event_id"], result["rsvp_id"], "approve")
        rsvp.decide(created["organizer_key"], created["event_id"], result["rsvp_id"], "approve")
        assert rsvp.db.get_rsvp(result["rsvp_id"])["status"] == "approved"

    def test_deny_revokes_key(self, rsvp, lifecycle):
        """Deny stamps the row and voids the pre-minted key."""
        created = _make_event(lifecycle)
        result = rsvp.submit_rsvp(created["event_id"], "Ada")
        rsvp.decide(created["organizer_key"], created["event_id"], result["rsvp_id"], "deny")

        row = rsvp.db.get_rsvp(result["rsvp_id"])
        assert row["status"] == "denied"
        assert row["decided_at"] is not None
        validation = rsvp.key_manager.validate_key(result["access_key"])
        assert validation["status"] == "invalid"

    def test_approve_after_deny_is_rejected(self, rsvp, lifecycle):
        """A denied RSVP cannot be revived; a new submission mints a new key."""
        created = _make_event(lifecycle)
        result = rsvp.submit_rsvp(created["event_id"], "Ada")
        rsvp.decide(created["organizer_key"], created["event_id"], result["rsvp_id"], "deny")
        with pytest.raises(RsvpValidationError, match="denied"):
            rsvp.decide(created["organizer_key"], created["event_id"], result["rsvp_id"], "approve")

    def test_unknown_rsvp_is_not_found(self, rsvp, lifecycle):
        """Deciding an RSVP that does not exist (or belongs elsewhere) is 404."""
        created = _make_event(lifecycle)
        with pytest.raises(RsvpNotFoundError):
            rsvp.decide(created["organizer_key"], created["event_id"], "rsvp_nope", "approve")

    def test_rsvp_from_another_event_is_not_found(self, rsvp, lifecycle):
        """An RSVP id for event A cannot be decided through event B's gate."""
        first = _make_event(lifecycle, "First")
        second = _make_event(lifecycle, "Second")
        result = rsvp.submit_rsvp(first["event_id"], "Ada")
        with pytest.raises(RsvpNotFoundError):
            rsvp.decide(second["organizer_key"], second["event_id"], result["rsvp_id"], "approve")

    def test_bad_decision_value_is_rejected(self, rsvp, lifecycle):
        """Anything but approve/deny fails validation."""
        created = _make_event(lifecycle)
        result = rsvp.submit_rsvp(created["event_id"], "Ada")
        with pytest.raises(RsvpValidationError, match="approve"):
            rsvp.decide(created["organizer_key"], created["event_id"], result["rsvp_id"], "maybe")

    def test_unauthorized_organizer_key_is_rejected(self, rsvp, lifecycle):
        """A organizer key for another event cannot decide this event's RSVPs."""
        created = _make_event(lifecycle)
        other = _make_event(lifecycle, "Other")
        result = rsvp.submit_rsvp(created["event_id"], "Ada")
        with pytest.raises(RsvpValidationError, match="grant access"):
            rsvp.decide(other["organizer_key"], created["event_id"], result["rsvp_id"], "approve")


class TestSettings:
    """The organizer gate: passphrase hash + auto-approve dial."""

    def test_defaults_are_off(self, rsvp, lifecycle):
        """A fresh event requires no passphrase and approves nothing."""
        created = _make_event(lifecycle)
        settings = rsvp.get_rsvp_settings(created["organizer_key"], created["event_id"])
        assert settings == {
            "passphrase_required": False,
            "auto_approve": None,
            "card_style": {"type": "none"},
            "flyer_asset_id": None,
            "knock_required": False,
            "knock": {"questions": []},
        }

    def test_passphrase_is_stored_hashed(self, rsvp, lifecycle):
        """Setting a passphrase stores a hash that differs from the secret."""
        created = _make_event(lifecycle)
        rsvp.update_rsvp_settings(created["organizer_key"], created["event_id"], passphrase="pw")
        raw = rsvp.db.cursor.execute(
            "SELECT rsvp_passphrase_hash FROM events WHERE event_id = ?",
            (created["event_id"],),
        ).fetchone()[0]
        assert raw != "pw"
        settings = rsvp.get_rsvp_settings(created["organizer_key"], created["event_id"])
        assert settings["passphrase_required"] is True

    def test_passphrase_can_be_cleared(self, rsvp, lifecycle):
        """An empty passphrase clears the gate."""
        created = _make_event(lifecycle)
        rsvp.update_rsvp_settings(created["organizer_key"], created["event_id"], passphrase="pw")
        rsvp.update_rsvp_settings(created["organizer_key"], created["event_id"], passphrase="")
        settings = rsvp.get_rsvp_settings(created["organizer_key"], created["event_id"])
        assert settings["passphrase_required"] is False

    def test_auto_approve_roundtrip(self, rsvp, lifecycle):
        """Integer dials are stored and read back."""
        created = _make_event(lifecycle)
        rsvp.update_rsvp_settings(created["organizer_key"], created["event_id"], auto_approve=5)
        settings = rsvp.get_rsvp_settings(created["organizer_key"], created["event_id"])
        assert settings["auto_approve"] == 5

    def test_auto_approve_bounds(self, rsvp, lifecycle):
        """Dials outside [0, 100000] and booleans are rejected."""
        created = _make_event(lifecycle)
        for bad in (-1, 100001, True):
            with pytest.raises(RsvpValidationError):
                rsvp.update_rsvp_settings(
                    created["organizer_key"], created["event_id"], auto_approve=bad
                )

    def test_unauthorized_organizer_key_is_rejected(self, rsvp, lifecycle):
        """Only a key granting access to the event can read its settings."""
        created = _make_event(lifecycle)
        other = _make_event(lifecycle, "Other")
        with pytest.raises(RsvpValidationError, match="grant access"):
            rsvp.get_rsvp_settings(other["organizer_key"], created["event_id"])


class TestCardStyle:
    """The organizer-chosen invite-card style (none/preset/flyer/image)."""

    def test_presets_match_the_card_renderer_registry(self):
        """The server's preset list is the renderer's list minus 'none'."""
        from src.rsvp.service import CARD_COVER_PRESETS

        assert set(CARD_COVER_PRESETS) == set(card_ref.COVER_PRESET_IDS) - {"none"}

    def test_defaults_to_none(self, rsvp, lifecycle):
        """A fresh event has no card style and no flyer."""
        created = _make_event(lifecycle)
        settings = rsvp.get_rsvp_settings(created["organizer_key"], created["event_id"])
        assert settings["card_style"] == {"type": "none"}
        assert settings["flyer_asset_id"] is None
        assert rsvp.get_public_view(created["event_id"])["event"]["card_style"] == {"type": "none"}

    def test_preset_roundtrip(self, rsvp, lifecycle):
        """A preset is stored, returned by settings, and exposed publicly."""
        created = _make_event(lifecycle)
        result = rsvp.update_rsvp_card_style(
            created["organizer_key"],
            created["event_id"],
            {"type": "preset", "id": "hatch"},
        )
        assert result == {
            "event_id": created["event_id"],
            "card_style": {"type": "preset", "id": "hatch"},
        }
        settings = rsvp.get_rsvp_settings(created["organizer_key"], created["event_id"])
        assert settings["card_style"] == {"type": "preset", "id": "hatch"}
        view = rsvp.get_public_view(created["event_id"])
        assert view["event"]["card_style"] == {"type": "preset", "id": "hatch"}

    def test_submit_response_carries_the_current_card_style(self, rsvp, lifecycle):
        """The submission response carries the style at submit time, so a
        funnel page loaded before an organizer edit still gets the new look."""
        created = _make_event(lifecycle)
        rsvp.update_rsvp_card_style(
            created["organizer_key"],
            created["event_id"],
            {"type": "preset", "id": "dots"},
        )
        result = rsvp.submit_rsvp(created["event_id"], "Ada")
        assert result["card_style"] == {"type": "preset", "id": "dots"}

    def test_none_clears_the_style(self, rsvp, lifecycle):
        """Selecting None clears the event style."""
        created = _make_event(lifecycle)
        rsvp.update_rsvp_card_style(
            created["organizer_key"], created["event_id"], {"type": "preset", "id": "dots"}
        )
        result = rsvp.update_rsvp_card_style(
            created["organizer_key"], created["event_id"], {"type": "none"}
        )
        assert result["card_style"] == {"type": "none"}

    def test_flyer_style_tracks_the_event_flyer(self, rsvp, lifecycle):
        """Flyer is dynamic: it uses the event flyer and falls back when removed."""
        created = _make_event(lifecycle)
        asset = lifecycle.content_manager.upload_media(
            input_key=created["organizer_key"],
            event_id=created["event_id"],
            filename="flyer.png",
            mime_type="image/png",
            data=_FLYER_BYTES,
        )
        lifecycle.set_flyer(created["organizer_key"], created["event_id"], asset["id"])
        result = rsvp.update_rsvp_card_style(
            created["organizer_key"], created["event_id"], {"type": "flyer"}
        )
        assert result["card_style"] == {"type": "flyer"}
        settings = rsvp.get_rsvp_settings(created["organizer_key"], created["event_id"])
        assert settings["flyer_asset_id"] == asset["id"]
        assert rsvp.get_public_view(created["event_id"])["event"]["card_style"] == {"type": "flyer"}

        lifecycle.set_flyer(created["organizer_key"], created["event_id"], None)
        assert rsvp.get_public_view(created["event_id"])["event"]["card_style"] == {"type": "none"}

    def test_flyer_without_a_flyer_is_rejected(self, rsvp, lifecycle):
        """You cannot select Flyer when the event has no flyer."""
        created = _make_event(lifecycle)
        with pytest.raises(RsvpValidationError, match="flyer"):
            rsvp.update_rsvp_card_style(
                created["organizer_key"], created["event_id"], {"type": "flyer"}
            )

    def test_image_style_roundtrip_and_cover_asset(self, rsvp, lifecycle):
        """A dedicated image is stored and served as the public cover asset."""
        created = _make_event(lifecycle)
        asset = lifecycle.content_manager.upload_media(
            input_key=created["organizer_key"],
            event_id=created["event_id"],
            filename="card.png",
            mime_type="image/png",
            data=_FLYER_BYTES,
        )
        result = rsvp.update_rsvp_card_style(
            created["organizer_key"],
            created["event_id"],
            {"type": "image", "asset_id": asset["id"]},
        )
        url = f"/api/events/{created['event_id']}/rsvp/card-cover"
        assert result["card_style"] == {"type": "image", "url": url}
        assert rsvp.get_public_view(created["event_id"])["event"]["card_style"] == {
            "type": "image",
            "url": url,
        }
        cover = rsvp.get_card_cover_asset(created["event_id"])
        assert cover["id"] == asset["id"]
        assert cover["data"] == _FLYER_BYTES

    def test_image_style_falls_back_when_asset_is_deleted(self, rsvp, lifecycle):
        """A deleted card image degrades to the classic card, not a broken URL."""
        created = _make_event(lifecycle)
        asset = lifecycle.content_manager.upload_media(
            input_key=created["organizer_key"],
            event_id=created["event_id"],
            filename="card.png",
            mime_type="image/png",
            data=_FLYER_BYTES,
        )
        rsvp.update_rsvp_card_style(
            created["organizer_key"],
            created["event_id"],
            {"type": "image", "asset_id": asset["id"]},
        )
        rsvp.db.delete_media_asset(asset["id"])
        assert rsvp.get_public_view(created["event_id"])["event"]["card_style"] == {"type": "none"}
        with pytest.raises(RsvpNotFoundError):
            rsvp.get_card_cover_asset(created["event_id"])

    def test_image_requires_an_owned_image_asset(self, rsvp, lifecycle):
        """Foreign, missing, and non-image assets are rejected."""
        created = _make_event(lifecycle)
        other = _make_event(lifecycle, "Other")
        foreign = lifecycle.content_manager.upload_media(
            input_key=other["organizer_key"],
            event_id=other["event_id"],
            filename="other.png",
            mime_type="image/png",
            data=_FLYER_BYTES,
        )
        document = lifecycle.content_manager.upload_media(
            input_key=created["organizer_key"],
            event_id=created["event_id"],
            filename="notes.txt",
            mime_type="text/plain",
            data=b"notes",
        )
        for asset_id in (foreign["id"], "asset_nope", document["id"]):
            with pytest.raises(RsvpValidationError, match="image"):
                rsvp.update_rsvp_card_style(
                    created["organizer_key"],
                    created["event_id"],
                    {"type": "image", "asset_id": asset_id},
                )

    def test_unknown_type_and_preset_are_rejected(self, rsvp, lifecycle):
        """Unknown style types and preset ids fail validation."""
        created = _make_event(lifecycle)
        for style in ({"type": "fancy"}, {"type": "preset", "id": "sparkles"}, {}):
            with pytest.raises(RsvpValidationError):
                rsvp.update_rsvp_card_style(created["organizer_key"], created["event_id"], style)

    def test_wrong_organizer_key_is_rejected(self, rsvp, lifecycle):
        """Only the event's organizer key can set its card style."""
        created = _make_event(lifecycle)
        other = _make_event(lifecycle, "Other")
        with pytest.raises(RsvpValidationError, match="grant access"):
            rsvp.update_rsvp_card_style(
                other["organizer_key"], created["event_id"], {"type": "none"}
            )

    def test_cover_asset_is_not_found_for_non_image_styles(self, rsvp, lifecycle):
        """None/preset/flyer have no cover asset to serve."""
        created = _make_event(lifecycle)
        for style in ({"type": "none"}, {"type": "preset", "id": "hatch"}):
            rsvp.update_rsvp_card_style(created["organizer_key"], created["event_id"], style)
            with pytest.raises(RsvpNotFoundError):
                rsvp.get_card_cover_asset(created["event_id"])

    def test_cover_asset_is_gone_after_wipe(self, rsvp, lifecycle):
        """A wiped event's cover route reports gone, not a stale image."""
        created = _make_event(lifecycle)
        asset = lifecycle.content_manager.upload_media(
            input_key=created["organizer_key"],
            event_id=created["event_id"],
            filename="card.png",
            mime_type="image/png",
            data=_FLYER_BYTES,
        )
        rsvp.update_rsvp_card_style(
            created["organizer_key"],
            created["event_id"],
            {"type": "image", "asset_id": asset["id"]},
        )
        rsvp.db.wipe_event(created["event_id"])
        with pytest.raises(RsvpGoneError):
            rsvp.get_card_cover_asset(created["event_id"])


class TestWipe:
    """wipe_event purges RSVP rows and voids every pre-minted key."""

    def test_wipe_purges_rsvps_and_keys(self, rsvp, lifecycle):
        """RSVP rows vanish and their keys stop validating."""
        created = _make_event(lifecycle)
        first = rsvp.submit_rsvp(created["event_id"], "Ada")
        second = rsvp.submit_rsvp(created["event_id"], "Grace")

        counts = rsvp.db.wipe_event(created["event_id"])
        assert counts["rsvps"] == 2
        assert rsvp.db.get_rsvp(first["rsvp_id"]) is None
        assert rsvp.db.get_rsvp(second["rsvp_id"]) is None
        for result in (first, second):
            validation = rsvp.key_manager.validate_key(result["access_key"])
            assert validation["status"] == "invalid"

    def test_wiped_event_answers_gone(self, rsvp, lifecycle):
        """The public view of a wiped event reports the ended state."""
        created = _make_event(lifecycle)
        rsvp.db.wipe_event(created["event_id"])
        view = rsvp.get_public_view(created["event_id"])
        assert view["status"] == "ended"


class TestPublicView:
    """The unauthenticated status endpoint leaks only safe fields."""

    def test_live_event_shape(self, rsvp, lifecycle):
        """Live events expose a nested event summary and the gate flag."""
        created = _make_event(lifecycle)
        view = rsvp.get_public_view(created["event_id"])
        assert view["status"] == "live"
        assert view["event"] == {
            "id": created["event_id"],
            "title": "Launch",
            "description": "A test event",
            "organizer_name": "",
            "flyer_asset_id": None,
            "card_style": {"type": "none"},
        }
        assert view["passphrase_required"] is False

    def test_public_view_flyer_asset_id_when_set(self, rsvp, lifecycle):
        """A set flyer is exposed to the funnel by asset id."""
        created = _make_event(lifecycle)
        asset = lifecycle.content_manager.upload_media(
            input_key=created["organizer_key"],
            event_id=created["event_id"],
            filename="flyer.png",
            mime_type="image/png",
            data=_FLYER_BYTES,
        )
        lifecycle.set_flyer(created["organizer_key"], created["event_id"], asset["id"])
        view = rsvp.get_public_view(created["event_id"])
        assert view["event"]["flyer_asset_id"] == asset["id"]
        by_slug = rsvp.get_public_view_by_slug(created["slug"])
        assert by_slug["event"]["flyer_asset_id"] == asset["id"]

    def test_public_view_includes_organizer_name_when_set(self, rsvp, lifecycle):
        """A named organizer is exposed to attendees on the public view."""
        created = lifecycle.create_event(
            "Launch", "A test event", "org_1", organizer_name="Cellar Collective"
        )
        view = rsvp.get_public_view(created["event_id"])
        assert view["event"]["organizer_name"] == "Cellar Collective"

    def test_public_view_organizer_name_defaults_blank(self, rsvp, lifecycle):
        """Without an organizer name, the public view reports a blank string."""
        created = _make_event(lifecycle)
        view = rsvp.get_public_view(created["event_id"])
        assert view["event"]["organizer_name"] == ""

    def test_public_view_by_slug_includes_organizer_name(self, rsvp, lifecycle):
        """The slug-based public view carries the organizer name too."""
        created = lifecycle.create_event(
            "Launch", "A test event", "org_1", organizer_name="Fog & Fern"
        )
        view = rsvp.get_public_view_by_slug(created["slug"])
        assert view["event"]["organizer_name"] == "Fog & Fern"

    def test_public_view_hides_description_when_toggled_off(self, rsvp, lifecycle):
        """A hidden description is absent from the public view, not blanked."""
        created = _make_event(lifecycle)
        lifecycle.update_event_fields(
            created["organizer_key"], created["event_id"], description_visible=False
        )

        view = rsvp.get_public_view(created["event_id"])

        assert "description" not in view["event"]
        assert view["event"]["title"] == "Launch"

    def test_passphrase_required_flag(self, rsvp, lifecycle):
        """Turning the passphrase gate on is visible to attendees."""
        created = _make_event(lifecycle)
        rsvp.update_rsvp_settings(created["organizer_key"], created["event_id"], passphrase="pw")
        view = rsvp.get_public_view(created["event_id"])
        assert view["passphrase_required"] is True

    def test_unknown_event_is_not_found(self, rsvp):
        """Unknown ids raise the not-found error."""
        with pytest.raises(RsvpNotFoundError):
            rsvp.get_public_view("event_nope")

    def test_get_public_view_by_slug(self, rsvp, lifecycle):
        """A human-readable share slug resolves to the same live public view."""
        created = _make_event(lifecycle)
        view = rsvp.get_public_view_by_slug(created["slug"])
        assert view["status"] == "live"
        assert view["event"]["id"] == created["event_id"]

    def test_get_public_view_by_slug_unknown(self, rsvp):
        """An unknown slug raises the not-found error."""
        with pytest.raises(RsvpNotFoundError):
            rsvp.get_public_view_by_slug("no-such-event")


class TestRsvpRateLimiter:
    """5 submissions per 600 s per client, with an injectable clock."""

    def test_allows_five_then_blocks(self):
        """The fixed window admits exactly max_requests hits."""
        limiter = RsvpRateLimiter()
        for _ in range(5):
            assert limiter.allow("c1")
        assert not limiter.allow("c1")

    def test_clients_are_isolated(self):
        """One client burning the window does not affect another."""
        limiter = RsvpRateLimiter()
        for _ in range(5):
            limiter.allow("c1")
        assert limiter.allow("c2")

    def test_window_rolls_over(self, clock):
        """After the window elapses the client is allowed again."""
        limiter = RsvpRateLimiter(clock=clock.timestamp)
        for _ in range(5):
            assert limiter.allow("c1")
        assert not limiter.allow("c1")
        clock.advance(seconds=601)
        assert limiter.allow("c1")


class TestGatewayGate:
    """process_request answers 'pending' for pre-minted RSVP keys."""

    @pytest.fixture
    def gateway(self, db, key_manager):
        """A bare gateway over the shared (fake) stack."""
        return Gateway(db=db, key_manager=key_manager)

    def test_pending_key_is_not_yet_useful(self, gateway, rsvp, lifecycle):
        """A pending RSVP key gets the approval message, never content."""
        created = _make_event(lifecycle)
        result = rsvp.submit_rsvp(created["event_id"], "Ada")
        response = gateway.process_request(
            {"key": result["access_key"], "content_id": created["event_id"]}
        )
        assert response["status"] == "pending"
        assert "awaiting organizer approval" in response["message"]

    def test_approved_key_reads_event_content(self, gateway, rsvp, lifecycle):
        """After approval the same pre-minted key opens the door."""
        created = _make_event(lifecycle)
        result = rsvp.submit_rsvp(created["event_id"], "Ada")
        rsvp.decide(created["organizer_key"], created["event_id"], result["rsvp_id"], "approve")
        response = gateway.process_request(
            {"key": result["access_key"], "content_id": created["event_id"]}
        )
        assert response["status"] == "success"
        assert response["data"]["id"] == created["event_id"]

    def test_denied_key_is_just_invalid(self, gateway, rsvp, lifecycle):
        """A denied RSVP's revoked key is rejected like any other dead key."""
        created = _make_event(lifecycle)
        result = rsvp.submit_rsvp(created["event_id"], "Ada")
        rsvp.decide(created["organizer_key"], created["event_id"], result["rsvp_id"], "deny")
        response = gateway.process_request(
            {"key": result["access_key"], "content_id": created["event_id"]}
        )
        assert response["status"] == "error"
        assert response["message"] == "Invalid key"

    def test_regular_keys_are_unaffected(self, gateway, lifecycle):
        """The gate changes nothing for keys without RSVP bookkeeping."""
        created = _make_event(lifecycle)
        response = gateway.process_request(
            {"key": created["organizer_key"], "content_id": created["event_id"]}
        )
        assert response["status"] == "success"


@pytest.fixture
def client(db, key_manager, content_manager, lifecycle):
    """TestClient for the full profile backed by an in-memory database."""
    app = create_app(
        db=db,
        key_manager=key_manager,
        content_manager=content_manager,
        lifecycle=lifecycle,
        profile="full",
    )
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def lite_client(db, key_manager, content_manager, lifecycle):
    """TestClient for the lite profile — RSVP routes must be mounted there too."""
    app = create_app(
        db=db,
        key_manager=key_manager,
        content_manager=content_manager,
        lifecycle=lifecycle,
        profile="lite",
    )
    with TestClient(app) as test_client:
        yield test_client


class TestAppWiring:
    """Both profiles expose the RSVP funnel endpoints."""

    _EXPECTED_PATHS = frozenset(
        {
            "/api/events/{event_id}/rsvp",
            "/api/events/{event_id}/rsvp/view",
            "/api/events/{event_id}/rsvp/flyer",
            "/api/events/{event_id}/rsvp/decide",
            "/api/events/{event_id}/rsvp/settings",
            "/api/events/{event_id}/rsvp/list",
            "/api/events/{event_id}/rsvp/card-style",
            "/api/events/{event_id}/rsvp/card-cover",
            "/api/events/{event_id}/rsvp/knock",
        }
    )

    def _rsvp_paths(self, app) -> set[str]:
        """Collect registered paths from the OpenAPI schema (covers routers)."""
        return set(app.openapi()["paths"])

    def test_full_profile_mounts_rsvp_routes(self, client):
        """The full profile registers every RSVP route."""
        assert self._rsvp_paths(client.app) >= self._EXPECTED_PATHS

    def test_lite_profile_mounts_rsvp_routes(self, lite_client):
        """The lite profile registers every RSVP route."""
        assert self._rsvp_paths(lite_client.app) >= self._EXPECTED_PATHS


class TestRoutes:
    """HTTP behavior of the RSVP funnel endpoints."""

    def test_submit_returns_201_with_pending_status(self, client, lifecycle):
        """A fresh submission is 201/pending and carries the one-time key."""
        created = _make_event(lifecycle)
        response = client.post(
            f"/api/events/{created['event_id']}/rsvp",
            json={"display_name": "Ada Lovelace", "contact": "ada@example.com"},
        )
        assert response.status_code == 201
        body = response.json()
        assert body["status"] == "pending"
        assert body["access_key"].startswith("local:")
        assert body["display_name"] == "Ada Lovelace"

    def test_submit_on_lite_profile_is_mounted(self, lite_client, lifecycle):
        """The lite door funnel also accepts RSVP submissions."""
        created = _make_event(lifecycle)
        response = lite_client.post(
            f"/api/events/{created['event_id']}/rsvp",
            json={"display_name": "Ada"},
        )
        assert response.status_code == 201
        assert response.json()["status"] == "pending"

    def test_honeypot_acknowledges_without_minting(self, client, lifecycle, db):
        """Bots that fill the hidden field get a canned reply and nothing else."""
        created = _make_event(lifecycle)
        response = client.post(
            f"/api/events/{created['event_id']}/rsvp",
            json={"display_name": "Bot", "website": "http://spam.example"},
        )
        assert response.status_code == 201
        assert response.json()["rsvp_id"] is None
        assert db.list_rsvps(created["event_id"]) == []
        db.cursor.execute("SELECT COUNT(*) FROM keys WHERE rsvp_id IS NOT NULL")
        assert db.cursor.fetchone()[0] == 0

    def test_submit_rate_limit_429_with_retry_after(self, client, lifecycle):
        """The sixth submission from one client is throttled with Retry-After."""
        created = _make_event(lifecycle)
        url = f"/api/events/{created['event_id']}/rsvp"
        for _ in range(5):
            assert client.post(url, json={"display_name": "Ada"}).status_code == 201
        throttled = client.post(url, json={"display_name": "Ada"})
        assert throttled.status_code == 429
        assert throttled.headers["retry-after"] == "600"

    def test_submit_requires_passphrase_when_gated(self, client, lifecycle):
        """400 with a clear message when the shared passphrase is missing."""
        created = _make_event(lifecycle)
        client.post(
            f"/api/events/{created['event_id']}/rsvp/settings",
            json={"organizer_key": created["organizer_key"], "passphrase": "pw"},
        )
        response = client.post(
            f"/api/events/{created['event_id']}/rsvp", json={"display_name": "Ada"}
        )
        assert response.status_code == 400
        assert "passphrase" in response.json()["detail"]

    def test_view_endpoint_minimal_and_no_store(self, client, lifecycle):
        """The attendee page data is live JSON with no-store caching."""
        created = _make_event(lifecycle)
        response = client.get(f"/api/events/{created['event_id']}/rsvp/view")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        body = response.json()
        assert body["status"] == "live"
        assert body["event"]["title"] == "Launch"
        assert body["passphrase_required"] is False

    def test_view_unknown_event_is_404(self, client):
        """Unknown event ids are 404 on the public view."""
        response = client.get("/api/events/event_nope/rsvp/view")
        assert response.status_code == 404

    def test_view_after_wipe_reports_ended(self, client, lifecycle, db):
        """Wiped events still answer the view with the ended state."""
        created = _make_event(lifecycle)
        db.wipe_event(created["event_id"])
        response = client.get(f"/api/events/{created['event_id']}/rsvp/view")
        assert response.status_code == 200
        assert response.json()["status"] == "ended"

    def test_flyer_served_publicly_without_key(self, client, lifecycle):
        """The funnel poster needs no key; bytes round-trip, cacheable."""
        created = _make_event(lifecycle)
        asset_id = _set_flyer_over_http(client, created)
        resp = client.get(f"/api/events/{created['event_id']}/rsvp/flyer")
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "image/png"
        assert resp.headers["content-disposition"].startswith("inline")
        assert resp.headers["cache-control"] == "public, max-age=86400"
        assert resp.headers["etag"] == f'"{asset_id}"'
        assert resp.headers["x-content-type-options"] == "nosniff"
        assert resp.content == _FLYER_BYTES

    def test_flyer_410_after_wipe(self, client, lifecycle, db):
        """A tombstoned event stops serving its poster with a 410."""
        created = _make_event(lifecycle)
        _set_flyer_over_http(client, created)
        db.wipe_event(created["event_id"])
        resp = client.get(f"/api/events/{created['event_id']}/rsvp/flyer")
        assert resp.status_code == 410
        assert resp.json()["detail"] == "This event has ended"

    def test_flyer_unknown_event_is_404(self, client):
        """Unknown event ids are 404 on the public flyer route."""
        assert client.get("/api/events/event_nope/rsvp/flyer").status_code == 404

    def test_flyer_404_when_absent(self, client, lifecycle):
        """Live events without a flyer report 404 on the flyer route."""
        created = _make_event(lifecycle)
        assert client.get(f"/api/events/{created['event_id']}/rsvp/flyer").status_code == 404

    def test_card_style_roundtrip_over_http(self, client, lifecycle):
        """The organizer sets a style; settings and the public view see it."""
        created = _make_event(lifecycle)
        response = _set_card_style_over_http(client, created, {"type": "preset", "id": "dots"})
        assert response.json() == {
            "event_id": created["event_id"],
            "card_style": {"type": "preset", "id": "dots"},
        }
        settings = client.get(
            f"/api/events/{created['event_id']}/rsvp/settings",
            params={"key": created["organizer_key"]},
        ).json()
        assert settings["card_style"] == {"type": "preset", "id": "dots"}
        view = client.get(f"/api/events/{created['event_id']}/rsvp/view").json()
        assert view["event"]["card_style"] == {"type": "preset", "id": "dots"}

    def test_card_style_rejects_bad_input_and_key(self, client, lifecycle):
        """Bad presets and unauthorized keys are 400, not 500."""
        created = _make_event(lifecycle)
        bad = client.post(
            f"/api/events/{created['event_id']}/rsvp/card-style",
            json={
                "organizer_key": created["organizer_key"],
                "style": {"type": "preset", "id": "sparkles"},
            },
        )
        assert bad.status_code == 400
        unauthorized = client.post(
            f"/api/events/{created['event_id']}/rsvp/card-style",
            json={"organizer_key": "local:not-a-real-key", "style": {"type": "none"}},
        )
        assert unauthorized.status_code == 400

    def test_card_cover_served_publicly_without_key(self, client, lifecycle):
        """The dedicated card image needs no key; bytes round-trip, cacheable."""
        created = _make_event(lifecycle)
        asset_id = _upload_media_over_http(client, created)
        _set_card_style_over_http(client, created, {"type": "image", "asset_id": asset_id})
        resp = client.get(f"/api/events/{created['event_id']}/rsvp/card-cover")
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "image/png"
        assert resp.headers["content-disposition"].startswith("inline")
        assert resp.headers["cache-control"] == "public, max-age=86400"
        assert resp.headers["etag"] == f'"{asset_id}"'
        assert resp.headers["x-content-type-options"] == "nosniff"
        assert resp.content == _FLYER_BYTES

    def test_card_cover_404_when_absent(self, client, lifecycle):
        """Events without an image style report 404 on the card-cover route."""
        created = _make_event(lifecycle)
        assert client.get(f"/api/events/{created['event_id']}/rsvp/card-cover").status_code == 404

    def test_card_cover_404_after_style_change(self, client, lifecycle):
        """Switching away from the image style stops serving the old asset."""
        created = _make_event(lifecycle)
        asset_id = _upload_media_over_http(client, created)
        _set_card_style_over_http(client, created, {"type": "image", "asset_id": asset_id})
        _set_card_style_over_http(client, created, {"type": "none"})
        assert client.get(f"/api/events/{created['event_id']}/rsvp/card-cover").status_code == 404

    def test_card_cover_410_after_wipe(self, client, lifecycle, db):
        """A tombstoned event stops serving its card image with a 410."""
        created = _make_event(lifecycle)
        asset_id = _upload_media_over_http(client, created)
        _set_card_style_over_http(client, created, {"type": "image", "asset_id": asset_id})
        db.wipe_event(created["event_id"])
        resp = client.get(f"/api/events/{created['event_id']}/rsvp/card-cover")
        assert resp.status_code == 410
        assert resp.json()["detail"] == "This event has ended"

    def test_card_cover_unknown_event_is_404(self, client):
        """Unknown event ids are 404 on the public card-cover route."""
        assert client.get("/api/events/event_nope/rsvp/card-cover").status_code == 404

    def test_decide_approve_flow(self, client, lifecycle):
        """Organizer approval works end-to-end over HTTP."""
        created = _make_event(lifecycle)
        rsvp_id = client.post(
            f"/api/events/{created['event_id']}/rsvp", json={"display_name": "Ada"}
        ).json()["rsvp_id"]
        response = client.post(
            f"/api/events/{created['event_id']}/rsvp/decide",
            json={
                "organizer_key": created["organizer_key"],
                "rsvp_id": rsvp_id,
                "decision": "approve",
            },
        )
        assert response.status_code == 200
        assert response.json()["decision"] == "approve"

    def test_decide_errors_map_to_400_and_404(self, client, lifecycle):
        """Bad decisions are 400; unknown RSVPs and ids are 404."""
        created = _make_event(lifecycle)
        rsvp_id = client.post(
            f"/api/events/{created['event_id']}/rsvp", json={"display_name": "Ada"}
        ).json()["rsvp_id"]
        url = f"/api/events/{created['event_id']}/rsvp/decide"
        bad_decision = client.post(
            url,
            json={
                "organizer_key": created["organizer_key"],
                "rsvp_id": rsvp_id,
                "decision": "maybe",
            },
        )
        assert bad_decision.status_code == 400
        unknown = client.post(
            url,
            json={
                "organizer_key": created["organizer_key"],
                "rsvp_id": "rsvp_nope",
                "decision": "approve",
            },
        )
        assert unknown.status_code == 404
        unauthorized = client.post(
            url,
            json={
                "organizer_key": "local:not-a-real-key",
                "rsvp_id": rsvp_id,
                "decision": "approve",
            },
        )
        assert unauthorized.status_code == 400

    def test_settings_roundtrip_over_http(self, client, lifecycle):
        """The gate settings survive a POST then GET round-trip."""
        created = _make_event(lifecycle)
        update = client.post(
            f"/api/events/{created['event_id']}/rsvp/settings",
            json={"organizer_key": created["organizer_key"], "passphrase": "pw", "auto_approve": 3},
        )
        assert update.status_code == 200
        assert update.json() == {
            "event_id": created["event_id"],
            "passphrase_required": True,
            "auto_approve": 3,
            "knock_required": False,
            "knock": {
                "questions": [
                    {
                        "id": "passphrase",
                        "type": "passphrase",
                        "prompt": "Passphrase",
                        "has_answer": True,
                    }
                ]
            },
        }
        read = client.get(
            f"/api/events/{created['event_id']}/rsvp/settings",
            params={"key": created["organizer_key"]},
        )
        assert read.status_code == 200
        assert read.json() == {
            "passphrase_required": True,
            "auto_approve": 3,
            "card_style": {"type": "none"},
            "flyer_asset_id": None,
            "knock_required": False,
            "knock": {
                "questions": [
                    {
                        "id": "passphrase",
                        "type": "passphrase",
                        "prompt": "Passphrase",
                        "has_answer": True,
                    }
                ]
            },
        }

    def test_settings_reject_wrong_key(self, client, lifecycle):
        """Settings endpoints require a key granting access to the event."""
        created = _make_event(lifecycle)
        response = client.get(
            f"/api/events/{created['event_id']}/rsvp/settings",
            params={"key": "local:not-a-real-key"},
        )
        assert response.status_code == 400

    def test_list_returns_decrypted_contacts(self, client, lifecycle):
        """The organizer tab sees names and decrypted contacts only."""
        created = _make_event(lifecycle)
        client.post(
            f"/api/events/{created['event_id']}/rsvp",
            json={"display_name": "Ada", "contact": "ada@example.com"},
        )
        response = client.get(
            f"/api/events/{created['event_id']}/rsvp/list",
            params={"key": created["organizer_key"]},
        )
        assert response.status_code == 200
        rows = response.json()
        assert len(rows) == 1
        assert rows[0]["display_name"] == "Ada"
        assert rows[0]["contact"] == "ada@example.com"
        assert rows[0]["status"] == "pending"

    def test_auto_approve_flow_over_http(self, client, lifecycle):
        """The dial auto-approves the first submission through the API."""
        created = _make_event(lifecycle)
        client.post(
            f"/api/events/{created['event_id']}/rsvp/settings",
            json={"organizer_key": created["organizer_key"], "auto_approve": 1},
        )
        first = client.post(f"/api/events/{created['event_id']}/rsvp", json={"display_name": "A"})
        second = client.post(f"/api/events/{created['event_id']}/rsvp", json={"display_name": "B"})
        assert first.json()["status"] == "approved"
        assert second.json()["status"] == "pending"


class TestPendingQueueCap:
    """The pending cap bounds attacker-minted key growth; denial frees slots."""

    def test_pending_cap_rejects_when_full(self, rsvp, lifecycle, monkeypatch):
        """Submissions beyond the per-event pending cap are rejected."""
        created = _make_event(lifecycle)
        monkeypatch.setattr("src.rsvp.service.MAX_PENDING_RSVP_PER_EVENT", 2)
        rsvp.submit_rsvp(created["event_id"], "One")
        rsvp.submit_rsvp(created["event_id"], "Two")
        with pytest.raises(RsvpValidationError, match="queue is full"):
            rsvp.submit_rsvp(created["event_id"], "Three")

    def test_denial_frees_a_pending_slot(self, rsvp, lifecycle, monkeypatch):
        """Denying a pending RSVP drops the queue count, admitting another."""
        created = _make_event(lifecycle)
        monkeypatch.setattr("src.rsvp.service.MAX_PENDING_RSVP_PER_EVENT", 1)
        first = rsvp.submit_rsvp(created["event_id"], "One")
        rsvp.decide(created["organizer_key"], created["event_id"], first["rsvp_id"], "deny")
        second = rsvp.submit_rsvp(created["event_id"], "Two")
        assert second["status"] == "pending"


class TestAutoApproveDialSemantics:
    """The dial keeps up to N currently-approved, not literally the first N."""

    def test_denied_approval_frees_the_dial_slot(self, rsvp, lifecycle):
        """dial=1: after denying the approved RSVP, the next one auto-approves."""
        created = _make_event(lifecycle)
        rsvp.update_rsvp_settings(created["organizer_key"], created["event_id"], auto_approve=1)
        first = rsvp.submit_rsvp(created["event_id"], "One")
        assert first["status"] == "approved"
        rsvp.decide(created["organizer_key"], created["event_id"], first["rsvp_id"], "deny")
        second = rsvp.submit_rsvp(created["event_id"], "Two")
        assert second["status"] == "approved"


class TestKnockSettings:
    """Organizer-configured knock questions and legacy passphrase migration."""

    def _save(self, rsvp, created, questions):
        return rsvp.update_rsvp_settings(
            created["organizer_key"], created["event_id"], knock=questions
        )

    def test_knock_roundtrip_and_organizer_shape(self, rsvp, lifecycle, db):
        """Saving a knock stores encrypted config and returns no secrets."""
        created = _make_event(lifecycle)
        result = self._save(rsvp, created, [_short_q(answers=["mira", "jo"]), _choice_q()])
        assert result["knock_required"] is True
        assert result["passphrase_required"] is False
        questions = result["knock"]["questions"]
        assert questions[0]["has_answer"] is True
        assert questions[0]["answer_count"] == 2
        assert questions[1]["correct"] == _oid(1)
        blob = json.dumps(result)
        assert "mira" not in blob
        assert "$argon2" not in blob

        settings = rsvp.get_rsvp_settings(created["organizer_key"], created["event_id"])
        assert settings["knock_required"] is True
        assert settings["knock"] == result["knock"]
        raw = db.cursor.execute(
            "SELECT rsvp_knock FROM events WHERE event_id = ?", (created["event_id"],)
        ).fetchone()[0]
        assert "mira" not in raw
        assert "argon2" not in raw
        stored = db.get_event(created["event_id"])["rsvp_knock"]
        assert len(stored["questions"][0]["answers"]) == 2
        assert all(h.startswith("$argon2") for h in stored["questions"][0]["answers"])

    def test_legacy_passphrase_behavior_unchanged(self, rsvp, lifecycle):
        """A legacy passphrase event keeps today's full public page + field."""
        created = _make_event(lifecycle)
        rsvp.update_rsvp_settings(created["organizer_key"], created["event_id"], passphrase="pw")
        settings = rsvp.get_rsvp_settings(created["organizer_key"], created["event_id"])
        assert settings["knock_required"] is False
        assert settings["passphrase_required"] is True
        assert settings["knock"]["questions"] == [
            {
                "id": "passphrase",
                "type": "passphrase",
                "prompt": "Passphrase",
                "has_answer": True,
            }
        ]
        view = rsvp.get_public_view(created["event_id"])
        assert view["locked"] is False
        assert view["knock_required"] is False
        assert view["passphrase_required"] is True
        assert view["event"]["description"] == "A test event"
        with pytest.raises(RsvpValidationError, match="passphrase"):
            rsvp.submit_rsvp(created["event_id"], "Ada")
        result = rsvp.submit_rsvp(created["event_id"], "Ada", passphrase="pw")
        assert result["status"] == "pending"

    def test_migrate_legacy_passphrase_into_knock(self, rsvp, lifecycle, db):
        """Saving the synthesized passphrase question moves the hash over."""
        created = _make_event(lifecycle)
        rsvp.update_rsvp_settings(created["organizer_key"], created["event_id"], passphrase="pw")
        old_hash = db.get_event(created["event_id"])["rsvp_passphrase_hash"]
        self._save(
            rsvp,
            created,
            [{"id": "passphrase", "type": "passphrase", "prompt": "Passphrase"}],
        )
        event = db.get_event(created["event_id"])
        assert event["rsvp_passphrase_hash"] is None
        assert event["rsvp_knock"]["questions"][0]["answer"] == old_hash
        view = rsvp.get_public_view(created["event_id"])
        assert view["locked"] is True
        token = rsvp.verify_knock(created["event_id"], {"passphrase": "pw"})["knock_token"]
        result = rsvp.submit_rsvp(created["event_id"], "Ada", knock_token=token)
        assert result["status"] == "pending"

    def test_knock_edit_preserves_answers_and_invalidates_tokens(self, rsvp, lifecycle, db):
        """Prompt edits keep hashes, rotate knock_id, and auto-approve leaves it."""
        created = _make_event(lifecycle)
        self._save(rsvp, created, [_short_q(answers=["mira"])])
        stored = db.get_event(created["event_id"])["rsvp_knock"]
        qid = stored["questions"][0]["id"]
        old_hashes = stored["questions"][0]["answers"]
        old_token = rsvp.verify_knock(created["event_id"], {qid: "mira"})["knock_token"]

        self._save(rsvp, created, [_short_q("Who invited you really?", qid=qid)])
        edited = db.get_event(created["event_id"])["rsvp_knock"]
        assert edited["questions"][0]["answers"] == old_hashes
        assert edited["knock_id"] != stored["knock_id"]
        with pytest.raises(RsvpValidationError, match="Answer the knock first"):
            rsvp.submit_rsvp(created["event_id"], "Ada", knock_token=old_token)
        new_token = rsvp.verify_knock(created["event_id"], {qid: "mira"})["knock_token"]
        assert rsvp.submit_rsvp(created["event_id"], "Ada", knock_token=new_token)["status"]

        rsvp.update_rsvp_settings(created["organizer_key"], created["event_id"], auto_approve=2)
        assert db.get_event(created["event_id"])["rsvp_knock"] == edited

    def test_clear_knock_restores_public_view(self, rsvp, lifecycle, db):
        """An empty knock list clears the gate and the stored config."""
        created = _make_event(lifecycle)
        self._save(rsvp, created, [_short_q(answers=["mira"])])
        self._save(rsvp, created, [])
        assert db.get_event(created["event_id"])["rsvp_knock"] is None
        settings = rsvp.get_rsvp_settings(created["organizer_key"], created["event_id"])
        assert settings["knock_required"] is False
        assert settings["knock"] == {"questions": []}
        view = rsvp.get_public_view(created["event_id"])
        assert view["locked"] is False
        assert view["knock_required"] is False
        assert view["event"]["description"] == "A test event"
        assert rsvp.submit_rsvp(created["event_id"], "Ada")["status"] == "pending"


class TestKnockViewAndSubmit:
    """Public view gating, knock verification, submission tokens, assets."""

    def _configure(self, rsvp, created, questions=None):
        questions = questions or [_short_q(answers=["mira"]), _choice_q()]
        return rsvp.update_rsvp_settings(
            created["organizer_key"], created["event_id"], knock=questions
        )

    def test_locked_view_hides_details(self, rsvp, lifecycle, db):
        """Locked views expose only id/title/questions; token reveals all."""
        created = _make_event(lifecycle)
        event_id = created["event_id"]
        db.set_event_flyer(event_id, "asset_x")
        db.set_rsvp_card_style(event_id, json.dumps({"type": "preset", "id": "hatch"}))
        db.cursor.execute(
            "UPDATE events SET organizer_name = ?, slug = ? WHERE event_id = ?",
            ("Club", "launch", event_id),
        )
        db.connection.commit()
        self._configure(rsvp, created)
        locked = rsvp.get_public_view(event_id)
        assert locked["status"] == "live"
        assert locked["locked"] is True
        assert locked["knock_required"] is True
        assert locked["event"] == {"id": event_id, "title": "Launch"}
        assert set(locked["knock"]["questions"][0]) == {"id", "type", "prompt"}
        assert "correct" not in locked["knock"]["questions"][1]
        blob = json.dumps(locked)
        for needle in (
            "description",
            "organizer_name",
            "flyer_asset_id",
            "card_style",
            "passphrase_required",
            "correct",
            "$argon2",
            "mira",
        ):
            assert needle not in blob

        qid = db.get_event(event_id)["rsvp_knock"]["questions"][0]["id"]
        cid = db.get_event(event_id)["rsvp_knock"]["questions"][1]["id"]
        token = rsvp.verify_knock(event_id, {qid: "mira", cid: _oid(1)})["knock_token"]
        unlocked = rsvp.get_public_view(event_id, token)
        assert unlocked["locked"] is False
        assert unlocked["knock_required"] is True
        assert unlocked["passphrase_required"] is False
        assert unlocked["event"]["description"] == "A test event"
        assert unlocked["event"]["organizer_name"] == "Club"
        assert unlocked["event"]["flyer_asset_id"] == "asset_x"
        assert unlocked["event"]["card_style"] == {"type": "preset", "id": "hatch"}
        by_slug = rsvp.get_public_view_by_slug("launch", token)
        assert by_slug["locked"] is False

    def test_verify_knock_returns_token_and_generic_failure(self, rsvp, lifecycle, db):
        """Wrong answers all get the same generic error; right answers token."""
        created = _make_event(lifecycle)
        event_id = created["event_id"]
        self._configure(rsvp, created)
        qid = db.get_event(event_id)["rsvp_knock"]["questions"][0]["id"]
        for bad in ({qid: "wrong"}, {}, {"q_unknown": "x"}):
            with pytest.raises(RsvpValidationError, match=r"That's not the knock\."):
                rsvp.verify_knock(event_id, bad)
        cid = db.get_event(event_id)["rsvp_knock"]["questions"][1]["id"]
        result = rsvp.verify_knock(event_id, {qid: "Mira", cid: _oid(1)})
        assert result["knock_token"].startswith("v1.")
        assert result["expires_at"]

        with pytest.raises(RsvpNotFoundError):
            rsvp.verify_knock("event_nope", {})
        plain = _make_event(lifecycle, "Plain")
        with pytest.raises(RsvpValidationError, match="no knock"):
            rsvp.verify_knock(plain["event_id"], {})
        wiped = _make_event(lifecycle, "Wiped")
        db.wipe_event(wiped["event_id"])
        with pytest.raises(RsvpGoneError):
            rsvp.verify_knock(wiped["event_id"], {})

    def test_submit_requires_knock_token(self, rsvp, lifecycle, db):
        """Stored knock submissions need a matching token; passphrase ignored."""
        created = _make_event(lifecycle)
        event_id = created["event_id"]
        self._configure(rsvp, created)
        qid = db.get_event(event_id)["rsvp_knock"]["questions"][0]["id"]
        cid = db.get_event(event_id)["rsvp_knock"]["questions"][1]["id"]
        with pytest.raises(RsvpValidationError, match="Answer the knock first"):
            rsvp.submit_rsvp(event_id, "Ada")
        with pytest.raises(RsvpValidationError, match="Answer the knock first"):
            rsvp.submit_rsvp(event_id, "Ada", passphrase="mira")
        other = _make_event(lifecycle, "Other")
        self._configure(rsvp, other)
        other_token = rsvp.verify_knock(
            other["event_id"],
            {
                db.get_event(other["event_id"])["rsvp_knock"]["questions"][0]["id"]: "mira",
                db.get_event(other["event_id"])["rsvp_knock"]["questions"][1]["id"]: _oid(1),
            },
        )["knock_token"]
        with pytest.raises(RsvpValidationError, match="Answer the knock first"):
            rsvp.submit_rsvp(event_id, "Ada", knock_token=other_token)
        token = rsvp.verify_knock(event_id, {qid: "mira", cid: _oid(1)})["knock_token"]
        assert rsvp.submit_rsvp(event_id, "Ada", knock_token=token)["status"] == "pending"

    def test_authorize_public_asset_credentials(self, rsvp, lifecycle, db):
        """Gated assets accept a token or a granted key; pending keys fail."""
        created = _make_event(lifecycle)
        event_id = created["event_id"]
        self._configure(rsvp, created)
        qid = db.get_event(event_id)["rsvp_knock"]["questions"][0]["id"]
        cid = db.get_event(event_id)["rsvp_knock"]["questions"][1]["id"]
        with pytest.raises(RsvpValidationError, match="Answer the knock first"):
            rsvp.authorize_public_asset(event_id)
        token = rsvp.verify_knock(event_id, {qid: "mira", cid: _oid(1)})["knock_token"]
        event, gated = rsvp.authorize_public_asset(event_id, knock_token=token)
        assert gated is True and event["id"] == event_id
        assert rsvp.authorize_public_asset(event_id, key=created["organizer_key"])[1] is True

        approved = rsvp.submit_rsvp(event_id, "Approved", knock_token=token)
        rsvp.decide(created["organizer_key"], event_id, approved["rsvp_id"], "approve")
        assert rsvp.authorize_public_asset(event_id, key=approved["access_key"])[1] is True
        pending = rsvp.submit_rsvp(event_id, "Pending", knock_token=token)
        with pytest.raises(RsvpValidationError, match="Answer the knock first"):
            rsvp.authorize_public_asset(event_id, key=pending["access_key"])

        plain = _make_event(lifecycle, "Plain")
        _, gated_plain = rsvp.authorize_public_asset(plain["event_id"])
        assert gated_plain is False
        wiped = _make_event(lifecycle, "Wiped")
        db.wipe_event(wiped["event_id"])
        with pytest.raises(RsvpGoneError):
            rsvp.authorize_public_asset(wiped["event_id"])

    def test_wipe_removes_knock_config(self, rsvp, lifecycle, db):
        """Wiping an event removes its stored knock and reports ended."""
        created = _make_event(lifecycle)
        self._configure(rsvp, created)
        db.wipe_event(created["event_id"])
        assert db.get_event(created["event_id"]) is None
        assert rsvp.get_public_view(created["event_id"])["status"] == "ended"


class TestKnockRoutes:
    """HTTP surface for the knock, gated view, images, submit and settings."""

    def _configure_http(self, client, created):
        response = _set_knock_over_http(client, created, [_short_q(answers=["mira"]), _choice_q()])
        assert response.status_code == 200, response.text
        questions = response.json()["knock"]["questions"]
        return questions[0]["id"], questions[1]["id"]

    def test_knock_route_returns_token_and_generic_failure(self, client, lifecycle):
        """Wrong/missing/unknown answers get one generic 400; right gets token."""
        created = _make_event(lifecycle)
        qid, cid = self._configure_http(client, created)
        url = f"/api/events/{created['event_id']}/rsvp/knock"
        for bad in ({qid: "wrong"}, {}, {"q_unknown": "x"}):
            response = client.post(url, json={"answers": bad})
            assert response.status_code == 400
            assert response.json() == {"detail": "That's not the knock."}
        ok = client.post(url, json={"answers": {qid: "mira", cid: _oid(1)}})
        assert ok.status_code == 200
        body = ok.json()
        assert body["knock_token"].startswith("v1.")
        assert body["expires_at"]

    def test_knock_route_rate_limited(self, client, lifecycle):
        """The 11th knock attempt from one client gets 429 + Retry-After."""
        created = _make_event(lifecycle)
        qid, _ = self._configure_http(client, created)
        url = f"/api/events/{created['event_id']}/rsvp/knock"
        for _ in range(10):
            assert client.post(url, json={"answers": {qid: "nope"}}).status_code == 400
        throttled = client.post(url, json={"answers": {qid: "nope"}})
        assert throttled.status_code == 429
        assert throttled.headers["retry-after"] == "600"
        assert throttled.json()["detail"] == "Too many attempts; try again later"

    def test_knock_route_404_410_and_no_knock(self, client, lifecycle, db):
        """Unknown → 404, wiped → 410, live event with no knock → 400."""
        unknown = client.post("/api/events/event_nope/rsvp/knock", json={"answers": {}})
        assert unknown.status_code == 404
        plain = _make_event(lifecycle, "Plain")
        no_knock = client.post(f"/api/events/{plain['event_id']}/rsvp/knock", json={"answers": {}})
        assert no_knock.status_code == 400
        assert no_knock.json()["detail"] == "This event has no knock"
        wiped = _make_event(lifecycle, "Wiped")
        self._configure_http(client, wiped)
        db.wipe_event(wiped["event_id"])
        gone = client.post(f"/api/events/{wiped['event_id']}/rsvp/knock", json={"answers": {}})
        assert gone.status_code == 410

    def test_view_locked_and_unlocked_over_http(self, client, lifecycle):
        """Locked view hides details; header or query token unlocks it."""
        created = _make_event(lifecycle)
        qid, cid = self._configure_http(client, created)
        url = f"/api/events/{created['event_id']}/rsvp/view"
        locked = client.get(url)
        assert locked.status_code == 200
        assert locked.headers["cache-control"] == "no-store"
        body = locked.json()
        assert body["locked"] is True
        assert body["knock_required"] is True
        assert body["event"] == {"id": created["event_id"], "title": "Launch"}
        assert "description" not in json.dumps(body)
        assert "organizer_name" not in json.dumps(body)
        assert "passphrase_required" not in json.dumps(body)
        token = _knock_token_over_http(client, created["event_id"], {qid: "mira", cid: _oid(1)})
        via_header = client.get(url, headers={"X-Knock-Token": token}).json()
        assert via_header["locked"] is False
        assert via_header["knock_required"] is True
        assert via_header["event"]["description"] == "A test event"
        via_query = client.get(url, params={"knock": token}).json()
        assert via_query["locked"] is False

    def test_gated_flyer_and_card_cover_require_credentials(self, client, lifecycle):
        """Gated images need a token or granted key; responses are no-store."""
        created = _make_event(lifecycle)
        _set_flyer_over_http(client, created)
        asset_id = _upload_media_over_http(client, created)
        _set_card_style_over_http(client, created, {"type": "image", "asset_id": asset_id})
        qid, cid = self._configure_http(client, created)
        base = f"/api/events/{created['event_id']}/rsvp"
        for route in ("flyer", "card-cover"):
            denied = client.get(f"{base}/{route}")
            assert denied.status_code == 403
            assert denied.json()["detail"] == "Answer the knock first"
        token = _knock_token_over_http(client, created["event_id"], {qid: "mira", cid: _oid(1)})
        flyer = client.get(f"{base}/flyer", params={"knock": token})
        assert flyer.status_code == 200
        assert flyer.headers["cache-control"] == "private, no-store"
        assert "etag" not in flyer.headers
        cover = client.get(f"{base}/card-cover", headers={"X-Knock-Token": token})
        assert cover.status_code == 200
        assert cover.headers["cache-control"] == "private, no-store"
        assert "etag" not in cover.headers
        for route in ("flyer", "card-cover"):
            organizer = client.get(f"{base}/{route}", params={"key": created["organizer_key"]})
            assert organizer.status_code == 200
        approved = client.post(
            f"{base}",
            json={"display_name": "Approved", "knock_token": token},
        ).json()
        client.post(
            f"{base}/decide",
            json={
                "organizer_key": created["organizer_key"],
                "rsvp_id": approved["rsvp_id"],
                "decision": "approve",
            },
        )
        granted = client.get(f"{base}/flyer", params={"key": approved["access_key"]})
        assert granted.status_code == 200
        pending = client.post(
            f"{base}", json={"display_name": "Pending", "knock_token": token}
        ).json()
        pending_resp = client.get(f"{base}/flyer", params={"key": pending["access_key"]})
        assert pending_resp.status_code == 403

    def test_submit_requires_knock_token_over_http(self, client, lifecycle):
        """Stored knock submissions need a token; token unlocks the funnel."""
        created = _make_event(lifecycle)
        qid, cid = self._configure_http(client, created)
        url = f"/api/events/{created['event_id']}/rsvp"
        denied = client.post(url, json={"display_name": "Ada"})
        assert denied.status_code == 400
        assert denied.json()["detail"] == "Answer the knock first"
        ignored = client.post(url, json={"display_name": "Ada", "passphrase": "mira"})
        assert ignored.status_code == 400
        token = _knock_token_over_http(client, created["event_id"], {qid: "mira", cid: _oid(1)})
        ok = client.post(url, json={"display_name": "Ada", "knock_token": token})
        assert ok.status_code == 201
        assert ok.json()["status"] == "pending"

    def test_non_ascii_knock_token_is_rejected_not_500(self, client, lifecycle):
        """Non-ASCII tokens are treated as invalid (locked/403/400, never 500)."""
        created = _make_event(lifecycle)
        _set_flyer_over_http(client, created)
        self._configure_http(client, created)
        base = f"/api/events/{created['event_id']}/rsvp"
        view = client.get(f"{base}/view", params={"knock": "v1.abc.ü"})
        assert view.status_code == 200
        assert view.json()["locked"] is True
        assert client.get(f"{base}/flyer", params={"knock": "v1.abc.ü"}).status_code == 403
        submit = client.post(f"{base}", json={"display_name": "Ada", "knock_token": "v1.abc.ü"})
        assert submit.status_code == 400
        assert submit.json()["detail"] == "Answer the knock first"

    def test_settings_knock_roundtrip_over_http(self, client, lifecycle):
        """Knock settings round-trip without leaking answers; bad input is 400."""
        created = _make_event(lifecycle)
        url = f"/api/events/{created['event_id']}/rsvp/settings"
        save = _set_knock_over_http(client, created, [_short_q(answers=["mira"]), _choice_q()])
        assert save.status_code == 200
        body = save.json()
        assert body["knock_required"] is True
        assert body["knock"]["questions"][0]["has_answer"] is True
        assert "mira" not in json.dumps(body)
        assert "$argon2" not in json.dumps(body)
        read = client.get(url, params={"key": created["organizer_key"]})
        assert read.status_code == 200
        assert read.json()["knock"] == body["knock"]
        cleared = _set_knock_over_http(client, created, [])
        assert cleared.status_code == 200
        assert cleared.json()["knock_required"] is False
        assert cleared.json()["knock"] == {"questions": []}
        for bad in (
            [_short_q(f"Q{i}", ["a"]) for i in range(6)],
            [_short_q("", ["a"])],
            [_choice_q(correct_index=0) | {"correct": _oid(9)}],
        ):
            assert _set_knock_over_http(client, created, bad).status_code == 400
