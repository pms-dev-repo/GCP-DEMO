from __future__ import annotations

from copy import deepcopy
from datetime import date, time
from io import BytesIO
import re
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from services.database import get_supabase
from services.daily_planner_sync import sync_daily_planner

_TEMPLATE = Path(__file__).resolve().parents[2] / "templates/sandy_lane/daily_planner.xlsx"
_SHEET = "xl/worksheets/sheet1.xml"
_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"


class DailyPlannerExportError(ValueError):
    pass


class DailyPlannerSnapshotNotFound(DailyPlannerExportError):
    pass


def _clock(value: str | None) -> str | None:
    if not value:
        return None
    if value == "TBA":
        return value
    return time.fromisoformat(value).strftime("%H:%M")


def _expand_rows(sheet: ET.Element, last_row: int, extra: int) -> None:
    if not extra:
        return
    data = sheet.find(f"{{{_NS}}}sheetData")
    assert data is not None

    def shift(reference: str) -> str:
        return re.sub(
            r"([A-Z]+\$?)([0-9]+)",
            lambda match: match[1] + str(int(match[2]) + (extra if int(match[2]) > last_row else 0)),
            reference,
        )

    template = next(row for row in data if int(row.get("r", "0")) == last_row)
    for row in data:
        row_id = int(row.get("r", "0"))
        if row_id > last_row:
            row.set("r", str(row_id + extra))
        for cell in row:
            cell.set("r", shift(cell.attrib["r"]))
            formula = cell.find(f"{{{_NS}}}f")
            if formula is not None and formula.text:
                formula.text = shift(formula.text)
                if row_id == last_row + 1:
                    formula.text = re.sub(
                        rf"(?<=:)([A-Z]+){last_row}\b",
                        lambda match: match[1] + str(last_row + extra),
                        formula.text,
                    )

    template_index = list(data).index(template)
    for offset in range(1, extra + 1):
        row = deepcopy(template)
        row.set("r", str(last_row + offset))
        for cell in row:
            cell.set("r", cell.attrib["r"].rstrip("0123456789") + str(last_row + offset))
            for child in list(cell):
                cell.remove(child)
        data.insert(template_index + offset, row)

    for element in sheet.iter():
        if element.tag != f"{{{_NS}}}c":
            for attribute in ("ref", "sqref", "activeCell", "topLeftCell"):
                if attribute in element.attrib:
                    element.set(attribute, shift(element.attrib[attribute]))


