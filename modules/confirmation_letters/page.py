from base64 import b64decode
from datetime import date, datetime
from io import BytesIO
from uuid import NAMESPACE_URL, uuid5
from zipfile import ZIP_DEFLATED, ZipFile

import streamlit as st
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches

from modules.communications.page import render as render_communications
from services.demo import record, store
from services.demo_documents import build_sandy_lane_letter_pdf
from services.guest_letter_branding import LOGO, apply_classic_letterhead, use_classic_title
from services.template_preview_pdf import render_pdf_pages
from utils.state import get_selected_guest_ids


def format_guest_letter_date(value):
    return value.strftime("%d %B %Y") if isinstance(value, date) else str(value or "")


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
            "and dining before arrival. Please contact reservations@example.invalid."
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


def _confirmation_kind(guest):
    return "cancellation" if guest["reservation_status"] == "Cancelled" else "confirmation"


def _sandy_lane_document(guest, kind, selected):
    stay = guest["stay"]
    context = {"guest_full_name": guest["full_name"], "confirmation_number": guest["confirmation_number"],
               "arrival_date": stay["arrival_date"], "departure_date": stay["departure_date"],
               "room_type": guest["room_type"]}
    if kind == "confirmation" and selected != "classic":
        preview, data = _reference_confirmation(selected, context)
        return CONFIRMATION_TEMPLATES[selected], preview, data
    detail = "confirmed" if kind == "confirmation" else "cancelled"
    name = f"Reservation {'Confirmation' if kind == 'confirmation' else 'Cancellation'}"
    lines = [f'Dear {guest["full_name"]},', f"Your reservation at Sandy Lane has been {detail}.",
             f'Confirmation number: {guest["confirmation_number"]}',
             f'Arrival: {format_guest_letter_date(stay["arrival_date"])}',
             f'Departure: {format_guest_letter_date(stay["departure_date"])}']
    if kind == "confirmation":
        lines.append(f'Room type: {guest["room_type"]}')
    lines.extend(("Kind regards,", "Reservations", "Sandy Lane"))
    document = Document()
    apply_classic_letterhead(document)
    use_classic_title(document.add_paragraph(name))
    for line in lines:
        document.add_paragraph(line)
    output = BytesIO()
    document.save(output)
    return name, "\n\n".join(lines), output.getvalue()


def _versions(guest, template_id):
    return store().setdefault("confirmation_versions", {}).setdefault((guest["id"], template_id), [])


def _acceptances(guest):
    return store().setdefault("confirmation_delivery", {}).setdefault(guest["id"], [])


def _save_version(guest, template_id, name, text, docx_bytes, selected):
    versions = _versions(guest, template_id)
    versions.append({"docx": docx_bytes, "text": text, "name": name, "template": selected})
    record("Generated confirmation", guest["full_name"], f"{name} · v{len(versions)}")


def _send_confirmation(guest, template_id, version, recipient):
    _acceptances(guest).insert(0, {
        "template_id": template_id, "version": version, "recipient": recipient,
        "reservation_recipient": recipient == guest["email"],
        "accepted_at": datetime.now().isoformat(timespec="minutes"),
    })
    record("Confirmation email", recipient, f'{guest["confirmation_number"]} · v{version}')


def _confirmation_card_statuses(guests):
    versions = store().get("confirmation_versions", {})
    return {guest["id"]: "Sent" if _acceptances(guest) else "Generated"
            for guest in guests if _acceptances(guest) or any(key[0] == guest["id"] for key in versions)}


def _render_email(guest, template_id, version, filename, key):
    with st.container(border=True):
        st.markdown("#### 3. Send by email")
        st.caption(f"PDF attachment · Active version v{version}")
        st.caption(filename)
        recipient = st.text_input("Recipient Email", guest["email"], key=f"{key}_recipient").strip().lower()
        confirmed = st.checkbox("I reviewed this letter and recipient", key=f"{key}_{recipient}_review")
        allowed = recipient.count("@") == 1 and recipient.endswith("@example.invalid")
        if st.button("Send email", key=f"{key}_send", disabled=not (allowed and confirmed)):
            _send_confirmation(guest, template_id, version, recipient)
            st.rerun()


