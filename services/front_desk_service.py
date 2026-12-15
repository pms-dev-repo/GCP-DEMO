from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
import secrets
from urllib.parse import urlparse, urlencode
from uuid import uuid4

from PIL import Image
import streamlit as st
from core.config import load_client_config
from services.database import get_supabase
from services.settings import get_setting
from services.template_service import staff_scope, render_template
from services.front_desk_mail import mail_settings, send_email, validate_address
from services.front_desk_documents import build_document
from services.front_desk_ohip import FrontDeskOhip

TABLE = "front_desk_requests"
DEFAULT_CONSENT = "I confirm that the information provided is accurate and authorize the hotel to use it to prepare my stay. My signature confirms this registration information; it does not authorize a payment. Please contact the Front Desk to correct your information."
DEFAULT_BODY = "Dear {{guest_name}},\n\nPlease complete your {{purpose}} for your stay at {{hotel_name}}.\n\n{{guest_link}}\n\nThis private link expires on {{expires_at}}. Please do not forward it.\n\nKind regards,\nFront Desk"


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def module_for(kind: str) -> str:
    if kind not in {"registration", "checkout"}:
        raise ValueError("Unknown request type.")
    return "registration_cards" if kind == "registration" else "checkout"


def token_hash(token: str) -> str:
    if not 32 <= len(str(token)) <= 128:
        raise ValueError("This private link is invalid or expired.")
    return sha256(token.encode()).hexdigest()


def eligible(guest: dict, kind: str) -> bool:
    status = str(guest.get("reservation_status", "")).replace("_", "").replace(" ", "").upper()
    statuses = {"RESERVED", "DUEIN"} if kind == "registration" else {"INHOUSE", "CHECKEDIN", "DUEOUT"}
    return (guest.get("movement") == ("Arrivals" if kind == "registration" else "Departures")
        and status in statuses and bool(guest.get("reservation_id"))
        and str(guest.get("room_type", "")).upper() != "PM" and not str(guest.get("room", "")).startswith("9"))


def list_requests(kind: str) -> list[dict]:
    client, _ = staff_scope(module_for(kind))
    return get_supabase().table(TABLE).select("id,reservation_id,confirmation_number,status,created_at,sent_at,completed_at,opera_status,choice:response->>choice,expires_at,delivery_error,opera_error").eq("client_code", client).eq("kind", kind).order("created_at", desc=True).limit(500).execute().data or []


def staff_request(request_id: str, kind: str) -> dict:
    client, _ = staff_scope(module_for(kind))
    rows = get_supabase().table(TABLE).select("*").eq("id", request_id).eq("client_code", client).eq("kind", kind).execute().data
    if not rows:
        raise ValueError("Request not found for this property.")
    return rows[0]


