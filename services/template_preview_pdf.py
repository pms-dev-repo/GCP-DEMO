from base64 import b64encode
from bisect import bisect_right
from html import escape
from io import BytesIO
from threading import Lock

import pypdfium2

from reportlab.lib.enums import TA_CENTER
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer
from reportlab.platypus.doctemplate import LayoutError

from services.guest_letter_branding import LOGO
from services.template_service import PLACEHOLDER, STYLE_MARKS, render_template, validate_formatting


FONTS = {"default": "Times-Roman", "serif": "Times-Roman", "sans-serif": "Helvetica", "monospace": "Courier"}
COLORS = {"default": "#111827", "navy": "#101c37", "blue": "#00688c", "gray": "#4b5563"}
MARK_TAGS = {"bold": "b", "italic": "i", "underline": "u"}


def _styled_body(content: str, sample: dict, formatting: dict) -> str:
    offsets = [0]
    for char in content:
        offsets.append(offsets[-1] + (2 if ord(char) > 0xFFFF else 1))
    boundaries = {key: [offset for pair in formatting.get(key, []) for offset in pair] for key in STYLE_MARKS}
    points = sorted({offset for ends in boundaries.values() for offset in ends})

    def styled(text, start):
        text = escape(text).replace("\n", "<br/>")
        for key, ends in boundaries.items():
            if bisect_right(ends, offsets[start]) % 2:
                tag = MARK_TAGS[key]
                text = f"<{tag}>{text}</{tag}>"
        return text

    def literal(start, end):
        first = bisect_right(points, offsets[start])
        last = bisect_right(points, offsets[end])
        spans = [start, *(bisect_right(offsets, point) - 1 for point in points[first:last]), end]
        return "".join(styled(content[left:right], left) for left, right in zip(spans, spans[1:]) if left < right)

    position = 0
    chunks = []
    for token in PLACEHOLDER.finditer(content):
        chunks.extend((literal(position, token.start()),
                       styled(sample.get(token[1], token[0]), token.start())))
        position = token.end()
    return "".join([*chunks, literal(position, len(content))])


def build_template_preview_pdf(values: dict, sample: dict, *, sandy_lane: bool) -> bytes:
    subject = values.get("subject", "")
    content = values.get("content", "")
    if not isinstance(subject, str) or not isinstance(content, str) or len(subject) > 250 or len(content) > 20000:
        raise ValueError("The template text exceeds the preview limits.")
    if not content.strip():
        raise ValueError("Add letter content before previewing the PDF.")
    formatting = validate_formatting(values.get("formatting", {}), content)
    output = BytesIO()
    document = SimpleDocTemplate(output, title="Template Studio sample preview",
                                 leftMargin=66, rightMargin=66, topMargin=52, bottomMargin=52)
    heading = ParagraphStyle("heading", fontName="Times-Roman", fontSize=19, leading=25, alignment=TA_CENTER)
    body = ParagraphStyle("body", fontName=FONTS[formatting.get("font", "default")],
                          textColor=COLORS[formatting.get("color", "default")], fontSize=11, leading=16)
    if sandy_lane:
        logo = Image(str(LOGO), width=134, height=134, kind="proportional")
        logo.hAlign = "CENTER"
        story = [logo]
    else:
        story = [Paragraph(escape(sample["hotel_name"]), heading)]
    story.append(Spacer(1, 18))
    if subject:
        story.extend((Paragraph(escape(render_template(subject, sample, strict=False)), heading), Spacer(1, 14)))
    story.append(Paragraph(_styled_body(content, sample, formatting), body))
    try:
        document.build(story)
    except LayoutError as exc:
        raise ValueError("The current letter does not fit the PDF preview layout.") from exc
    return output.getvalue()


# PDFium calls must be serialized across Streamlit sessions.
_pdfium_lock = Lock()


def render_pdf_pages(pdf: bytes) -> list[str]:
    images = []
    with _pdfium_lock, pypdfium2.PdfDocument(pdf) as document:
        for page in document:
            try:
                bitmap = page.render(scale=1.35)
                try:
                    png = BytesIO()
                    bitmap.to_pil().save(png, format="PNG")
                    images.append(b64encode(png.getvalue()).decode("ascii"))
                finally:
                    bitmap.close()
            finally:
                page.close()
    return images
