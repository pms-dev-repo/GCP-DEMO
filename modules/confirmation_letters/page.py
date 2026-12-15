from __future__ import annotations

from datetime import date, datetime
from io import BytesIO
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo
from typing import Any

import streamlit as st
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches

from components.guest_letter_templates import render_letter_email_batch, render_versioned_letter
from modules.communications.page import render as render_communications
from utils.state import get_selected_guest_ids
from core.config import get_default_client_code, load_client_config
from services.confirmation_letter_email_history import STORAGE_ERRORS, latest_acceptance
from services.guest_letter_versions import generated_confirmation_reservations
from services.guest_letter_branding import LOGO, apply_classic_letterhead, use_classic_title
from services.guest_letter_dates import format_guest_letter_date
from services.guest_letter_service import build_guest_letter_context, render_guest_letter_docx
from services.template_service import staff_scope
from services.ohip_client import OhipError
from services.ohip_config import OhipConfigurationError
from services.document_service import generate_guest_document, generate_guest_pdf
from services.email_service import send_guest_email
from services.guest_service import (
    filter_cancellations_by_date,
    filter_confirmations_by_arrival_date,
    get_available_cancellation_dates,
    get_available_confirmation_dates,
    load_guests,
    load_room_type_descriptions,
)


def _init_state(guests: list[dict[str, Any]]) -> None:
    st.session_state.setdefault("confirmation_documents", {})
    st.session_state.setdefault("cancellation_documents", {})
    st.session_state.setdefault("confirmation_sent", set())
    st.session_state.setdefault("cancellation_sent", set())
    for guest in guests:
        communications = guest.get("communications", {})
        guest_id = guest.get("id")
        if communications.get("confirmation_letter") == "Sent":
            st.session_state.confirmation_sent.add(guest_id)
        if communications.get("cancellation_letter") == "Sent":
            st.session_state.cancellation_sent.add(guest_id)


def _status(guest: dict[str, Any], kind: str) -> str:
    guest_id = guest["id"]
    if kind == "confirmation":
        if guest_id in st.session_state.confirmation_sent:
            return "Sent"
        if guest_id in st.session_state.confirmation_documents:
            return "Generated"
        original = guest.get("communications", {}).get("confirmation_letter", "Pending")
    else:
        if guest_id in st.session_state.cancellation_sent:
            return "Sent"
        if guest_id in st.session_state.cancellation_documents:
            return "Generated"
        original = guest.get("communications", {}).get("cancellation_letter", "Pending")
    if not guest.get("email"):
        return "Missing Email"
    return original if original in {"Pending", "Generated", "Sent"} else "Pending"


def _metric_cards(guests: list[dict[str, Any]], kind: str) -> None:
    statuses = [_status(g, kind) for g in guests]
    columns = st.columns(4)
    labels = (
        ("New reservations" if kind == "confirmation" else "New cancellations", len(guests)),
        ("Generated", statuses.count("Generated")),
        ("Sent", statuses.count("Sent")),
        ("Pending", statuses.count("Pending") + statuses.count("Missing Email")),
    )
    for column, (label, value) in zip(columns, labels):
        with column:
            st.metric(label, value)


def _render_list(guests: list[dict[str, Any]], kind: str) -> None:
    if not guests:
        st.info("No records found for the selected date.")
        return

    selected_key = f"selected_{kind}_guest"
    valid_ids = {guest["id"] for guest in guests}
    if st.session_state.get(selected_key) not in valid_ids:
        st.session_state[selected_key] = guests[0]["id"]

    left, right = st.columns([0.42, 0.58], gap="large")
    with left:
        st.markdown("### Reservations")
        search = st.text_input("Search", key=f"search_{kind}", placeholder="Guest or confirmation number")
        normalized = search.strip().lower()
        shown = [g for g in guests if not normalized or normalized in str(g.get("full_name", "")).lower() or normalized in str(g.get("confirmation_number", "")).lower()]
        for guest in shown:
            status = _status(guest, kind)
            label = f"{guest.get('full_name', 'Guest')}  ·  {guest.get('confirmation_number', '')}  ·  {status}"
            if st.button(label, key=f"{kind}_{guest['id']}", use_container_width=True):
                st.session_state[selected_key] = guest["id"]
                st.rerun()

    selected = next(g for g in guests if g["id"] == st.session_state[selected_key])
    with right:
        _render_detail(selected, kind)


