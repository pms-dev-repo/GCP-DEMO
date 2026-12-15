"""Shared email preparation and confirmed delivery for Sandy Lane letters."""
from contextlib import nullcontext
from hashlib import sha256
from uuid import uuid4

import streamlit as st

from services.confirmation_letter_email_history import record_acceptance
from services.front_desk_mail import MailDeliveryError, mail_settings, send_email, validate_address
from services.guest_letter_email_draft import build_guest_letter_draft
from services.settings import get_bool_setting
from services.template_service import staff_scope


def render_guest_letter_email(guest: dict, pdf: bytes, *, filename: str, key: str,
                              subject: str = "Your Sandy Lane letter", module: str = "communications",
                              document: tuple[str, int] | None = None, inline: bool = False) -> None:
    with (nullcontext() if inline else st.expander("Prepare email", expanded=module == "confirmation_letters")):
        recipient = st.text_input("Recipient email", value=guest.get("email") or "", key=f"{key}_to")
        title = st.text_input("Email subject", value=subject, key=f"{key}_subject")
        body = st.text_area("Email message", value="Please find your Sandy Lane letter attached.",
                            key=f"{key}_body")
        if not recipient.strip():
            st.caption("Enter the recipient address to prepare the draft.")
            return
        try:
            draft = build_guest_letter_draft(recipient, title, body, pdf, filename)
        except ValueError:
            st.warning("Enter one valid email address and make sure the PDF is available.")
            return
        st.download_button("Download email draft", draft, file_name="Guest_Letter.eml",
                           mime="message/rfc822", key=f"{key}_download", on_click="ignore")
        st.caption("You can also open the draft and send it from your mail app.")
        if get_bool_setting("GCP_GUEST_LETTER_EMAIL_SEND_ENABLED", False):
            _render_send_confirmation(guest, recipient, title, body, pdf, filename, key, module, document)
        elif module == "confirmation_letters":
            st.info("Direct sending is disabled in this environment. You can download the email draft.")


def _render_send_confirmation(guest, recipient, title, body, pdf, filename, key, module, document):
    try:
        client, _ = staff_scope(module)
        if client != "sandy_lane" or guest.get("client_code") != client:
            raise PermissionError
        recipient = validate_address(recipient)
        sender = mail_settings("GCP_GUEST_LETTER")["sender"]
    except PermissionError:
        st.warning("You do not have permission to send this letter.")
        return
    except ValueError:
        st.warning("Direct email is unavailable. Check the recipient or sender configuration.")
        return

    subject = " ".join(title.splitlines()).strip() or "Your guest letter"
    # MIME boundaries can vary, so hash the stable fields and attachment bytes.
    fingerprint = sha256(repr((key, sender, recipient, subject, body, filename)).encode() + pdf).hexdigest()
    attempts = st.session_state.setdefault("guest_letter_mail_attempts", {})
    if attempts.get(fingerprint) == "accepted":
        st.success(f"Email accepted by the mail server for {recipient}.", icon="✅")
        return
    if attempts.get(fingerprint) in {"pending", "uncertain"}:
        st.warning("Delivery could not be confirmed. Check the sender mailbox before trying again.")
        return
    st.caption(f"From: {sender} · To: {recipient} · Attachment: {filename}")
    confirmed = st.checkbox("I reviewed the recipient and attachment", key=f"confirm_{fingerprint}")
    if not st.button("Send email", type="primary", key=f"send_{fingerprint}", disabled=not confirmed):
        return

    request_id = str(uuid4())
    attempts[fingerprint] = "pending"
    with st.status("Sending email…", expanded=True) as status:
        progress_bar = st.progress(0, text="Preparing the message")
        stages = {
            "Connecting": (20, "Connecting to the mail server"),
            "TLS": (40, "Securing the connection"),
            "Authenticating": (60, "Authenticating the sender"),
            "Sending": (80, "Submitting the message"),
        }

        def show_progress(stage):
            if stage in stages:
                percent, label = stages[stage]
                progress_bar.progress(percent, text=label)

        try:
            send_email(recipient, subject, body, request_id.replace('-', ''), pdf=pdf,
                       attachment_filename=filename, progress=show_progress, settings_prefix="GCP_GUEST_LETTER")
        except MailDeliveryError as exc:
            if exc.diagnostic["outcome"] == "UNCERTAIN":
                attempts[fingerprint] = "uncertain"
                status.update(label="Email acceptance could not be confirmed", state="error")
                st.warning("Check the sender mailbox before trying again.")
            else:
                attempts.pop(fingerprint, None)
                status.update(label="The mail server did not accept the email", state="error")
                st.error("Reason: " + exc.diagnostic["category"] + ".")
        else:
            attempts[fingerprint] = "accepted"
            progress_bar.progress(100, text="Accepted by the mail server")
            status.update(label="Email accepted", state="complete", expanded=False)
            if module == "confirmation_letters" and document:
                record_acceptance(guest, request_id, document, recipient)
                st.rerun()
    if attempts.get(fingerprint) == "accepted":
        st.success(f"Email accepted by the mail server for {recipient}.", icon="✅")
