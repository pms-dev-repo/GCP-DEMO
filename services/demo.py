from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import streamlit as st

from core.config import get_active_client_code, load_client_config


def today(code=None):
    return datetime.now(ZoneInfo(load_client_config(code)["client"]["timezone"])).date()


def store(code=None):
    return st.session_state.setdefault("demo_data", {}).setdefault(code or get_active_client_code(), {})


def record(kind, recipient, detail, code=None):
    store(code).setdefault("history", []).insert(0, {
        "Time": datetime.now().isoformat(timespec="seconds"),
        "Action": kind,
        "Recipient": recipient,
        "Detail": detail,
        "Status": "Simulated",
    })


NAMES = {
    "coral_demo": ("Amelia Rowan", "Mateo Vale", "Nora Finch", "Theo Mercer", "Iris Linden", "Luca Hart"),
    "harbor_demo": ("Maya Shore", "Elio Birch", "Clara Reed", "Rafael Glen", "Ava Wells", "Hugo Brook"),
}


def reservations(code):
    business_date = today(code)
    offsets = ((0, 4), (1, 2), (-3, 0), (-2, 1), (1, 7), (-5, -1))
    statuses = ("Due In", "Due In", "Due Out", "In House", "Cancelled", "Checked Out")
    movements = ("Arrival", "Arrival", "Departure", "In House", "Cancelled", "Checked Out")
    result = []
    for index, (name, (arrival, departure), status, movement) in enumerate(zip(NAMES[code], offsets, statuses, movements), 1):
        result.append({
            "id": f"{code}-{index}", "confirmation_number": f"D-{code[:2].upper()}-{4100 + index}",
            "full_name": name, "guest_name": name, "first_name": name.split()[0],
            "email": f"{name.lower().replace(' ', '.')}@example.invalid",
            "phone": f"+1 202 555 01{index:02}", "room": str(200 + index),
            "room_type": "Ocean Suite" if index == 1 else "Deluxe Room",
            "document_type": "Passport", "document_number": f"DEMO-{index:04}",
            "movement": movement, "reservation_status": status,
            "cancellation_date": business_date if status == "Cancelled" else None,
            "vip_code": "VIP" if index == 1 else "", "source_code": "DIRECT", "market_code": "LEISURE",
            "stay": {"arrival_date": business_date + timedelta(days=arrival),
                     "departure_date": business_date + timedelta(days=departure),
                     "nights": departure - arrival, "adults": 2, "children": int(index == 2)},
        })
    return result


def figures(code, day=None):
    business_date = day or today(code)
    adjustment = 6 if code == "harbor_demo" else 0
    return [
        {"business_date": business_date, "metric": metric, "in_house": house + adjustment,
         "less_departure": departure, "plus_arrivals": arrival,
         "exp_in_house": house + adjustment - departure + arrival, "exo": 0}
        for metric, house, departure, arrival in (
            ("Rooms", 64, 12, 18), ("Persons", 119, 21, 33), ("Children", 16, 3, 4),
        )
    ]