CONFIRMATION_TEMPLATES = {
    "classic": "Sandy Lane Classic",
    "customized": "Customized Guest Confirmation",
    "v2": "Sandy Lane Confirmation Letter v2",
}


def _confirmation_template_id(kind: str, template: str = "classic") -> str:
    path = f"gcp/confirmation-letters/sandy-lane/{kind}"
    if template != "classic":
        path += f"/{template}"
    return str(uuid5(NAMESPACE_URL, path))


def _confirmation_card_statuses(guests: list[dict]) -> dict[str, str]:
    template_ids = [
        _confirmation_template_id(kind, template)
        for kind in ("confirmation", "cancellation")
        for template in (CONFIRMATION_TEMPLATES if kind == "confirmation" else ("classic",))
    ]
    try:
        generated = generated_confirmation_reservations(guests, template_ids)
    except (PermissionError, *STORAGE_ERRORS):
        return {guest["id"]: "Status unavailable" for guest in guests}
    return {
        guest["id"]: "Generated" for guest in guests
        if str(guest.get("reservation_id") or "").strip() in generated
    }


def _reference_confirmation(letter: str, context: dict[str, str]) -> tuple[str, bytes]:
    guest_name = context["guest_full_name"] or "Guest"
    if letter == "customized":
        intro = (
            "Thank you for making your reservation at the Sandy Lane Hotel & Golf Club, Barbados. "
            "We have reserved the following accommodations for you."
        )
        closing = "We look forward to having you as our guest."
        signature = "Best regards,\nReservations Office"
    else:
        intro = (
            "Thank you for choosing Sandy Lane. The Sandy Lane team looks forward to welcoming "
            "you to the resort and to sharing everything that makes Sandy Lane your home away from home."
        )
        closing = (
            "Personalize Your Stay\nOur Reservations team can help you plan golf, spa, tennis "
            "and dining before arrival. Please contact reservations@sandylane.com."
        )
        signature = "Kind regards,\nReservations\nSandy Lane"

    fields = {
        "Arrival": format_guest_letter_date(context["arrival_date"]),
        "Departure": format_guest_letter_date(context["departure_date"]),
        "Room Type": context["room_type"],
        "Confirmation Number": context["confirmation_number"],
    }
    greeting = f"Dear {guest_name},"
    preview = "\n\n".join((
        greeting, intro, "\n".join(f"{key}: {value}" for key, value in fields.items()),
        closing, signature,
    ))

    document = Document()
    apply_classic_letterhead(document)
    document.core_properties.title = CONFIRMATION_TEMPLATES[letter]
    if letter == "v2":
        hero = document.add_paragraph()
        hero.alignment = WD_ALIGN_PARAGRAPH.CENTER
        hero.add_run().add_picture(str(LOGO.with_name("sandy_lane_confirmation_resort.jpg")), width=Inches(4.7))
    use_classic_title(document.add_paragraph("Reservation Confirmation"))
    document.add_paragraph(greeting)
    document.add_paragraph(intro)
    table = document.add_table(rows=2, cols=len(fields))
    table.style = "Table Grid"
    for label_cell, value_cell, (label, value) in zip(table.rows[0].cells, table.rows[1].cells, fields.items()):
        label_cell.paragraphs[0].add_run(label).bold = True
        value_cell.text = value
    document.add_paragraph(closing)
    document.add_paragraph(signature)
    output = BytesIO()
    document.save(output)
    return preview, output.getvalue()


def _render_sandy_lane_letter(guest: dict[str, Any], kind: str) -> None:
    client, _ = staff_scope("confirmation_letters")
    if client not in {"sandy_lane", "GCPHOTEL"} or guest.get("client_code") != client or not guest.get("reservation_id"):
        st.warning("An authorized Sandy Lane reservation is required.")
        return
    event, history_available = latest_acceptance(guest)
    with st.container(border=True):
        if event:
            accepted = datetime.fromisoformat(event["accepted_at"]).astimezone(ZoneInfo("America/Barbados"))
            status = "Guest email accepted" if event["reservation_recipient"] else "Email accepted for an alternate address"
            st.success(f"Email status · {status} · {accepted:%d %b %Y %H:%M} Barbados time")
        elif history_available:
            st.info("Email status · No send recorded")
        else:
            st.info("Email status · No send recorded in this session")
        if not history_available:
            st.caption("Shared email history is unavailable.")
    selected = "classic"
    if kind == "confirmation":
        selected = st.selectbox(
            "Letter Template", list(CONFIRMATION_TEMPLATES),
            format_func=CONFIRMATION_TEMPLATES.__getitem__,
            key="sandy_lane_confirmation_template",
        )
    name, preview, generate = _sandy_lane_document(guest, kind, selected)
    if selected == "classic":
        st.caption(f"Template · Sandy Lane Classic · {name}")
    render_versioned_letter(
        guest, _confirmation_template_id(kind, selected), module="confirmation_letters",
        letter_name=name, generate=generate, preview_text=preview,
    )


