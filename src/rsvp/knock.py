# Copyright (c) 2026 gatekeyp contributors

"""RSVP knock config, answer hashing, shapes and stateless unlock tokens."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError

if TYPE_CHECKING:
    from src.core.key_manager import KeyManager

MAX_KNOCK_QUESTIONS = 5
MAX_PROMPT_LENGTH = 200
MAX_ACCEPTED_ANSWERS = 10
MAX_ANSWER_LENGTH = 128
MAX_CHOICE_OPTIONS = 10
MIN_CHOICE_OPTIONS = 2
KNOCK_TOKEN_TTL_SECONDS = 7200

KNOCK_TYPE_SHORT_ANSWER = "short_answer"
KNOCK_TYPE_PASSPHRASE = "passphrase"  # noqa: S105 - question type name, not a secret
KNOCK_TYPE_CHOICE = "choice"
_KNOCK_TYPES = (KNOCK_TYPE_SHORT_ANSWER, KNOCK_TYPE_PASSPHRASE, KNOCK_TYPE_CHOICE)
_TOKEN_PARTS = 3

_QID_RE = re.compile(r"^q_[0-9a-f]{32}$")
_OID_RE = re.compile(r"^o_[0-9a-f]{32}$")

# Human-chosen answers are low-entropy, so hash them with Argon2id at the same
# low-memory parameters as the legacy RSVP passphrase.
_argon2 = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)


class KnockValidationError(ValueError):
    """Raised when knock config or answers fail validation (safe to surface)."""


def hash_secret(value: str) -> str:
    """Argon2id-hash a human-chosen secret for storage."""
    return _argon2.hash(value)


def secret_matches(key_manager: KeyManager, given: str, stored_hash: str) -> bool:
    """Verify a secret against an Argon2id hash or a legacy keyed HMAC."""
    if stored_hash.startswith("$argon2"):
        try:
            return _argon2.verify(stored_hash, given)
        except VerificationError:
            return False
    return hmac.compare_digest(key_manager.hash_key(given), stored_hash)


def normalize_short_answer(value: str) -> str:
    """Normalize a short answer: trim, collapse whitespace, casefold."""
    return " ".join(value.split()).casefold()


def normalize_passphrase(value: str) -> str:
    """Normalize a passphrase: trim only (case-sensitive)."""
    return value.strip()


def stored_knock(event: dict) -> dict | None:
    """Return the event's stored new-style knock, or None."""
    knock = event.get("rsvp_knock")
    if isinstance(knock, dict) and isinstance(knock.get("questions"), list) and knock["questions"]:
        return knock
    return None


def builder_knock(event: dict) -> dict | None:
    """Return the stored knock, or synthesize one from a legacy passphrase."""
    knock = stored_knock(event)
    if knock is not None:
        return knock
    legacy_hash = event.get("rsvp_passphrase_hash")
    if not legacy_hash:
        return None
    digest = hashlib.sha256(legacy_hash.encode()).hexdigest()[:16]
    return {
        "version": 1,
        "knock_id": f"legacy-{digest}",
        "questions": [
            {
                "id": "passphrase",
                "type": KNOCK_TYPE_PASSPHRASE,
                "prompt": "Passphrase",
                "answer": legacy_hash,
            }
        ],
    }


def _fresh_id(prefix: str, used: set[str]) -> str:
    """Generate a unique id with the given prefix."""
    while True:
        candidate = f"{prefix}_{secrets.token_hex(16)}"
        if candidate not in used:
            return candidate


def _clean_prompt(item: dict) -> str:
    prompt = item.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        message = "Each knock question needs a prompt"
        raise KnockValidationError(message)
    prompt = prompt.strip()
    if len(prompt) > MAX_PROMPT_LENGTH:
        message = f"Knock prompts are limited to {MAX_PROMPT_LENGTH} characters"
        raise KnockValidationError(message)
    return prompt


