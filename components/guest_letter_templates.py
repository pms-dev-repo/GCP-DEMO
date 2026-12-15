from __future__ import annotations

from base64 import b64decode
import os
import re
from collections.abc import Callable
from datetime import datetime
from hashlib import sha256
from unicodedata import normalize
from uuid import NAMESPACE_URL, uuid4, uuid5
from zoneinfo import ZoneInfo

import streamlit as st
from streamlit_pdf_viewer import pdf_viewer
from httpx import HTTPError
from postgrest.exceptions import APIError
from storage3.exceptions import StorageApiError
from components.guest_letter_email import render_guest_letter_email

from core.config import ConfigurationError
from services.confirmation_letter_email_history import latest_acceptance, record_acceptance
from services.database import DatabaseConfigurationError
from services.guest_letter_service import (
    guest_letter_scope, list_guest_letter_templates, generate_guest_letter,
    render_guest_letter_docx,
)
from services.guest_letter_versions import (
    MIME, active_letter_version, load_letter_versions, save_letter_version, validate_docx,
)
from services.guest_letter_dates import format_guest_letter_date
from services.guest_letter_pdf import combine_letter_pdfs, render_letter_pdf
from services.document_service import render_standard_guest_document
from services.front_desk_mail import MailDeliveryError, mail_settings, send_email, validate_address
from services.settings import get_bool_setting
from services.template_preview_pdf import render_pdf_pages
from services.template_service import staff_scope

STORAGE_ERRORS = (DatabaseConfigurationError, HTTPError, APIError, RuntimeError)
DOCX_PREVIEW_KEY = "studio_letter_docx_preview"
PDF_PREVIEW_KEY = "studio_letter_pdf_preview"
BATCH_PDF_KEY = "studio_letter_batch_pdf"
WELCOME_LETTER_LABEL = "Welcome Letter"
BATCH_EMAIL_KEY = "studio_letter_batch_email"


def _generate_letter_bytes(guest: dict, template_id: str, template: dict | None) -> bytes:
    if template is None:
        return render_standard_guest_document(guest)
    letter = generate_guest_letter(guest, template_id, expected_template_version=template["version"])
    return render_guest_letter_docx(letter)


def _batch_template_cards(labels, descriptions, module):
    key = f"{module}_batch_cards"
    st.html(f"""
    <style>
    .st-key-{key} [role="radiogroup"] {{ gap: .55rem; }}
    .st-key-{key} label:has(input[type="radio"]) {{
        width: 100%; margin: 0; padding: .8rem .9rem; border: 1px solid #d9dde5;
        border-radius: 10px; background: white; cursor: pointer;
    }}
    .st-key-{key} label:has(input:checked) {{
        border-color: #101c37; background: #edf2fa; box-shadow: inset 3px 0 #101c37;
    }}
    .st-key-{key} label:focus-within {{ outline: 2px solid #00688c; outline-offset: 2px; }}
    </style>
    """)
    def card_label(option):
        title = re.sub(r"([\\\`*_{}\[\]()<>!])", r"\\\1", labels[option])
        return f"**{title}**  \n{descriptions.get(option, '')}"

    with st.container(key=key):
        return st.radio(
            "Letter template", list(labels), key=f"{module}_batch_template",
            format_func=card_label,
        )


