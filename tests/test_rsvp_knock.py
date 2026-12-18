# Copyright (c) 2026 gatekeyp contributors

"""Unit tests for the RSVP knock module: config, hashing, shapes, tokens."""

import json
import re
from datetime import UTC, datetime, timedelta

import pytest
from helpers import TEST_HMAC_SECRET, TEST_ORGANIZER_KEY

from src.core.key_manager import KeyManager
from src.db.database_handler import DatabaseHandler
from src.rsvp.knock import (
    KNOCK_TOKEN_TTL_SECONDS,
    KnockValidationError,
    build_knock_config,
    hash_secret,
    issue_knock_token,
    normalize_passphrase,
    normalize_short_answer,
    organizer_questions,
    public_questions,
    secret_matches,
    verify_answers,
    verify_knock_token,
)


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


def _oid(n: int = 1) -> str:
    """A well-formed 32-hex option id."""
    return "o_" + f"{n:032x}"


def _choice(question_id: str | None = None, **overrides: object) -> dict:
    """A valid choice question payload (well-formed option ids)."""
    payload = {
        "id": question_id,
        "type": "choice",
        "prompt": "Which night?",
        "options": [
            {"id": _oid(1), "label": "Friday"},
            {"id": _oid(2), "label": "Sunday"},
        ],
        "correct": _oid(1),
    }
    payload.update(overrides)
    return payload


def _short(prompt: str = "Who invited you?", answers=None, question_id=None) -> dict:
    """A short-answer question payload."""
    payload: dict = {"id": question_id, "type": "short_answer", "prompt": prompt}
    if answers is not None:
        payload["answers"] = answers
    return payload


class TestNormalization:
    def test_short_answer_normalization(self):
        assert normalize_short_answer("  Friday   night ") == "friday night"
        assert normalize_short_answer("FRIDAY NIGHT") == "friday night"
        assert normalize_short_answer("Straße") == "strasse"

    def test_passphrase_is_case_sensitive_and_trimmed(self):
        assert normalize_passphrase("  Sesame  ") == "Sesame"
        assert normalize_passphrase("sesame") != normalize_passphrase("Sesame")


