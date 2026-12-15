"""Approved classic Sandy Lane letterhead."""
from pathlib import Path

from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches, Pt, RGBColor

LOGO = Path(__file__).resolve().parents[1] / "assets" / "sandy_lane_logo.png"


def use_classic_title(paragraph) -> None:
    paragraph.style = "Title"
    for run in paragraph.runs:
        run.font.name = "Times New Roman"


def apply_classic_letterhead(document) -> None:
    for section in document.sections:
        section.left_margin = section.right_margin = Inches(1.15)
        section.top_margin = Inches(1.8)
        section.header_distance = Inches(.48)
        paragraph = section.header.paragraphs[0]
        paragraph.clear()
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        paragraph.add_run().add_picture(str(LOGO), width=Inches(1.85))

    normal = document.styles["Normal"]
    normal.font.name = "Times New Roman"
    normal.font.size = Pt(11)
    normal.paragraph_format.space_after = Pt(12)
    normal.paragraph_format.line_spacing = 1.18
    title = document.styles["Title"]
    title.font.name = "Times New Roman"
    title.font.size = Pt(20)
    title.font.color.rgb = RGBColor(0, 0, 0)
    title.font.bold = False
    title.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title.paragraph_format.space_after = Pt(24)
    for border in title.element.xpath(".//w:pBdr"):
        border.getparent().remove(border)