def _preview_batch_letter(rows, selected, generate, module, scope):
    if not rows:
        return
    reservations = {guest["reservation_id"]: (guest, template_id, name, version)
                    for guest, template_id, name, version in rows}
    st.dataframe([
        {"Reservation": guest.get("confirmation_number") or guest["reservation_id"],
         "Guest": guest.get("full_name"), "Movement": guest.get("movement"), "Letter": name}
        for guest, _, name, _ in rows
    ], hide_index=True, width="stretch")
    reference = st.selectbox(
        "Reservation to preview", list(reservations), key=f"{module}_batch_preview_guest",
        format_func=lambda key: (
            f"{reservations[key][0].get('full_name') or 'Guest'} · "
            f"{reservations[key][0].get('confirmation_number') or key}"
        ),
    )
    guest, template_id, name, template_version = reservations[reference]
    preview_key = f"{module}_batch_letter_preview"
    identity = (*scope, selected, template_id, template_version, reference)
    if st.button("Preview PDF", key=f"{module}_batch_preview_pdf"):
        st.session_state.pop(preview_key, None)
        try:
            with st.spinner("Preparing the selected letter preview…"):
                active = load_letter_versions(guest, template_id, module=module)
                docx = active[1] if active else generate(guest, selected)
                pdf = render_letter_pdf(docx)
                images = [b64decode(page) for page in render_pdf_pages(pdf)]
                st.session_state[preview_key] = (identity, active[0] if active else None, images, pdf)
        except (PermissionError, ValueError, *STORAGE_ERRORS, StorageApiError, OSError):
            st.error("This letter could not be previewed.")
            return
    cached = st.session_state.get(preview_key)
    if not cached:
        return
    if cached[0] != identity or active_letter_version(guest, template_id, module=module) != cached[1]:
        st.session_state.pop(preview_key, None)
        return
    with st.container(border=True):
        st.text(name)
        for image in cached[2]:
            st.image(image, width="stretch")
        st.download_button("Download preview PDF", cached[3], "letter-preview.pdf",
                           mime="application/pdf", key=f"{module}_batch_preview_download", on_click="ignore")


def render_guest_letter_email_batch(guests: list[dict]) -> None:
    if os.environ.get("GCP_GUEST_LETTER_REVISIONS") != "1":
        return
    try:
        templates = {str(row["id"]): row for row in list_guest_letter_templates()}
    except (PermissionError, ValueError, *STORAGE_ERRORS):
        st.error("The letter templates could not be loaded.")
        return
    labels = {"standard": "Standard by movement", **{key: row["name"] for key, row in templates.items()}}

    def resolve(guest, selected):
        if selected == "standard":
            name = "Arrival letter" if str(guest.get("movement", "")).strip().lower() == "arrivals" else "Departure letter"
            return _standard_template_id(guest), name, 1
        return selected, labels[selected], templates[selected]["version"]

    render_letter_email_batch(
        guests, labels, {"standard": "Picks the arrival or departure letter for each reservation."},
        resolve, lambda guest, selected: _generate_letter_bytes(guest, resolve(guest, selected)[0], templates.get(selected)),
        module="communications",
    )