def build_daily_planner_excel(
    business_date: date,
    figures: list[dict[str, Any]],
    arrivals: list[dict[str, Any]],
    departures: list[dict[str, Any]],
    celebrations: list[dict[str, Any]],
) -> bytes:
    values: dict[str, Any] = {"C14": (business_date - date(1899, 12, 30)).days}
    for item in figures:
        metric = int(item["sort_order"])
        row = 18 + metric
        if metric != 5:
            for column, key in (
                ("C", "in_house"), ("D", "less_departure"), ("E", "plus_arrivals")
            ):
                values[f"{column}{row}"] = item[key]
            values[f"O{row}"] = item.get("exo")

    sections = (
        (arrivals, 29, 24, "arrivals"),
        (departures, 58, 17, "departures"),
        (celebrations, 80, 3, "celebrations"),
    )
    insertions: list[tuple[int, int]] = []
    offset = 0
    for rows, first, capacity, label in sections:
        first += offset
        extra = max(0, len(rows) - capacity)
        insertions.append((first + capacity - 1, extra))
        offset += extra
        for row, item in enumerate(rows, first):
            if label == "celebrations":
                fields = {
                    "B": item.get("room_no"),
                    "C": item.get("last_name"),
                    "D": item.get("first_names") or item.get("guest_name"),
                    "F": item.get("celebration"),
                    "H": item.get("remarks"),
                }
            else:
                arrival = label == "arrivals"
                fields = {
                    "B": item.get("transport_flight"),
                    "C": item.get("origin_iata" if arrival else "destination_iata"),
                    "D": _clock(item.get("transport_time")),
                    "E": _clock(item.get("expected_arrival_time" if arrival else "expected_departure_time")),
                    "F": item.get("rooms"),
                    "G": item.get("passengers"),
                    "H": item.get("room_no"),
                    "O": item.get("guest_name"),
                }
                if arrival:
                    fields.update(
                        I=item.get("source_code"),
                        J=item.get("number_of_nights"),
                        K=item.get("prev_stays"),
                        N=item.get("transport_code"),
                    )
            values.update({f"{column}{row}": value for column, value in fields.items()})

    output = BytesIO()
    with ZipFile(_TEMPLATE) as source, ZipFile(output, "w") as result:
        sheet = ET.fromstring(source.read(_SHEET))
        for last_row, extra in insertions:
            _expand_rows(sheet, last_row, extra)
        merges = sheet.find(f"{{{_NS}}}mergeCells")
        # The reference merges some consecutive reservations that shared a flight.
        # Unmerge only when a populated row needs its own value in that column.
        for merge in list(merges):
            start, end = merge.get("ref").split(":")
            start_column = start.rstrip("0123456789")
            end_column = end.rstrip("0123456789")
            first = int(start[len(start_column):])
            last = int(end[len(end_column):])
            if start_column == end_column and any(
                values.get(f"{start_column}{row}") not in (None, "")
                for row in range(first + 1, last + 1)
            ):
                merges.remove(merge)
        merges.set("count", str(len(merges)))
        cells = {cell.get("r"): cell for cell in sheet.findall(f".//{{{_NS}}}c")}
        for address, value in values.items():
            if value is None or value == "":
                continue
            cell = cells[address]
            if isinstance(value, (int, float)):
                cell.set("t", "n")
                ET.SubElement(cell, f"{{{_NS}}}v").text = str(value)
            else:
                cell.set("t", "inlineStr")
                inline = ET.SubElement(cell, f"{{{_NS}}}is")
                ET.SubElement(inline, f"{{{_NS}}}t").text = str(value)

        for entry in source.infolist():
            content = source.read(entry)
            if entry.filename == _SHEET:
                content = ET.tostring(sheet, encoding="utf-8")
            elif entry.filename == "xl/workbook.xml" and offset:
                # Preserve workbook namespaces and extend the template's print area.
                content = re.sub(
                    rb"(\!\$B\$3:\$O\$)([0-9]+)",
                    lambda match: match[1] + str(int(match[2]) + offset).encode(),
                    content,
                    count=1,
                )
            result.writestr(entry, content)
    return output.getvalue()


def load_daily_planner_excel(client_code: str, business_date: date) -> bytes:
    database = get_supabase()
    date_string = business_date.isoformat()

    def load(view: str, date_column: str | None, order: str) -> list[dict[str, Any]]:
        query = database.table(view).select("*").eq("client_code", client_code)
        if date_column:
            query = query.eq(date_column, date_string)
        return query.order(order).execute().data or []

    figures = load("vw_daily_figures", "business_date", "sort_order")
    if not figures:
        try:
            sync_daily_planner(client_code, business_date, require_open_business_date=True)
        except ValueError as exc:
            raise DailyPlannerExportError(str(exc)) from exc
        figures = load("vw_daily_figures", "business_date", "sort_order")
    if {item["sort_order"] for item in figures} != set(range(1, 7)):
        raise DailyPlannerExportError(
            "This date has no complete Daily Figures snapshot. Sync Daily Figures from OHIP first."
        )
    arrivals = load("vw_daily_arrivals_transportation", "transport_date", "transport_time")
    departures = load("vw_daily_departures_transportation", "transport_date", "transport_time")
    celebrations = load("vw_daily_inhouse_birthdays", None, "room_no")
    if not load("vw_daily_figures", "business_date", "sort_order"):
        raise DailyPlannerExportError("The synchronized date changed during export. Try again.")
    return build_daily_planner_excel(business_date, figures, arrivals, departures, celebrations)



def list_daily_planner_history_dates(client_code: str) -> list[date]:
    rows = get_supabase().rpc(
        "daily_planner_history_dates", {"p_client_code": client_code}
    ).execute().data or []
    return [date.fromisoformat(row["business_date"]) for row in rows]


def load_daily_planner_history(client_code: str, business_date: date) -> dict[str, Any]:
    snapshot = get_supabase().rpc(
        "daily_planner_history",
        {"p_client_code": client_code, "p_business_date": business_date.isoformat()},
    ).execute().data
    if snapshot is None:
        raise DailyPlannerSnapshotNotFound("There is no complete snapshot for this business date.")
    if not snapshot or {row["sort_order"] for row in snapshot["figures"]} != set(range(1, 7)):
        raise DailyPlannerExportError("There is no complete snapshot for this business date.")
    return snapshot