def _build_short_answer(item: dict, qid: str, existing_q: dict | None) -> dict:
    answers = item.get("answers")
    if answers is None:
        hashes = list(existing_q.get("answers") or []) if existing_q else []
        if not hashes:
            message = "Each short-answer question needs an answer"
            raise KnockValidationError(message)
    else:
        if not isinstance(answers, list) or not 1 <= len(answers) <= MAX_ACCEPTED_ANSWERS:
            message = f"Short-answer questions need 1 to {MAX_ACCEPTED_ANSWERS} accepted answers"
            raise KnockValidationError(message)
        normalized: list[str] = []
        for raw in answers:
            if not isinstance(raw, str) or not raw.strip():
                message = "Accepted answers cannot be empty"
                raise KnockValidationError(message)
            if len(raw.strip()) > MAX_ANSWER_LENGTH:
                message = f"Accepted answers are limited to {MAX_ANSWER_LENGTH} characters"
                raise KnockValidationError(message)
            norm = normalize_short_answer(raw)
            if norm in normalized:
                message = "Accepted answers must be unique"
                raise KnockValidationError(message)
            normalized.append(norm)
        hashes = [hash_secret(norm) for norm in normalized]
    return {
        "id": qid,
        "type": KNOCK_TYPE_SHORT_ANSWER,
        "prompt": _clean_prompt(item),
        "answers": hashes,
    }


def _build_passphrase(
    item: dict,
    qid: str,
    existing_q: dict | None,
    legacy_passphrase_hash: str | None,
) -> dict:
    answers = item.get("answers")
    if answers is None:
        if qid == "passphrase" and legacy_passphrase_hash:
            answer_hash = legacy_passphrase_hash
        elif existing_q and existing_q.get("answer"):
            answer_hash = existing_q["answer"]
        else:
            message = "Each passphrase question needs an answer"
            raise KnockValidationError(message)
    else:
        if not isinstance(answers, list) or len(answers) != 1:
            message = "A passphrase question needs exactly one answer"
            raise KnockValidationError(message)
        raw = answers[0]
        if not isinstance(raw, str) or not raw.strip():
            message = "Passphrase answers cannot be empty"
            raise KnockValidationError(message)
        if len(raw.strip()) > MAX_ANSWER_LENGTH:
            message = f"Passphrase answers are limited to {MAX_ANSWER_LENGTH} characters"
            raise KnockValidationError(message)
        answer_hash = hash_secret(normalize_passphrase(raw))
    return {
        "id": qid,
        "type": KNOCK_TYPE_PASSPHRASE,
        "prompt": _clean_prompt(item),
        "answer": answer_hash,
    }


def _build_choice(item: dict, qid: str, existing_q: dict | None) -> dict:
    options_in = item.get("options")
    if (
        not isinstance(options_in, list)
        or not MIN_CHOICE_OPTIONS <= len(options_in) <= MAX_CHOICE_OPTIONS
    ):
        message = (
            f"Multiple-choice questions need {MIN_CHOICE_OPTIONS} to {MAX_CHOICE_OPTIONS} options"
        )
        raise KnockValidationError(message)
    existing_option_ids = {o["id"] for o in (existing_q or {}).get("options", [])}
    used_oids: set[str] = set()
    labels: set[str] = set()
    options: list[dict] = []
    for raw in options_in:
        if not isinstance(raw, dict):
            message = "Each option needs a label"
            raise KnockValidationError(message)
        label = raw.get("label")
        if not isinstance(label, str) or not label.strip():
            message = "Each option needs a label"
            raise KnockValidationError(message)
        label = label.strip()
        if len(label) > MAX_ANSWER_LENGTH:
            message = f"Option labels are limited to {MAX_ANSWER_LENGTH} characters"
            raise KnockValidationError(message)
        if label.casefold() in labels:
            message = "Option labels must be unique"
            raise KnockValidationError(message)
        labels.add(label.casefold())
        raw_oid = raw.get("id")
        if (
            isinstance(raw_oid, str)
            and (raw_oid in existing_option_ids or _OID_RE.fullmatch(raw_oid))
            and raw_oid not in used_oids
        ):
            oid = raw_oid
        else:
            oid = _fresh_id("o", used_oids)
        used_oids.add(oid)
        options.append({"id": oid, "label": label})
    correct = item.get("correct")
    if not isinstance(correct, str) or correct not in used_oids:
        message = "Each multiple-choice question needs a correct option"
        raise KnockValidationError(message)
    return {
        "id": qid,
        "type": KNOCK_TYPE_CHOICE,
        "prompt": _clean_prompt(item),
        "options": options,
        "correct": correct,
    }


