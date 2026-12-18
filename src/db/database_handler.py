# Copyright (c) 2026 gatekeyp contributors

import inspect
import json
import logging
import os
import sqlite3
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from functools import wraps

from cryptography.fernet import Fernet

logger = logging.getLogger(__name__)

# Legacy-schema guards: a row exposes a Phase B RSVP field only when its
# column count is strictly greater than that field's index.
_KEY_RSVP_MIN_COLS = 7  # keys.rsvp_id lives at column index 7
_EVENT_RPH_MIN_COLS = 8  # events.rsvp_passphrase_hash lives at column index 8
_EVENT_RAA_MIN_COLS = 9  # events.rsvp_auto_approve lives at column index 9
_EVENT_KNOCK_MIN_COLS = 23  # events.rsvp_knock lives at column index 23
_EVENT_FLYER_MIN_COLS = 10  # events.flyer_asset_id lives at column index 10
_EVENT_SLUG_MIN_COLS = 11  # events.slug lives at column index 11
_EVENT_ORGANIZER_NAME_MIN_COLS = 12  # events.organizer_name lives at column index 12
_EVENT_LOCATION_GEO_MIN_COLS = 13  # events.location_geo lives at column index 13
_EVENT_SHOW_MAP_MIN_COLS = 14  # events.show_map lives at column index 14
_EVENT_DATE_MIN_COLS = 15  # events.event_date lives at column index 15
_EVENT_TIME_MIN_COLS = 16  # events.event_time lives at column index 16
_EVENT_TIMEZONE_MIN_COLS = 17  # events.event_timezone lives at column index 17
_EVENT_DESC_VIS_MIN_COLS = 18  # events.description_visible lives at column index 18
_EVENT_LOC_VIS_MIN_COLS = 19  # events.location_visible lives at column index 19
_EVENT_DATE_VIS_MIN_COLS = 20  # events.date_visible lives at column index 20
_EVENT_TIME_VIS_MIN_COLS = 21  # events.time_visible lives at column index 21
_EVENT_CARD_STYLE_MIN_COLS = 22  # events.card_style lives at column index 22
_RSVP_MSG_MIN_COLS = 8  # rsvps.message lives at column index 8


class MissingOrganizerKeyError(ValueError):
    """Raised when no organizer key is available for encryption-at-rest."""

    def __init__(self) -> None:
        super().__init__(
            "GATEKEYP_ORGANIZER_KEY environment variable must be set "
            "for encryption-at-rest. Refusing to start with unencrypted storage."
        )


class DecryptionError(ValueError):
    """Raised when stored data cannot be decrypted."""

    def __init__(self, message: str) -> None:
        super().__init__(message)


