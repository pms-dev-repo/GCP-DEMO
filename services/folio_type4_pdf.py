"""Type 4 presentation only. Receives ordered rows; no projection, IO or lookup.

Letter geometry and a repeated reservation header follow the measured OPERA
report. The flow frame, not a transaction count, determines page breaks. Tax
disclosures absent from the selected model are never reconstructed from totals.
"""
from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import (BaseDocTemplate, Frame, PageTemplate, Paragraph,
                               LongTable, Table, TableStyle, Spacer, KeepTogether)

from services.guest_billing import Integrity

PAGE_WIDTH, PAGE_HEIGHT = letter
SIDE_MARGIN = 36
# Measured template regions in points from the top of the Letter page.
LEDGER_TOP = 250
LEDGER_BOTTOM = 622
ROW_LEADING = 12.06
HEADER_PADDING = 4
INK = colors.HexColor('#203E35')
MUTED = colors.HexColor('#59665F')
PALE = colors.HexColor('#F2F5F1')
RULE_COLOR = colors.HexColor('#DEE5DD')


def build_type4_pdf(statement):
    # Local import avoids changing the existing Detailed renderer or its styles.
    from services.billing_statement_pdf import amount_text, statement_date, NumberedCanvas

    reservation, window = statement.reservation, statement.window
    ref = reservation.reference
    partial = window.status is Integrity.PARTIAL
    width = PAGE_WIDTH - 2 * SIDE_MARGIN
    body = ParagraphStyle('Type4Body', fontName='Helvetica', fontSize=9,
                          leading=ROW_LEADING, textColor=INK, splitLongWords=True)
    label = ParagraphStyle('Type4Label', parent=body, fontSize=7.5, leading=10, textColor=MUTED)
    money_style = ParagraphStyle('Type4Money', parent=body, alignment=2)
    heading = ParagraphStyle('Type4Heading', parent=body, fontName='Helvetica-Bold', leading=13)

    def p(value, style=body):
        return Paragraph(escape(str(value if value is not None else 'Not supplied')), style)

    currencies = sorted({m.currency for t in window.transactions for m in (t.debit, t.credit) if m}
                        | ({window.balance.currency} if window.balance else set()))
    currency = ', '.join(currencies) or 'Not supplied'
    single_currency = currencies[0] if len(currencies) == 1 else None

    def money(value):
        if value is None:
            return ''
        return ('' if value.currency == single_currency else value.currency + ' ') + amount_text(value)

    folios = {t.folio_id for t in window.transactions if t.folio_id}
    folio = next(iter(folios)) if len(folios) == 1 else 'Multiple folios' if folios else None
    left = [('Confirmation', ref.confirmation), ('Room', reservation.room),
            ('Arrival', statement_date(reservation.arrival)), ('Departure', statement_date(reservation.departure))]
    if statement.bill_to_name:
        left.insert(0, ('Bill to', statement.bill_to_name))
    elif reservation.guest_name:
        left.insert(0, ('Guest', reservation.guest_name))
    right = [('Folio', folio), ('Billing window', window.number),
             ('Reservation status', {'CheckedIn': 'Checked In', 'CheckedOut': 'Checked Out'}.get(
                 statement.reservation_status, statement.reservation_status)),
             ('Snapshot date', statement_date(statement.saved_at, timestamp=True)), ('Currency', currency)]
    meta = []
    for i in range(max(len(left), len(right))):
        a = left[i] if i < len(left) else ('', '')
        b = right[i] if i < len(right) else ('', '')
        meta.append([p(a[0], label), p(a[1]), p(b[0], label), p(b[1])])
    info = Table(meta, colWidths=[70, width / 2 - 70, 84, width / 2 - 84])
    info.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, -1), PALE),
                             ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                             ('TOPPADDING', (0, 0), (-1, -1), 3),
                             ('BOTTOMPADDING', (0, 0), (-1, -1), 3)]))
    _, info_height = info.wrap(width, PAGE_HEIGHT)
    # Longer reservation metadata expands the header and reduces ledger capacity.
    ledger_top = max(LEDGER_TOP, 108 + info_height + 24)
    buffer = BytesIO()
    doc = BaseDocTemplate(buffer, pagesize=letter, leftMargin=SIDE_MARGIN, rightMargin=SIDE_MARGIN,
                          title='Sandy Lane Arrangement Summary per Day', author='GCP', invariant=1)
    frame = Frame(SIDE_MARGIN, PAGE_HEIGHT - LEDGER_BOTTOM, width,
                  LEDGER_BOTTOM - ledger_top, leftPadding=0, rightPadding=0,
                  topPadding=0, bottomPadding=0, id='Type4Ledger')

    def chrome(canvas, document):
        canvas.saveState()
        canvas.setFillColor(INK)
        canvas.setFont('Times-Roman', 20)
        canvas.drawString(SIDE_MARGIN, PAGE_HEIGHT - 35, 'SANDY LANE')
        canvas.setFont('Helvetica', 7)
        canvas.drawRightString(PAGE_WIDTH - SIDE_MARGIN, PAGE_HEIGHT - 32, 'GCP | GUEST SERVICES')
        canvas.setStrokeColor(INK)
        canvas.line(SIDE_MARGIN, PAGE_HEIGHT - 45, PAGE_WIDTH - SIDE_MARGIN, PAGE_HEIGHT - 45)
        if partial:
            canvas.setFillColor(colors.HexColor('#785B2D'))
            canvas.setFont('Helvetica-Bold', 7)
            canvas.drawString(SIDE_MARGIN, PAGE_HEIGHT - 57, 'PARTIAL | INTERIM / INCOMPLETE STATEMENT')
        canvas.setFillColor(INK)
        canvas.setFont('Helvetica', 17)
        canvas.drawString(SIDE_MARGIN, PAGE_HEIGHT - 88, 'Arrangement Summary per Day')
        info.drawOn(canvas, SIDE_MARGIN, PAGE_HEIGHT - 108 - info_height)
        canvas.setFillColor(MUTED)
        canvas.setFont('Helvetica', 7.5)
        canvas.drawString(SIDE_MARGIN, PAGE_HEIGHT - ledger_top + 8, 'Charges and credits in ' + currency)
        canvas.setStrokeColor(RULE_COLOR)
        canvas.line(SIDE_MARGIN, 55, PAGE_WIDTH - SIDE_MARGIN, 55)
        canvas.setFont('Helvetica', 6.5)
        canvas.drawString(SIDE_MARGIN, 44, 'Observed amounts are not a certified final balance.' if partial
                          else 'Statement amounts reflect the selected billing data.')
        canvas.drawString(SIDE_MARGIN, 34, 'This document is not an original OPERA fiscal invoice.')
        canvas.drawString(SIDE_MARGIN, 20, 'Currency: ' + currency)
        # NumberedCanvas uses the Detailed/A4 right edge; add Letter numbering here.
        canvas.restoreState()

    class Type4Canvas(NumberedCanvas):
        def save(self):
            states = self._page_states
            for state in states:
                self.__dict__.update(state)
                self.saveState()
                self.setFont('Helvetica', 7)
                self.drawRightString(PAGE_WIDTH - SIDE_MARGIN, 20,
                                     f'Page {self._pageNumber} of {len(states)}')
                self.restoreState()
                # Bypass the A4-specific numbering in NumberedCanvas.save.
                super(NumberedCanvas, self).showPage()
            super(NumberedCanvas, self).save()

    doc.addPageTemplates(PageTemplate(id='Type4', frames=[frame], onPage=chrome))
    headers = [p('Date'), p('Code'), p('Description')]
    for text in ('Charges', 'Credits'):
        headers.append(Paragraph(escape(text) + '<br/>' + escape(currency), body))
    rows = [headers]
    for t in window.transactions:
        rows.append([p(statement_date(t.business_date)), p(t.code),
                     p(t.description or 'Description not supplied'),
                     p(money(t.charge_amount), money_style), p(money(t.credit_amount), money_style)])

    class LedgerTable(LongTable):
        def onSplit(self, fragment, byRow=1):
            if len(fragment._cellvalues) > 1:
                row = fragment._cellvalues[1]
                if not row[0] and row[2]:
                    row[0] = p('Continued', label)

    table = LedgerTable(rows, colWidths=[64, 38, width - 294, 96, 96], repeatRows=1,
                        splitByRow=1, splitInRow=1, hAlign='LEFT')
    table.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 4), ('RIGHTPADDING', (0, 0), (-1, -1), 4),
        ('TOPPADDING', (0, 0), (-1, -1), 0), ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        ('TOPPADDING', (0, 0), (-1, 0), HEADER_PADDING),
        ('BOTTOMPADDING', (0, 0), (-1, 0), HEADER_PADDING),
        ('BACKGROUND', (0, 0), (-1, 0), PALE),
        ('LINEBELOW', (0, 0), (-1, 0), .6, INK),
        ('LINEBELOW', (0, 1), (-1, -1), .2, RULE_COLOR)]))
    summary_rows = [('Total Charges', window.debits), ('Total Credits', window.credits),
                    ('Observed net (not an OPERA balance)', window.net)]
    if window.balance is not None:
        summary_rows.append(('OPERA window balance', window.balance))
    summary = Table([[p(k), p(money(v) if v is not None else 'Not supplied', money_style)]
                     for k, v in summary_rows], colWidths=[width - 120, 120])
    summary.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, -1), PALE),
                                 ('TOPPADDING', (0, 0), (-1, -1), 1),
                                 ('BOTTOMPADDING', (0, 0), (-1, -1), 1),
                                 ('LINEABOVE', (0, 2), (-1, 2), .6, INK)]))
    note = f'{len(window.transactions)} summary rows. ' + (
        'Observed amounts do not establish a final balance.' if partial
        else 'Amounts reflect the selected billing statement.')
    ledger = table if window.transactions else p('No financial rows in the selected statement.')
    story = [ledger, Spacer(1, 8), KeepTogether([
        p('Observed totals' if partial else 'Statement summary', heading), summary,
        Spacer(1, 4), p(note, label)])]
    doc.build(story, canvasmaker=Type4Canvas)
    return buffer.getvalue()
