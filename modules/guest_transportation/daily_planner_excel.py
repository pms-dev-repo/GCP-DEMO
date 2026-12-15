from datetime import datetime, timedelta, timezone
from io import BytesIO

from openpyxl import Workbook

from services.demo import figures, today
from services.demo_errors import DailyPlannerExportError
from services.guest_transportation_service import load_transportation_guests


def list_daily_planner_history_dates(code):
    return [today(code) - timedelta(days=offset) for offset in (1, 2, 3)]


def load_daily_planner_history(code, day):
    movements = load_transportation_guests(code, day)
    return {
        "figures": figures(code, day),
        "arrivals": [_row(g) for g in movements if g["movement"] == "Arrival"],
        "departures": [_row(g) for g in movements if g["movement"] == "Departure"],
        "celebrations": [{"room_no": "205", "guest_name": "Demo Guest",
                          "celebration": "Anniversary", "remarks": "Demo amenity"}],
        "synced_at": datetime.combine(day, datetime.min.time(), timezone.utc).isoformat(),
    }


def _row(guest):
    return {"guest_name": guest["full_name"], "room_no": guest["room"], "rooms": 1,
            "passengers": guest["stay"]["adults"] + guest["stay"]["children"],
            "transport_flight": guest["transport"]["transport_number"],
            "transport_code": guest["transport"]["station"],
            "confirmation_number": guest["confirmation_number"],
            "operational_notes": guest["transport_assignment"].get("notes", "")}


def build_daily_planner_excel(day, figures, arrivals, departures, celebrations):
    workbook = Workbook()
    workbook.remove(workbook.active)
    for title, entries in (("Figures", figures), ("Arrivals", arrivals),
                           ("Departures", departures), ("Celebrations", celebrations)):
        sheet = workbook.create_sheet(title)
        sheet.append(["GCP Commercial Demo", day.isoformat()])
        if entries:
            columns = list(entries[0])
            sheet.append(columns)
            for entry in entries:
                sheet.append([entry.get(column) for column in columns])
        sheet.freeze_panes = "A3"
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def load_daily_planner_excel(code, day):
    snapshot = load_daily_planner_history(code, day)
    return build_daily_planner_excel(day, *(snapshot[key] for key in ("figures", "arrivals", "departures", "celebrations")))
