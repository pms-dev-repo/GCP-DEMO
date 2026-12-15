from __future__ import annotations

import hashlib
import logging
from datetime import date, datetime, timezone
from time import sleep
from typing import Any
from uuid import uuid4

import httpx
import requests
import streamlit as st

from core.config import load_client_config
from services.database import get_supabase
from services.guest_transportation_service import (
    _is_pm_room,
    _reservation_id,
    map_ohip_transportation_reservation,
)
from services.ohip_client import OhipClient, OhipError
from services.ohip_diagnostics import safe_metadata
from services.ohip_config import load_ohip_config
from services.twilio_service import (
    InvalidPhoneNumberError,
    mask_phone_number,
    normalize_phone_number,
    send_sms,
)


SMS_MESSAGES_TABLE = "sms_messages"
SMS_OPT_OUTS_TABLE = "sms_opt_outs"


class SmsAuditError(RuntimeError):
    """Raised when a message cannot be safely recorded in the audit log."""


def phone_hash(phone: str) -> str:
    return hashlib.sha256(phone.encode("utf-8")).hexdigest()


def sms_guest_name(guest: dict[str, Any]) -> str:
    name = str(guest.get("full_name") or "").strip() or "Guest"
    title = str(guest.get("profile_title") or "").strip()
    if not title or name.split(maxsplit=1)[0].rstrip(".").casefold() == title.rstrip(".").casefold():
        return name
    return f"{title} {name}"


def personalize_message(template: str, guest: dict[str, Any], hotel_name: str) -> str:
    stay = guest.get("stay") or {}
    first_name = (str(guest.get("first_name") or guest.get("full_name") or "").split() or ["Guest"])[0]
    title = str(guest.get("profile_title") or "").strip()
    surname = str(guest.get("last_name") or "").strip()
    values = {
        "first_name": first_name,
        "guest_title": title,
        "guest_name": sms_guest_name(guest),
        "salutation": f"{title} {surname}" if title and surname else (
            sms_guest_name(guest) if title else first_name
        ),
        "hotel_name": hotel_name,
        "arrival_date": str(stay.get("arrival_date") or ""),
        "departure_date": str(stay.get("departure_date") or ""),
    }
    message = str(template or "")
    for key, value in values.items():
        message = message.replace("{{" + key + "}}", value)
    return message.strip()


def map_sms_recipient(
    record: dict[str, Any], default_country_code: str, opted_out_hashes: set[str] | None = None
) -> dict[str, Any] | None:
    guest = map_ohip_transportation_reservation(record, "Departure")
    if _is_pm_room(guest):
        return None
    if str(guest.get("reservation_status") or "").upper() == "CANCELLED":
        return None

    raw_phone = str(guest.get("phone") or "").strip()
    normalized_phone = ""
    reason = "Missing phone"
    if raw_phone:
        try:
            normalized_phone = normalize_phone_number(raw_phone, default_country_code)
            reason = ""
        except InvalidPhoneNumberError:
            reason = "Invalid phone"

    hashed = phone_hash(normalized_phone) if normalized_phone else ""
    if hashed and hashed in (opted_out_hashes or set()):
        reason = "Opted out"

    guest.update(
        {
            "phone": normalized_phone,
            "phone_masked": mask_phone_number(normalized_phone) if normalized_phone else "—",
            "phone_hash": hashed,
            "eligible": not reason,
            "ineligible_reason": reason,
        }
    )
    return guest


class SmsLoadError(RuntimeError):
    pass


def _read_with_retry(read, *args, **kwargs):
    try:
        return read(*args, **kwargs)
    except (OhipError, requests.RequestException, httpx.TransportError) as exc:
        cause = exc.__cause__ if isinstance(exc, OhipError) else exc
        status = safe_metadata(exc)["http_status"]
        if status not in {500, 502, 503, 504} and not isinstance(
            cause, (requests.ConnectionError, requests.Timeout, httpx.TransportError)
        ):
            raise
        sleep(0.35)

    return read(*args, **kwargs)


