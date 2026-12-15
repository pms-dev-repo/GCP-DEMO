"""Render demo Word content with the existing local PDF dependency."""
from io import BytesIO
from xml.sax.saxutils import escape

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.table import Table as WordTable
from docx.text.paragraph import Paragraph as WordParagraph
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT, TA_RIGHT
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table


ALIGNMENT = {WD_ALIGN_PARAGRAPH.CENTER: TA_CENTER, WD_ALIGN_PARAGRAPH.RIGHT: TA_RIGHT,
             WD_ALIGN_PARAGRAPH.JUSTIFY: TA_JUSTIFY}


def paragraph_markup(paragraph):
    chunks = []
    for run in paragraph.runs:
        value = escape(run.text).replace("\n", "<br/>")
        for enabled, tag in ((run.bold, "b"), (run.italic, "i"), (run.underline, "u")):
            if enabled:
                value = f"<{tag}>{value}</{tag}>"
        chunks.append(value)
    return "".join(chunks) or escape(paragraph.text)


def render_docx_pdf(docx_path):
    source = Document(docx_path)
    section = source.sections[0]
    pdf_path = docx_path.with_suffix(".pdf")
    pdf = SimpleDocTemplate(
        str(pdf_path), pagesize=(section.page_width.pt, section.page_height.pt),
        leftMargin=section.left_margin.pt, rightMargin=section.right_margin.pt,
        topMargin=min(section.top_margin.pt, 90), bottomMargin=section.bottom_margin.pt,
    )
    body = ParagraphStyle("Demo body", fontName="Times-Roman", fontSize=11, leading=15, spaceAfter=9)
    story = []

    def add_paragraph(paragraph):
        for drawing in paragraph._element.xpath(".//a:blip"):
            relationship = paragraph.part.rels.get(drawing.get(
                "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"
            ))
            if relationship is not None and not relationship.is_external:
                image = Image(BytesIO(relationship.target_part.blob))
                scale = min(132 / image.drawWidth, 65 / image.drawHeight, 1)
                image.drawWidth *= scale
                image.drawHeight *= scale
                image.hAlign = "CENTER"
                story.extend((image, Spacer(1, 12)))
        text = paragraph_markup(paragraph)
        if text.strip():
            title = paragraph.style.name == "Title" if paragraph.style else False
            style = ParagraphStyle("Demo paragraph", parent=body,
                fontSize=20 if title else 11, leading=24 if title else 15,
                alignment=ALIGNMENT.get(paragraph.alignment, TA_CENTER if title else TA_LEFT))
            story.append(Paragraph(text, style))
        elif not paragraph._element.xpath(".//a:blip"):
            story.append(Spacer(1, 6))

    for paragraph in section.header.paragraphs:
        add_paragraph(paragraph)
    for item in source.iter_inner_content():
        if isinstance(item, WordParagraph):
            add_paragraph(item)
        elif isinstance(item, WordTable) and item.rows:
            cells = [[Paragraph(escape(cell.text).replace("\n", "<br/>"), body)
                      for cell in row.cells] for row in item.rows]
            story.append(Table(cells, hAlign="LEFT"))
    for paragraph in section.footer.paragraphs:
        if paragraph.text.strip():
            add_paragraph(paragraph)
    pdf.build(story or [Spacer(1, 1)])
    return pdf_path
