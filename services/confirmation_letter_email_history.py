"""SMTP acceptance history for confirmation letters."""
from datetime import datetime, timezone

import streamlit as st
from httpx import HTTPError
from postgrest.exceptions import APIError

from services.database import DatabaseConfigurationError, get_supabase
from services.template_service import staff_scope

TABLE = "confirmation_letter_email_history"
STORAGE_ERRORS = (APIError, HTTPError, DatabaseConfigurationError)
SESSION_KEY = "confirmation_letter_email_history"


def _reservation_scope(guest: dict) -> tuple[str, str, str]:
    client, actor = staff_scope("confirmation_letters")
    reservation = str(guest.get("reservation_id") or "").strip()
    if client not in {"sandy_lane", "GCPHOTEL"} or guest.get("client_code") != client or not reservation:
        raise PermissionError("An authorized Sandy Lane reservation is required.")
    return client, reservation, actor


def record_acceptance(guest: dict, request_id: str, document: tuple[str, int], recipient: str) -> None:
    client, reservation, actor = _reservation_scope(guest)
    template_id, version = document
    event = {
        "id": request_id,
        "client_code": client,
        "reservation_id": reservation,
        "template_id": template_id,
        "version": version,
        "reservation_recipient": recipient.casefold() == str(guest.get("email") or "").strip().casefold(),
        "accepted_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sent_by": actor,
    }
    events = st.session_state.setdefault(SESSION_KEY, {})
    for key in ((client, reservation), (client, reservation, template_id)):
        previous = events.get(key)
        if event["reservation_recipient"] or not (previous and previous["reservation_recipient"]):
            events[key] = event
    try:
        get_supabase().table(TABLE).insert(event).execute()
    except STORAGE_ERRORS:
        return


def latest_acceptance(guest: dict, *, template_id: str | None = None) -> tuple[dict | None, bool]:
    client, reservation, _ = _reservation_scope(guest)
    key = (client, reservation, template_id) if template_id else (client, reservation)
    local = st.session_state.get(SESSION_KEY, {}).get(key)
    try:
        query = (get_supabase().table(TABLE).select("accepted_at,version,reservation_recipient")
                 .eq("client_code", client).eq("reservation_id", reservation))
        if template_id:
            query = query.eq("template_id", template_id)
        rows = (query.order("reservation_recipient", desc=True)
                .order("accepted_at", desc=True).limit(1).execute().data or [])
    except STORAGE_ERRORS:
        return local, False
    candidates = [*rows, *([local] if local else [])]
    latest = max(candidates, key=lambda event: (
        event["reservation_recipient"], datetime.fromisoformat(event["accepted_at"])
    ), default=None)
    return latest, True