def render_letter_email_batch(guests, labels, descriptions, resolve, generate, *, module):
    batch_key = f"{BATCH_EMAIL_KEY}_{module}"
    try:
        client, actor = staff_scope(module)
        if client not in {"sandy_lane", "GCPHOTEL"} or any(guest.get("client_code") != client for guest in guests):
            return
        with st.container(border=True):
            st.subheader("Review letters and send by email")
            selected = _batch_template_cards(labels, descriptions, module)
            rows = [(guest, *resolve(guest, selected)) for guest in guests if guest.get("reservation_id")]
            _preview_batch_letter(rows, selected, generate, module, (client, actor))
            if len(guests) > 5:
                st.info("You can preview this selection. Choose up to five reservations to prepare an email batch.")
                return
            if not get_bool_setting("GCP_GUEST_LETTER_EMAIL_SEND_ENABLED", False):
                st.info("Direct email is disabled in this environment.")
                return
            sender = mail_settings("GCP_GUEST_LETTER")["sender"]
            st.markdown("**Recipient email addresses**")
            st.caption("Addresses from OPERA can be edited for this send.")
            targets = []
            invalid = len(guests) - len(rows)
            seen = set()
            for guest, template_id, name, template_version in rows:
                reservation_id = guest["reservation_id"]
                if reservation_id in seen:
                    invalid += 1
                    continue
                seen.add(reservation_id)
                entered = st.text_input(
                    f"Recipient email · {guest.get('full_name') or 'Guest'} · "
                    f"{guest.get('confirmation_number') or reservation_id}",
                    value=guest.get("email") or "", key=f"{module}_batch_to_{client}_{actor}_{reservation_id}",
                )
                try:
                    recipient = validate_address(entered.strip())
                except ValueError:
                    invalid += 1
                    continue
                targets.append((guest, template_id, recipient, name, template_version))
            identity = (client, actor, sender, selected, tuple(
                (guest["reservation_id"], template_id, recipient, version)
                for guest, template_id, recipient, _, version in targets
            ))
            cached = st.session_state.get(batch_key)
            if cached and (invalid or cached[0] != identity):
                st.session_state.pop(batch_key, None)
                cached = None
            if invalid:
                st.warning(f"{invalid} selection(s) need a valid email or reservation ID, or are duplicates.")
            if st.button("Prepare email batch", key=f"{module}_prepare_batch", disabled=invalid > 0 or not targets):
                st.session_state.pop(batch_key, None)
                cached = None
                prepared = []
                with st.spinner("Preparing a separate PDF for each guest…"):
                    for index, (guest, template_id, recipient, name, template_version) in enumerate(targets, start=1):
                        try:
                            active = load_letter_versions(guest, template_id, module=module)
                            if active is None:
                                docx = generate(guest, selected)
                                save_letter_version(guest, template_id, docx, expected_version=0,
                                                    template_version=template_version, module=module)
                                active = load_letter_versions(guest, template_id, module=module)
                            version, docx, _ = active
                            filename = _active_word_filename(guest, template_id, name, version)[:-5] + ".pdf"
                            prepared.append((version, filename, render_letter_pdf(docx)))
                        except Exception:
                            st.error(f"Letter {index} could not be prepared. The batch was not sent.")
                            return
                cached = (identity, prepared, uuid4().hex)
                st.session_state[batch_key] = cached
            if cached:
                _review_batch_email(targets, cached, sender, labels[selected], module, client, actor, batch_key)
    except (PermissionError, ValueError, *STORAGE_ERRORS, StorageApiError, OSError):
        st.error("The letters could not be prepared. Check the selected reservations or email configuration.")


def _review_batch_email(targets, cached, sender, label, module, client, actor, batch_key):
    _, prepared, batch_id = cached
    if any(active_letter_version(guest, template, module=module) != pdf[0]
           for (guest, template, _, _, _), pdf in zip(targets, prepared)):
        st.session_state.pop(batch_key, None)
        st.warning("A letter changed. Prepare the email batch again to use the active version.")
        return
    subject = st.text_input("Batch email subject", value=f"{label} · Sandy Lane", max_chars=250,
                            key=f"{module}_batch_subject_{batch_id}")
    body = st.text_area("Batch email message", value="Please find your Sandy Lane letter attached.",
                        max_chars=5000, key=f"{module}_batch_body")
    subject = " ".join(subject.splitlines()).strip() or "Your Sandy Lane letter"
    attempts = st.session_state.setdefault(f"{module}_batch_mail_attempts_{client}_{actor}", {})
    keys = [(sender, guest["reservation_id"], template, version, recipient.lower())
            for (guest, template, recipient, _, _), (version, _, _) in zip(targets, prepared)]
    st.caption(f"From: {sender}. Each recipient receives only the PDF listed for their reservation.")
    outcomes = [attempts.get(key, "Ready") for key in keys]
    accepted = outcomes.count("Accepted")
    if accepted:
        st.success(f"{accepted} of {len(keys)} emails accepted by the mail server.", icon="✅")
    if failed := outcomes.count("Failed"):
        st.error(f"{failed} email(s) could not be sent. You can retry those recipients.")
    if outcomes.count("Uncertain"):
        st.warning("Some results are unconfirmed. Check the sender mailbox before trying again.")
    labels = {"Accepted": "✓ Accepted by mail server", "Failed": "Failed · Can retry",
              "Uncertain": "Unconfirmed · Check mailbox", "Ready": "Ready"}
    st.table([
        {"Guest": guest.get("full_name"), "Recipient": recipient, "Version": version,
         "Attachment": filename, "Status": labels[outcome]}
        for (guest, _, recipient, _, _), (version, filename, _), outcome in zip(targets, prepared, outcomes)
    ])
    remaining = outcomes.count("Ready") + outcomes.count("Failed")
    review_id = sha256(repr((batch_id, subject, body)).encode()).hexdigest()
    confirmed = st.checkbox("I reviewed these recipients and attachments", key=f"review_{review_id}")
    if st.button(f"Send {remaining} email(s)", key=f"send_{review_id}", disabled=not confirmed or not remaining):
        with st.status("Sending emails…", expanded=True) as status:
            progress_bar = st.progress(0, text=f"0 of {remaining} processed")
            processed = 0
            for (guest, template_id, recipient, _, _), (version, filename, pdf), key in zip(targets, prepared, keys):
                if attempts.get(key) not in {None, "Failed"}:
                    continue
                if active_letter_version(guest, template_id, module=module) != version:
                    status.update(label="Sending stopped because a letter changed", state="error")
                    st.warning("Prepare the remaining letters again before sending.")
                    return
                status.update(label=f"Sending email {processed + 1} of {remaining}…")
                attempts[key] = "Uncertain"
                request_id = uuid4()
                try:
                    send_email(recipient, subject, body, request_id.hex, pdf=pdf,
                               attachment_filename=filename, settings_prefix="GCP_GUEST_LETTER")
                except MailDeliveryError as exc:
                    if exc.diagnostic["outcome"] != "UNCERTAIN":
                        attempts[key] = "Failed"
                else:
                    attempts[key] = "Accepted"
                    if module == "confirmation_letters":
                        record_acceptance(guest, str(request_id), (template_id, version), recipient)
                processed += 1
                progress_bar.progress(processed / remaining, text=f"{processed} of {remaining} processed")
            status.update(label="Batch processed", state="complete", expanded=False)
        st.rerun()