def prepare(guest: dict, kind: str, template_id: str | None = None, consent_id: str | None = None) -> tuple[dict, str]:
    client, actor = staff_scope(module_for(kind))
    if not eligible(guest, kind):
        raise ValueError("This reservation is not eligible for this workflow.")
    recipient = validate_address(guest.get("email", ""))
    config = load_client_config(client)
    consent = DEFAULT_CONSENT
    snapshot = {"subject": "Please complete your pre-registration" if kind == "registration" else "Please review your departure folio", "content": DEFAULT_BODY, "version": 1}
    for ident, is_consent in ((template_id, False), (consent_id, True)):
        if not ident:
            continue
        rows = get_supabase().table("communication_templates").select("*").eq("client_code", client).eq("id", ident).eq("status", "Active").execute().data
        expected = "Consent" if is_consent else ("Registration" if kind == "registration" else "Check-Out")
        if not rows or rows[0]["category"] != expected:
            raise ValueError("Select an active template in the correct category.")
        if is_consent:
            consent = rows[0]["content"]
        else:
            snapshot = {key: rows[0][key] for key in ("subject", "content", "version", "id")}
    snapshot["consent"] = consent
    stay = guest.get("stay", {})
    guest_snapshot = {"full_name": guest.get("full_name", ""), "email": recipient,
        "hotel_name": config["client"]["name"], "arrival_date": stay.get("arrival_date", ""),
        "departure_date": stay.get("departure_date", ""), "confirmation_number": guest.get("confirmation_number", "")}
    if not guest_snapshot["confirmation_number"]:
        raise ValueError("A reservation confirmation number is required.")
    token = secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc) + timedelta(hours=48)
    row = {"id": str(uuid4()), "client_code": client, "hotel_id": config["ohip"]["hotel_id"],
        "reservation_id": guest["reservation_id"], "confirmation_number": guest_snapshot["confirmation_number"],
        "kind": kind, "token_hash": token_hash(token), "expires_at": expires.isoformat(), "status": "Prepared",
        "guest": guest_snapshot, "template_snapshot": snapshot, "created_by": actor,
        "document": FrontDeskOhip(config).folio(guest["reservation_id"]) if kind == "checkout" else {}}
    # Only unsent drafts can be replaced, using a compare-and-set guard.
    existing = get_supabase().table(TABLE).select("id,status").eq("client_code", client).eq("reservation_id", guest["reservation_id"]).eq("kind", kind).execute().data
    if existing:
        if existing[0]["status"] != "Prepared":
            raise ValueError("A request already exists. Review its status before contacting the guest again.")
        row["id"] = existing[0]["id"]
        result = get_supabase().table(TABLE).update(row).eq("id", row["id"]).eq("client_code", client).eq("status", "Prepared").execute()
    else:
        result = get_supabase().table(TABLE).insert(row).execute()
    if not result.data:
        raise ValueError("The request changed in another session. Reload and try again.")
    return result.data[0], token


def email_preview(row: dict, token: str) -> tuple[str, str]:
    if token_hash(token) != row["token_hash"]:
        raise ValueError("Prepare the request again to create a new private link.")
    base = str(get_setting("FRONT_DESK_PUBLIC_URL", "")).rstrip("/")
    parsed = urlparse(base)
    if parsed.scheme != "https" or not parsed.netloc or parsed.query or parsed.fragment or parsed.username:
        raise ValueError("Set FRONT_DESK_PUBLIC_URL to the HTTPS address of this deployment.")
    values = {**row["guest"], "guest_name": row["guest"]["full_name"], "purpose": "registration card" if row["kind"] == "registration" else "folio review", "expires_at": row["expires_at"], "guest_link": base + "/?" + urlencode({"guest_request": token})}
    template = row["template_snapshot"]
    return render_template(template["subject"], values), render_template(template["content"], values)


def deliver(request_id: str, kind: str, token: str) -> None:
    row = staff_request(request_id, kind)
    mail_settings()
    subject, body = email_preview(row, token)
    pdf = build_document(row) if kind == "checkout" else None
    claimed = get_supabase().table(TABLE).update({"status": "Sending"}).eq("id", request_id).eq("status", "Prepared").eq("token_hash", token_hash(token)).gt("expires_at", now()).execute().data
    if not claimed:
        raise ValueError("This request was already sent, changed, or expired.")
    try:
        send_email(row["guest"]["email"], subject, body, request_id, pdf)
    except Exception:
        get_supabase().table(TABLE).update({"status": "DeliveryUnknown", "delivery_error": "Delivery could not be confirmed. Check the mail provider before retrying."}).eq("id", request_id).eq("status", "Sending").execute()
        raise ValueError("Delivery could not be confirmed. No automatic retry will be made.") from None
    get_supabase().table(TABLE).update({"status": "Sent", "sent_at": now()}).eq("id", request_id).eq("status", "Sending").execute()


def public_request(token: str) -> dict:
    rows = get_supabase().table(TABLE).select("*").eq("token_hash", token_hash(token)).gt("expires_at", now()).in_("status", ["Sending", "Sent", "DeliveryUnknown", "Completed"]).execute().data
    if not rows:
        raise ValueError("This private link is invalid, expired, or no longer available.")
    return rows[0]