def _resolve_qid(raw_id: object, existing_by_id: dict, used_qids: set[str]) -> str:
    if (
        isinstance(raw_id, str)
        and raw_id
        and (raw_id in existing_by_id or raw_id == "passphrase" or _QID_RE.fullmatch(raw_id))
        and raw_id not in used_qids
    ):
        return raw_id
    return _fresh_id("q", used_qids)


def _build_question(
    item: dict,
    qid: str,
    existing_q: dict | None,
    legacy_passphrase_hash: str | None,
) -> dict:
    qtype = item.get("type")
    if qtype not in _KNOCK_TYPES:
        message = "Unknown knock question type"
        raise KnockValidationError(message)
    same_type = existing_q if existing_q and existing_q.get("type") == qtype else None
    if qtype == KNOCK_TYPE_SHORT_ANSWER:
        return _build_short_answer(item, qid, same_type)
    if qtype == KNOCK_TYPE_PASSPHRASE:
        return _build_passphrase(item, qid, same_type, legacy_passphrase_hash)
    return _build_choice(item, qid, same_type)


def build_knock_config(
    questions: list[dict],
    *,
    existing: dict | None,
    legacy_passphrase_hash: str | None,
    key_manager: KeyManager,
) -> dict | None:
    """Validate question payloads and build the canonical encrypted config.

    Empty list clears the knock (returns None). Existing question hashes are
    reused when ``answers`` is omitted for an existing same-type question;
    a legacy passphrase hash is migrated when the incoming question is the
    special ``passphrase`` question. ``knock_id`` changes only when the
    canonical questions change.
    """
    del key_manager  # reserved for future hashing hooks; hashing uses the module hasher
    if not isinstance(questions, list):
        message = "Knock questions must be a list"
        raise KnockValidationError(message)
    if not questions:
        return None
    if len(questions) > MAX_KNOCK_QUESTIONS:
        message = f"An event can have at most {MAX_KNOCK_QUESTIONS} knock questions"
        raise KnockValidationError(message)

    existing_questions = (existing or {}).get("questions") or []
    existing_by_id = {
        q["id"]: q
        for q in existing_questions
        if isinstance(q, dict) and isinstance(q.get("id"), str)
    }
    used_qids: set[str] = set()
    canonical: list[dict] = []
    for item in questions:
        if not isinstance(item, dict):
            message = "Each knock question must be an object"
            raise KnockValidationError(message)
        qid = _resolve_qid(item.get("id"), existing_by_id, used_qids)
        used_qids.add(qid)
        canonical.append(
            _build_question(item, qid, existing_by_id.get(qid), legacy_passphrase_hash)
        )

    if existing and existing.get("questions") == canonical and existing.get("knock_id"):
        knock_id = existing["knock_id"]
    else:
        knock_id = _fresh_id("k", set())
    return {"version": 1, "knock_id": knock_id, "questions": canonical}


def public_questions(config: dict) -> list[dict]:
    """Attendee-facing question shape: no answers, hashes, or correct marks."""
    out: list[dict] = []
    for q in config.get("questions", []):
        item: dict = {"id": q["id"], "type": q["type"], "prompt": q["prompt"]}
        if q["type"] == KNOCK_TYPE_CHOICE:
            item["options"] = [{"id": o["id"], "label": o["label"]} for o in q.get("options", [])]
        out.append(item)
    return out