def _active_word_filename(guest: dict, template_id: str, template_name: str, version: int) -> str:
    def safe(value: str, fallback: str, limit: int) -> str:
        ascii_value = normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
        return re.sub(r"[^A-Za-z0-9-]+", "-", ascii_value).strip("-")[:limit].rstrip("-") or fallback

    confirmation = safe(str(guest.get("confirmation_number") or ""), "no-confirmation", 30)
    guest_name = safe(str(guest.get("full_name") or ""), "guest", 55)
    template = safe(template_name, "letter", 35)
    day = datetime.now(ZoneInfo("America/Barbados")).date().isoformat()
    identity = f"{guest['reservation_id']}:{template_id}"
    suffix = sha256(identity.encode()).hexdigest()[:8]
    return f"{confirmation}_{guest_name}_{day}_{template}_v{version}_{suffix}.docx"


def _standard_template_id(guest: dict) -> str:
    movement = str(guest.get("movement", "")).strip().lower()
    if movement not in {"arrivals", "departures"}:
        raise ValueError("Select an arrival or departure to generate a standard letter.")
    return str(uuid5(NAMESPACE_URL, f"gcp/guest-letters/standard/{movement}"))


def _display_printable_pdf(data: bytes, filename: str, key: str) -> None:
    pdf_viewer(data, height=650, key=key)
    st.download_button("Download printable PDF", data, file_name=filename,
                       mime="application/pdf", key=f"{key}_download", on_click="ignore")
    st.caption("To print, open the downloaded PDF and use your PDF viewer’s Print command.")


def _render_active_pdf(guest: dict, selected: str, version: int, docx_bytes: bytes, *,
                       module: str, letter_name: str) -> None:
    identity = (guest["client_code"], guest["reservation_id"], selected, version)
    preview_key = f"{PDF_PREVIEW_KEY}_{module}"
    cached = st.session_state.get(preview_key)
    refresh_pdf = bool(cached and cached[0][:-1] == identity[:-1] and cached[0] != identity)
    if cached and cached[0] != identity:
        st.session_state.pop(preview_key, None)
        cached = None

    st.markdown("#### 2. Review the letter")
    if not cached and (refresh_pdf or st.button(
        "Generate PDF preview", type="primary", key=f"generate_pdf_{identity}",
    )):
        try:
            with st.spinner("Converting the active Word document…"):
                cached = (identity, render_letter_pdf(docx_bytes))
            st.session_state[preview_key] = cached
        except Exception:
            st.error("The active Word document could not be converted to PDF. You can retry or download the Word file.")
    if not cached:
        st.caption(f"Generate the PDF for version {version} to review the layout and prepare the email.")
        return

    filename = _active_word_filename(guest, selected, letter_name, version).removesuffix(".docx") + ".pdf"
    key = f"studio_pdf_{module}_{guest['reservation_id']}_{selected}_{version}"
    preview, email = st.columns([3, 2], gap="medium")
    with preview:
        _display_printable_pdf(cached[1], filename, key)
    with email, st.container(border=True):
        st.markdown("#### 3. Send by email")
        st.caption(f"PDF attachment · Active version v{version}")
        render_guest_letter_email(
            guest, cached[1], filename=filename, key=f"{key}_email", module=module,
            document=(selected, version), subject=f"Your Sandy Lane {letter_name.lower()}",
            inline=True,
        )


