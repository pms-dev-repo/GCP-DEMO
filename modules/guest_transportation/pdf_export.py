from __future__ import annotations

from datetime import date, datetime
from io import BytesIO
from typing import Any
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)


NAVY = colors.HexColor("#101C37")
GOLD = colors.HexColor("#D4AE38")
LIGHT_BLUE = colors.HexColor("#EAF3F6")
GRID = colors.HexColor("#CDD5DF")
MUTED = colors.HexColor("#667085")


def _text(value: Any) -> str:
    return str(value or "").strip()


def _cell(style: ParagraphStyle, *lines: Any) -> Paragraph:
    content = "<br/>".join(escape(_text(line)) for line in lines if _text(line))
    return Paragraph(content or "-", style)


def _page_footer(canvas: Canvas, document: SimpleDocTemplate) -> None:
    canvas.saveState()
    width, _height = landscape(A4)
    canvas.setStrokeColor(GOLD)
    canvas.setLineWidth(0.8)
    canvas.line(10 * mm, 9 * mm, width - 10 * mm, 9 * mm)
    canvas.setFillColor(MUTED)
    canvas.setFont("Helvetica", 7)
    canvas.drawString(10 * mm, 5.5 * mm, "GCP - Guest Transportation")
    canvas.drawRightString(
        width - 10 * mm,
        5.5 * mm,
        f"Page {document.page}",
    )
    canvas.restoreState()


def _transport_table(
    rows: list[dict[str, Any]],
    cell_style: ParagraphStyle,
    header_style: ParagraphStyle,
    empty_message: str,
) -> Table:
    headers = [
        "Date",
        "Time",
        "Guest",
        "Travel group",
        "Codes",
        "Transport",
        "Notes",
    ]
    table_data: list[list[Any]] = [
        [Paragraph(header, header_style) for header in headers]
    ]
    for row in rows:
        guest_line = f"{_text(row.get('Guest'))} | Room {_text(row.get('Room')) or '-'}"
        confirmation_line = (
            f"Conf: {_text(row.get('Confirmation')) or '-'} | "
            f"Pax: {_text(row.get('Pax')) or '0'}"
        )
        group_line = _text(row.get("Travel Group")) or "Individual"
        linked_line = _text(row.get("Linked Reservations"))
        codes = (
            f"VIP: {_text(row.get('VIP Code')) or '-'} | "
            f"Source: {_text(row.get('Source Code')) or '-'} | "
            f"Market: {_text(row.get('Market Code')) or '-'}"
        )
        transport_line = (
            f"{_text(row.get('Type')) or '-'} | {_text(row.get('Carrier')) or '-'} "
            f"{_text(row.get('Transport Number')) or ''}"
        ).strip()
        station_line = (
            f"Station: {_text(row.get('Station')) or '-'} | "
            f"Required: {_text(row.get('Required')) or 'No'}"
        )
        table_data.append(
            [
                _cell(cell_style, row.get("Date")),
                _cell(cell_style, row.get("Time")),
                _cell(cell_style, guest_line, confirmation_line),
                _cell(cell_style, group_line, linked_line),
                _cell(cell_style, codes),
                _cell(cell_style, transport_line, station_line),
                _cell(
                    cell_style,
                    f"Reservation: {_text(row.get('Reservation Notes')) or '-'}",
                    f"Operational: {_text(row.get('Operational Notes')) or '-'}",
                ),
            ]
        )

    if not rows:
        table_data.append(
            [Paragraph(empty_message, cell_style), "", "", "", "", "", ""]
        )

    table = Table(
        table_data,
        colWidths=[20 * mm, 16 * mm, 47 * mm, 38 * mm, 36 * mm, 50 * mm, 48 * mm],
        repeatRows=1,
        hAlign="LEFT",
    )
    style = TableStyle(
        [
            ("BACKGROUND", (0, 0), (-1, 0), NAVY),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("GRID", (0, 0), (-1, -1), 0.35, GRID),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_BLUE]),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ]
    )
    if not rows:
        style.add("SPAN", (0, 1), (-1, 1))
        style.add("ALIGN", (0, 1), (-1, 1), "CENTER")
    table.setStyle(style)
    return table


def build_operational_board_pdf(
    property_name: str,
    arrival_date: date,
    departure_date: date,
    rows: list[dict[str, Any]],
) -> bytes:
    """Build a landscape operational board PDF from the visible board rows."""
    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        leftMargin=10 * mm,
        rightMargin=10 * mm,
        topMargin=10 * mm,
        bottomMargin=14 * mm,
        title="Daily Planner",
        author="GCP",
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "TransportTitle",
        parent=styles["Title"],
        fontName="Helvetica-Bold",
        fontSize=18,
        leading=21,
        textColor=NAVY,
        spaceAfter=2 * mm,
    )
    meta_style = ParagraphStyle(
        "TransportMeta",
        parent=styles["BodyText"],
        fontSize=8.5,
        leading=11,
        textColor=MUTED,
    )
    cell_style = ParagraphStyle(
        "TransportCell",
        parent=styles["BodyText"],
        fontSize=6.5,
        leading=8,
        textColor=NAVY,
    )
    header_style = ParagraphStyle(
        "TransportHeader",
        parent=cell_style,
        fontName="Helvetica-Bold",
        textColor=colors.white,
        alignment=1,
    )

    date_label = (
        f"Business date: {arrival_date:%d %b %Y}"
        if arrival_date == departure_date
        else f"Arrival date: {arrival_date:%d %b %Y} | Departure date: {departure_date:%d %b %Y}"
    )
    story: list[Any] = [
        Paragraph("Daily Planner", title_style),
        Paragraph(escape(property_name), styles["Heading3"]),
        Paragraph(date_label, meta_style),
        Paragraph(
            f"Generated: {datetime.now():%d %b %Y %H:%M} | Records: {len(rows)}",
            meta_style,
        ),
        Spacer(1, 4 * mm),
    ]

    arrivals = [
        row for row in rows if _text(row.get("Direction")).casefold() == "arrival"
    ]
    departures = [
        row for row in rows if _text(row.get("Direction")).casefold() == "departure"
    ]
    section_style = ParagraphStyle(
        "TransportSection",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=12,
        leading=15,
        textColor=NAVY,
        spaceBefore=2 * mm,
        spaceAfter=2 * mm,
    )
    story.extend(
        [
            Paragraph(f"Arrivals ({len(arrivals)})", section_style),
            _transport_table(
                arrivals,
                cell_style,
                header_style,
                "No arrivals for the selected date.",
            ),
            PageBreak(),
            Paragraph(f"Departures ({len(departures)})", section_style),
            _transport_table(
                departures,
                cell_style,
                header_style,
                "No departures for the selected date.",
            ),
        ]
    )
    document.build(story, onFirstPage=_page_footer, onLaterPages=_page_footer)
    return buffer.getvalue()