def _sandy_lane_document(guest, kind, selected):
    context = build_guest_letter_context(guest, load_client_config())
    if kind == "confirmation" and (code := context["room_type"]):
        try:
            catalog = load_room_type_descriptions(get_default_client_code())
        except (OhipError, OhipConfigurationError):
            st.caption("Room type descriptions are unavailable. The OPERA code will be used.")
        else:
            context["room_type"] = catalog.get(code.upper(), code)
    if kind == "confirmation" and selected != "classic":
        preview, data = _reference_confirmation(selected, context)
        return CONFIRMATION_TEMPLATES[selected], preview, lambda: data

    reference = context["confirmation_number"]
    arrival = format_guest_letter_date(context["arrival_date"])
    departure = format_guest_letter_date(context["departure_date"])
    greeting = f"Dear {context['guest_full_name'] or 'Guest'},"
    if kind == "confirmation":
        name = "Reservation Confirmation"
        message = "We are pleased to confirm your reservation at Sandy Lane."
        room_type = context["room_type"]
    else:
        name = "Reservation Cancellation"
        message = "We confirm that your reservation at Sandy Lane has been cancelled."
        room_type = ""
    details = "\n".join(
        f"{label}: {value}" for label, value in (
            ("Confirmation number", reference), ("Arrival", arrival),
            ("Departure", departure), ("Room type", room_type),
        ) if value
    )
    content = "\n\n".join(filter(None, (
        greeting, message, details, "Kind regards,\nReservations\nSandy Lane",
    )))
    return name, content, lambda: render_guest_letter_docx({
        "template_name": name, "subject": name, "content": content,
    })


def _confirmation_kind(guest):
    return "cancellation" if str(guest.get("reservation_status", "")).upper() == "CANCELLED" else "confirmation"


def _render_confirmation_batch(guests):
    has_confirmation = any(_confirmation_kind(guest) == "confirmation" for guest in guests)
    labels = CONFIRMATION_TEMPLATES if has_confirmation else {"classic": "Reservation Cancellation"}
    descriptions = {
        "classic": "The existing Sandy Lane letterhead and reservation details.",
        "customized": "The existing customized confirmation layout.",
        "v2": "The existing Sandy Lane confirmation letter v2 layout.",
    }

    def resolve(guest, selected):
        kind = _confirmation_kind(guest)
        if kind == "cancellation":
            return _confirmation_template_id(kind), "Reservation Cancellation", 1
        return _confirmation_template_id(kind, selected), CONFIRMATION_TEMPLATES[selected], 1

    def generate(guest, selected):
        kind = _confirmation_kind(guest)
        _, _, build = _sandy_lane_document(guest, kind, selected if kind == "confirmation" else "classic")
        return build()

    render_letter_email_batch(guests, labels, descriptions, resolve, generate, module="confirmation_letters")