class DatabaseHandler:
    """
    Handles interactions with the database for Keys, Events, Content Blocks,
    Media Assets, Bulletins, and Comments.
    Implements encryption-at-rest for sensitive payloads (Fernet/AES-GCM).
    """

    def __init__(
        self,
        db_path: str | None = None,
        organizer_key: str | None = None,
    ) -> None:
        """
        Initialize the database handler.

        Fail-secure: requires a organizer key for encryption-at-rest.
        The organizer key can be provided directly or via the GATEKEYP_ORGANIZER_KEY
        environment variable. If neither is available, the application refuses
        to start rather than running with unencrypted storage.

        Args:
            db_path: Path to the SQLite database file. Use ':memory:' for tests.
            organizer_key: Fernet-compatible organizer key (base64-encoded 32-byte key).
                        If None, reads from GATEKEYP_ORGANIZER_KEY env var.
        """
        if organizer_key is None:
            organizer_key = os.environ.get("GATEKEYP_ORGANIZER_KEY")
        if organizer_key is None:
            raise MissingOrganizerKeyError
        # Path resolution: explicit argument > GATEKEYP_DB_PATH env > "keys.db".
        db_path = db_path or os.environ.get("GATEKEYP_DB_PATH") or "keys.db"
        raw = organizer_key.encode() if isinstance(organizer_key, str) else organizer_key
        self.fernet = Fernet(raw)
        self.connection = sqlite3.connect(db_path, check_same_thread=False)
        self.cursor = self.connection.cursor()
        self._db_lock = threading.RLock()
        # Serialize every DB method across threads: the HTTP layer (FastAPI
        # threadpool) calls into this handler from several worker threads at
        # once (e.g. the organizer RSVP tab fires its list + settings calls via
        # Promise.all). Despite sqlite3.threadsafety == 3, concurrent
        # multi-statement operations on the shared connection were observed to
        # fail with "sqlite3.ProgrammingError: Recursive use of cursors not
        # allowed" and "sqlite3.InterfaceError: bad parameter or other API
        # misuse"; a re-entrant lock keeps each method call atomic.
        self._serialize_methods()
        self._initialize_tables()
        self._migrate_schema()

    def _serialize_methods(self) -> None:
        """Wrap this instance's public methods with the shared RLock.

        Wrapped functions are stored as instance attributes; internal
        ``self.method()`` re-entries stay safe because the lock re-enters.
        """
        for name, fn in inspect.getmembers(type(self), inspect.isfunction):
            if name.startswith("_"):
                continue

            def make_locked(f: Callable[..., object]) -> Callable[..., object]:
                @wraps(f)
                def wrapper(*args: object, **kwargs: object) -> object:
                    with self._db_lock:
                        return f(self, *args, **kwargs)  # type: ignore[arg-type]

                return wrapper

            setattr(self, name, make_locked(fn))

    def _initialize_tables(self) -> None:
        """Create all tables if they don't exist."""
        self.cursor.execute("""
            CREATE TABLE IF NOT EXISTS keys (
                hash_key TEXT PRIMARY KEY,
                type TEXT,
                expires_at TEXT,
                created_at TEXT,
                revoked INTEGER DEFAULT 0,
                revoked_at TEXT,
                owner_id TEXT
            )
        """)
        self.cursor.execute("""
            CREATE TABLE IF NOT EXISTS content_blocks (
                block_id TEXT PRIMARY KEY,
                event_id TEXT,
                key_id TEXT,
                content_type TEXT,
                payload TEXT,
                created_at TEXT
            )
        """)
        self.cursor.execute("""
            CREATE TABLE IF NOT EXISTS events (
                event_id TEXT PRIMARY KEY,
                title TEXT,
                description TEXT,
                organizer_id TEXT,
                location_data TEXT,
                created_at TEXT,
                mode TEXT DEFAULT 'standard',
                expires_at TEXT,
                rsvp_passphrase_hash TEXT,
                rsvp_auto_approve INTEGER,
                flyer_asset_id TEXT,
                slug TEXT,
                organizer_name TEXT,
                location_geo TEXT,
                show_map INTEGER NOT NULL DEFAULT 1,
                event_date TEXT,
                event_time TEXT,
                event_timezone TEXT,
                description_visible INTEGER NOT NULL DEFAULT 1,
                location_visible INTEGER NOT NULL DEFAULT 1,
                date_visible INTEGER NOT NULL DEFAULT 1,
                time_visible INTEGER NOT NULL DEFAULT 1,
                card_style TEXT,
                rsvp_knock TEXT
            )
        """)
        self.cursor.execute("""
            CREATE TABLE IF NOT EXISTS key_content_links (
                key_hash TEXT,
                content_id TEXT,
                content_type TEXT,
                PRIMARY KEY (key_hash, content_id, content_type)
            )
        """)
        # Phase 2: Media assets (flyers, images, documents)
        self.cursor.execute("""
            CREATE TABLE IF NOT EXISTS media_assets (
                asset_id TEXT PRIMARY KEY,
                event_id TEXT,
                key_id TEXT,
                filename TEXT,
                mime_type TEXT,
                size_bytes INTEGER,
                data BLOB,
                created_at TEXT
            )
        """)
        # Phase 2: Secure communication boards (bulletins)
        self.cursor.execute("""
            CREATE TABLE IF NOT EXISTS bulletins (
                bulletin_id TEXT PRIMARY KEY,
                event_id TEXT,
                key_id TEXT,
                title TEXT,
                body TEXT,
                author_id TEXT,
                media_id TEXT,
                created_at TEXT,
                updated_at TEXT
            )
        """)
        # Phase 2: Comments on bulletins
        self.cursor.execute("""
            CREATE TABLE IF NOT EXISTS comments (
                comment_id TEXT PRIMARY KEY,
                bulletin_id TEXT,
                key_id TEXT,
                body TEXT,
                author_id TEXT,
                created_at TEXT,
                parent_comment_id TEXT
            )
        """)
        # Phase A: Ephemeral event tombstones (marker that data was wiped)
        self.cursor.execute("""
            CREATE TABLE IF NOT EXISTS event_tombstones (
                event_id TEXT PRIMARY KEY,
                ended_at TEXT
            )
        """)
        # Phase B: RSVP requests (pull-flow funnel; the pre-minted access key
        # is persisted as a keyed HMAC in `keys` and linked back via rsvp_id)
        self.cursor.execute("""
            CREATE TABLE IF NOT EXISTS rsvps (
                rsvp_id TEXT PRIMARY KEY,
                event_id TEXT,
                display_name TEXT,
                contact TEXT,
                status TEXT DEFAULT 'pending',
                key_hash TEXT,
                created_at TEXT,
                decided_at TEXT,
                message TEXT
            )
        """)
        self.connection.commit()

    def _migrate_schema(self) -> None:
        """Add missing columns to existing tables (for backward compatibility)."""
        # Check and add missing columns to 'keys'
        self._ensure_column("keys", "created_at", "TEXT")
        self._ensure_column("keys", "revoked", "INTEGER DEFAULT 0")
        self._ensure_column("keys", "revoked_at", "TEXT")
        self._ensure_column("keys", "owner_id", "TEXT")

        # Check and add missing columns to 'content_blocks'
        self._ensure_column("content_blocks", "created_at", "TEXT")

        # Check and add missing columns to 'events'
        self._ensure_column("events", "location_data", "TEXT")
        self._ensure_column("events", "created_at", "TEXT")

        # Phase A: Ephemeral events (mode flag + expiry deadline)
        self._ensure_column("events", "mode", "TEXT DEFAULT 'standard'")
        self._ensure_column("events", "expires_at", "TEXT")

        # Phase B: RSVP funnel settings (per-event, defaults off/manual)
        self._ensure_column("events", "rsvp_passphrase_hash", "TEXT")
        self._ensure_column("events", "rsvp_auto_approve", "INTEGER")

        # Flyer cover: the event flyer uploaded at creation is referenced by
        # asset id so card covers can reuse it.
        self._ensure_column("events", "flyer_asset_id", "TEXT")

        # Human-readable share slug for the RSVP funnel URL.
        self._ensure_column("events", "slug", "TEXT")
        self.cursor.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_events_slug ON events (slug)")

        # Optional human-readable organizer name shown to guests on the
        # RSVP funnel and attendee pages. Optional (blank when unset).
        self._ensure_column("events", "organizer_name", "TEXT")

        # Directions map: encrypted geocoded coordinates + per-event switch.
        self._ensure_column("events", "location_geo", "TEXT")
        self._ensure_column("events", "show_map", "INTEGER NOT NULL DEFAULT 1")

        # Editable schedule fields + per-field visibility switches.
        self._ensure_column("events", "event_date", "TEXT")
        self._ensure_column("events", "event_time", "TEXT")
        self._ensure_column("events", "event_timezone", "TEXT")
        self._ensure_column("events", "description_visible", "INTEGER NOT NULL DEFAULT 1")
        self._ensure_column("events", "location_visible", "INTEGER NOT NULL DEFAULT 1")
        self._ensure_column("events", "date_visible", "INTEGER NOT NULL DEFAULT 1")
        self._ensure_column("events", "time_visible", "INTEGER NOT NULL DEFAULT 1")

        # Organizer-chosen invite-card style (JSON; NULL = classic paper card).
        self._ensure_column("events", "card_style", "TEXT")

        # Organizer-configured RSVP knock (encrypted JSON; NULL = no knock).
        self._ensure_column("events", "rsvp_knock", "TEXT")

        # Phase B: RSVP requests link back to their pre-minted access keys
        self._ensure_column("keys", "rsvp_id", "TEXT")

        # Phase A: Tombstones table may not exist in pre-Phase-A databases
        self.cursor.execute("""
            CREATE TABLE IF NOT EXISTS event_tombstones (
                event_id TEXT PRIMARY KEY,
                ended_at TEXT
            )
        """)

        # Phase B: rsvps table may not exist in pre-Phase-B databases
        self.cursor.execute("""
            CREATE TABLE IF NOT EXISTS rsvps (
                rsvp_id TEXT PRIMARY KEY,
                event_id TEXT,
                display_name TEXT,
                contact TEXT,
                status TEXT DEFAULT 'pending',
                key_hash TEXT,
                created_at TEXT,
                decided_at TEXT,
                message TEXT
            )
        """)

        # Phase 2: Check and add missing columns to 'media_assets'
        self._ensure_column("media_assets", "created_at", "TEXT")

        # Phase 2: Check and add missing columns to 'bulletins'
        self._ensure_column("bulletins", "updated_at", "TEXT")
        self._ensure_column("bulletins", "media_id", "TEXT")

        # Phase 2: Check and add missing columns to 'comments'
        self._ensure_column("comments", "parent_comment_id", "TEXT")

        # Pre-mint note: free-text message an attendee sends with their RSVP
        # (organizer-only, encrypted at rest like the contact field)
        self._ensure_column("rsvps", "message", "TEXT")

        self.connection.commit()

    def _ensure_column(self, table: str, column: str, col_type: str) -> None:
        """Add a column to a table if it doesn't already exist."""
        self.cursor.execute(f"PRAGMA table_info({table})")
        columns = [row[1] for row in self.cursor.fetchall()]
        if column not in columns:
            self.cursor.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_type}")

    def _encrypt(self, plaintext: str) -> str:
        """Encrypt a sensitive string for storage at rest."""
        return self.fernet.encrypt(plaintext.encode()).decode()

    def _decrypt(self, ciphertext: str) -> str:
        """Decrypt a sensitive string retrieved from storage."""
        return self.fernet.decrypt(ciphertext.encode()).decode()

    def _encrypt_bytes(self, data: bytes) -> bytes:
        """Encrypt sensitive binary data for storage at rest."""
        return self.fernet.encrypt(data)

    def _decrypt_bytes(self, ciphertext: bytes) -> bytes:
        """Decrypt sensitive binary data retrieved from storage."""
        return self.fernet.decrypt(ciphertext)

    def _now_iso(self) -> str:
        """Return current UTC time in ISO format."""
        return datetime.now(UTC).isoformat()

    # ------------------------------------------------------------------
    # Keys
    # ------------------------------------------------------------------

    def get_key(self, hash_key: str) -> dict | None:
        """Retrieve a key record by its hash."""
        self.cursor.execute("SELECT * FROM keys WHERE hash_key = ?", (hash_key,))
        result = self.cursor.fetchone()
        if result:
            return {
                "id": result[0],
                "hash_key": result[0],
                "type": result[1],
                "expires_at": result[2],
                "created_at": result[3],
                "revoked": bool(result[4]),
                "revoked_at": result[5],
                "owner_id": result[6],
                "rsvp_id": result[7] if len(result) > _KEY_RSVP_MIN_COLS else None,
            }
        return None

    def add_key(
        self,
        hash_key: str,
        key_type: str,
        expires_at: str | None = None,
        owner_id: str | None = None,
        rsvp_id: str | None = None,
    ) -> None:
        """Add a new key record."""
        now = self._now_iso()
        self.cursor.execute(
            """
            INSERT INTO keys
                (hash_key, type, expires_at, created_at, revoked, revoked_at, owner_id, rsvp_id)
            VALUES (?, ?, ?, ?, 0, NULL, ?, ?)
        """,
            (hash_key, key_type, expires_at, now, owner_id, rsvp_id),
        )
        self.connection.commit()

    def revoke_key(self, hash_key: str) -> bool:
        """Mark a key as revoked. Returns True if a key was revoked."""
        now = self._now_iso()
        self.cursor.execute(
            """
            UPDATE keys SET revoked = 1, revoked_at = ? WHERE hash_key = ? AND revoked = 0
        """,
            (now, hash_key),
        )
        self.connection.commit()
        return self.cursor.rowcount > 0

    def is_key_revoked(self, hash_key: str) -> bool:
        """Check if a key has been revoked."""
        self.cursor.execute("SELECT revoked FROM keys WHERE hash_key = ?", (hash_key,))
        result = self.cursor.fetchone()
        return bool(result and result[0])

    def list_keys(self) -> list[dict]:
        """List all keys (for admin/rotation workflows)."""
        self.cursor.execute("SELECT * FROM keys")
        results = self.cursor.fetchall()
        return [
            {
                "id": r[0],
                "hash_key": r[0],
                "type": r[1],
                "expires_at": r[2],
                "created_at": r[3],
                "revoked": bool(r[4]),
                "revoked_at": r[5],
                "owner_id": r[6],
                "rsvp_id": r[7] if len(r) > _KEY_RSVP_MIN_COLS else None,
            }
            for r in results
        ]

    def list_access_keys_for_event(self, event_id: str) -> list[dict]:
        """Access keys (type='access') linked to an event's content, in one query.

        Replaces the N+1 pattern of listing every key then probing each key's
        content links. ``DISTINCT`` guards against a key carrying more than one
        link to the same content id under different content types.
        """
        self.cursor.execute(
            """
            SELECT DISTINCT k.*
            FROM keys k
            JOIN key_content_links l ON l.key_hash = k.hash_key
            WHERE k.type = 'access' AND l.content_id = ?
            """,
            (event_id,),
        )
        results = self.cursor.fetchall()
        return [
            {
                "id": r[0],
                "hash_key": r[0],
                "type": r[1],
                "expires_at": r[2],
                "created_at": r[3],
                "revoked": bool(r[4]),
                "revoked_at": r[5],
                "owner_id": r[6],
                "rsvp_id": r[7] if len(r) > _KEY_RSVP_MIN_COLS else None,
            }
            for r in results
        ]

    # ------------------------------------------------------------------
    # Content Blocks
    # ------------------------------------------------------------------

    def get_content_block(self, block_id: str) -> dict | None:
        """Retrieve a content block, decrypting the payload."""
        self.cursor.execute("SELECT * FROM content_blocks WHERE block_id = ?", (block_id,))
        result = self.cursor.fetchone()
        if result:
            payload = result[4]
            try:
                payload = self._decrypt(payload)
            except (ValueError, TypeError) as err:
                # If decryption fails, the payload may be legacy plaintext.
                # In a hardened system, we treat this as an error.
                message = f"Failed to decrypt payload for content block {block_id}"
                raise DecryptionError(message) from err
            return {
                "id": result[0],
                "event_id": result[1],
                "key_id": result[2],
                "content_type": result[3],
                "payload": payload,
                "created_at": result[5],
            }
        return None

    def add_content_block(
        self,
        block_id: str,
        event_id: str,
        key_id: str,
        content_type: str,
        payload: str,
    ) -> None:
        """Add a content block, encrypting the payload at rest."""
        now = self._now_iso()
        encrypted_payload = self._encrypt(payload)
        self.cursor.execute(
            """
            INSERT INTO content_blocks
                (block_id, event_id, key_id, content_type, payload, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
        """,
            (block_id, event_id, key_id, content_type, encrypted_payload, now),
        )
        # Also create a key_content_link for the many-to-many mapping
        self.add_key_content_link(key_id, block_id, "block")
        self.connection.commit()

    # ------------------------------------------------------------------
    # Events
    # ------------------------------------------------------------------

    def _parse_rsvp_knock(self, raw_knock: str | None, event_id: str) -> dict | None:
        """Decrypt and parse the event's RSVP knock JSON; malformed fails safe."""
        if not raw_knock:
            return None
        try:
            decrypted_knock = self._decrypt(raw_knock)
        except (ValueError, TypeError) as err:
            message = f"Failed to decrypt rsvp_knock for event {event_id}"
            raise DecryptionError(message) from err
        try:
            parsed_knock = json.loads(decrypted_knock)
        except (ValueError, TypeError):
            parsed_knock = None
        if isinstance(parsed_knock, dict):
            return parsed_knock
        logger.warning("Malformed rsvp_knock for event %s", event_id)
        return None

    def get_event(self, event_id: str) -> dict | None:
        """Retrieve an event, decrypting location_data if present."""
        self.cursor.execute("SELECT * FROM events WHERE event_id = ?", (event_id,))
        result = self.cursor.fetchone()
        if result:
            location_data = result[4]
            if location_data:
                try:
                    location_data = self._decrypt(location_data)
                except (ValueError, TypeError) as err:
                    message = f"Failed to decrypt location_data for event {event_id}"
                    raise DecryptionError(message) from err

            raw_knock = result[23] if len(result) > _EVENT_KNOCK_MIN_COLS else None
            knock_config = self._parse_rsvp_knock(raw_knock, event_id)

            location_geo = result[13] if len(result) > _EVENT_LOCATION_GEO_MIN_COLS else None
            location_lat = None
            location_lon = None
            if location_geo:
                try:
                    location_geo = self._decrypt(location_geo)
                except (ValueError, TypeError) as err:
                    message = f"Failed to decrypt location_geo for event {event_id}"
                    raise DecryptionError(message) from err
                try:
                    point = json.loads(location_geo)
                    location_lat = float(point["lat"])
                    location_lon = float(point["lon"])
                except (ValueError, TypeError, KeyError):
                    logger.warning("Malformed location_geo for event %s", event_id)

            return {
                "id": result[0],
                "title": result[1],
                "description": result[2],
                "organizer_id": result[3],
                "location_data": location_data,
                "created_at": result[5],
                "mode": result[6],
                "expires_at": result[7],
                "rsvp_passphrase_hash": result[8] if len(result) > _EVENT_RPH_MIN_COLS else None,
                "rsvp_auto_approve": result[9] if len(result) > _EVENT_RAA_MIN_COLS else None,
                "flyer_asset_id": result[10] if len(result) > _EVENT_FLYER_MIN_COLS else None,
                "slug": result[11] if len(result) > _EVENT_SLUG_MIN_COLS else None,
                "organizer_name": (
                    result[12] or "" if len(result) > _EVENT_ORGANIZER_NAME_MIN_COLS else ""
                ),
                "location_lat": location_lat,
                "location_lon": location_lon,
                "show_map": (bool(result[14]) if len(result) > _EVENT_SHOW_MAP_MIN_COLS else True),
                "event_date": result[15] if len(result) > _EVENT_DATE_MIN_COLS else None,
                "event_time": result[16] if len(result) > _EVENT_TIME_MIN_COLS else None,
                "event_timezone": (
                    result[17] or "" if len(result) > _EVENT_TIMEZONE_MIN_COLS else ""
                ),
                "description_visible": (
                    bool(result[18]) if len(result) > _EVENT_DESC_VIS_MIN_COLS else True
                ),
                "location_visible": (
                    bool(result[19]) if len(result) > _EVENT_LOC_VIS_MIN_COLS else True
                ),
                "date_visible": (
                    bool(result[20]) if len(result) > _EVENT_DATE_VIS_MIN_COLS else True
                ),
                "time_visible": (
                    bool(result[21]) if len(result) > _EVENT_TIME_VIS_MIN_COLS else True
                ),
                "card_style": (result[22] if len(result) > _EVENT_CARD_STYLE_MIN_COLS else None),
                "rsvp_knock": knock_config,
            }
        return None

    def get_event_by_slug(self, slug: str) -> dict | None:
        """Retrieve an event by its human-readable share slug."""
        self.cursor.execute("SELECT * FROM events WHERE slug = ?", (slug,))
        result = self.cursor.fetchone()
        if not result:
            return None
        return self.get_event(result[0])

    def set_event_flyer(self, event_id: str, asset_id: str | None) -> None:
        """Point an event at its flyer media asset (None clears it)."""
        self.cursor.execute(
            "UPDATE events SET flyer_asset_id = ? WHERE event_id = ?",
            (asset_id, event_id),
        )
        self.connection.commit()

    def add_event(
        self,
        event_id: str,
        title: str,
        description: str,
        organizer_id: str,
        location_data: str | None = None,
        slug: str | None = None,
        organizer_name: str = "",
        *,
        location_geo: str | None = None,
        show_map: bool = True,
        event_date: str | None = None,
        event_time: str | None = None,
        event_timezone: str = "",
    ) -> None:
        """Add an event, encrypting location and coordinates at rest."""
        now = self._now_iso()
        encrypted_location = self._encrypt(location_data) if location_data else None
        encrypted_geo = self._encrypt(location_geo) if location_geo else None
        self.cursor.execute(
            """
            INSERT INTO events
                (event_id, title, description, organizer_id, location_data, created_at,
                 slug, organizer_name, location_geo, show_map,
                 event_date, event_time, event_timezone)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (
                event_id,
                title,
                description,
                organizer_id,
                encrypted_location,
                now,
                slug,
                organizer_name or "",
                encrypted_geo,
                1 if show_map else 0,
                event_date,
                event_time,
                event_timezone or "",
            ),
        )
        self.connection.commit()

    def set_event_location_geo(self, event_id: str, location_geo: str | None) -> None:
        """Set or clear the encrypted geocoded coordinates for an event."""
        encrypted_geo = self._encrypt(location_geo) if location_geo else None
        self.cursor.execute(
            "UPDATE events SET location_geo = ? WHERE event_id = ?",
            (encrypted_geo, event_id),
        )
        self.connection.commit()

    def set_event_show_map(self, event_id: str, *, show_map: bool) -> None:
        """Set the per-event directions-map switch."""
        self.cursor.execute(
            "UPDATE events SET show_map = ? WHERE event_id = ?",
            (1 if show_map else 0, event_id),
        )
        self.connection.commit()

    def set_event_fields(self, event_id: str, **changes: object) -> None:
        """Update only the provided event columns (partial update)."""
        statements = {
            "title": "UPDATE events SET title = ? WHERE event_id = ?",
            "description": "UPDATE events SET description = ? WHERE event_id = ?",
            "event_date": "UPDATE events SET event_date = ? WHERE event_id = ?",
            "event_time": "UPDATE events SET event_time = ? WHERE event_id = ?",
            "event_timezone": "UPDATE events SET event_timezone = ? WHERE event_id = ?",
            "location_data": "UPDATE events SET location_data = ? WHERE event_id = ?",
            "description_visible": "UPDATE events SET description_visible = ? WHERE event_id = ?",
            "location_visible": "UPDATE events SET location_visible = ? WHERE event_id = ?",
            "date_visible": "UPDATE events SET date_visible = ? WHERE event_id = ?",
            "time_visible": "UPDATE events SET time_visible = ? WHERE event_id = ?",
        }
        unknown = set(changes) - set(statements)
        if unknown:
            message = f"Unsupported event fields: {sorted(unknown)}"
            raise ValueError(message)
        for column, raw_value in changes.items():
            if column.endswith("_visible"):
                value: object = 1 if raw_value else 0
            elif column == "location_data":
                text = str(raw_value) if raw_value else ""
                value = self._encrypt(text) if text else None
            else:
                value = raw_value
            self.cursor.execute(statements[column], (value, event_id))
        self.connection.commit()

    # ------------------------------------------------------------------
    # Ephemeral Events (Phase A)
    # ------------------------------------------------------------------

    def set_event_mode(self, event_id: str, mode: str, expires_at: str | None = None) -> None:
        """Set an event's mode ('standard' or 'ephemeral') and expiry timestamp."""
        self.cursor.execute(
            "UPDATE events SET mode = ?, expires_at = ? WHERE event_id = ?",
            (mode, expires_at, event_id),
        )
        self.connection.commit()

    def set_rsvp_settings(
        self,
        event_id: str,
        passphrase_hash: str | None,
        auto_approve: int | None,
    ) -> None:
        """Set the per-event RSVP gate: optional passphrase (hashed) + dial."""
        self.cursor.execute(
            "UPDATE events SET rsvp_passphrase_hash = ?, rsvp_auto_approve = ? WHERE event_id = ?",
            (passphrase_hash, auto_approve, event_id),
        )
        self.connection.commit()

    def set_rsvp_card_style(self, event_id: str, style_json: str | None) -> None:
        """Store the organizer-chosen invite-card style (NULL clears it)."""
        self.cursor.execute(
            "UPDATE events SET card_style = ? WHERE event_id = ?",
            (style_json, event_id),
        )
        self.connection.commit()

    def set_rsvp_knock(self, event_id: str, config: dict | None) -> None:
        """Store the encrypted RSVP knock config (None clears it)."""
        value = None if config is None else self._encrypt(json.dumps(config, separators=(",", ":")))
        self.cursor.execute(
            "UPDATE events SET rsvp_knock = ? WHERE event_id = ?",
            (value, event_id),
        )
        self.connection.commit()

    def get_expired_event_ids(self, now_iso: str) -> list[str]:
        """List ephemeral event IDs whose expiry timestamp has passed."""
        self.cursor.execute(
            """
            SELECT event_id FROM events
            WHERE mode = 'ephemeral' AND expires_at IS NOT NULL AND expires_at <= ?
            """,
            (now_iso,),
        )
        return [row[0] for row in self.cursor.fetchall()]

    def get_tombstone(self, event_id: str) -> dict | None:
        """Retrieve the tombstone record for an event, if any."""
        self.cursor.execute(
            "SELECT event_id, ended_at FROM event_tombstones WHERE event_id = ?", (event_id,)
        )
        result = self.cursor.fetchone()
        if result:
            return {"event_id": result[0], "ended_at": result[1]}
        return None

    # ------------------------------------------------------------------
    # RSVPs (Phase B - pull-flow invite funnel)
    # ------------------------------------------------------------------

    def add_rsvp(
        self,
        rsvp_id: str,
        event_id: str,
        display_name: str,
        contact: str | None,
        key_hash: str | None,
        status: str = "pending",
        message: str | None = None,
    ) -> None:
        """Add an RSVP row.

        `contact` and `message` are stored encrypted — both are visible only
        to the organizer.
        """
        now = self._now_iso()
        encrypted_contact = self._encrypt(contact) if contact else None
        encrypted_message = self._encrypt(message) if message else None
        self.cursor.execute(
            """
            INSERT INTO rsvps
                (rsvp_id, event_id, display_name, contact, status, key_hash,
                 created_at, decided_at, message)
            VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?)
        """,
            (
                rsvp_id,
                event_id,
                display_name,
                encrypted_contact,
                status,
                key_hash,
                now,
                encrypted_message,
            ),
        )
        self.connection.commit()

    def _rsvp_message(self, result: tuple, rsvp_id: str) -> str | None:
        """Extract + decrypt rsvps.message; legacy rows predate the column."""
        if len(result) <= _RSVP_MSG_MIN_COLS:
            return None
        encrypted_message = result[8]
        if not encrypted_message:
            return None
        try:
            return self._decrypt(encrypted_message)
        except (ValueError, TypeError) as err:
            message = f"Failed to decrypt message for RSVP {rsvp_id}"
            raise DecryptionError(message) from err

    def _rsvp_key_revoked(self, key_hash: str | None) -> bool:
        """Whether the access key behind an RSVP row is revoked."""
        if not key_hash:
            return False
        key = self.get_key(key_hash)
        return bool(key and key.get("revoked"))

    def get_rsvp(self, rsvp_id: str) -> dict | None:
        """Retrieve an RSVP row, decrypting the contact and message fields."""
        self.cursor.execute("SELECT * FROM rsvps WHERE rsvp_id = ?", (rsvp_id,))
        result = self.cursor.fetchone()
        if result:
            contact = result[3]
            if contact:
                try:
                    contact = self._decrypt(contact)
                except (ValueError, TypeError) as err:
                    message = f"Failed to decrypt contact for RSVP {rsvp_id}"
                    raise DecryptionError(message) from err
            return {
                "id": result[0],
                "event_id": result[1],
                "display_name": result[2],
                "contact": contact,
                "status": result[4],
                "key_hash": result[5],
                "created_at": result[6],
                "decided_at": result[7],
                "message": self._rsvp_message(result, rsvp_id),
            }
        return None

    def list_rsvps(self, event_id: str) -> list[dict]:
        """List all RSVP rows for an event, oldest first, decrypting contacts."""
        self.cursor.execute(
            "SELECT * FROM rsvps WHERE event_id = ? ORDER BY created_at ASC", (event_id,)
        )
        rows = self.cursor.fetchall()
        out: list[dict] = []
        for result in rows:
            contact = result[3]
            if contact:
                try:
                    contact = self._decrypt(contact)
                except (ValueError, TypeError) as err:
                    message = f"Failed to decrypt contact for RSVP {result[0]}"
                    raise DecryptionError(message) from err
            out.append(
                {
                    "id": result[0],
                    "event_id": result[1],
                    "display_name": result[2],
                    "contact": contact,
                    "status": result[4],
                    "key_hash": result[5],
                    "key_revoked": self._rsvp_key_revoked(result[5]),
                    "created_at": result[6],
                    "decided_at": result[7],
                    "message": self._rsvp_message(result, result[0]),
                }
            )
        return out

    def set_rsvp_status(self, rsvp_id: str, status: str) -> bool:
        """Flip an RSVP's status and stamp the decision time. True if updated."""
        self.cursor.execute(
            "UPDATE rsvps SET status = ?, decided_at = ? WHERE rsvp_id = ?",
            (status, self._now_iso(), rsvp_id),
        )
        self.connection.commit()
        return self.cursor.rowcount > 0

    def list_content_blocks_for_event(self, event_id: str) -> list[dict]:
        """List all content blocks for an event, decrypting payloads."""
        self.cursor.execute(
            "SELECT * FROM content_blocks WHERE event_id = ? ORDER BY created_at ASC",
            (event_id,),
        )
        blocks = []
        for result in self.cursor.fetchall():
            payload = result[4]
            try:
                payload = self._decrypt(payload) if payload else payload
            except (ValueError, TypeError) as err:
                block_id = result[0]
                message = f"Failed to decrypt content block {block_id}"
                raise DecryptionError(message) from err
            blocks.append(
                {
                    "id": result[0],
                    "event_id": result[1],
                    "key_id": result[2],
                    "content_type": result[3],
                    "payload": payload,
                    "created_at": result[5],
                }
            )
        return blocks

    def wipe_event(self, event_id: str, *, tombstone: bool = True) -> dict[str, int]:
        """
        Permanently delete every trace of an event in one transaction.

        Removes the event row, its content blocks, media assets, bulletins
        (and their comments), all RSVP rows (and the pre-minted access keys
        they link to), all key->content links for the event's content,
        and any key that no longer links to any remaining content. Intended
        for ephemeral event expiry; standard events use decommission_event
        (revoke-only) instead.

        Args:
            event_id: The event to wipe.
            tombstone: Whether to leave a tombstone row (set False when
                rolling back a partially-created event).

        Returns:
            Deletion counts per table, for logging and verification.
        """
        counts: dict[str, int] = {
            "comments": 0,
            "bulletins": 0,
            "media_assets": 0,
            "content_blocks": 0,
            "rsvps": 0,
            "key_content_links": 0,
            "keys": 0,
            "events": 0,
        }
        try:
            self.cursor.execute(
                "SELECT block_id FROM content_blocks WHERE event_id = ?", (event_id,)
            )
            block_ids = [row[0] for row in self.cursor.fetchall()]
            self.cursor.execute("SELECT asset_id FROM media_assets WHERE event_id = ?", (event_id,))
            asset_ids = [row[0] for row in self.cursor.fetchall()]
            self.cursor.execute("SELECT bulletin_id FROM bulletins WHERE event_id = ?", (event_id,))
            bulletin_ids = [row[0] for row in self.cursor.fetchall()]
            # Pre-minted RSVP keys may carry no content links yet (pending
            # approval), so they must be captured here before the rows vanish.
            self.cursor.execute("SELECT key_hash FROM rsvps WHERE event_id = ?", (event_id,))
            rsvp_keys = [row[0] for row in self.cursor.fetchall() if row[0]]
            content_ids = [event_id, *block_ids, *asset_ids, *bulletin_ids]
            # Keys touching this event's content, captured before links vanish
            affected_keys: set[str] = set()
            for content_id in content_ids:
                self.cursor.execute(
                    "SELECT DISTINCT key_hash FROM key_content_links WHERE content_id = ?",
                    (content_id,),
                )
                affected_keys.update(row[0] for row in self.cursor.fetchall())
            affected_keys.update(rsvp_keys)
            self.cursor.execute(
                """
                DELETE FROM comments
                WHERE bulletin_id IN (SELECT bulletin_id FROM bulletins WHERE event_id = ?)
                """,
                (event_id,),
            )
            counts["comments"] = self.cursor.rowcount
            self.cursor.execute("DELETE FROM bulletins WHERE event_id = ?", (event_id,))
            counts["bulletins"] = self.cursor.rowcount
            self.cursor.execute("DELETE FROM media_assets WHERE event_id = ?", (event_id,))
            counts["media_assets"] = self.cursor.rowcount
            self.cursor.execute("DELETE FROM content_blocks WHERE event_id = ?", (event_id,))
            counts["content_blocks"] = self.cursor.rowcount
            removed_links = 0
            for content_id in content_ids:
                self.cursor.execute(
                    "DELETE FROM key_content_links WHERE content_id = ?", (content_id,)
                )
                removed_links += self.cursor.rowcount
            counts["key_content_links"] = removed_links
            # Keys that exist solely for this event are deleted outright
            for key_hash in affected_keys:
                self.cursor.execute(
                    "SELECT COUNT(*) FROM key_content_links WHERE key_hash = ?", (key_hash,)
                )
                remaining = self.cursor.fetchone()
                if not remaining or remaining[0] == 0:
                    self.cursor.execute("DELETE FROM keys WHERE hash_key = ?", (key_hash,))
                    counts["keys"] = counts.get("keys", 0) + 1
            self.cursor.execute("DELETE FROM rsvps WHERE event_id = ?", (event_id,))
            counts["rsvps"] = self.cursor.rowcount
            self.cursor.execute("DELETE FROM events WHERE event_id = ?", (event_id,))
            counts["events"] = self.cursor.rowcount
            if tombstone and counts["events"] > 0:
                self.cursor.execute(
                    "INSERT OR IGNORE INTO event_tombstones (event_id, ended_at) VALUES (?, ?)",
                    (event_id, self._now_iso()),
                )
        except Exception:
            self.connection.rollback()
            raise
        self.connection.commit()
        return counts

    # ------------------------------------------------------------------
    # Key ↔ Content Links (many-to-many)
    # ------------------------------------------------------------------

    def add_key_content_link(self, key_hash: str, content_id: str, content_type: str) -> None:
        """Create a many-to-many link between a key and a content item."""
        self.cursor.execute(
            """
            INSERT OR IGNORE INTO key_content_links (key_hash, content_id, content_type)
            VALUES (?, ?, ?)
        """,
            (key_hash, content_id, content_type),
        )
        self.connection.commit()

    def get_content_ids_for_key(self, key_hash: str) -> list[dict]:
        """Get all content IDs linked to a given key hash."""
        self.cursor.execute(
            """
            SELECT content_id, content_type FROM key_content_links WHERE key_hash = ?
        """,
            (key_hash,),
        )
        results = self.cursor.fetchall()
        return [{"content_id": r[0], "content_type": r[1]} for r in results]

    def get_keys_for_content(self, content_id: str) -> list[str]:
        """Get all key hashes linked to a given content item."""
        self.cursor.execute(
            """
            SELECT key_hash FROM key_content_links WHERE content_id = ?
        """,
            (content_id,),
        )
        results = self.cursor.fetchall()
        return [r[0] for r in results]

    def get_parent_event(self, content_id: str) -> str | None:
        """
        Resolve a content item to its owning event.

        Event ids map to themselves; content blocks, bulletins and media
        assets resolve to their ``event_id``. Returns ``None`` for unknown
        ids. Used to let any key with event-level access read or contribute
        to content created after the key was issued.

        Args:
            content_id: An event, block, bulletin or media asset id.

        Returns:
            The owning event id, or ``None`` if the item is not found.
        """
        if not content_id:
            return None
        self.cursor.execute("SELECT 1 FROM events WHERE event_id = ?", (content_id,))
        if self.cursor.fetchone():
            return content_id
        for table in ("content_blocks", "bulletins", "media_assets"):
            event_queries = {
                "content_blocks": "SELECT event_id FROM content_blocks WHERE block_id = ?",
                "bulletins": "SELECT event_id FROM bulletins WHERE bulletin_id = ?",
                "media_assets": "SELECT event_id FROM media_assets WHERE asset_id = ?",
            }
            self.cursor.execute(event_queries[table], (content_id,))
            row = self.cursor.fetchone()
            if row:
                return row[0]
        return None

    # ------------------------------------------------------------------
    # Media Assets (Phase 2)
    # ------------------------------------------------------------------

    def add_media_asset(
        self,
        asset_id: str,
        event_id: str,
        key_id: str,
        filename: str,
        mime_type: str,
        data: bytes,
    ) -> None:
        """
        Add a media asset (flyer, image, document), encrypting the binary
        data at rest. Also creates a key_content_link for key-gated access.
        """
        now = self._now_iso()
        encrypted_data = self._encrypt_bytes(data)
        self.cursor.execute(
            """
            INSERT INTO media_assets
                (asset_id, event_id, key_id, filename, mime_type, size_bytes, data, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (asset_id, event_id, key_id, filename, mime_type, len(data), encrypted_data, now),
        )
        self.add_key_content_link(key_id, asset_id, "media")
        self.connection.commit()

    def get_media_asset(self, asset_id: str) -> dict | None:
        """Retrieve a media asset, decrypting the binary data."""
        self.cursor.execute("SELECT * FROM media_assets WHERE asset_id = ?", (asset_id,))
        result = self.cursor.fetchone()
        if result:
            try:
                data = self._decrypt_bytes(result[6])
            except (ValueError, TypeError) as err:
                message = f"Failed to decrypt media asset {asset_id}"
                raise DecryptionError(message) from err
            return {
                "id": result[0],
                "event_id": result[1],
                "key_id": result[2],
                "filename": result[3],
                "mime_type": result[4],
                "size_bytes": result[5],
                "data": data,
                "created_at": result[7],
            }
        return None

    def get_media_asset_meta(self, asset_id: str) -> dict | None:
        """Retrieve media metadata without decrypting or returning the blob."""
        self.cursor.execute(
            """
            SELECT asset_id, event_id, filename, mime_type, size_bytes, created_at
            FROM media_assets WHERE asset_id = ?
            """,
            (asset_id,),
        )
        result = self.cursor.fetchone()
        if result:
            return {
                "id": result[0],
                "event_id": result[1],
                "filename": result[2],
                "mime_type": result[3],
                "size_bytes": result[4],
                "created_at": result[5],
            }
        return None

    def list_media_assets(self, event_id: str | None = None) -> list[dict]:
        """List media assets, optionally filtered by event. Does not return binary data."""
        if event_id:
            self.cursor.execute("SELECT * FROM media_assets WHERE event_id = ?", (event_id,))
        else:
            self.cursor.execute("SELECT * FROM media_assets")
        results = self.cursor.fetchall()
        return [
            {
                "id": r[0],
                "event_id": r[1],
                "key_id": r[2],
                "filename": r[3],
                "mime_type": r[4],
                "size_bytes": r[5],
                "created_at": r[7],
            }
            for r in results
        ]

    def delete_media_asset(self, asset_id: str) -> bool:
        """Delete a media asset. Returns True if an asset was deleted."""
        self.cursor.execute("DELETE FROM media_assets WHERE asset_id = ?", (asset_id,))
        self.connection.commit()
        return self.cursor.rowcount > 0

    # ------------------------------------------------------------------
    # Bulletins (Phase 2 - Secure Communication Boards)
    # ------------------------------------------------------------------

    def add_bulletin(
        self,
        bulletin_id: str,
        event_id: str,
        key_id: str,
        title: str,
        body: str,
        author_id: str,
        media_id: str | None = None,
    ) -> None:
        """
        Add a bulletin (communication board post), encrypting the body at rest.
        Also creates a key_content_link for key-gated access.

        media_id optionally links an already-uploaded media asset to the post.
        """
        now = self._now_iso()
        encrypted_body = self._encrypt(body)
        self.cursor.execute(
            """
            INSERT INTO bulletins
                (bulletin_id, event_id, key_id, title, body, author_id,
                 media_id, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (bulletin_id, event_id, key_id, title, encrypted_body, author_id, media_id, now, now),
        )
        self.add_key_content_link(key_id, bulletin_id, "bulletin")
        self.connection.commit()

    def get_bulletin(self, bulletin_id: str) -> dict | None:
        """Retrieve a bulletin, decrypting the body."""
        self.cursor.execute("SELECT * FROM bulletins WHERE bulletin_id = ?", (bulletin_id,))
        result = self.cursor.fetchone()
        if result:
            try:
                body = self._decrypt(result[4])
            except (ValueError, TypeError) as err:
                message = f"Failed to decrypt bulletin {bulletin_id}"
                raise DecryptionError(message) from err
            return {
                "id": result[0],
                "event_id": result[1],
                "key_id": result[2],
                "title": result[3],
                "body": body,
                "author_id": result[5],
                "media_id": result[6],
                "created_at": result[7],
                "updated_at": result[8],
            }
        return None

    def list_bulletins(self, event_id: str | None = None) -> list[dict]:
        """List bulletins, optionally filtered by event. Does not return body content."""
        if event_id:
            self.cursor.execute(
                "SELECT * FROM bulletins WHERE event_id = ? ORDER BY created_at DESC",
                (event_id,),
            )
        else:
            self.cursor.execute("SELECT * FROM bulletins ORDER BY created_at DESC")
        results = self.cursor.fetchall()
        return [
            {
                "id": r[0],
                "event_id": r[1],
                "key_id": r[2],
                "title": r[3],
                "author_id": r[5],
                "media_id": r[6],
                "created_at": r[7],
                "updated_at": r[8],
            }
            for r in results
        ]

    def update_bulletin(
        self, bulletin_id: str, title: str | None = None, body: str | None = None
    ) -> bool:
        """Update a bulletin's title and/or body. Returns True if updated."""
        now = self._now_iso()

        if title is not None and body is not None:
            self.cursor.execute(
                "UPDATE bulletins SET title = ?, body = ?, updated_at = ? WHERE bulletin_id = ?",
                (title, self._encrypt(body), now, bulletin_id),
            )
        elif title is not None:
            self.cursor.execute(
                "UPDATE bulletins SET title = ?, updated_at = ? WHERE bulletin_id = ?",
                (title, now, bulletin_id),
            )
        elif body is not None:
            self.cursor.execute(
                "UPDATE bulletins SET body = ?, updated_at = ? WHERE bulletin_id = ?",
                (self._encrypt(body), now, bulletin_id),
            )
        else:
            return False

        self.connection.commit()
        return self.cursor.rowcount > 0

    def delete_bulletin(self, bulletin_id: str) -> bool:
        """Delete a bulletin and its comments. Returns True if a bulletin was deleted."""
        # Delete associated comments first
        self.cursor.execute("DELETE FROM comments WHERE bulletin_id = ?", (bulletin_id,))
        # Delete the bulletin
        self.cursor.execute("DELETE FROM bulletins WHERE bulletin_id = ?", (bulletin_id,))
        self.connection.commit()
        return self.cursor.rowcount > 0

    # ------------------------------------------------------------------
    # Comments (Phase 2 - Secure Communication Boards)
    # ------------------------------------------------------------------

    def add_comment(
        self,
        comment_id: str,
        bulletin_id: str,
        key_id: str,
        body: str,
        author_id: str,
        parent_comment_id: str | None = None,
    ) -> None:
        """Add a comment to a bulletin, encrypting the body at rest."""
        now = self._now_iso()
        encrypted_body = self._encrypt(body)
        self.cursor.execute(
            """
            INSERT INTO comments
                (comment_id, bulletin_id, key_id, body, author_id, created_at, parent_comment_id)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
            (comment_id, bulletin_id, key_id, encrypted_body, author_id, now, parent_comment_id),
        )
        self.connection.commit()

    def get_comment(self, comment_id: str) -> dict | None:
        """Retrieve a comment, decrypting the body."""
        self.cursor.execute("SELECT * FROM comments WHERE comment_id = ?", (comment_id,))
        result = self.cursor.fetchone()
        if result:
            try:
                body = self._decrypt(result[3])
            except (ValueError, TypeError) as err:
                message = f"Failed to decrypt comment {comment_id}"
                raise DecryptionError(message) from err
            return {
                "id": result[0],
                "bulletin_id": result[1],
                "key_id": result[2],
                "body": body,
                "author_id": result[4],
                "created_at": result[5],
                "parent_comment_id": result[6],
            }
        return None

    def list_comments(self, bulletin_id: str) -> list[dict]:
        """List all comments for a bulletin, decrypting bodies."""
        self.cursor.execute(
            "SELECT * FROM comments WHERE bulletin_id = ? ORDER BY created_at ASC",
            (bulletin_id,),
        )
        results = self.cursor.fetchall()
        comments: list[dict] = []
        for r in results:
            try:
                body = self._decrypt(r[3])
            except (ValueError, TypeError) as err:
                message = f"Failed to decrypt comment {r[0]}"
                raise DecryptionError(message) from err
            comments.append(
                {
                    "id": r[0],
                    "bulletin_id": r[1],
                    "key_id": r[2],
                    "body": body,
                    "author_id": r[4],
                    "created_at": r[5],
                    "parent_comment_id": r[6],
                }
            )
        return comments

    def delete_comment(self, comment_id: str) -> bool:
        """Delete a comment. Returns True if a comment was deleted."""
        self.cursor.execute("DELETE FROM comments WHERE comment_id = ?", (comment_id,))
        self.connection.commit()
        return self.cursor.rowcount > 0

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def close(self) -> None:
        """Close the database connection."""
        self.connection.close()
