# Copyright (c) 2026 gatekeyp contributors

"""HTTP routes for the RSVP funnel.

The attendee side is intentionally unauthenticated: anyone with the event id
can request an invite, subject to a per-client rate limit and an optional
shared passphrase. Every submission pre-mints its access key server-side; the
raw key is returned exactly once and stays grant-free until the organizer (or
the auto-approve dial) approves it. Organizer endpoints require the event's
organizer key.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from src.db.database_handler import DecryptionError
from src.rsvp.service import (
    MAX_AUTO_APPROVE,
    MAX_CONTACT_LENGTH,
    MAX_DISPLAY_NAME_LENGTH,
    MAX_MESSAGE_LENGTH,
    RSVP_STATUS_PENDING,
    RsvpGoneError,
    RsvpNotFoundError,
    RsvpValidationError,
)

if TYPE_CHECKING:
    from src.rsvp.service import RsvpService

_RETRY_AFTER_SECONDS = "600"


class KnockOptionInput(BaseModel):
    """One multiple-choice option in an organizer knock payload."""

    id: str | None = Field(default=None, max_length=64)
    label: str = Field(default="", max_length=128)


class KnockQuestionInput(BaseModel):
    """One knock question in an organizer settings payload."""

    id: str | None = Field(default=None, max_length=64)
    type: str = Field(default="", max_length=32)
    prompt: str = Field(default="", max_length=200)
    answers: list[str] | None = Field(default=None, max_length=10)
    options: list[KnockOptionInput] | None = Field(default=None, max_length=10)
    correct: str | None = Field(default=None, max_length=64)


class KnockRequest(BaseModel):
    """Attendee answers to the event's knock questions."""

    answers: dict[str, str] = Field(default_factory=dict)


class RsvpSubmissionRequest(BaseModel):
    """Request to RSVP to an event (unauthenticated, rate limited)."""

    display_name: str = Field(default="", max_length=MAX_DISPLAY_NAME_LENGTH)
    contact: str | None = Field(default=None, max_length=MAX_CONTACT_LENGTH)
    passphrase: str | None = Field(default=None, max_length=MAX_CONTACT_LENGTH)
    message: str | None = Field(default=None, max_length=MAX_MESSAGE_LENGTH)
    knock_token: str | None = Field(default=None, max_length=1024)
    # Honeypot: humans never see this field (hidden in the form). Bots that
    # fill it get a canned acknowledgement and nothing is stored or minted.
    website: str | None = Field(default=None, max_length=256)


class RsvpDecisionRequest(BaseModel):
    """Organizer decision on a pending RSVP."""

    organizer_key: str = Field(
        ...,
        min_length=1,
        max_length=2048,
    )
    rsvp_id: str = Field(..., min_length=1, max_length=256)
    decision: str = Field(..., min_length=1, max_length=16)


class RsvpSettingsRequest(BaseModel):
    """Update the RSVP gate for an event (organizer-gated)."""

    organizer_key: str = Field(
        ...,
        min_length=1,
        max_length=2048,
    )
    passphrase: str | None = Field(default=None, max_length=MAX_CONTACT_LENGTH)
    auto_approve: int | None = Field(default=None, ge=0, le=MAX_AUTO_APPROVE)
    knock: list[KnockQuestionInput] | None = None


class RsvpCardStyleRequest(BaseModel):
    """Set the event's invite-card style (organizer-gated)."""

    organizer_key: str = Field(
        ...,
        min_length=1,
        max_length=2048,
    )
    style: dict = Field(...)


def _request_knock_token(request: Request, knock: str | None) -> str | None:
    """Read the knock token from the header or the query string."""
    return request.headers.get("x-knock-token") or knock


