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


# Each row describes one stay. Both movements come from its dates.
# Nights, adults, children, room type, market, booking source, VIP
_STAYS = (
    (2, 1, 0, "Executive Suite", "CORPORATE", "DIRECT", True),
    (4, 2, 2, "Family Suite", "LEISURE", "DIRECT", False),
    (3, 8, 0, "Four-Bedroom Residence", "GROUP", "AGENCY", False),
    (1, 1, 0, "Deluxe King", "CORPORATE", "GDS", False),
    (3, 2, 0, "Premier King", "LEISURE", "OTA", False),
    (5, 2, 3, "Two-Bedroom Suite", "LEISURE", "AGENCY", True),
    (2, 6, 0, "Three-Bedroom Residence", "GROUP", "DIRECT", False),
    (4, 1, 1, "Deluxe Twin", "LEISURE", "OTA", False),
    (2, 2, 0, "Deluxe King", "LEISURE", "DIRECT", False),
    (1, 1, 0, "Premier King", "CORPORATE", "GDS", False),
    (3, 3, 0, "Junior Suite", "LEISURE", "AGENCY", False),
    (2, 2, 1, "Family Suite", "LEISURE", "DIRECT", False),
    (4, 2, 0, "Executive Suite", "CORPORATE", "DIRECT", True),
)
_FIRST = (
    "Sofia Ethan Naomi Lucas Priya Daniel Hana Oliver Grace Andre Elena Kenji "
    "Camila Noah Isabel Arjun Laura James Zoe Gabriel Fatima Liam Chloe Rafael "
    "Leila Alexander Amara David Aisha Julian Audrey"
).split()
_LAST = (
    "Bennett Kim Alvarez Laurent Patel Rossi Chen Walker Okafor Park Murphy Singh "
    "Morales Clarke Nakamura Wright Silva Shah Brooks Martin Costa Taylor Nguyen "
    "Morgan Tanaka Williams Khan Lopez Edwards Bell Anderson"
).split()


def _daily_stays(code, business_date):
    # Five lead-in days supply departures for the entire two-week window.
    # Key the rotation to the arrival date so a stay survives midnight.
    for offset in range(-12, 8):
        arrival = business_date + timedelta(days=offset)
        day = arrival.toordinal()
        rotation = day % 31
        count = (10, 11, 10, 12, 13, 12, 10)[arrival.weekday()]
        for slot, profile in enumerate(_STAYS[:count]):
            nights, adults, children, room_type, market, source, vip = profile
            if market == "GROUP":
                adults -= (day + slot) % 2
            departure = arrival + timedelta(days=nights)
            if departure < business_date - timedelta(days=7):
                continue
            if arrival >= business_date:
                status, movement = "Due In", "Arrival"
            elif departure == business_date:
                status, movement = "Due Out", "Departure"
            elif departure < business_date:
                status = movement = "Checked Out"
            else:
                status = movement = "In House"

            first = _FIRST[(rotation + 7 * slot) % len(_FIRST)]
            last = _LAST[(3 * rotation + 5 * slot) % len(_LAST)]
            name = f"{first} {last}"
            ref = f"{arrival:%y-%m-%d}-{slot + 10:02}"
            area = (212, 646, 917, 332, 718)[rotation // 7]
            yield {
                "id": f"{code}-{arrival:%Y%m%d}-{slot:02}",
                "confirmation_number": f"D-{code[:2].upper()}-{ref}",
                "full_name": name, "guest_name": name, "first_name": first,
                "email": f"{first.lower()}.{last.lower()}@example.invalid",
                "phone": f"+1 {area} 555 01{rotation % 7 * 13 + slot:02}",
                # Rotate six rooms per profile, longer than the longest stay.
                "room": str((slot + 14) * 100 + day % 6 + 1),
                "room_type": room_type, "document_type": "Passport",
                "document_number": f"DEMO-{ref}", "movement": movement,
                "reservation_status": status, "cancellation_date": None,
                "vip_code": "VIP" if vip else "", "source_code": source,
                "market_code": market,
                "stay": {"arrival_date": arrival, "departure_date": departure,
                         "nights": nights, "adults": adults, "children": children},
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
    result.extend(_daily_stays(code, business_date))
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