def render_versioned_letter_batch(guests: list[dict]) -> None:
    if os.environ.get("GCP_GUEST_LETTER_REVISIONS") != "1":
        return
    try:
        client, _ = guest_letter_scope()
        if client not in {"sandy_lane", "GCPHOTEL"} or any(guest.get("client_code") != client for guest in guests):
            return
        with st.expander("Print saved letters"):
            if len(guests) > 5:
                st.info("Select up to five guests per print batch.")
                return
            templates = {"standard": WELCOME_LETTER_LABEL}
            templates.update({str(row["id"]): row["name"] for row in list_guest_letter_templates()})
            selected = st.selectbox("Saved letter template", list(templates),
                                    format_func=templates.__getitem__, key="studio_batch_template")
            template_ids = [_standard_template_id(guest) if selected == "standard" else selected for guest in guests]
            versions = [active_letter_version(guest, template_id)
                        for guest, template_id in zip(guests, template_ids)]
            identity = (client, selected, tuple(
                (guest["reservation_id"], template_id, version)
                for guest, template_id, version in zip(guests, template_ids, versions)
            ))
            cached = st.session_state.get(BATCH_PDF_KEY)
            if cached and cached[0] != identity:
                st.session_state.pop(BATCH_PDF_KEY, None)
                cached = None
            missing = versions.count(None)
            if missing:
                st.warning(f"{missing} selected reservation(s) have no saved letter for this template.")
            if st.button("Prepare combined PDF", disabled=bool(missing)):
                st.session_state.pop(BATCH_PDF_KEY, None)
                cached = None
                documents = []
                with st.spinner("Preparing the active letters…"):
                    for number, (guest, version, template_id) in enumerate(
                        zip(guests, versions, template_ids), start=1,
                    ):
                        try:
                            active = load_letter_versions(guest, template_id)
                            if not active or active[0] != version:
                                raise ValueError("The active letter changed.")
                            documents.append(render_letter_pdf(active[1]))
                        except Exception:
                            st.error(f"Letter {number} could not be prepared. No partial batch was published.")
                            return
                    cached = (identity, combine_letter_pdfs(documents))
                    st.session_state[BATCH_PDF_KEY] = cached
            if cached:
                _display_printable_pdf(cached[1], "Sandy_Lane_Guest_Letters.pdf", "studio_batch_pdf")
    except (PermissionError, ValueError, *STORAGE_ERRORS, StorageApiError, OSError):
        st.error("The saved letters could not be prepared for printing.")


