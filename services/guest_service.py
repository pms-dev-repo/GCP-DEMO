from datetime import date, datetime

from services.demo import reservations


def _parse_guest_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def load_guests(code, *, arrival_from, arrival_to):
    return [{**guest, "movement": "Arrivals"} for guest in reservations(code)
            if guest["reservation_status"] != "Cancelled"
            and arrival_from <= guest["stay"]["arrival_date"] <= arrival_to]


def filter_guests_by_stay_dates(*, guests, arrival_from, arrival_to, departure_from, departure_to,
                               include_cancellations=False):
    """Filter the fixture rows using the source workspace's date contract."""
    result = []
    for guest in guests:
        if guest["reservation_status"] == "Cancelled" and not include_cancellations:
            continue
        for movement, field, start, end in (
            ("Arrivals", "arrival_date", arrival_from, arrival_to),
            ("Departures", "departure_date", departure_from, departure_to),
        ):
            day = guest["stay"][field]
            if start <= day <= end:
                result.append({**guest, "movement": movement, "id": f"{guest['id']}-{movement.lower()}"})
    return result