def build_rsvp_router(  # noqa: C901, PLR0915 - many routes
    service: RsvpService,
) -> APIRouter:
    """Build the RSVP funnel router bound to the shared service."""
    router = APIRouter()

    @router.post("/api/events/{event_id}/rsvp", status_code=201)
    def submit_rsvp(event_id: str, body: RsvpSubmissionRequest, request: Request) -> dict:
        """Submit an RSVP and receive the pre-minted access card (shown once)."""
        if body.website:
            # Honeypot hit: acknowledge like a real submission, store nothing.
            return {
                "rsvp_id": None,
                "event_id": event_id,
                "status": RSVP_STATUS_PENDING,
                "message": "RSVP received; your access card will arrive once approved",
            }
        client_id = request.client.host if request.client else "unknown"
        if not service.rate_limiter.allow(client_id):
            raise HTTPException(
                status_code=429,
                detail="Too many RSVP attempts; try again later",
                headers={"Retry-After": _RETRY_AFTER_SECONDS},
            )
        try:
            return service.submit_rsvp(
                event_id,
                body.display_name or None,
                contact=body.contact,
                passphrase=body.passphrase,
                message=body.message,
                knock_token=body.knock_token,
            )
        except RsvpValidationError as err:
            raise HTTPException(status_code=400, detail=str(err)) from err
        except RsvpNotFoundError as err:
            raise HTTPException(status_code=404, detail=str(err)) from err
        except RsvpGoneError as err:
            raise HTTPException(status_code=410, detail=str(err)) from err

    @router.post("/api/events/{event_id}/rsvp/knock")
    def verify_knock(event_id: str, body: KnockRequest, request: Request) -> dict:
        """Verify the attendee's knock answers and return an unlock token."""
        client_id = request.client.host if request.client else "unknown"
        if not service.knock_rate_limiter.allow(client_id):
            raise HTTPException(
                status_code=429,
                detail="Too many attempts; try again later",
                headers={"Retry-After": _RETRY_AFTER_SECONDS},
            )
        try:
            return service.verify_knock(event_id, body.answers)
        except RsvpValidationError as err:
            raise HTTPException(status_code=400, detail=str(err)) from err
        except RsvpNotFoundError as err:
            raise HTTPException(status_code=404, detail=str(err)) from err
        except RsvpGoneError as err:
            raise HTTPException(status_code=410, detail=str(err)) from err

    @router.get("/api/events/{event_id}/rsvp/view")
    def rsvp_public_view(event_id: str, request: Request, knock: str | None = None) -> JSONResponse:
        """Minimal public RSVP-page data: title, description, gate flags."""
        try:
            view = service.get_public_view(event_id, _request_knock_token(request, knock))
        except RsvpNotFoundError as err:
            raise HTTPException(status_code=404, detail="Event not found") from err
        return JSONResponse(view, headers={"Cache-Control": "no-store"})

    @router.get("/api/events/by-slug/{slug}/rsvp/view")
    def rsvp_public_view_by_slug(
        slug: str, request: Request, knock: str | None = None
    ) -> JSONResponse:
        """Resolve a human-readable share slug to an event's public RSVP view."""
        try:
            view = service.get_public_view_by_slug(slug, _request_knock_token(request, knock))
        except RsvpNotFoundError as err:
            raise HTTPException(status_code=404, detail="Event not found") from err
        return JSONResponse(view, headers={"Cache-Control": "no-store"})

    @router.get("/api/events/{event_id}/rsvp/flyer")
    def rsvp_public_flyer(
        event_id: str,
        request: Request,
        knock: str | None = None,
        key: str | None = None,
    ) -> Response:
        """Serve the event poster; gated by knock token or event key."""
        try:
            event, gated = service.authorize_public_asset(
                event_id, knock_token=_request_knock_token(request, knock), key=key
            )
        except RsvpValidationError as err:
            raise HTTPException(status_code=403, detail=str(err)) from err
        except RsvpNotFoundError as err:
            raise HTTPException(status_code=404, detail="Event not found") from err
        except RsvpGoneError as err:
            raise HTTPException(status_code=410, detail="This event has ended") from err
        asset_id = event.get("flyer_asset_id")
        if asset_id is None:
            raise HTTPException(status_code=404, detail="No flyer for this event")
        try:
            asset = service.db.get_media_asset(asset_id)
        except DecryptionError as err:
            message = "Flyer could not be decrypted"
            raise HTTPException(status_code=500, detail=message) from err
        if asset is None:
            raise HTTPException(status_code=404, detail="Flyer not found")
        filename = quote(asset["filename"])
        headers = {
            "Content-Disposition": f'inline; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
        }
        if gated:
            headers["Cache-Control"] = "private, no-store"
        else:
            # Public poster, immutable per asset id: browsers may cache it
            # for a day instead of re-downloading + re-decrypting the blob
            # on every funnel visit. Gated posters are never cached.
            headers["Cache-Control"] = "public, max-age=86400"
            headers["ETag"] = f'"{asset_id}"'
        return Response(
            content=asset["data"],
            media_type=asset["mime_type"],
            headers=headers,
        )

    @router.get("/api/events/{event_id}/rsvp/card-cover")
    def rsvp_card_cover(
        event_id: str,
        request: Request,
        knock: str | None = None,
        key: str | None = None,
    ) -> Response:
        """Serve the organizer's dedicated card image; gated like the flyer."""
        try:
            _, gated = service.authorize_public_asset(
                event_id, knock_token=_request_knock_token(request, knock), key=key
            )
        except RsvpValidationError as err:
            raise HTTPException(status_code=403, detail=str(err)) from err
        except RsvpNotFoundError as err:
            raise HTTPException(status_code=404, detail="Event not found") from err
        except RsvpGoneError as err:
            raise HTTPException(status_code=410, detail="This event has ended") from err
        try:
            asset = service.get_card_cover_asset(event_id)
        except RsvpNotFoundError as err:
            message = "No card cover for this event"
            raise HTTPException(status_code=404, detail=message) from err
        except RsvpGoneError as err:
            raise HTTPException(status_code=410, detail="This event has ended") from err
        except DecryptionError as err:
            message = "Card cover could not be decrypted"
            raise HTTPException(status_code=500, detail=message) from err
        filename = quote(asset["filename"])
        headers = {
            "Content-Disposition": f'inline; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
        }
        if gated:
            headers["Cache-Control"] = "private, no-store"
        else:
            headers["Cache-Control"] = "public, max-age=86400"
            headers["ETag"] = f'"{asset["id"]}"'
        return Response(
            content=asset["data"],
            media_type=asset["mime_type"],
            headers=headers,
        )

    @router.post("/api/events/{event_id}/rsvp/decide")
    def decide_rsvp(event_id: str, body: RsvpDecisionRequest) -> dict:
        """Approve or deny an RSVP (organizer-gated)."""
        try:
            return service.decide(body.organizer_key, event_id, body.rsvp_id, body.decision)
        except RsvpValidationError as err:
            raise HTTPException(status_code=400, detail=str(err)) from err
        except RsvpNotFoundError as err:
            raise HTTPException(status_code=404, detail=str(err)) from err

    @router.get("/api/events/{event_id}/rsvp/settings")
    def get_rsvp_settings(event_id: str, key: str) -> dict:
        """Read the RSVP gate settings (organizer-gated)."""
        try:
            return service.get_rsvp_settings(key, event_id)
        except RsvpValidationError as err:
            raise HTTPException(status_code=400, detail=str(err)) from err

    @router.post("/api/events/{event_id}/rsvp/settings")
    def update_rsvp_settings(event_id: str, body: RsvpSettingsRequest) -> dict:
        """Set the RSVP gate: knock questions or legacy passphrase + dial."""
        knock = [q.model_dump() for q in body.knock] if body.knock is not None else None
        try:
            return service.update_rsvp_settings(
                body.organizer_key,
                event_id,
                passphrase=body.passphrase,
                auto_approve=body.auto_approve,
                knock=knock,
            )
        except RsvpValidationError as err:
            raise HTTPException(status_code=400, detail=str(err)) from err

    @router.post("/api/events/{event_id}/rsvp/card-style")
    def update_rsvp_card_style(event_id: str, body: RsvpCardStyleRequest) -> dict:
        """Set the event's invite-card style (organizer-gated)."""
        try:
            return service.update_rsvp_card_style(body.organizer_key, event_id, body.style)
        except RsvpValidationError as err:
            raise HTTPException(status_code=400, detail=str(err)) from err
        except RsvpNotFoundError as err:
            raise HTTPException(status_code=404, detail=str(err)) from err

    @router.get("/api/events/{event_id}/rsvp/list")
    def list_rsvps(event_id: str, key: str) -> list[dict]:
        """List RSVPs for the organizer tab (contacts decrypted server-side)."""
        try:
            return service.list_rsvps_for_event(key, event_id)
        except RsvpValidationError as err:
            raise HTTPException(status_code=400, detail=str(err)) from err

    return router
