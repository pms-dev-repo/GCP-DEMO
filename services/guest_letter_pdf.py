"""Convert active guest letters to printable PDFs without shared local files."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from pypdf import PdfReader, PdfWriter

from services.document_service import generate_guest_pdf


def render_letter_pdf(docx_bytes: bytes) -> bytes:
    with TemporaryDirectory(prefix="gcp_guest_letter_") as directory:
        source = Path(directory) / "letter.docx"
        source.write_bytes(docx_bytes)
        pdf = generate_guest_pdf(source).read_bytes()
        if not PdfReader(BytesIO(pdf)).pages:
            raise ValueError("The converter returned a PDF with no pages.")
        return pdf


def combine_letter_pdfs(documents: list[bytes]) -> bytes:
    if not documents:
        raise ValueError("No guest letters are available to print.")
    writer = PdfWriter()
    output = BytesIO()
    try:
        for document in documents:
            writer.append(BytesIO(document), import_outline=False)
        writer.write(output)
        return output.getvalue()
    finally:
        writer.close()
