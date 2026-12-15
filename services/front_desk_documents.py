from io import BytesIO
import base64
from xml.sax.saxutils import escape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Image, Table, TableStyle


def build_document(row: dict) -> bytes:
    stream = BytesIO()
    doc = SimpleDocTemplate(stream, pagesize=A4)
    styles = getSampleStyleSheet()
    def para(text):
        return Paragraph(escape(str(text)).replace("\n", "<br/>"), styles["BodyText"])
    registration = row["kind"] == "registration"
    story = [Paragraph("Registration Card" if registration else "Guest Folio Review", styles["Title"]),
        para(row["guest"].get("hotel_name", "")), Spacer(1, 12)]
    for key in ("full_name", "confirmation_number", "arrival_date", "departure_date"):
        story.append(para(f"{key.replace('_', ' ').title()}: {row['guest'].get(key, '')}"))
    if registration:
        for key, value in row.get("registration_details", {}).items():
            story.append(para(f"{key.replace('_', ' ').title()}: {value if value is not None else ''}"))
        story.extend([Spacer(1, 12), para(row["template_snapshot"]["consent"])])
        if row["template_snapshot"].get("marketing_consent"):
            story.append(para(row["template_snapshot"]["marketing_consent"]))
        for key, value in row.get("response", {}).items():
            if key != "signature_png_base64":
                story.append(para(f"{key.replace('_', ' ').title()}: {value}"))
        signature = row.get("response", {}).get("signature_png_base64")
        if signature:
            story.extend([Spacer(1, 12), Image(BytesIO(base64.b64decode(signature)), width=240, height=80, kind="proportional")])
    else:
        data = row["document"]
        story.extend([Spacer(1, 12), para(f"As of: {data['as_of']}"), para("Statement for review; additional charges may apply. This is not a payment receipt.")])
        table_rows = [[para(x) for x in ("Date", "Description", "Debit", "Credit")]]
        for item in data["rows"]:
            table_rows.append([para(item.get(key, "")) for key in ("Date", "Description", "Debit", "Credit")])
        table = Table(table_rows, colWidths=[65, 240, 65, 65], repeatRows=1)
        table.setStyle(TableStyle([("VALIGN", (0,0), (-1,-1), "TOP"), ("LINEBELOW", (0,0), (-1,0), 0.5, "#999999")]))
        story.extend([table, Spacer(1,12), para(f"Balance: {data['balance']} {data['currency']}")])
    story.extend([Spacer(1,12), para(f"GCP reference: {row['id']}")])
    doc.build(story)
    return stream.getvalue()
