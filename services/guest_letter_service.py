"""Read-only Guest Letters consumption of property-owned Studio templates."""
from __future__ import annotations

from io import BytesIO
from docx import Document
from services.guest_letter_branding import apply_classic_letterhead, use_classic_title
from services.guest_letter_dates import format_guest_letter_date

from core.config import load_client_config, module_enabled
from services.template_service import staff_scope, render_template, template_content_issues
from services.database import get_supabase


def guest_letter_scope() -> tuple[str, dict]:
    client, _ = staff_scope("communications")
    config = load_client_config(client)
    if not module_enabled("communications", config):
        raise PermissionError("Guest Letters is not enabled for this property.")
    return client, config


def list_guest_letter_templates() -> list[dict]:
    client, _ = guest_letter_scope()
    rows = (get_supabase().table("communication_templates").select("*")
            .eq("client_code", client).eq("status", "Active").order("name").execute().data or [])
    # Registration and consent templates are not guest letters. Other is the
    # existing Studio storage category displayed to staff as Custom.
    return sorted(
        [row for row in rows if row.get("client_code") == client
         and row.get("status") == "Active" and row.get("category") in {"Guest Letter", "Other"}],
        key=lambda row: (str(row.get("name") or "").casefold(), str(row["id"])),
    )


def build_guest_letter_context(reservation: dict, property_context: dict) -> dict[str, str]:
    client = str(property_context.get("client", {}).get("code") or "")
    hotel = str((property_context.get("ohip") or {}).get("hotel_id")
                or (property_context.get("reports") or {}).get("property_code") or "")
    if reservation.get("client_code") and reservation["client_code"] != client:
        raise PermissionError("This reservation does not belong to the active property.")
    if reservation.get("hotel_id") and str(reservation["hotel_id"]).upper() != hotel.upper():
        raise PermissionError("This reservation does not belong to the active property.")
    def text(value):
        return str(value) if value is not None else ""
    stay = reservation.get("stay") or {}
    values = {
        "guest_first_name": text(reservation.get("first_name")),
        "guest_last_name": text(reservation.get("last_name")),
        "guest_full_name": text(reservation.get("full_name")),
        "confirmation_number": text(reservation.get("confirmation_number")),
        "arrival_date": text(stay.get("arrival_date")),
        "departure_date": text(stay.get("departure_date")),
        "room_number": text(reservation.get("room")),
        "room_type": text(reservation.get("room_type")),
        "property_name": text(property_context.get("client", {}).get("name")),
    }
    # Keep templates authored before the canonical field names working.
    values.update(guest_name=values["guest_full_name"], full_name=values["guest_full_name"],
                  hotel_name=values["property_name"])
    return values


def generate_guest_letter(
    reservation: dict, template_id: str, *, expected_template_version: int | None = None
) -> dict[str, str]:
    client, config = guest_letter_scope()
    # Provenance is stamped at the app's existing property-scoped load boundary.
    if reservation.get("client_code") != client:
        raise PermissionError("This reservation does not belong to the active property.")
    rows = (get_supabase().table("communication_templates").select("*")
            .eq("client_code", client).eq("id", template_id).eq("status", "Active").execute().data or [])
    if not rows or rows[0].get("client_code") != client or rows[0].get("status") != "Active" or rows[0].get("category") not in {"Guest Letter", "Other"}:
        raise ValueError("This letter template is no longer available. Select an active template.")
    template = rows[0]
    if expected_template_version is not None and template.get("version") != expected_template_version:
        raise ValueError("The template changed. Reload it before generating the letter.")
    subject, content = str(template.get("subject") or ""), str(template.get("content") or "")
    issues = template_content_issues(subject + "\n" + content)
    if issues:
        raise ValueError(" ".join(issues))
    values = build_guest_letter_context(reservation, config)
    if client == "sandy_lane":
        for field in ("arrival_date", "departure_date"):
            values[field] = format_guest_letter_date(values[field])
    # Missing supported values are blank; placeholders not supplied by this
    # reservation contract still fail strict rendering rather than disappearing.
    return {
        "template_name": str(template["name"]),
        "subject": render_template(subject, values),
        "content": render_template(content, values),
    }


def render_guest_letter_docx(letter: dict[str, str]) -> bytes:
    """Compose an editable Sandy Lane letter from already rendered Studio text."""
    document = Document()
    apply_classic_letterhead(document)
    document.core_properties.title = letter["subject"] or letter["template_name"]
    if letter["subject"]:
        use_classic_title(document.add_paragraph(letter["subject"], style="Title"))
    for block in letter["content"].strip().split("\n\n"):
        if block.strip():
            document.add_paragraph(block.strip())
    output = BytesIO()
    document.save(output)
    return output.getvalue()