class TestBuildKnockConfig:
    def test_build_config_validates_limits(self, key_manager):
        assert (
            build_knock_config(
                [], existing=None, legacy_passphrase_hash=None, key_manager=key_manager
            )
            is None
        )

        too_many = [_short(f"Q{i}", ["a"]) for i in range(6)]
        with pytest.raises(KnockValidationError):
            build_knock_config(
                too_many, existing=None, legacy_passphrase_hash=None, key_manager=key_manager
            )
        with pytest.raises(KnockValidationError):
            build_knock_config(
                [_short("", ["a"])],
                existing=None,
                legacy_passphrase_hash=None,
                key_manager=key_manager,
            )
        with pytest.raises(KnockValidationError):
            build_knock_config(
                [_short(answers=None)],
                existing=None,
                legacy_passphrase_hash=None,
                key_manager=key_manager,
            )
        with pytest.raises(KnockValidationError):
            build_knock_config(
                [_short(answers=["a"] * 11)],
                existing=None,
                legacy_passphrase_hash=None,
                key_manager=key_manager,
            )
        with pytest.raises(KnockValidationError):
            build_knock_config(
                [_short(answers=["  "])],
                existing=None,
                legacy_passphrase_hash=None,
                key_manager=key_manager,
            )
        with pytest.raises(KnockValidationError):
            build_knock_config(
                [_short(answers=["Mira", " mira "])],
                existing=None,
                legacy_passphrase_hash=None,
                key_manager=key_manager,
            )
        with pytest.raises(KnockValidationError):
            build_knock_config(
                [_choice(options=[{"id": _oid(1), "label": "Friday"}], correct=_oid(1))],
                existing=None,
                legacy_passphrase_hash=None,
                key_manager=key_manager,
            )
        with pytest.raises(KnockValidationError):
            build_knock_config(
                [_choice(options=[{"id": _oid(i), "label": f"Opt {i}"} for i in range(11)])],
                existing=None,
                legacy_passphrase_hash=None,
                key_manager=key_manager,
            )
        with pytest.raises(KnockValidationError):
            build_knock_config(
                [
                    _choice(
                        options=[
                            {"id": _oid(1), "label": "Same"},
                            {"id": _oid(2), "label": " same "},
                        ]
                    )
                ],
                existing=None,
                legacy_passphrase_hash=None,
                key_manager=key_manager,
            )
        with pytest.raises(KnockValidationError):
            build_knock_config(
                [_choice(correct=None)],
                existing=None,
                legacy_passphrase_hash=None,
                key_manager=key_manager,
            )
        with pytest.raises(KnockValidationError):
            build_knock_config(
                [_choice(correct=_oid(9))],
                existing=None,
                legacy_passphrase_hash=None,
                key_manager=key_manager,
            )
        with pytest.raises(KnockValidationError):
            build_knock_config(
                [{"id": None, "type": "passphrase", "prompt": "Word", "answers": ["a", "b"]}],
                existing=None,
                legacy_passphrase_hash=None,
                key_manager=key_manager,
            )

    def test_build_config_hashes_answers_and_generates_ids(self, key_manager):
        config = build_knock_config(
            [_short(answers=["Mira", "Jo"]), _choice()],
            existing=None,
            legacy_passphrase_hash=None,
            key_manager=key_manager,
        )
        assert config is not None
        assert re.fullmatch(r"k_[0-9a-f]{32}", config["knock_id"])
        short, choice = config["questions"]
        assert re.fullmatch(r"q_[0-9a-f]{32}", short["id"])
        assert re.fullmatch(r"q_[0-9a-f]{32}", choice["id"])
        assert len(short["answers"]) == 2
        for hashed in short["answers"]:
            assert hashed.startswith("$argon2id$")
            assert hashed not in {"Mira", "Jo"}
        assert short["answers"] != ["Mira", "Jo"]
        assert [o["id"] for o in choice["options"]] == [_oid(1), _oid(2)]
        assert choice["correct"] == _oid(1)
        assert "answers" not in choice and "answer" not in short

    def test_build_config_preserves_hashes_and_knock_id(self, key_manager):
        first = build_knock_config(
            [_short(answers=["Mira"])],
            existing=None,
            legacy_passphrase_hash=None,
            key_manager=key_manager,
        )
        assert first is not None
        qid = first["questions"][0]["id"]
        first_hashes = first["questions"][0]["answers"]
        same = build_knock_config(
            [_short(question_id=qid)],
            existing=first,
            legacy_passphrase_hash=None,
            key_manager=key_manager,
        )
        assert same is not None
        assert same["knock_id"] == first["knock_id"]
        assert same["questions"][0]["answers"] == first_hashes

        edited = build_knock_config(
            [_short("Who invited you really?", question_id=qid)],
            existing=first,
            legacy_passphrase_hash=None,
            key_manager=key_manager,
        )
        assert edited is not None
        assert edited["questions"][0]["answers"] == first_hashes
        assert edited["knock_id"] != first["knock_id"]

        rotated = build_knock_config(
            [_short("Who invited you?", answers=["Jo"], question_id=qid)],
            existing=edited,
            legacy_passphrase_hash=None,
            key_manager=key_manager,
        )
        assert rotated is not None
        assert rotated["questions"][0]["answers"] != first_hashes

        choice = build_knock_config(
            [_choice()],
            existing=None,
            legacy_passphrase_hash=None,
            key_manager=key_manager,
        )
        assert choice is not None
        assert [o["id"] for o in choice["questions"][0]["options"]] == [_oid(1), _oid(2)]
        assert choice["questions"][0]["correct"] == _oid(1)

    def test_build_config_migrates_legacy_passphrase(self, key_manager):
        config = build_knock_config(
            [{"id": "passphrase", "type": "passphrase", "prompt": "Passphrase"}],
            existing=None,
            legacy_passphrase_hash="$argon2id$legacy",
            key_manager=key_manager,
        )
        assert config is not None
        question = config["questions"][0]
        assert question["id"] == "passphrase"
        assert question["answer"] == "$argon2id$legacy"

    def test_hashes_and_matches_secrets(self, key_manager):
        hashed = hash_secret("Sesame")
        assert hashed.startswith("$argon2")
        assert secret_matches(key_manager, "Sesame", hashed)
        assert not secret_matches(key_manager, "sesame", hashed)
        legacy = key_manager.hash_key("oldword")
        assert secret_matches(key_manager, "oldword", legacy)