def organizer_questions(config: dict) -> list[dict]:
    """Organizer-facing question shape: edit metadata, never answers/hashes."""
    out: list[dict] = []
    for q in config.get("questions", []):
        if q["type"] == KNOCK_TYPE_SHORT_ANSWER:
            out.append(
                {
                    "id": q["id"],
                    "type": q["type"],
                    "prompt": q["prompt"],
                    "has_answer": True,
                    "answer_count": len(q.get("answers", [])),
                }
            )
        elif q["type"] == KNOCK_TYPE_PASSPHRASE:
            out.append(
                {"id": q["id"], "type": q["type"], "prompt": q["prompt"], "has_answer": True}
            )
        else:
            out.append(
                {
                    "id": q["id"],
                    "type": q["type"],
                    "prompt": q["prompt"],
                    "options": [{"id": o["id"], "label": o["label"]} for o in q.get("options", [])],
                    "correct": q["correct"],
                }
            )
    return out


def _answer_matches(q: dict, given: object, key_manager: KeyManager) -> bool:
    if q["type"] == KNOCK_TYPE_CHOICE:
        return isinstance(given, str) and given == q.get("correct")
    if not isinstance(given, str):
        return False
    if q["type"] == KNOCK_TYPE_SHORT_ANSWER:
        norm = normalize_short_answer(given)
        return any(secret_matches(key_manager, norm, h) for h in q.get("answers", []))
    if q["type"] == KNOCK_TYPE_PASSPHRASE:
        norm = normalize_passphrase(given)
        return secret_matches(key_manager, norm, q.get("answer", ""))
    return False


def verify_answers(config: dict, answers: dict[str, str], key_manager: KeyManager) -> bool:
    """Verify all questions in order; fail fast on the first wrong answer."""
    if not isinstance(answers, dict):
        return False
    for q in config.get("questions", []):
        if not _answer_matches(q, answers.get(q["id"]), key_manager):
            return False
    return True


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def _sign(signing_input: str, secret: bytes) -> str:
    message = b"rsvp-knock-v1|" + signing_input.encode()
    return hmac.new(secret, message, hashlib.sha256).hexdigest()


def issue_knock_token(
    event_id: str, knock_id: str, *, secret: bytes, now: datetime
) -> tuple[str, str]:
    """Issue a stateless event/config-scoped unlock token and its expiry."""
    expires = int(now.timestamp()) + KNOCK_TOKEN_TTL_SECONDS
    payload = {"e": event_id, "k": knock_id, "x": expires}
    encoded = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode())
    signing_input = f"v1.{encoded}"
    token = f"{signing_input}.{_sign(signing_input, secret)}"
    return token, datetime.fromtimestamp(expires, UTC).isoformat()


def verify_knock_token(
    token: str | None,
    event_id: str,
    knock_id: str,
    *,
    secret: bytes,
    now: datetime,
) -> bool:
    """Verify token signature, scope and expiry; any failure is invalid."""
    if not isinstance(token, str):
        return False
    parts = token.split(".")
    if len(parts) != _TOKEN_PARTS or parts[0] != "v1":
        return False
    signing_input = f"{parts[0]}.{parts[1]}"
    try:
        provided_mac = parts[2].encode("ascii")
    except UnicodeEncodeError:
        return False
    expected_mac = _sign(signing_input, secret).encode("ascii")
    if not hmac.compare_digest(provided_mac, expected_mac):
        return False
    try:
        payload = json.loads(_b64url_decode(parts[1]))
    except (ValueError, TypeError):
        return False
    if not isinstance(payload, dict):
        return False
    expires = payload.get("x")
    if isinstance(expires, bool) or not isinstance(expires, int):
        return False
    return (
        payload.get("e") == event_id
        and payload.get("k") == knock_id
        and expires > int(now.timestamp())
    )
