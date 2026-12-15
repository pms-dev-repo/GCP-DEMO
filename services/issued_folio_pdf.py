from datetime import date
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def build_issued_folio_pdf(row):
    guest = row["guest"]
    reservation = SimpleNamespace(guest_name=guest["full_name"], room=guest["room"],
                                  arrival=guest["stay"]["arrival_date"], departure=guest["stay"]["departure_date"])
    number = row["Folio"]
    diagnostic = row["diagnostic"]
    window = SimpleNamespace(number=row["Window"], balance=row["Amount"], transactions=[
        SimpleNamespace(description="Accommodation", business_date=row["Issue date"], posting_date=None,
                        charge_amount=row["Amount"] + Decimal("100.00"), credit_amount=None),
        SimpleNamespace(description="Deposit", business_date=row["Issue date"], posting_date=None,
                        charge_amount=None, credit_amount=Decimal("100.00")),
    ])
    output = BytesIO()
    doc = SimpleDocTemplate(output, pagesize=A4, leftMargin=36, rightMargin=36,
                            topMargin=230 if diagnostic else 212, bottomMargin=44, title=f"Folio {number}", author="GCP")
    ink = colors.HexColor("#1B2D2A")
    body = ParagraphStyle("Issued body", fontName="Helvetica", fontSize=8, leading=10, textColor=ink)
    numeric = ParagraphStyle("Issued amount", parent=body, alignment=2)
    currency = row.get("Currency")
    issue_date = date.fromisoformat(row["Issue date"]).strftime("%d-%m-%Y")

    def p(text, style=body):
        return Paragraph(escape(str(text or "")), style)

    def money(value):
        return "" if value is None else f"{value:,.2f} USD"

    def date_label(value):
        if not value:
            return "—"
        if isinstance(value, str):
            value = date.fromisoformat(value[:10])
        return value.strftime("%d-%m-%Y")

    lines = [[p("Date"), p("Description"), p("Charges", numeric), p("Credits", numeric)]]
    for trx in window.transactions:
        label = trx.description or ""
        description = p(label)
        lines.append([
            p(date_label(trx.business_date or trx.posting_date)), description,
            p(money(trx.charge_amount), numeric), p(money(trx.credit_amount), numeric),
        ])
    transactions = LongTable(lines, colWidths=[76, doc.width - 268, 96, 96],
                             repeatRows=1, splitInRow=1)
    transactions.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EEF2EF")),
        ("LINEABOVE", (0, 0), (-1, 0), 0.7, ink),
        ("LINEBELOW", (0, 0), (-1, 0), 0.7, ink),
    ]))
    total = row.get("Amount")
    summary = []
    if total is not None:
        amount = Decimal(str(total))
        precision = max(2, -amount.as_tuple().exponent)
        summary.append(("Folio Amount", f"{amount:,.{precision}f}" + (f" {currency}" if currency else "")))
    if window.balance is not None and not diagnostic:
        summary.append(("Total balance", money(window.balance)))
    totals = Table([[p(label), p(value, numeric)] for label, value in summary],
                   colWidths=[doc.width - 130, 130]) if summary else None
    story = [transactions]
    if totals:
        totals.setStyle(TableStyle([("LINEABOVE", (0, 0), (-1, 0), 0.6, ink)]))
        from reportlab.platypus import KeepTogether
        story.append(KeepTogether([Spacer(1, 12), totals]))

    def page(canvas, _):
        canvas.saveState()
        canvas.setFillColor(ink)
        y = A4[1]
        canvas.setFont("Times-Roman", 21)
        canvas.drawString(36, y - 39, "Sandy Lane")
        canvas.setFont("Helvetica-Bold", 10)
        canvas.drawString(36, y - 63, "Folio statement")
        metadata = (
            ("Payee name", reservation.guest_name),
            ("Confirmation no.", row.get("Confirmation number")),
            ("Arrival", date_label(reservation.arrival)),
            ("Departure", date_label(reservation.departure)),
        )
        identifiers = (
            ("Folio no.", number), ("Issue date", issue_date),
            ("Room no.", row.get("Room") or reservation.room), ("Window", window.number),
            ("Cashier no.", "DEMO"),
        )
        for x, fields in ((36, metadata), (315, identifiers)):
            for i, (label, value) in enumerate(fields):
                line = Paragraph(
                    f"{escape(label)}: {escape(str(value if value is not None else '—'))}", body
                )
                line.wrapOn(canvas, 235, 12)
                line.drawOn(canvas, x, y - 84 - i * 18)
        if diagnostic:
            canvas.setFont("Helvetica-Bold", 9)
            canvas.drawString(36, y - 200, "INCOMPLETE BILLING DETAIL - NOT AN OFFICIAL INVOICE")
        canvas.setFont("Helvetica", 7)
        canvas.drawString(36, 22, "GCP commercial demo - fictitious billing data.")
        canvas.restoreState()

    doc.build(story, onFirstPage=page, onLaterPages=page)
    return output.getvalue()