class TestShapesAndVerification:
    def _config(self, key_manager):
        config = build_knock_config(
            [
                _short(answers=["Friday night"]),
                {"id": None, "type": "passphrase", "prompt": "Word", "answers": ["Sesame"]},
                _choice(),
            ],
            existing=None,
            legacy_passphrase_hash=None,
            key_manager=key_manager,
        )
        assert config is not None
        return config

    def test_verify_answers_generic_and_fail_fast(self, key_manager):
        config = self._config(key_manager)
        short, phrase, choice = config["questions"]
        good = {
            short["id"]: "  FRIDAY   night ",
            phrase["id"]: " Sesame ",
            choice["id"]: _oid(1),
        }
        assert verify_answers(config, good, key_manager) is True
        assert verify_answers(config, {**good, choice["id"]: _oid(2)}, key_manager) is False
        assert verify_answers(config, {**good, short["id"]: "Saturday"}, key_manager) is False
        assert verify_answers(config, {**good, phrase["id"]: "sesame"}, key_manager) is False
        assert verify_answers(config, {short["id"]: "Friday night"}, key_manager) is False
        assert verify_answers(config, {"q_unknown": "x"}, key_manager) is False
        assert verify_answers(config, {**good, short["id"]: ["Friday night"]}, key_manager) is False

    def test_public_and_organizer_shapes_never_expose_answers_or_hashes(self, key_manager):
        config = self._config(key_manager)
        public = public_questions(config)
        organizer = organizer_questions(config)
        public_blob = json.dumps(public)
        organizer_blob = json.dumps(organizer)
        for blob in (public_blob, organizer_blob):
            assert "$argon2" not in blob
            assert "Sesame" not in blob
            assert "Friday night" not in blob
            assert "secret" not in blob.lower()
        assert "correct" not in public_blob
        assert "has_answer" not in public_blob
        assert public[2]["options"] == [
            {"id": _oid(1), "label": "Friday"},
            {"id": _oid(2), "label": "Sunday"},
        ]
        assert organizer[0] == {
            "id": config["questions"][0]["id"],
            "type": "short_answer",
            "prompt": "Who invited you?",
            "has_answer": True,
            "answer_count": 1,
        }
        assert organizer[1]["has_answer"] is True
        assert "answer_count" not in organizer[1]
        assert organizer[2]["correct"] == _oid(1)
        assert organizer[2]["options"] == public[2]["options"]


class TestKnockToken:
    def test_token_roundtrip_expiry_tamper_and_scope(self):
        secret = b"test-hmac-secret"
        now = datetime(2026, 1, 1, tzinfo=UTC)
        token, expires_at = issue_knock_token("event_1", "k_abc", secret=secret, now=now)
        assert token.startswith("v1.")
        assert expires_at == (now + timedelta(seconds=KNOCK_TOKEN_TTL_SECONDS)).isoformat()
        assert verify_knock_token(token, "event_1", "k_abc", secret=secret, now=now) is True
        assert verify_knock_token(token, "event_2", "k_abc", secret=secret, now=now) is False
        assert verify_knock_token(token, "event_1", "k_other", secret=secret, now=now) is False
        assert (
            verify_knock_token(
                token, "event_1", "k_abc", secret=secret, now=now + timedelta(seconds=7201)
            )
            is False
        )
        assert verify_knock_token(token, "event_1", "k_abc", secret=b"wrong", now=now) is False
        head, payload, mac = token.split(".")
        tampered_mac = mac[:-1] + ("0" if mac[-1] != "0" else "1")
        assert (
            verify_knock_token(
                f"{head}.{payload}.{tampered_mac}", "event_1", "k_abc", secret=secret, now=now
            )
            is False
        )
        assert (
            verify_knock_token(
                f"{head}.{payload}x.{mac}", "event_1", "k_abc", secret=secret, now=now
            )
            is False
        )
        assert verify_knock_token(None, "event_1", "k_abc", secret=secret, now=now) is False
        assert verify_knock_token("garbage", "event_1", "k_abc", secret=secret, now=now) is False
        assert verify_knock_token("v1.abc.ü", "event_1", "k_abc", secret=secret, now=now) is False
        assert verify_knock_token("v1.ü.abc", "event_1", "k_abc", secret=secret, now=now) is False
