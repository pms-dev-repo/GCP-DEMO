from io import BytesIO
from xml.sax.saxutils import escape

from docx import Document
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer

from services.guest_letter_branding import LOGO


def build_pdf(title, lines):
    output = BytesIO()
    styles = getSampleStyleSheet()
    styles["Title"].textColor = colors.HexColor("#12304A")
    story = [Paragraph("GCP · COMMERCIAL DEMO", styles["Heading3"]),
             Paragraph(escape(title), styles["Title"])]
    for line in lines:
        story.extend([Spacer(1, 8), Paragraph(escape(str(line)), styles["BodyText"])])
    SimpleDocTemplate(output).build(story)
    return output.getvalue()


def build_docx(title, lines):
    document = Document()
    document.add_heading(title, level=0)
    document.add_paragraph("GCP · COMMERCIAL DEMO")
    for line in lines:
        document.add_paragraph(str(line))
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def build_sandy_lane_letter_pdf(title, content, variant):
    output = BytesIO()
    styles = getSampleStyleSheet()
    styles["BodyText"].fontName = "Times-Roman"
    styles["BodyText"].fontSize = 11
    styles["BodyText"].leading = 14
    logo = Image(str(LOGO), width=134, height=74, kind="proportional")
    logo.hAlign = "CENTER"
    story = [logo, Spacer(1, 18)]
    if variant == "v2":
        image = Image(str(LOGO.with_name("sandy_lane_confirmation_resort.jpg")),
                      width=335, height=180, kind="proportional")
        image.hAlign = "CENTER"
        story.extend([image, Spacer(1, 10)])
    story.append(Paragraph(escape(title), styles["Title"]))
    for paragraph in content.split("\n\n"):
        story.extend([Paragraph(escape(paragraph).replace("\n", "<br/>"), styles["BodyText"]), Spacer(1, 9)])
    SimpleDocTemplate(output, title=title).build(story)
    return output.getvalue()


def build_registration_pdf(card):
    guest = card["guest"]
    response = card["response"]
    output = BytesIO()
    styles = getSampleStyleSheet()
    story = [Paragraph("Registration Card", styles["Title"])]
    fields = {
        "Card": card["registration_card_number"], "Guest": guest["full_name"],
        "Confirmation": guest["confirmation_number"], "Arrival": guest["arrival_date"],
        "Departure": guest["departure_date"], "Room type": guest["room_type"],
        "Email": response["email"], "Phone": response["phone"],
        "Document": f'{response["document_type"]} {response["document_number"]}',
        "Country of residence": response["country"], "Typed signature": response["typed_signature"],
        "Signed at": response["signed_at"],
    }
    for label, value in fields.items():
        story.append(Paragraph(f"<b>{escape(label)}</b> {escape(str(value))}", styles["BodyText"]))
    if card["signature_png"]:
        story.extend([Spacer(1, 10), Image(BytesIO(card["signature_png"]), width=300, height=100,
                                         kind="proportional")])
    SimpleDocTemplate(output).build(story)
    return output.getvalue()
