"""SMTP delivery with TLS. Transport acceptance is not inbox delivery."""
from email.message import EmailMessage
from email.utils import parseaddr
import smtplib
import ssl
import streamlit as st
from services.settings import get_setting, get_bool_setting


class MailDeliveryError(Exception):
    """Only allowlisted metadata; never retain server text or addresses."""
    def __init__(self, category, stage, outcome, smtp_code=None):
        self.diagnostic = dict(category=category, stage=stage, outcome=outcome,
                               smtp_code=smtp_code)
        super().__init__(category)


def safe_mail_diagnostic(error, stage="unknown"):
    if isinstance(error, MailDeliveryError):
        return dict(error.diagnostic)
    code = getattr(error, "smtp_code", None)
    code = code if type(code) is int and 400 <= code <= 599 else None
    if isinstance(error, smtplib.SMTPAuthenticationError):
        category = "authentication rejected"
    elif isinstance(error, smtplib.SMTPSenderRefused):
        category = "sender rejected"
    elif isinstance(error, smtplib.SMTPRecipientsRefused):
        category = "recipient rejected"
    elif isinstance(error, smtplib.SMTPDataError):
        category = "message rejected"
    elif isinstance(error, ssl.SSLError):
        category = "TLS failure"
    elif isinstance(error, smtplib.SMTPNotSupportedError):
        category = "SMTP capability unavailable"
    elif isinstance(error, (OSError, smtplib.SMTPServerDisconnected)):
        category = "TLS/connectivity failure"
    elif stage == "configuration":
        category = "configuration invalid"
    else:
        category = "unclassified transport failure"
    explicit_rejection = isinstance(error, (smtplib.SMTPAuthenticationError,
        smtplib.SMTPSenderRefused, smtplib.SMTPRecipientsRefused, smtplib.SMTPDataError))
    outcome = "FAILED" if explicit_rejection or stage in (
        "configuration", "connect", "starttls", "authentication") else "UNCERTAIN"
    return dict(category=category, stage=stage, outcome=outcome, smtp_code=code)


def validate_address(value: str) -> str:
    value = str(value).strip()
    if "\n" in value or "\r" in value or parseaddr(value)[1] != value or value.count("@") != 1 or "." not in value.split("@")[-1]:
        raise ValueError("A valid recipient email address is required.")
    return value


def mail_settings(prefix: str = "FRONT_DESK") -> dict:
    keys = ["FRONT_DESK_SMTP_HOST", "FRONT_DESK_SMTP_USER", "FRONT_DESK_SMTP_PASSWORD"]
    values = {key: str(get_setting(key.replace("FRONT_DESK", prefix, 1), "")) for key in keys}
    if not all(values.values()) or not get_bool_setting(f"{prefix}_EMAIL_ENABLED", False):
        raise ValueError("Email delivery is not configured. Connect the sender mailbox before sending.")
    default_sender = "soporte@pmsconsulting.cl" if prefix == "FRONT_DESK" else ""
    values["sender"] = validate_address(str(get_setting(f"{prefix}_EMAIL_FROM", default_sender)))
    return values


def send_email(to: str, subject: str, body: str, request_id: str, pdf: bytes | None = None, *, attachment_filename: str = "Guest-folio.pdf", progress=None, settings_prefix: str = "FRONT_DESK") -> None:
    progress = progress or (lambda stage: None)
    stage = "configuration"
    try:
        cfg = mail_settings() if settings_prefix == "FRONT_DESK" else mail_settings(settings_prefix)
        message = EmailMessage()
        message["From"], message["To"], message["Subject"] = cfg["sender"], validate_address(to), subject
        message["Message-ID"] = f"<gcp-{request_id}@{cfg['sender'].split('@')[1]}>"
        message.set_content(body)
        if pdf:
            message.add_attachment(pdf, maintype="application", subtype="pdf", filename=attachment_filename)
        stage = "connect"
        progress("Connecting")
        with smtplib.SMTP(cfg["FRONT_DESK_SMTP_HOST"], 587, timeout=30) as smtp:
            stage = "starttls"
            progress("TLS")
            smtp.starttls(context=ssl.create_default_context())
            stage = "authentication"
            progress("Authenticating")
            smtp.login(cfg["FRONT_DESK_SMTP_USER"], cfg["FRONT_DESK_SMTP_PASSWORD"])
            stage = "submission"
            progress("Sending")
            rejected = smtp.send_message(message)
            if rejected:
                raise smtplib.SMTPRecipientsRefused(rejected)
            stage = "closing"
    except Exception as error:
        if stage == "closing":
            return
        diagnostic = safe_mail_diagnostic(error, stage)
        raise MailDeliveryError(**diagnostic) from None