def _render_sandy_lane_letter(guest, kind):
    event = next(iter(_acceptances(guest)), None)
    with st.container(border=True):
        if event:
            st.success(f'Email status · Simulated · {event["accepted_at"]}')
        else:
            st.info("Email status · No send recorded")
    selected = "classic"
    if kind == "confirmation":
        selected = st.selectbox("Letter Template", list(CONFIRMATION_TEMPLATES),
                                format_func=CONFIRMATION_TEMPLATES.__getitem__,
                                key="sandy_lane_confirmation_template")
    template_id = _confirmation_template_id(kind, selected)
    name, preview, docx_bytes = _sandy_lane_document(guest, kind, selected)
    key = f'{guest["id"]}_{template_id}'
    versions = _versions(guest, template_id)
    with st.container(border=True):
        st.markdown("#### 1. Prepare the letter")
        st.text(guest["full_name"])
        st.caption(" · ".join([name, guest["confirmation_number"],
                               format_guest_letter_date(guest["stay"]["arrival_date"]),
                               format_guest_letter_date(guest["stay"]["departure_date"])]))
    if not versions:
        if st.toggle("Preview personalized letter", key=f"{key}_draft_preview"):
            with st.container(border=True):
                st.text(preview)
        if st.button("Generate Letter", type="primary", key=f"{key}_generate"):
            _save_version(guest, template_id, name, preview, docx_bytes, selected)
            st.rerun()
        return
    version = len(versions)
    active = versions[-1]
    filename = f'{guest["confirmation_number"]}-{selected}-v{version}'
    st.caption(f"Active version · v{version}")
    with st.expander("Word document and revisions"):
        st.text(active["text"])
        st.download_button("Download active Word document", active["docx"], f"{filename}.docx",
                           key=f"{key}_docx", on_click="ignore")
        if version > 1:
            st.download_button("Download original Word document", versions[0]["docx"],
                               f'{guest["confirmation_number"]}-{selected}-v1.docx',
                               key=f"{key}_original", on_click="ignore")
        if st.button("Regenerate from reservation", key=f"{key}_regenerate"):
            _save_version(guest, template_id, name, preview, docx_bytes, selected)
            st.rerun()
        with st.form(f"{key}_revision", clear_on_submit=True):
            upload = st.file_uploader("Upload the edited Word document", type=["docx"])
            submitted = st.form_submit_button("Save revised document")
        if submitted:
            if not upload or upload.size > 5_000_000:
                st.warning("Choose an edited DOCX up to 5 MB.")
            else:
                try:
                    data = upload.getvalue()
                    revised = Document(BytesIO(data))
                    text = "\n\n".join(paragraph.text for paragraph in revised.paragraphs if paragraph.text)
                    if not text:
                        raise ValueError("Empty document")
                except Exception:
                    st.warning("Choose a readable Word document with letter text.")
                else:
                    _save_version(guest, template_id, name, text, data, selected)
                    st.rerun()
    st.markdown("#### 2. Review the letter")
    if "pdf" not in active and st.button("Generate PDF preview", type="primary", key=f"{key}_pdf"):
        active["pdf"] = build_sandy_lane_letter_pdf(name, active["text"], active["template"])
        active["pages"] = [b64decode(page) for page in render_pdf_pages(active["pdf"])]
    if "pdf" not in active:
        st.caption(f"Generate the PDF for version {version} to review the layout and prepare the email.")
        return
    preview_col, email_col = st.columns([3, 2], gap="medium")
    with preview_col:
        st.image(active["pages"], width="stretch")
        st.download_button("Download PDF", active["pdf"], f"{filename}.pdf",
                           key=f"{key}_{version}_download", mime="application/pdf")
    with email_col:
        _render_email(guest, template_id, version, f"{filename}.pdf", f"{key}_{version}_email")


def _render_confirmation_batch(guests):
    st.markdown("#### Prepare confirmation letters by email")
    selected = st.selectbox("Letter Template", list(CONFIRMATION_TEMPLATES),
                            format_func=CONFIRMATION_TEMPLATES.__getitem__, key="sandy_batch_template")
    st.dataframe([{"Guest": guest["full_name"], "Confirmation": guest["confirmation_number"],
                   "Recipient": guest["email"]} for guest in guests], hide_index=True)
    identity = (selected, tuple(guest["id"] for guest in guests))
    if st.button("Generate Letters", type="primary", key="sandy_batch_generate"):
        output = BytesIO()
        deliveries = []
        with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
            for guest in guests:
                kind = _confirmation_kind(guest)
                variant = selected if kind == "confirmation" else "classic"
                template_id = _confirmation_template_id(kind, variant)
                name, preview, docx_bytes = _sandy_lane_document(guest, kind, variant)
                _save_version(guest, template_id, name, preview, docx_bytes, variant)
                pdf = build_sandy_lane_letter_pdf(name, preview, variant)
                archive.writestr(f'{guest["confirmation_number"]}.pdf', pdf)
                deliveries.append((guest, template_id, len(_versions(guest, template_id))))
        st.session_state.confirmation_batch = identity, output.getvalue(), deliveries, False
    batch = st.session_state.get("confirmation_batch")
    if not batch or batch[0] != identity:
        return
    st.download_button("Download letter PDFs", batch[1], "confirmation-letters.zip", mime="application/zip")
    if batch[3]:
        st.success("Batch email delivery simulated.")
        return
    confirmed = st.checkbox("I reviewed the letters and recipients", key="sandy_batch_review")
    if st.button("Send batch email", disabled=not confirmed, key="sandy_batch_send"):
        for guest, template_id, version in batch[2]:
            _send_confirmation(guest, template_id, version, guest["email"])
        st.session_state.confirmation_batch = (*batch[:3], True)
        st.rerun()


def _render_confirmation_workspace(guests):
    ids = get_selected_guest_ids()
    selected = [guest for guest in guests if guest["id"] in ids]
    if len(selected) > 1:
        _render_confirmation_batch(selected)
        return
    guest = next((guest for guest in guests if guest["id"] == st.session_state.selected_guest_id), None)
    if guest:
        _render_sandy_lane_letter(guest, _confirmation_kind(guest))


def render(guests):
    render_communications(guests, workspace=_render_confirmation_workspace, arrivals_only=True,
                          card_statuses=_confirmation_card_statuses)