def render_versioned_letter(
    guest: dict, selected: str, template: dict | None = None, *,
    module: str = "communications", letter_name: str | None = None,
    generate: Callable[[], bytes] | None = None, preview_text: str | None = None,
) -> None:
    template_version = template["version"] if template else 1
    name = letter_name or (str(template["name"]) if template else WELCOME_LETTER_LABEL)
    reservation_id = guest["reservation_id"]
    stay = guest.get("stay") or {}
    with st.container(border=True):
        st.markdown("#### 1. Prepare the letter")
        st.text(str(guest.get("full_name") or "Selected guest"))
        details = [
            str(guest.get("confirmation_number") or ""),
            format_guest_letter_date(stay.get("arrival_date")),
            format_guest_letter_date(stay.get("departure_date")),
        ]
        st.caption(" · ".join(filter(None, [name, *details])))
    try:
        active = load_letter_versions(guest, selected, include_original=True, module=module)
        if active is None:
            if st.toggle("Preview personalized letter", key=f"letter_draft_preview_{reservation_id}_{selected}_{template_version}"):
                lines = (preview_text if preview_text is not None else "\n".join(
                    validate_docx(generate() if generate else _generate_letter_bytes(guest, selected, template))
                ))
                with st.container(border=True):
                    st.text(lines)
            if st.button("Generate Letter", type="primary", key=f"generate_letter_{guest['reservation_id']}_{selected}"):
                docx_bytes = generate() if generate else _generate_letter_bytes(guest, selected, template)
                save_letter_version(
                    guest, selected, docx_bytes,
                    expected_version=0, template_version=template_version, module=module,
                )
                st.rerun()
            return

        version, docx_bytes, original = active
        st.caption(f"Active version · v{version}")
        if module == "confirmation_letters":
            accepted, _ = latest_acceptance(guest, template_id=selected)
            if accepted and accepted["reservation_recipient"] and accepted["version"] < version:
                st.info(f"Version v{version} is newer than the last version accepted for the guest (v{accepted['version']}).")
        with st.expander("Word document and revisions"):
            st.text("\n".join(validate_docx(docx_bytes)))
            st.download_button(
                "Download active Word document", docx_bytes,
                file_name=_active_word_filename(guest, selected, name, version),
                mime=MIME, on_click="ignore", key=f"active_word_{reservation_id}_{selected}",
            )
            if version > 1 and original is not None:
                st.download_button(
                    "Download original Word document", original,
                    file_name=_active_word_filename(guest, selected, name, 1),
                    mime=MIME, on_click="ignore", key=f"original_word_{reservation_id}_{selected}",
                )
            _render_letter_revision(
                guest, selected, version, template_version, module=module, generate=generate,
            )
        _render_active_pdf(guest, selected, version, docx_bytes, module=module, letter_name=name)
    except (PermissionError, ValueError) as exc:
        st.warning(str(exc))
    except (*STORAGE_ERRORS, StorageApiError, OSError):
        st.error("The saved Word document could not be accessed. Try again.")


def _render_letter_revision(
    guest: dict, selected: str, version: int, template_version: int, *,
    module: str, generate: Callable[[], bytes] | None,
) -> None:
    if module == "confirmation_letters" and generate is not None:
        if st.button(
            "Regenerate from reservation",
            key=f"regenerate_letter_{guest['reservation_id']}_{selected}",
            help="Creates a new active version from the selected template and keeps previous versions.",
        ):
            save_letter_version(
                guest, selected, generate(), expected_version=version,
                template_version=template_version, module=module,
            )
            st.rerun()

    form_key = f"letter_revision_{guest['reservation_id']}_{selected}_{version}"
    with st.form(form_key, clear_on_submit=True):
        upload = st.file_uploader("Upload the edited Word document", type=["docx"])
        submitted = st.form_submit_button("Save revised document")
    if submitted:
        if upload is None:
            st.warning("Choose the edited DOCX first.")
            return
        save_letter_version(
            guest, selected, upload.getvalue(),
            expected_version=version, template_version=template_version, module=module,
        )
        st.rerun()


