"""Prepare a local email draft with an individual Guest Letters attachment."""
from email.headerregistry import Address
from email.message import EmailMessage
from email.policy import SMTP


def build_guest_letter_draft(recipient: str, subject: str, body: str,
                             pdf: bytes, filename: str) -> bytes:
    address = Address(addr_spec=recipient.strip())
    if not address.username or not address.domain:
        raise ValueError("Enter one valid recipient email address.")
    if not pdf.startswith(b"%PDF-"):
        raise ValueError("Generate a valid letter PDF first.")
    message = EmailMessage(policy=SMTP)
    message["To"] = address
    message["Subject"] = " ".join(subject.splitlines()).strip() or "Your guest letter"
    message["X-Unsent"] = "1"
    message.set_content(body)
    message.add_attachment(pdf, maintype="application", subtype="pdf", filename=filename)
    return message.as_bytes()