def _render_detail(guest: dict[str, Any], kind: str) -> None:
    stay = guest.get("stay", {})
    status = _status(guest, kind)
    title = "Confirmation letter" if kind == "confirmation" else "Cancellation letter"
    st.markdown(f"### {title}")
    st.caption(f"Status: {status}")

    a, b = st.columns(2)
    with a:
        st.write(f"**Guest:** {guest.get('full_name', '—')}")
        st.write(f"**Confirmation:** {guest.get('confirmation_number', '—')}")
        st.write(f"**Email:** {guest.get('email') or 'Missing email'}")
        st.write(f"**Language:** {guest.get('preferred_language', guest.get('template', {}).get('language', 'English'))}")
    with b:
        st.write(f"**Arrival:** {stay.get('arrival_date', '—')}")
        st.write(f"**Departure:** {stay.get('departure_date', '—')}")
        st.write(f"**Room type:** {guest.get('room_type', '—')}")
        if kind == "cancellation":
            st.write(f"**Cancelled:** {guest.get('cancellation_date', '—')}")
            st.write(f"**Reason:** {guest.get('cancellation_reason', '—')}")

    if st.session_state.get("active_client_code") in {"sandy_lane", "GCPHOTEL"}:
        _render_sandy_lane_letter(guest, kind)
        return

    document_map = st.session_state.confirmation_documents if kind == "confirmation" else st.session_state.cancellation_documents
    guest_id = guest["id"]
    c1, c2, c3 = st.columns(3)
    with c1:
        if st.button("Generate DOCX", key=f"generate_{kind}_{guest_id}", use_container_width=True):
            try:
                path = generate_guest_document(guest, document_kind=kind)
                document_map[guest_id] = str(path)
                st.success("Letter generated.")
                st.rerun()
            except Exception as exc:
                st.error(str(exc))
    with c2:
        path_value = document_map.get(guest_id)
        if path_value and Path(path_value).is_file():
            path = Path(path_value)
            st.download_button("Download DOCX", path.read_bytes(), file_name=path.name, key=f"download_{kind}_{guest_id}", use_container_width=True)
        else:
            st.button("Download DOCX", disabled=True, key=f"download_disabled_{kind}_{guest_id}", use_container_width=True)
    with c3:
        if st.button("Send Email", key=f"send_{kind}_{guest_id}", use_container_width=True, disabled=not bool(document_map.get(guest_id))):
            if send_guest_email(guest):
                target = st.session_state.confirmation_sent if kind == "confirmation" else st.session_state.cancellation_sent
                target.add(guest_id)
                st.success("Email sent successfully.")
                st.rerun()
            else:
                st.error("The reservation does not have an email address.")

    path_value = document_map.get(guest_id)
    if path_value:
        if st.button("Generate PDF", key=f"pdf_{kind}_{guest_id}"):
            try:
                pdf_path = generate_guest_pdf(path_value)
                st.download_button("Download PDF", pdf_path.read_bytes(), file_name=pdf_path.name, key=f"pdf_download_{kind}_{guest_id}")
            except Exception as exc:
                st.error(str(exc))


def _render_confirmation_workspace(guests: list[dict[str, Any]]) -> None:
    selected_ids = get_selected_guest_ids()
    if selected_ids:
        selected = {guest["id"]: guest for guest in guests if guest["id"] in selected_ids}
        if not selected:
            return
        if len(selected) > 1:
            _render_confirmation_batch(list(selected.values()))
            return
        guest = next(iter(selected.values()))
    else:
        guest = next(
            (guest for guest in guests if guest["id"] == st.session_state.selected_guest_id),
            None,
        )
        if guest is None:
            return
    _render_sandy_lane_letter(guest, _confirmation_kind(guest))


def render(guests: list[dict[str, Any]] | None = None) -> None:
    client_code = st.session_state.get("active_client_code", get_default_client_code())
    if guests is None:
        guests = [{**guest, "client_code": client_code} for guest in load_guests(client_code)]
    if client_code in {"sandy_lane", "GCPHOTEL"}:
        render_communications(
            guests, workspace=_render_confirmation_workspace, arrivals_only=True,
            card_statuses=_confirmation_card_statuses,
        )
        return

    _init_state(guests)

    st.markdown("## Confirmation Letters")
    st.caption("Generate, review and send confirmation and cancellation letters.")

    confirmation_tab, cancellation_tab = st.tabs(["Confirmation", "Cancellation"])

    with confirmation_tab:
        dates = get_available_confirmation_dates(guests)
        if not dates:
            st.info("No arrival dates are available.")
        else:
            selected_date = st.selectbox("Arrival Date", dates, format_func=lambda value: value.strftime("%d %b %Y"), key="confirmation_arrival_date")
            filtered = filter_confirmations_by_arrival_date(guests, selected_date)
            _metric_cards(filtered, "confirmation")
            st.divider()
            _render_list(filtered, "confirmation")

    with cancellation_tab:
        dates = get_available_cancellation_dates(guests)
        if not dates:
            st.info("No cancellation dates are available.")
        else:
            selected_date = st.selectbox("Cancellation Date", dates, format_func=lambda value: value.strftime("%d %b %Y"), key="cancellation_date")
            filtered = filter_cancellations_by_date(guests, selected_date)
            _metric_cards(filtered, "cancellation")
            st.divider()
            _render_list(filtered, "cancellation")
