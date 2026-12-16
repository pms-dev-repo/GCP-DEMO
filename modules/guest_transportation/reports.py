from io import BytesIO
from xml.sax.saxutils import escape

import streamlit as st
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter
from reportlab.lib.pagesizes import landscape, A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Paragraph, Table, Spacer

from .pdf_export import NAVY, GOLD, GRID, _page_footer

NAMES = [
    "Daily Transportation Manifest",
    "Airport Arrivals and Departures",
    "Driver Assignment Report",
    "Vehicle Assignment Report",
    "Vehicle Utilization Report",
    "Transportation Provider Report",
    "Transportation Revenue Report",
    "Airport Pickup Report",
    "Airport Drop-off Report",
]


def report(m, day, rows, index):
    from .workspace import summary

    if index in (7, 8):
        kind = "Pickup" if index == 7 else "Drop-off"
        rows = [r for r in rows if r["kind"] == kind]
        index = 1
    if index == 4:
        result = []
        for car, v in m.cars.items():
            trips = [r for r in rows if r["car"] == car and r["status"] != "Cancelled"]
            minutes = sum(r["minutes"] for r in trips)
            result.append(
                {
                    "Vehicle": car,
                    "Model": v[0],
                    "Trips": len(trips),
                    "Booked minutes": minutes,
                    "% of 24 hours": round(minutes / 14.4, 1),
                }
            )
        return result
    first = ["Time", "Airport", "Driver", "Vehicle", "", "Provider", "Provider"][index]
    columns = list(
        dict.fromkeys(
            [
                first,
                *"Time ID Guest Confirmation Service Airport Flight Guests Bags Vehicle Driver Status".split(),
            ]
        )
    )
    if index == 0:
        columns += ["VIP", "Instructions"]
    if index == 1:
        columns += ["Flight status", "Scheduled"]
    if index == 6:
        columns += ["Booked USD"]
    result = []
    for r in rows:
        record = summary(m, r)
        record.update(
            {
                "Booked USD": 0 if r["status"] == "Cancelled" else r["usd"],
                "Flight status": m.flight(r)["status"],
                "Scheduled": r["transport"]["eta"],
            }
        )
        result.append({k: record[k] for k in columns})
    result.sort(key=lambda row: row[first])
    if index == 6:
        total = dict.fromkeys(columns, "")
        total.update(
            {
                "Provider": "Total",
                "Booked USD": sum(row["Booked USD"] for row in result),
            }
        )
        result.append(total)
    return result


def export(title, rows):
    matrix = [list(rows[0]), *[list(r.values()) for r in rows]]
    widths = [
        max(5, min(28, max(len(str(v)) for v in col))) + 2 for col in zip(*matrix)
    ]
    excel, pdf = BytesIO(), BytesIO()
    book = Workbook()
    sheet = book.active
    sheet.append([title])
    sheet.merge_cells(start_row=1, end_row=1, start_column=1, end_column=len(widths))
    for row in matrix:
        sheet.append(row)
    for i, w in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(i)].width = max(16, w + 3)
    for row in sheet:
        for cell in row:
            if isinstance(cell.value, str):
                cell.data_type = "s"
            cell.alignment = Alignment(wrap_text=True)
            if cell.row <= 2:
                cell.fill = PatternFill("solid", fgColor="101C37")
                cell.font = Font(color="FFFFFF", bold=True)
    sheet.row_dimensions[1].height = 32
    sheet.freeze_panes = "B3"
    sheet.auto_filter.ref = f"A2:{get_column_letter(len(widths))}{sheet.max_row}"
    book.save(excel)
    doc = SimpleDocTemplate(
        pdf,
        pagesize=landscape(A4),
        leftMargin=24,
        rightMargin=24,
        topMargin=28,
        bottomMargin=40,
    )
    style = ParagraphStyle("body", fontSize=7, leading=9, textColor=NAVY)
    cells = [[Paragraph(escape(str(v)), style) for v in row] for row in matrix]
    grid = Table(
        cells,
        colWidths=[775 * w / sum(widths) for w in widths],
        repeatRows=1,
        style=[
            ("BACKGROUND", (0, 0), (-1, 0), GOLD),
            ("LINEBELOW", (0, 0), (-1, -1), 0.4, GRID),
            ("LEFTPADDING", (0, 0), (-1, -1), 3),
            ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ],
    )
    doc.build(
        [
            Paragraph(title, ParagraphStyle("heading", fontSize=14, textColor=NAVY)),
            Spacer(1, 16),
            grid,
        ],
        onFirstPage=_page_footer,
        onLaterPages=_page_footer,
    )
    return pdf.getvalue(), excel.getvalue()


def reports(m, day, rows):
    name = st.selectbox("Report", NAMES)
    if not rows:
        st.info("No matching services.")
        return
    data = report(m, day, rows, NAMES.index(name))
    if not data:
        st.info("No matching services.")
        return
    title = f"GCP Hotel | {name} | {day} | Demo rates, no OPERA postings"
    st.caption(
        "Filtered services · Fictional booked rates in USD · Cancelled trips excluded from revenue and utilization."
    )
    pdf, xlsx = export(title, data)
    a, b = st.columns(2)
    a.download_button("Download PDF", pdf, f"{name}-{day}.pdf")
    b.download_button("Download Excel", xlsx, f"{name}-{day}.xlsx")
    st.dataframe(data, hide_index=True)