def validate_registration(response: dict, signature: bytes) -> dict:
    keys = ("legal_name", "email", "phone", "nationality", "address", "document_type", "document_number")
    cleaned = {key: str(response.get(key, "")).strip() for key in keys}
    if not all(cleaned.values()) or any(len(value) > 500 for value in cleaned.values()):
        raise ValueError("Complete all required fields (maximum 500 characters each).")
    validate_address(cleaned["email"])
    if response.get("consent") is not True:
        raise ValueError("Please accept the registration statement before signing.")
    if not signature or len(signature) > 500000:
        raise ValueError("A handwritten signature is required.")
    try:
        img = Image.open(BytesIO(signature))
        if img.format != "PNG" or img.width * img.height > 1000000:
            raise ValueError
        img = img.convert("RGBA")
        bg = Image.new("RGBA", img.size, "white")
        bg.alpha_composite(img)
        pixels = bg.convert("RGB")
        if sum(1 for y in range(pixels.height) for x in range(pixels.width) if max(pixels.getpixel((x, y))) < 220) < 25:
            raise ValueError
    except Exception:
        raise ValueError("Draw a visible signature before submitting.") from None
    return {**cleaned, "consent": True, "signature_png_base64": base64.b64encode(signature).decode("ascii")}


def submit_response(token: str, response: dict, signature: bytes = b"") -> dict:
    row = public_request(token)
    if row["status"] == "Completed":
        return row
    if row["kind"] == "registration":
        cleaned = validate_registration(response, signature)
    else:
        choice = response.get("choice")
        if choice not in {"card_on_file", "front_desk"} or response.get("consent") is not True or not str(response.get("legal_name", "")).strip():
            raise ValueError("Select a departure preference, enter your name, and confirm your response.")
        cleaned = {"choice": choice, "legal_name": str(response["legal_name"]).strip()[:200], "consent": True,
            "balance": row["document"]["balance"], "currency": row["document"]["currency"], "folio_as_of": row["document"]["as_of"]}
    completed = now()
    cleaned["signed_at"] = completed
    result = get_supabase().table(TABLE).update({"response": cleaned, "status": "Completed", "completed_at": completed}).eq("id", row["id"]).eq("token_hash", token_hash(token)).gt("expires_at", completed).in_("status", ["Sending", "Sent", "DeliveryUnknown"]).execute()
    if not result.data:
        raise ValueError("This request has already been completed or has expired.")
    completed_row = result.data[0]
    if completed_row["kind"] == "registration":
        config = load_client_config(completed_row["client_code"])
        if config.get("front_desk", {}).get("opera_write_enabled"):
            try:
                _sync_completed_registration(completed_row)
            except Exception:
                # A PMS outage must never discard the guest's signed response.
                pass
    return completed_row


def sync_registration(request_id: str) -> None:
    row = staff_request(request_id, "registration")
    _sync_completed_registration(row)


def _sync_completed_registration(row: dict) -> None:
    request_id = row["id"]
    if row["status"] != "Completed":
        raise ValueError("A signed registration card is required.")
    if row["opera_status"] == "Synced":
        return
    config = load_client_config(row["client_code"])
    adapter = FrontDeskOhip(config)
    if not config.get("front_desk", {}).get("opera_write_enabled") or not config.get("front_desk", {}).get("attachment_link_type"):
        raise ValueError("Configure and validate the OPERA attachment link type before enabling synchronization.")
    claimed = get_supabase().table(TABLE).update({"opera_status": "Syncing", "opera_error": None}).eq("id", request_id).in_("opera_status", ["Pending", "RetryRequired"]).execute().data
    if not claimed:
        raise ValueError("Synchronization is already running or awaiting reconciliation.")
    try:
        if not row.get("opera_attachment_at"):
            adapter.attach_registration(row["reservation_id"], request_id, build_document(row))
            get_supabase().table(TABLE).update({"opera_attachment_at": now()}).eq("id", request_id).execute()
        adapter.preregister(row["reservation_id"], row["confirmation_number"])
        get_supabase().table(TABLE).update({"opera_status": "Synced", "opera_synced_at": now()}).eq("id", request_id).execute()
    except Exception:
        get_supabase().table(TABLE).update({"opera_status": "ReviewRequired", "opera_error": "Verify the attachment and pre-registration in OPERA before any retry."}).eq("id", request_id).execute()
        raise ValueError("OPERA synchronization could not be confirmed. The signed card remains saved in GCP.") from None
