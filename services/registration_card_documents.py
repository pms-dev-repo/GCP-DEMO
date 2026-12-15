"""Render and retrieve signed registration cards."""
from __future__ import annotations

from hashlib import sha256
from urllib.parse import quote

from services.database import get_supabase
from services.front_desk_documents import build_document

BUCKET = "registration-card-documents"
PRIVACY_CONSENT = "I authorize the hotel to process the information provided for purposes related to my stay."
MARKETING_CONSENT = "I would like to receive hotel news and promotional communications."


def render_card_pdf(card: dict) -> bytes:
    guest = card.get("guest") or {}
    return build_document({
        "id": card["registration_card_number"],
        "kind": "registration",
        "guest": guest,
        "registration_details": {
            key: guest.get(key) for key in ("room", "room_type", "adults", "children")
        },
        "template_snapshot": card.get("template_snapshot") or {
            "consent": PRIVACY_CONSENT, "marketing_consent": MARKETING_CONSENT,
        },
        "response": card.get("response") or {},
    })


def store_card_pdf(card: dict) -> dict:
    pdf = render_card_pdf(card)
    # An immutable signed response produces one stable object per property/card.
    path = "/".join(quote(str(part), safe="") for part in (
        card["client_code"], card["registration_card_number"], "signed.pdf",
    ))
    get_supabase().storage.from_(BUCKET).upload(
        path, pdf, file_options={"content-type": "application/pdf", "upsert": "true"},
    )
    guest = card.get("guest") or {}
    return {
        "status": "Stored", "bucket": BUCKET, "path": path,
        "filename": f"{card['registration_card_number']}.pdf",
        "content_type": "application/pdf", "size_bytes": len(pdf),
        "sha256": sha256(pdf).hexdigest(), "completed_at": card.get("completed_at"),
        "attachment_state": "Demo only",
        "client_code": card["client_code"], "hotel_id": guest.get("hotel_id"),
        "reservation_id": guest.get("reservation_id"),
        "reservation_name_id": guest.get("reservation_name_id"),
        "confirmation_number": card.get("confirmation_number"),
    }


def download_card_pdf(card: dict) -> bytes:
    """Return the verified signed PDF for the staff-selected demo card."""
    document = card.get("final_document") or {}
    expected = "/".join(quote(str(part), safe="") for part in (
        card["client_code"], card["registration_card_number"], "signed.pdf",
    ))
    if card.get("status") != "Signed" or document.get("status") != "Stored" or (
        document.get("bucket") != BUCKET or document.get("path") != expected
    ):
        raise ValueError("The final PDF is not available.")
    data = get_supabase().storage.from_(BUCKET).download(expected)
    if len(data) != document.get("size_bytes") or sha256(data).hexdigest() != document.get("sha256"):
        raise ValueError("The final PDF could not be verified.")
    return data
