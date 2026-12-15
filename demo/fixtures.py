from datetime import date, timedelta

HOTEL = "GCPHOTEL"
PEOPLE = (
    ("Mira", "Silverfern", "Ms."),
    ("Theo", "Coppervale", "Mr."),
    ("Inez", "Moonridge", "Ms."),
    ("Rory", "Glassbrook", "Mx."),
)


def guests():
    today = date.today()
    for offset in range(-2, 31):
        movement_date = today + timedelta(days=offset)
        for index, (first, last, title) in enumerate(PEOPLE):
            arrival = index < 2
            checkin = movement_date if arrival else movement_date - timedelta(days=3)
            checkout = checkin + timedelta(days=3)
            key = str(900000 + (offset + 2) * 4 + index)
            yield {
                "id": key, "reservation_id": key, "reservation_name_id": key,
                "confirmation_number": f"DEMO-{key}", "client_code": HOTEL, "hotel_id": HOTEL,
                "first_name": first, "last_name": last, "full_name": f"{first} {last}",
                "salutation": title, "title": title, "email": f"{first.lower()}@example.invalid",
                "phone": f"+1202555010{index}", "room": str(201 + index), "room_type": "DLX",
                "room_type_description": "Deluxe Room", "nationality": "US", "language": "en",
                "movement": "Arrivals" if arrival else "Departures",
                "reservation_status": "Reserved" if arrival else "CheckedIn",
                "stay": {"arrival_date": checkin.isoformat(), "departure_date": checkout.isoformat(),
                         "nights": 3, "adults": 2, "children": index % 2, "eta": "15:30"},
                "transport": {"flight_number": "DH101", "flight": "DH101",
                              "transfer": "Airport pickup" if arrival else "Airport drop-off",
                              "arrival_time": "15:30", "departure_time": "11:30"},
            }


def day_rows():
    return [g for g in guests() if g["stay"][
        "arrival_date" if g["movement"] == "Arrivals" else "departure_date"] == date.today().isoformat()]


def folio_rows():
    for guest in guests():
        if guest["movement"] == "Departures":
            yield {
                "hotel_id": HOTEL, "property": HOTEL, "folio_number": str(int(guest["id"]) + 100000),
                "issue_date": guest["stay"]["departure_date"], "window_number": 1,
                "amount": "742.50" if guest["room"] == "203" else "360.00", "currency": "USD",
                "status": "Issued", "room": guest["room"], "confirmation_number": guest["confirmation_number"],
                "folio_sequence": int(guest["id"]), "reservation_id": guest["id"],
            }


def seed():
    today = date.today()
    key = {"client_code": HOTEL, "business_date": today.isoformat()}
    figures = [
        {**key, "sort_order": index, "metric": metric, "in_house": house,
         "less_departure": dep, "plus_arrivals": arr, "exp_in_house": house - dep + arr, "exo": exo}
        for index, (metric, house, dep, arr, exo) in enumerate([
            ("Adults", 28, 4, 4, 0), ("Children -18", 4, 1, 1, None),
            ("Children -12", 3, 0, 0, None), ("Children -3", 1, 0, 0, None),
            ("Persons", 36, 5, 5, 0), ("Rooms", 14, 2, 2, 0),
        ], 1)
    ]
    templates = [
        {"id": f"00000000-0000-4000-8000-{i:012d}", "client_code": HOTEL,
         "name": name, "category": category, "status": "Active", "version": 1,
         "language": "EN", "subject": name, "formatting": {},
         "content": "Dear {{guest_name}},\n\n" + body + "\n\nKind regards,\n{{hotel_name}}"}
        for i, (name, category, body) in enumerate((
            ("Welcome letter", "Guest Letter", "Welcome to {{hotel_name}}. We look forward to seeing you on {{arrival_date}}."),
            ("Thank-you letter", "Guest Letter", "Thank you for staying with us. We hope to welcome you back soon."),
        ), 1)
    ]
    return {
        "communication_templates": templates,
        "app_users": [{"id": "00000000-0000-4000-8000-000000000001", "hotel_id": HOTEL,
                       "full_name": "Demo Administrator", "role": "Hotel Admin", "status": "Active",
                       "email": "demo@hotel.example", "created_at": today.isoformat()}],
        "vw_daily_figures": figures, "gf_issued_folios": list(folio_rows()),
        "rpt_statistics_manager": [{"business_date": today.isoformat(), "property": HOTEL,
                                    "arrival_rooms": 2, "departure_rooms": 2, "occupied_rooms": 14,
                                    "occupancy_pct": 70, "total_revenue": 3100, "room_revenue": 2700}],
        "rpt_room_performance": [{"property": HOTEL, "room": str(201 + i), "room_nights": 19 - i,
                                  "stay_count": 5, "room_no": str(201 + i)} for i in range(4)],
        "rpt_repeat_guest_monthly": [{"property": HOTEL, "calendar_year": today.year, "stay_month": i,
                                      "total_guests": 85, "repeat_guests": 22} for i in range(1, 13)],
        "openflights_airlines": [{"name": "Demo Horizon Air", "iata_code": "DH", "icao_code": "DMH",
                                 "country": "United States", "active": True}],
        "openflights_airports": [
            {"name": name, "iata_code": code, "city": city, "country": "United States"}
            for name, code, city in (("Demo Harbor Airport", "XDH", "Harbor City"),
                                      ("Demo Valley Airport", "XDV", "Silver Valley"))],
        "openflights_routes": [{"airline_code": "DH", "source_airport_code": "XDH",
                                "destination_airport_code": "XDV", "stops": 0}],
    }


def planner_snapshot(business_date):
    from datetime import datetime, timezone
    groups = {"arrivals": [], "departures": []}
    for guest in guests():
        is_arrival = guest["movement"] == "Arrivals"
        stay = guest["stay"]
        if stay["arrival_date" if is_arrival else "departure_date"] != business_date:
            continue
        groups["arrivals" if is_arrival else "departures"].append({
            "room_no": guest["room"], "guest_name": guest["full_name"], "rooms": 1,
            "passengers": stay["adults"] + stay["children"], "transport_flight": "DH101",
            "transport_time": "15:30" if is_arrival else "11:30",
            "expected_arrival_time": "16:15", "expected_departure_time": "10:45",
            "transport_code": "DEMO", "number_of_nights": stay["nights"], "prev_stays": 0,
        })
    figures = [{**row, "business_date": business_date} for row in seed()["vw_daily_figures"]]
    return {"business_date": business_date, "synced_at": datetime.now(timezone.utc).isoformat(),
            "figures": figures, **groups, "celebrations": []}
