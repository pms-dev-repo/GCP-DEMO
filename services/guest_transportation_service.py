from datetime import datetime

from services.demo import reservations, store, today


def load_transportation_guests(code, day=None):
    business_date = day or today(code)
    result = []
    for guest in reservations(code):
        if guest["reservation_status"] == "Cancelled":
            continue
        for direction in ("Arrival", "Departure"):
            if guest["stay"][f"{direction.lower()}_date"] != business_date:
                continue
            guest_id = f"{guest['id']}-{direction.lower()}"
            result.append({
                **guest, "id": guest_id, "movement": direction,
                "transport": {"transportation_required": guest["room"] != "202",
                              "transfer": "Airport", "carrier": "DB", "transport_number": "DB254",
                              "eta": "14:15", "station": "BGI", "source_type": "Air",
                              "opera_notes": "Demo transfer from main terminal"},
                "transport_assignment": store(code).get("transport", {}).get(guest_id, {}),
            })
    return result


def save_transportation_assignment(code, guest_id, values):
    result = {**values, "updated_at": datetime.now().isoformat(timespec="microseconds")}
    store(code).setdefault("transport", {})[guest_id] = result
    return result