class OhipSmsSource:
    """Read-only OHIP source for full departure reservations."""

    def __init__(self, client: OhipClient, default_country_code: str) -> None:
        self.client = client
        self.default_country_code = default_country_code

    def _search_all(self, departure_date: date) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        while len(records) < 5000:
            result = _read_with_retry(
                self.client.search_reservations,
                search_type="Departure",
                start_date=departure_date,
                end_date=departure_date,
                limit=200,
                offset=len(records),
            )
            records.extend(result.records)
            if len(result.records) < 200:
                break
        return records

    def load(self, departure_date: date, opted_out_hashes: set[str] | None = None) -> list[dict[str, Any]]:
        recipients: list[dict[str, Any]] = []
        seen: set[str] = set()
        for summary in self._search_all(departure_date):
            reservation_id = _reservation_id(summary)
            if not reservation_id or reservation_id in seen:
                continue
            seen.add(reservation_id)
            result = _read_with_retry(self.client.get_reservation, reservation_id)
            detail = result.records[0] if result.records else summary
            recipient = map_sms_recipient(
                detail, self.default_country_code, opted_out_hashes
            )
            if recipient:
                recipients.append(recipient)
        return recipients


@st.cache_resource(show_spinner=False)
def _get_sms_ohip_client(client_code: str) -> OhipClient:
    config = load_client_config(client_code)
    return OhipClient(load_ohip_config(config))


def load_opted_out_hashes(client_code: str) -> set[str]:
    response = (
        get_supabase().table(SMS_OPT_OUTS_TABLE).select("phone_hash")
        .eq("client_code", client_code).eq("active", True).execute()
    )
    return {str(row["phone_hash"]) for row in (response.data or []) if row.get("phone_hash")}


@st.cache_data(show_spinner=False, ttl=300)
def load_sms_departures(client_code: str, departure_date: date) -> list[dict[str, Any]]:
    config = load_client_config(client_code)
    sms_config = config.get("guest_sms") or {}
    country_code = str(sms_config.get("default_country_code") or "").strip()
    logger = logging.getLogger(__name__)
    try:
        opted_out = _read_with_retry(load_opted_out_hashes, client_code)
    except Exception as exc:
        logger.warning("Guest SMS load failed at consent register (%s)", type(exc).__name__)
        raise SmsLoadError(
            "Could not verify SMS consent. Choose Update from OPERA to try again."
        ) from None

    try:
        return OhipSmsSource(_get_sms_ohip_client(client_code), country_code).load(
            departure_date, opted_out
        )
    except Exception as exc:
        details = safe_metadata(exc)
        logger.warning(
            "Guest SMS load failed at OPERA (%s, HTTP %s)",
            details["category"], details["http_status"],
        )
        raise SmsLoadError(
            "Could not load departures from OPERA. Choose Update from OPERA to try again."
        ) from None


def send_recipient_message(
    *, client_code: str, guest: dict[str, Any], body: str, send_mode: str,
    sent_by: str, batch_id: str | None = None,
) -> dict[str, str]:
    if not guest.get("eligible") or not guest.get("phone"):
        raise ValueError("This reservation is not eligible for SMS.")
    if send_mode not in {"on_demand", "bulk"}:
        raise ValueError("Invalid SMS send mode.")

    audit_id = str(uuid4())
    now = datetime.now(timezone.utc).isoformat()
    config = load_client_config(client_code)
    hotel_id = str((config.get("ohip") or {}).get("hotel_id") or "").strip()
    audit = {
        "id": audit_id,
        "batch_id": batch_id,
        "client_code": client_code,
        "hotel_id": hotel_id,
        "reservation_id": str(guest.get("reservation_id") or ""),
        "confirmation_number": str(guest.get("confirmation_number") or ""),
        "guest_name": str(guest.get("full_name") or ""),
        "phone_masked": str(guest.get("phone_masked") or ""),
        "phone_hash": str(guest.get("phone_hash") or ""),
        "message_body": str(body).strip(),
        "send_mode": send_mode,
        "status": "pending",
        "sent_by": sent_by,
        "created_at": now,
        "updated_at": now,
    }
    try:
        get_supabase().table(SMS_MESSAGES_TABLE).insert(audit).execute()
    except Exception as exc:
        raise SmsAuditError("The SMS audit log is unavailable; no message was sent.") from exc

    try:
        result = send_sms(to=str(guest["phone"]), body=str(body))
    except Exception as exc:
        get_supabase().table(SMS_MESSAGES_TABLE).update(
            {"status": "failed", "error_message": type(exc).__name__, "updated_at": datetime.now(timezone.utc).isoformat()}
        ).eq("id", audit_id).execute()
        raise

    get_supabase().table(SMS_MESSAGES_TABLE).update(
        {"twilio_sid": result.sid, "status": result.status, "updated_at": datetime.now(timezone.utc).isoformat()}
    ).eq("id", audit_id).execute()
    return {"id": audit_id, "sid": result.sid, "status": result.status}
