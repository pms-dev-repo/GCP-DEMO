"""Printable GCP presentation of one verified issued folio."""
from datetime import date
from decimal import Decimal
from io import BytesIO
import re
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from services.billing_statement_pdf import NumberedCanvas, amount_text
from services.guest_billing import Integrity
from services.folio_http import TRANSACTION_DETAIL_PATH
from services.guest_folios_ohip import FolioError, internal_id
from services.ohip_client import OhipError


def has_issued_posting_detail(window):
    """An issued folio can list valid postings even if OPERA omits its window balance."""
    if isinstance(window, dict):
        status = window["status"]
        terminal = window["terminal"]
        issues = window["issues"]
        transactions = [(item["debit"], item["credit"]) for item in window["transactions"]]
    else:
        status = window.status
        terminal = window.terminal
        issues = window.issues
        transactions = [(item.debit, item.credit) for item in window.transactions]
    return (
        status in (Integrity.PARTIAL, Integrity.PARTIAL.value) and terminal is True
        and bool(transactions)
        and set(issues) <= {"range", "sides", "balance"}
        and all(debit is not None or credit is not None for debit, credit in transactions)
    )


def masked_card_reference(value):
    """Only display the last four from a source value that is already masked."""
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r"[Xx*• -]*[Xx*•][Xx*• -]*(\d{4})[ -]*", value.strip())
    if not match:
        return None
    return f"XXXXXXXX{match[1]}"


def payment_cashiers(pages, reservation_id, number, window):
    """Match cashier evidence only to payments in the selected folio and window."""
    payments = {
        t.transaction_id for t in window.transactions
        if t.folio_id == number and (t.transaction_type or "").casefold() == "payment"
    }
    labels = {}
    for page in pages:
        payload = page.get("payload") or {}
        info = payload.get("reservationFolioInformation")
        blocks = info if isinstance(info, list) else [info]
        for block in blocks:
            reservation = (block or {}).get("reservationInfo") or {}
            if reservation.get("hotelId") != "SANDYL":
                continue
            try:
                if internal_id(reservation) != reservation_id:
                    continue
            except FolioError:
                continue
            for source in block.get("folioWindows", []):
                if source.get("folioWindowNo") != window.number or source.get("confidential"):
                    continue
                for folio in source.get("folios", []):
                    if str(folio.get("folioNoWithPrefix", folio.get("folioNo"))) != number:
                        continue
                    for posting in folio.get("postings", []):
                        transaction_id = str(posting.get("transactionNo"))
                        if transaction_id not in payments or posting.get("folioWindowNo", window.number) != window.number:
                            continue
                        cashier = posting.get("cashierInfo") or {}
                        cashier_id = cashier.get("cashierId")
                        name = cashier.get("cashierName")
                        cashier_id = str(cashier_id) if type(cashier_id) in (str, int) else ""
                        name = " ".join(name.split()) if isinstance(name, str) else ""
                        label = " · ".join(part for part in (cashier_id, name) if part)
                        if label:
                            labels.setdefault(transaction_id, set()).add(label)
    return {key: next(iter(values)) for key, values in labels.items() if len(values) == 1}


def payment_cards(reader, number, window):
    """Return masked card numbers only for exact payments in the verified window."""
    masks = {}
    for trx in window.transactions:
        if trx.folio_id != number or (trx.transaction_type or "").casefold() != "payment":
            continue
        if not re.fullmatch(r"[0-9]{1,20}", trx.transaction_id):
            continue
        try:
            detail = reader.get(TRANSACTION_DETAIL_PATH, {"transactionNo": trx.transaction_id})
        except (FolioError, OhipError):
            continue
        if not isinstance(detail, dict) or detail.get("warnings"):
            continue
        rows = detail.get("transactions")
        if not isinstance(rows, list) or len(rows) != 1:
            continue
        payment = rows[0]
        if (not isinstance(payment, dict)
                or str(payment.get("transactionNo")) != trx.transaction_id
                or str(payment.get("folioNo")) != number
                or payment.get("folioWindowNo") != window.number
                or str(payment.get("transactionType")).casefold() != "payment"):
            continue
        method = payment.get("paymentMethod")
        card = method.get("paymentCard") if isinstance(method, dict) else None
        if not isinstance(card, dict):
            continue
        mask = masked_card_reference(card.get("cardNumberMasked"))
        digits = card.get("cardNumberLast4Digits")
        if not mask and isinstance(digits, str) and re.fullmatch(r"[0-9]{4}", digits):
            mask = f"XXXXXXXX{digits}"
        if mask:
            masks[trx.transaction_id] = mask
    return masks


def build_issued_folio_pdf(row, reservation, window, *, bill_to=None, diagnostic=False, cashier=None, cards=None, cashiers=None):
    ref = reservation.reference
    number = row["Folio"]
    valid_status = (
        window.status is Integrity.PARTIAL if diagnostic
        else window.status is Integrity.COMPLETE or has_issued_posting_detail(window)
    )
    if (not valid_status or window.confidential
            or (diagnostic and not window.transactions)
            or ref.hotel_id not in {"SANDYL", "GCPHOTEL"} or window.number != row["Window"]
            or any((t.hotel_id, t.reservation_id, t.window, t.folio_id)
                   != (ref.hotel_id, ref.reservation_id, window.number, number)
                   for t in window.transactions)):
        raise FolioError("Complete billing detail for the selected folio is required.")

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
        return "" if value is None else amount_text(value)

    def date_label(value):
        if not value:
            return "—"
        if isinstance(value, str):
            value = date.fromisoformat(value[:10])
        return value.strftime("%d-%m-%Y")

    lines = [[p("Date"), p("Description"), p("Charges", numeric), p("Credits", numeric)]]
    for trx in window.transactions:
        label = trx.description or ""
        payment_cashier = None
        if (trx.transaction_type or "").casefold() == "payment":
            transaction_card = masked_card_reference((cards or {}).get(trx.transaction_id))
            transaction_card = transaction_card or masked_card_reference(trx.reference)
            if label and transaction_card:
                label = f"{label.upper()} {transaction_card}"
            payment_cashier = (cashiers or {}).get(trx.transaction_id)
        description = p(label)
        if payment_cashier:
            description = Paragraph(
                f"{escape(label)}<br/><font size='7'>Cashier: {escape(payment_cashier)}</font>", body
            )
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
        summary.append(("Total balance (OPERA)", money(window.balance)))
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
        canvas.drawString(36, y - 39, "GCPHotel" if ref.hotel_id == "GCPHOTEL" else "Sandy Lane")
        canvas.setFont("Helvetica-Bold", 10)
        canvas.drawString(36, y - 63, "Folio statement")
        metadata = (
            ("Payee name", bill_to or reservation.guest_name),
            ("Confirmation no.", row.get("Confirmation number") or ref.confirmation),
            ("Arrival", date_label(reservation.arrival)),
            ("Departure", date_label(reservation.departure)),
        )
        identifiers = (
            ("Folio no.", number), ("Issue date", issue_date),
            ("Room no.", row.get("Room") or reservation.room), ("Window", window.number),
            ("Cashier no.", cashier),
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
        canvas.drawString(36, 22, "GCP statement from OPERA billing data. Original invoice available in OPERA.")
        canvas.restoreState()

    doc.build(story, onFirstPage=page, onLaterPages=page, canvasmaker=NumberedCanvas)
    return output.getvalue()