def render_guest_letter_templates(guest: dict) -> bool:
    """Return True when the Studio path replaces the legacy single-guest UI."""
    try:
        client, _ = guest_letter_scope()
    except PermissionError as exc:
        st.session_state.pop(DOCX_PREVIEW_KEY, None)
        st.error(str(exc))
        return True
    except ConfigurationError:
        st.session_state.pop(DOCX_PREVIEW_KEY, None)
        st.error("The active property configuration could not be loaded.")
        return True
    if guest.get("client_code") != client:
        st.session_state.pop(DOCX_PREVIEW_KEY, None)
        st.error("This reservation does not belong to the active property.")
        return True
    try:
        templates = list_guest_letter_templates()
    except PermissionError as exc:
        st.session_state.pop(DOCX_PREVIEW_KEY, None)
        st.error(str(exc))
        return True
    except STORAGE_ERRORS:
        st.session_state.pop(DOCX_PREVIEW_KEY, None)
        st.info("Saved letter templates could not be loaded. Your standard letter remains available.")
        return False
    versioned = client in {"sandy_lane", "GCPHOTEL"} and os.environ.get("GCP_GUEST_LETTER_REVISIONS") == "1"
    if not templates and not versioned:
        st.session_state.pop(DOCX_PREVIEW_KEY, None)
        st.caption("No saved letter templates are available. Use the standard letter below.")
        return False
    options = {str(row["id"]): row for row in templates}
    standard_label = WELCOME_LETTER_LABEL if client in {"sandy_lane", "GCPHOTEL"} else "Standard letter"
    labels = {}
    names = [str(row["name"]) for row in templates]
    occurrences = {}
    used_labels = {standard_label}
    for ident, row in options.items():
        name = str(row["name"])
        occurrences[name] = occurrences.get(name, 0) + 1
        label = name
        if names.count(name) > 1 or label in used_labels:
            label = f"{name} ({occurrences[name]})"
            while label in used_labels or label in names:
                occurrences[name] += 1
                label = f"{name} ({occurrences[name]})"
        labels[ident] = label
        used_labels.add(label)
    guest_id = str(guest.get("id") or guest.get("reservation_id") or "")
    key = f"guest_letter_template_{client}_{guest_id}"
    if st.session_state.get(key, "standard") not in {"standard", *options}:
        st.session_state[key] = "standard"
    selected = st.selectbox(
        "Letter Template", ["standard", *options],
        format_func=lambda value: standard_label if value == "standard" else labels[value],
        key=key,
    )
    if selected == "standard":
        st.session_state.pop(DOCX_PREVIEW_KEY, None)
        if versioned and guest.get("reservation_id") and str(guest.get("movement", "")).lower() in {"arrivals", "departures"}:
            st.caption(WELCOME_LETTER_LABEL)
            render_versioned_letter(guest, _standard_template_id(guest), letter_name=WELCOME_LETTER_LABEL)
            return True
        return False
    template = options[selected]
    preview_identity = (client, guest_id, selected, template.get("version"))
    preview = st.session_state.get(DOCX_PREVIEW_KEY)
    if preview and preview["identity"] != preview_identity:
        st.session_state.pop(DOCX_PREVIEW_KEY, None)
        preview = None
    st.caption("Custom" if template["category"] == "Other" else template["category"])
    st.caption(f"Guest: {guest.get('full_name') or 'Selected guest'} · Confirmation: {guest.get('confirmation_number') or '—'}")
    if versioned:
        st.session_state.pop(DOCX_PREVIEW_KEY, None)
        render_versioned_letter(guest, selected, template)
        return True
    result = None
    if st.button("Generate Letter", key=f"guest_letter_generate_{client}_{guest_id}", type="primary"):
        st.session_state.pop(DOCX_PREVIEW_KEY, None)
        preview = None
        try:
            result = generate_guest_letter(guest, selected)
        except PermissionError as exc:
            st.error(str(exc))
        except ValueError as exc:
            st.warning(str(exc))
        except STORAGE_ERRORS:
            st.error("The letter could not be generated. Please try again or use the standard letter.")
        if result is not None and client in {"sandy_lane", "GCPHOTEL"}:
            try:
                docx_bytes = render_guest_letter_docx(result)
            except (OSError, ValueError):
                st.error("The Word document could not be created. The text preview is available below.")
            else:
                preview = {"identity": preview_identity, "letter": result, "docx": docx_bytes}
                st.session_state[DOCX_PREVIEW_KEY] = preview
    if preview:
        result = preview["letter"]
    if result is not None:
        st.subheader("Letter Preview")
        st.caption(f"Template: {result['template_name']} · Guest: {guest.get('full_name') or 'Selected guest'}")
        if result["subject"]:
            st.text(result["subject"])
        st.text(result["content"])
    if preview:
        st.download_button(
            "Download Word document",
            data=preview["docx"],
            file_name="Sandy_Lane_Guest_Letter.docx",
            mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            on_click="ignore",
        )
    return True
